"""Stage orchestration, resumption and error/cancel handling."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from vidtrans.config import Settings
from vidtrans.domain.errors import TaskCancelled, VidtransError
from vidtrans.domain.models import StageName, StageStatus, TaskRecord
from vidtrans.logging import TaskLogger, log_event, reset_task_id, set_task_id
from vidtrans.pipeline import stages
from vidtrans.pipeline.artifacts import ArtifactManifest
from vidtrans.pipeline.context import DBTaskCancelCheck, PipelineBackend, PipelineContext

_STAGE_HANDLERS: dict[StageName, Callable[..., stages.StageResult]] = {
    StageName.PREPARE: stages.stage_prepare,
    StageName.DOWNLOAD: stages.stage_download,
    StageName.SOURCE: stages.stage_source,
    StageName.TRANSLATE: stages.stage_translate,
    StageName.TTS: stages.stage_tts,
    StageName.RENDER: stages.stage_render,
    StageName.UPLOAD: stages.stage_upload,
}

# Stages whose artifacts feed later stages; rerunning one invalidates all
# downstream stages so stale outputs from an earlier attempt are never reused.
_DEPENDENT_STAGES = frozenset(
    {
        StageName.DOWNLOAD,
        StageName.SOURCE,
        StageName.TRANSLATE,
        StageName.TTS,
        StageName.RENDER,
    }
)


def _stage_handler(stage: StageName) -> Callable[..., stages.StageResult]:
    return _STAGE_HANDLERS[stage]


def _duration_ms(started: float) -> float:
    """Return elapsed wall time rounded to hundredths of a millisecond."""

    return round((time.perf_counter() - started) * 1000, 2)


def run_task(
    task: TaskRecord,
    *,
    backend: PipelineBackend,
    settings: Settings,
    repository,
    settings_service=None,
    logger: TaskLogger | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> TaskRecord:
    """Execute all pending stages, persisting progress and final state.

    Also binds the task id for structured logging and emits ``task.start`` /
    ``task.end`` (or ``task.error`` when an unexpected exception escapes) with
    duration and status. Stage execution emits ``stage.start``, ``stage.end``
    and ``stage.error`` events.
    """

    token = set_task_id(task.id)
    started = time.perf_counter()
    log_event("task.start", message=f"task {task.id} started", task_id=task.id)
    try:
        result = _execute_task(
            task,
            backend=backend,
            settings=settings,
            repository=repository,
            settings_service=settings_service,
            logger=logger,
            is_cancelled=is_cancelled,
        )
    except BaseException as exc:
        log_event(
            "task.error",
            level="error",
            message=f"task {task.id} aborted: {type(exc).__name__}",
            task_id=task.id,
            duration_ms=_duration_ms(started),
            error_type=type(exc).__name__,
            error=str(exc),
        )
        raise
    else:
        log_event(
            "task.end",
            message=f"task {task.id} {result.status.value}",
            task_id=task.id,
            status=result.status.value,
            duration_ms=_duration_ms(started),
        )
        return result
    finally:
        reset_task_id(token)


def _execute_task(
    task: TaskRecord,
    *,
    backend: PipelineBackend,
    settings: Settings,
    repository,
    settings_service=None,
    logger: TaskLogger | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> TaskRecord:
    """Run pending pipeline stages and return the persisted final task state."""

    workdir: Path = settings.work_dir / task.id
    workdir.mkdir(parents=True, exist_ok=True)
    manifest = ArtifactManifest.load(workdir)
    cancel_check = is_cancelled or DBTaskCancelCheck(repository, task.id)
    secrets = settings_service.secret_values() if settings_service is not None else []
    active_logger = logger or TaskLogger(workdir / "task.log", secrets)

    def progress(stage: StageName, value: float, message: str = "") -> None:
        repository.update_stage(task.id, stage, StageStatus.RUNNING, value, message)

    context = PipelineContext(
        task=task,
        workdir=workdir,
        options=task.options,
        settings=settings,
        log=active_logger,
        is_cancelled=cancel_check,
        progress=progress,
        repository=repository,
        settings_service=settings_service,
    )

    for stage in StageName:
        if stage == StageName.FINALIZE:
            continue
        current_stages = {item.name: item.status for item in repository.get_stages(task.id)}
        status = current_stages.get(stage.value)
        if status == StageStatus.SKIPPED.value:
            continue
        if status == StageStatus.SUCCEEDED.value and manifest.validate(
            stage.value, media_probe=backend.probe_media
        ):
            continue
        if cancel_check():
            return _cancel(task, repository, active_logger, stage)
        if stage in _DEPENDENT_STAGES:
            repository.reset_stages_after(task.id, stage.value)
        repository.update_stage(task.id, stage, StageStatus.RUNNING, 0.0, "")
        stage_started = time.perf_counter()
        log_event(
            "stage.start",
            message=f"stage {stage.value} started",
            task_id=task.id,
            stage=stage.value,
        )
        try:
            handler = _stage_handler(stage)
            if stage in {StageName.SOURCE, StageName.TRANSLATE, StageName.TTS, StageName.RENDER, StageName.UPLOAD}:
                result = handler(context, backend, manifest)
            else:
                result = handler(context, backend)
        except TaskCancelled:
            log_event(
                "stage.end",
                level="warning",
                message=f"stage {stage.value} cancelled",
                task_id=task.id,
                stage=stage.value,
                status="cancelled",
                duration_ms=_duration_ms(stage_started),
            )
            active_logger.warning(f"任务在 {stage.value} 阶段被取消")
            repository.update_stage(task.id, stage, StageStatus.CANCELLED, message="已取消")
            return _cancel(task, repository, active_logger, stage)
        except VidtransError as exc:
            log_event(
                "stage.error",
                level="error",
                message=f"stage {stage.value} failed: {exc.code}",
                task_id=task.id,
                stage=stage.value,
                duration_ms=_duration_ms(stage_started),
                error_code=exc.code,
                error_type=type(exc).__name__,
                error=exc.message,
                detail=exc.detail,
            )
            detail = f" | {exc.detail}" if exc.detail else ""
            active_logger.error(f"{stage.value} 阶段失败: {exc.code}: {exc.message}{detail}")
            repository.update_stage(task.id, stage, StageStatus.FAILED, message=exc.message)
            repository.fail_task(
                task.id,
                error_code=exc.code,
                error_message=exc.message,
                stage=stage.value,
            )
            return repository.require_task(task.id)
        except Exception as exc:  # noqa: BLE001 - convert unknown failures to a task state
            log_event(
                "stage.error",
                level="error",
                message=f"stage {stage.value} failed: {type(exc).__name__}",
                task_id=task.id,
                stage=stage.value,
                duration_ms=_duration_ms(stage_started),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            active_logger.error(f"{stage.value} 阶段内部错误: {type(exc).__name__}: {exc}")
            message = f"内部错误（{stage.value}），请查看任务日志"
            repository.update_stage(task.id, stage, StageStatus.FAILED, message=message)
            repository.fail_task(
                task.id,
                error_code="internal_error",
                error_message=message,
                stage=stage.value,
            )
            return repository.require_task(task.id)
        if result.files:
            manifest.record(stage.value, result.files, result.meta)
        message = "完成"
        repository.update_stage(task.id, stage, StageStatus.SUCCEEDED, 1.0, message)
        active_logger.info(f"{stage.value} 阶段完成")
        log_event(
            "stage.end",
            message=f"stage {stage.value} completed",
            task_id=task.id,
            stage=stage.value,
            status="succeeded",
            duration_ms=_duration_ms(stage_started),
        )

    result_payload = {"manifest": manifest.as_dict()}
    upload_meta = manifest.meta(StageName.UPLOAD)
    if upload_meta:
        result_payload["uploads"] = upload_meta.get("uploads", [])
    repository.complete_task(task.id, result=result_payload, artifacts=manifest.as_dict())
    active_logger.info("任务完成")
    return repository.require_task(task.id)


def _cancel(task: TaskRecord, repository, logger: TaskLogger, stage: StageName) -> TaskRecord:
    logger.warning("任务取消已生效")
    repository.mark_cancelled(task.id)
    return repository.require_task(task.id)
