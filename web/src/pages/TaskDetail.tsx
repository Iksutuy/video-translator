import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, getErrorMessage } from "../api/client";
import type { TaskStatus } from "../api/types";
import { useApp } from "../app/AppContext";
import { ArtifactList, UploadResults } from "../components/ArtifactList";
import { ErrorNotice, LoadingState } from "../components/Feedback";
import {
  ArrowLeftIcon,
  ClockIcon,
  ExternalLinkIcon,
  GlobeIcon,
  PauseIcon,
  RefreshIcon,
  WarningIcon,
} from "../components/icons";
import { StagePanel } from "../components/StagePanel";
import { Button, buttonClassName } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Chip, StatusChip } from "../components/ui/Chip";
import { useToast } from "../components/ui/Toast";
import { useTaskEvents, type TaskConnectionState } from "../hooks/useTaskEvents";
import { formatDateTime, formatDuration, languageLabel, platformLabel } from "../lib/format";
import { STATUS_ACCENTS, TASK_STATUS_LABELS, isTerminalStatus } from "../lib/status";

/** Human-readable SSE connection state. */
function connectionText(connection: TaskConnectionState, status: TaskStatus | undefined): string {
  switch (connection) {
    case "connecting":
      return "正在连接实时进度…";
    case "open":
      return "实时更新已连接";
    case "reconnecting":
      return "实时连接中断，正在重连…";
    case "closed":
      return status && isTerminalStatus(status) ? "任务已结束，实时更新已停止" : "实时更新未连接";
  }
}

/**
 * Collapsible task log tail. Loads the last 200 sanitized lines when opened and
 * refreshes whenever the task status changes while the panel is open.
 */
function LogPanel({ taskId, status }: { taskId: string; status: TaskStatus }): React.JSX.Element {
  const [open, setOpen] = useState(false);
  const [logs, setLogs] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const text = await api.getLogs(taskId, 200);
      setLogs(text);
    } catch (loadError) {
      setError(getErrorMessage(loadError));
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    if (open) {
      void load();
    }
  }, [open, load, status]);

  const content = loading && logs === null ? "加载中…" : logs && logs.length > 0 ? logs : "暂无日志";

  return (
    <Card padding="md" aria-labelledby="log-panel-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="log-panel-heading" className="font-pop-display text-pop-title text-on-surface">
          日志
        </h2>
        <Button variant="outlined" aria-expanded={open} aria-controls="task-log-panel" onClick={() => setOpen((value) => !value)}>
          {open ? "收起日志" : "展开日志"}
        </Button>
      </div>
      {open ? (
        <div id="task-log-panel" className="mt-3 flex flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-pop-label text-on-surface-variant">最后 200 行（已脱敏）</span>
            <Button variant="outlined" loading={loading} onClick={() => void load()}>
              <RefreshIcon className="size-4" />
              刷新
            </Button>
          </div>
          {error ? (
            <p role="alert" className="flex items-start gap-1.5 text-pop-label font-semibold text-error">
              <WarningIcon className="mt-0.5 size-4" />
              <span>{error}</span>
            </p>
          ) : null}
          <pre
            tabIndex={0}
            aria-label="任务日志"
            className="max-h-80 overflow-auto rounded-field border-2 border-outline bg-surface-container-lowest p-3 font-pop-mono text-pop-label leading-pop-normal text-on-surface"
          >
            {content}
          </pre>
        </div>
      ) : null}
    </Card>
  );
}

/** One metadata row in the task info card. */
function InfoRow({ label, children }: { label: string; children: React.ReactNode }): React.JSX.Element {
  return (
    <div className="flex items-start justify-between gap-3">
      <dt className="shrink-0 text-on-surface-variant">{label}</dt>
      <dd className="min-w-0 break-words text-right font-semibold text-on-surface">{children}</dd>
    </div>
  );
}

/**
 * Task detail page: status card with cancel/retry actions, live SSE updates
 * (auto-reconnect while non-terminal, stop at terminal), stage stepper, overall
 * progress, artifact preview/download list, upload results, logs and options
 * summary. Error / loading / not-found states are handled explicitly.
 */
