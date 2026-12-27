"""Stage orchestration, resumption and error/cancel handling."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from vidtrans.config import Settings
from vidtrans.domain.errors import TaskCancelled, VidtransError
from vidtrans.domain.models import StageName, StageStatus, TaskRecord
from vidtrans.logging import TaskLogger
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
    """Execute all pending stages, persisting progress and final state."""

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
        try:
            handler = _stage_handler(stage)
            if stage in {StageName.SOURCE, StageName.TRANSLATE, StageName.TTS, StageName.RENDER, StageName.UPLOAD}:
                result = handler(context, backend, manifest)
            else:
                result = handler(context, backend)
        except TaskCancelled:
            active_logger.warning(f"任务在 {stage.value} 阶段被取消")
            repository.update_stage(task.id, stage, StageStatus.CANCELLED, message="已取消")
            return _cancel(task, repository, active_logger, stage)
        except VidtransError as exc:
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