export function TaskDetail(): React.JSX.Element {
  const params = useParams<{ id: string }>();
  const taskId = params.id;
  const { options } = useApp();
  const { toast } = useToast();
  const { task, connection, error, applyTask, reload } = useTaskEvents(taskId);
  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const handleCancel = async () => {
    if (!task || cancelling) {
      return;
    }
    setCancelling(true);
    setActionError(null);
    try {
      const updated = await api.cancelTask(task.id);
      applyTask(updated);
      toast(updated.cancel_requested ? "已请求取消，任务会在当前步骤结束后停止" : "任务已取消", { tone: "success" });
    } catch (cancelError) {
      const message = getErrorMessage(cancelError);
      setActionError(message);
      toast(message, { tone: "error" });
    } finally {
      setCancelling(false);
    }
  };

  const handleRetry = async () => {
    if (!task || retrying) {
      return;
    }
    setRetrying(true);
    setActionError(null);
    try {
      const updated = await api.retryTask(task.id);
      applyTask(updated);
      toast("已重新加入队列，将复用已完成的阶段", { tone: "success" });
    } catch (retryError) {
      const message = getErrorMessage(retryError);
      setActionError(message);
      toast(message, { tone: "error" });
    } finally {
      setRetrying(false);
    }
  };

  if (!task && !error) {
    return <LoadingState label="正在加载任务…" />;
  }

  if (!task) {
    return (
      <div className="flex flex-col gap-4">
        <ErrorNotice
          title="无法加载任务"
          message={error ?? "任务不存在或已被删除"}
          hint="请确认任务 ID 是否正确；若刚刚创建，请返回任务列表查看。"
          action={
            <div className="flex flex-wrap gap-2">
              <Button variant="outlined" onClick={reload}>
                <RefreshIcon className="size-4" />
                重新加载
              </Button>
              <Link to="/history" className={buttonClassName({ variant: "outlined" })}>
                返回任务列表
              </Link>
            </div>
          }
        />
      </div>
    );
  }

  const active = task.status === "queued" || task.status === "running";
  const retryable = task.status === "failed" || task.status === "cancelled";
  const subtitleModeLabel =
    options.subtitle_modes.find((mode) => mode.value === task.options.subtitle_mode)?.label ?? task.options.subtitle_mode;
  const subtitleSourceLabel =
    options.subtitle_sources.find((source) => source.value === task.options.subtitle_source)?.label ??
    task.options.subtitle_source;
  const dubbingLabel =
    options.dubbing_modes.find((mode) => mode.value === task.options.dubbing_mode)?.label ?? task.options.dubbing_mode;
  const uploadLabel = task.options.upload_backend
    ? (options.upload_backends.find((backend) => backend.value === task.options.upload_backend)?.label ??
      task.options.upload_backend)
    : "跟随设置";

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/history" className="inline-flex min-h-11 items-center gap-2 rounded-pill px-2 text-pop-label font-semibold text-secondary underline">
          <ArrowLeftIcon className="size-4" />
          返回任务列表
        </Link>
        <span role="status" aria-live="polite" className="text-pop-label text-on-surface-variant">
          <span className="sr-only">任务状态：</span>
          {TASK_STATUS_LABELS[task.status]}
        </span>
      </div>

      {error && task ? (
        <ErrorNotice
          title="实时更新异常"
          message={error}
          hint="可点击重新连接；已显示的数据仍然有效。"
          action={
            <Button variant="outlined" onClick={reload}>
              <RefreshIcon className="size-4" />
              重新连接
            </Button>
          }
        />
      ) : null}

      {actionError ? <ErrorNotice title="操作失败" message={actionError} hint="请稍后重试；若任务状态已变化，页面会自动刷新。" /> : null}

      <Card accent={STATUS_ACCENTS[task.status]} padding="md" aria-labelledby="task-title-heading">
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h1 id="task-title-heading" className="break-words font-pop-display text-pop-headline leading-pop-tight text-on-surface">
                  {task.title ?? "未命名视频"}
                </h1>
                <StatusChip status={task.status} />
                {task.cancel_requested && active ? <Chip tone="warning">已请求取消</Chip> : null}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-pop-label text-on-surface-variant">
                <span className="inline-flex items-center gap-1">
                  <GlobeIcon className="size-4" />
                  {platformLabel(task.platform)}
                </span>
                <span className="inline-flex items-center gap-1">
                  <ClockIcon className="size-4" />
                  {formatDuration(task.duration_s)}
                </span>
                <span>创建于 {formatDateTime(task.created_at)}</span>
                <span>
                  任务 ID：<span className="break-all font-pop-mono">{task.id}</span>
                </span>
                {task.attempt > 1 ? <span>第 {task.attempt} 次尝试</span> : null}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              {active ? (
                <Button
                  variant="danger"
                  loading={cancelling}
                  disabled={task.cancel_requested || cancelling}
                  onClick={() => void handleCancel()}
                >
                  <PauseIcon className="size-4" />
                  {task.cancel_requested ? "正在取消…" : "取消任务"}
                </Button>
              ) : null}
              {retryable ? (
                <Button loading={retrying} disabled={retrying} onClick={() => void handleRetry()}>
                  <RefreshIcon className="size-4" />
                  重试任务
                </Button>
              ) : null}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-pop-label">
            <a
              href={task.source_url}
              target="_blank"
              rel="noreferrer noopener"
              className="inline-flex min-h-11 items-center gap-1 break-all font-semibold text-secondary underline"
            >
              <ExternalLinkIcon className="size-4" />
              查看原视频链接
            </a>
            <span role="status" aria-live="polite" className="text-on-surface-variant">
              {connectionText(connection, task.status)}
            </span>
          </div>

          {task.status === "failed" ? (
            <div
              role="alert"
              className="rounded-field border-2 border-pop-line bg-error-container p-3 text-on-error-container"
            >
              <p className="flex items-center gap-2 font-semibold">
                <WarningIcon className="size-5" />
                任务失败{task.error_code ? `（${task.error_code}）` : ""}
              </p>
              <p className="mt-1 break-words text-pop-label leading-pop-normal">
                {task.error_message ?? "未提供错误信息，请查看日志或重试。"}
              </p>
              <p className="mt-1 text-pop-label leading-pop-normal">
                可修正设置或上传 Cookie 后点击「重试任务」；已完成的阶段会复用，不会重复计费。
              </p>
            </div>
          ) : null}
          {task.status === "cancelled" ? (
            <p className="text-pop-label text-on-surface-variant">任务已取消，可点击「重试任务」重新排队。</p>
          ) : null}
          {task.status === "succeeded" ? (
            <p className="text-pop-label text-on-surface-variant">任务已完成，可在下方预览成片并下载全部产物。</p>
          ) : null}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="flex flex-col gap-4 lg:col-span-2">
          <StagePanel task={task} />
          <ArtifactList taskId={task.id} artifacts={task.artifacts ?? []} />
          <UploadResults uploads={task.result?.uploads ?? []} />
        </div>
        <div className="flex flex-col gap-4">
          <LogPanel taskId={task.id} status={task.status} />
          <Card padding="md" aria-labelledby="task-info-heading">
            <h2 id="task-info-heading" className="font-pop-display text-pop-title text-on-surface">
              任务信息
            </h2>
            <dl className="mt-3 flex flex-col gap-2 text-pop-label">
              <InfoRow label="字幕模式">{subtitleModeLabel}</InfoRow>
              <InfoRow label="字幕来源">{subtitleSourceLabel}</InfoRow>
              <InfoRow label="目标语言">{languageLabel(task.options.target_language, options.languages)}</InfoRow>
              <InfoRow label="配音模式">{dubbingLabel}</InfoRow>
              <InfoRow label="上传目标">{uploadLabel}</InfoRow>
              <InfoRow label="开始时间">{formatDateTime(task.started_at)}</InfoRow>
              <InfoRow label="结束时间">{formatDateTime(task.finished_at)}</InfoRow>
            </dl>
            <div className="mt-4 flex flex-wrap gap-2">
              <Link to="/" className={buttonClassName({ variant: "outlined" })}>
                返回译制台
              </Link>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}

