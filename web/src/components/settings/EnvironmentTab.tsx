import { useCallback, useEffect, useState } from "react";

import { api, getErrorMessage } from "../../api/client";
import type { EnvironmentStatus, RuntimeSource } from "../../api/types";
import { asrModelKindLabel, formatModelLanguages } from "../../lib/asrModels";
import { formatBytes, formatCheckValue } from "../../lib/format";
import {
  CheckIcon,
  DownloadIcon,
  MinusIcon,
  RefreshIcon,
  TrashIcon,
  WarningIcon,
} from "../icons";
import { ErrorNotice, LoadingState } from "../Feedback";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Chip } from "../ui/Chip";
import { Dialog } from "../ui/Dialog";
import { useToast } from "../ui/Toast";

const SOURCE_LABELS: Record<RuntimeSource, string> = {
  bundled: "内置",
  managed: "受管安装",
  env: "环境变量",
  path: "PATH",
  dev: "开发环境",
  missing: "未找到",
  system: "系统",
};

type DeleteTarget =
  | { kind: "version"; toolId: string; toolLabel: string; version: string }
  | { kind: "model"; name: string; label: string };

/** Resolve a runtime source enum to its Chinese display label. */
function sourceLabel(source: RuntimeSource): string {
  return SOURCE_LABELS[source] ?? source;
}

/** Props for {@link EnvironmentTab}. */
export interface EnvironmentTabProps {
  /** Called after a successful tool/model mutation (capabilities may change). */
  onChanged?: () => void;
}

/**
 * 运行环境 tab: loads `GET /api/v1/environment` and renders checks, managed
 * tools (yt-dlp, ffmpeg/ffprobe) with install/activate/rollback/delete actions
 * and local ASR model downloads. Every mutation refreshes `GET /environment`
 * before updating the view; destructive deletes go through a confirm dialog.
 */
export function EnvironmentTab({ onChanged }: EnvironmentTabProps): React.JSX.Element {
  const { toast } = useToast();
  const [status, setStatus] = useState<EnvironmentStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DeleteTarget | null>(null);
  const [deleting, setDeleting] = useState(false);

  /** Fetch the environment status; `showLoading` shows the blocking spinner. */
  const load = useCallback(async (showLoading: boolean) => {
    if (showLoading) {
      setLoading(true);
    }
    try {
      const next = await api.getEnvironment();
      setStatus(next);
      setError(null);
    } catch (loadError) {
      setError(getErrorMessage(loadError));
    } finally {
      if (showLoading) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void load(true);
  }, [load]);

  /**
   * Run a non-destructive mutation, then refresh `GET /environment` and notify
   * the page so capability badges can update.
   */
  const runMutation = async (key: string, action: () => Promise<unknown>, successMessage: string) => {
    setBusyKey(key);
    setActionError(null);
    try {
      await action();
      const next = await api.getEnvironment();
      setStatus(next);
      setError(null);
      toast(successMessage, { tone: "success" });
      onChanged?.();
    } catch (mutationError) {
      const message = getErrorMessage(mutationError);
      setActionError(message);
      toast(message, { tone: "error" });
    } finally {
      setBusyKey(null);
    }
  };

  /** Delete the version/model chosen in the confirmation dialog, then refresh. */
  const confirmDelete = async () => {
    if (!deleteTarget) {
      return;
    }
    setDeleting(true);
    setActionError(null);
    try {
      if (deleteTarget.kind === "version") {
        await api.deleteToolVersion(deleteTarget.toolId, deleteTarget.version);
      } else {
        await api.deleteModel(deleteTarget.name);
      }
      const next = await api.getEnvironment();
      setStatus(next);
      setError(null);
      toast(
        deleteTarget.kind === "version"
          ? `已删除版本 ${deleteTarget.version}`
          : `已删除模型 ${deleteTarget.label}`,
        { tone: "success" },
      );
      setDeleteTarget(null);
      onChanged?.();
    } catch (deleteError) {
      const message = getErrorMessage(deleteError);
      setActionError(message);
      toast(message, { tone: "error" });
    } finally {
      setDeleting(false);
    }
  };

  if (loading && !status) {
    return <LoadingState label="正在检查运行环境…" />;
  }

  if (error && !status) {
    return (
      <ErrorNotice
        title="无法加载运行环境"
        message={error}
        hint="请确认后端服务可用后重试。"
        action={
          <Button variant="outlined" onClick={() => void load(true)}>
            <RefreshIcon className="size-4" />
            重试
          </Button>
        }
      />
    );
  }

  if (!status) {
    return <p className="text-pop-label text-on-surface-variant">暂无运行环境信息。</p>;
  }

  const requiredFailed = status.checks.filter((check) => check.required && !check.ok);
  const optionalFailed = status.checks.filter((check) => !check.required && !check.ok);
  const deleteTitle = deleteTarget
    ? deleteTarget.kind === "version"
      ? `删除 ${deleteTarget.toolLabel} ${deleteTarget.version}？`
      : `删除本地 ASR 模型 ${deleteTarget.label}？`
    : "";
  const deleteDescription =
    deleteTarget?.kind === "version"
      ? "删除后该版本不可用于激活或回滚；如正在使用，请先切换到其他版本。"
      : "删除后需重新下载才能离线使用本地 ASR。";

  return (
    <div className="flex flex-col gap-5">
      {error ? (
        <ErrorNotice
          title="刷新运行环境失败"
          message={error}
          hint="当前显示的是上一次成功读取的环境状态。"
        />
      ) : null}
      {actionError ? (
        <div
          role="alert"
          className="rounded-field border-2 border-pop-line bg-error-container p-3 text-on-error-container"
        >
          <p className="flex items-start gap-1.5 font-semibold">
            <WarningIcon className="mt-0.5 size-4 shrink-0" />
            <span>{actionError}</span>
          </p>
        </div>
      ) : null}

      <Card padding="md" role="region" aria-labelledby="environment-checks-heading">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="environment-checks-heading" className="font-pop-display text-pop-title text-on-surface">
              环境检查
            </h2>
            <p className="mt-1 text-pop-label text-on-surface-variant">
              平台 {status.platform} · 检查时间 {status.checked_at}
            </p>
          </div>
          <Button variant="outlined" loading={loading} onClick={() => void load(true)}>
            <RefreshIcon className="size-4" />
            刷新
          </Button>
        </div>
        {requiredFailed.length > 0 ? (
          <div
            role="alert"
            className="mt-3 rounded-field border-2 border-pop-line bg-error-container p-3 text-on-error-container"
          >
            <p className="flex items-start gap-1.5 font-semibold">
              <WarningIcon className="mt-0.5 size-4 shrink-0" />
              <span>必需环境检查未通过：{requiredFailed.map((check) => check.label || check.name).join("、")}</span>
            </p>
          </div>
        ) : null}
        {optionalFailed.length > 0 ? (
          <div
            role="status"
            className="mt-3 rounded-field border-2 border-pop-line bg-warning-container p-3 text-on-warning-container"
          >
            <p className="flex items-start gap-1.5 font-semibold">
              <WarningIcon className="mt-0.5 size-4 shrink-0" />
              <span>可选检查未通过：{optionalFailed.map((check) => check.label || check.name).join("、")}</span>
            </p>
          </div>
        ) : null}
        <ul className="mt-4 flex flex-col gap-2">
          {status.checks.map((check) => {
            const parts = [formatCheckValue(check.value), check.detail, check.path].filter(Boolean);
            return (
              <li
                key={check.name}
                className="flex flex-wrap items-start justify-between gap-2 rounded-field border-2 border-pop-line bg-surface-container-lowest p-3"
              >
                <div className="min-w-0 flex-1">
                  <p className="font-semibold text-on-surface">{check.label || check.name}</p>
                  <p className="mt-0.5 break-words text-pop-label text-on-surface-variant">
                    {parts.join(" · ")}
                    {parts.length > 0 ? " · " : ""}
                    来源：{sourceLabel(check.source)}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Chip tone="neutral">{check.required ? "必需" : "可选"}</Chip>
                  {check.ok ? (
                    <Chip tone="success" icon={<CheckIcon className="size-3.5" />}>
                      通过
                    </Chip>
                  ) : check.required ? (
                    <Chip tone="error" icon={<WarningIcon className="size-3.5" />}>
                      未通过
                    </Chip>
                  ) : (
                    <Chip tone="warning" icon={<WarningIcon className="size-3.5" />}>
                      警告
                    </Chip>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </Card>

      <Card padding="md" role="region" aria-labelledby="environment-tools-heading">
        <h2 id="environment-tools-heading" className="font-pop-display text-pop-title text-on-surface">
          运行时工具
        </h2>
        <p className="mt-1 text-pop-label text-on-surface-variant">
          管理 yt-dlp 与 ffmpeg/ffprobe 的受管版本；安装、激活、回滚或删除后会重新读取环境状态。
        </p>
        <div className="mt-4 flex flex-col gap-4">
          {status.tools.map((tool) => {
            const toolHeadingId = `environment-tool-${tool.id}-heading`;
            const rollbackKey = `rollback:${tool.id}`;
            return (
              <section
                key={tool.id}
                aria-labelledby={toolHeadingId}
                className="rounded-card border-2 border-pop-line bg-surface-container-lowest p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 id={toolHeadingId} className="font-pop-display text-pop-title text-on-surface">
                      {tool.label}
                    </h3>
                    <p className="mt-1 text-pop-label text-on-surface-variant">
                      {tool.description}
                      {tool.notes ? ` · ${tool.notes}` : ""}
                    </p>
                  </div>
                  {tool.previous_version ? (
                    <Button
                      variant="outlined"
                      loading={busyKey === rollbackKey}
                      disabled={busyKey !== null}
                      onClick={() =>
                        void runMutation(
                          rollbackKey,
                          () => api.rollbackTool(tool.id),
                          `已回滚 ${tool.label} 到 ${tool.previous_version}`,
                        )
                      }
                    >
                      <RefreshIcon className="size-4" />
                      回滚到 {tool.previous_version}
                    </Button>
                  ) : null}
                </div>
                <div className="mt-3 flex flex-col gap-1 text-pop-label text-on-surface">
                  <p className="font-semibold">
                    当前版本：{tool.current.version || "未找到"}（来源：{sourceLabel(tool.current.source)}）
                  </p>
                  {tool.current.path ? (
                    <p className="break-all text-on-surface-variant">路径：{tool.current.path}</p>
                  ) : null}
                  {!tool.current.ok && tool.current.message ? (
                    <p role="alert" className="flex items-start gap-1.5 font-semibold text-error">
                      <WarningIcon className="mt-0.5 size-4 shrink-0" />
                      <span>{tool.current.message}</span>
                    </p>
                  ) : null}
                  <p className="text-on-surface-variant">
                    受管激活版本：{tool.active_version ?? "无"}
                    {tool.previous_version ? ` · 可回滚版本：${tool.previous_version}` : ""}
                  </p>
                </div>
                <div className="mt-4 grid gap-4 md:grid-cols-2">
                  <div>
                    <h4 className="font-semibold text-on-surface">可安装版本</h4>
                    {tool.available.length === 0 ? (
                      <p className="mt-1 text-pop-label text-on-surface-variant">暂无可用版本。</p>
                    ) : (
                      <ul className="mt-2 flex flex-col gap-2">
                        {tool.available.map((version) => {
                          const installKey = `install:${tool.id}:${version.version}`;
                          return (
                            <li
                              key={version.version}
                              className="rounded-field border-2 border-pop-line bg-surface-container-low p-3"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div>
                                  <p className="font-semibold text-on-surface">
                                    {version.version}
                                    {version.label ? `（${version.label}）` : ""}
                                  </p>
                                  <p className="text-pop-label text-on-surface-variant">
                                    {formatBytes(version.size_bytes)}
                                    {version.notes ? ` · ${version.notes}` : ""}
                                  </p>
                                </div>
                                <Button
                                  variant="outlined"
                                  loading={busyKey === installKey}
                                  disabled={busyKey !== null}
                                  aria-label={`安装 ${tool.label} ${version.version}`}
                                  onClick={() =>
                                    void runMutation(
                                      installKey,
                                      () => api.installTool(tool.id, version.version),
                                      `已安装 ${tool.label} ${version.version}，请在已安装版本中启用`,
                                    )
                                  }
                                >
                                  安装
                                </Button>
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                  <div>
                    <h4 className="font-semibold text-on-surface">已安装版本</h4>
                    {tool.installed.length === 0 ? (
                      <p className="mt-1 text-pop-label text-on-surface-variant">尚未安装受管版本。</p>
                    ) : (
                      <ul className="mt-2 flex flex-col gap-2">
                        {tool.installed.map((installed) => {
                          const isActive = installed.version === tool.active_version;
                          const activateKey = `activate:${tool.id}:${installed.version}`;
                          return (
                            <li
                              key={installed.version}
                              className="rounded-field border-2 border-pop-line bg-surface-container-low p-3"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div>
                                  <p className="font-semibold text-on-surface">
                                    {installed.version}
                                    {isActive ? "（当前激活）" : ""}
                                  </p>
                                  <p className="break-all text-pop-label text-on-surface-variant">
                                    {formatBytes(installed.size_bytes)} · 安装于 {installed.installed_at}
                                  </p>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                  <Button
                                    variant="outlined"
                                    loading={busyKey === activateKey}
                                    disabled={isActive || busyKey !== null}
                                    aria-label={`启用 ${tool.label} ${installed.version}`}
                                    onClick={() =>
                                      void runMutation(
                                        activateKey,
                                        () => api.activateTool(tool.id, installed.version),
                                        `已启用 ${tool.label} ${installed.version}`,
                                      )
                                    }
                                  >
                                    启用
                                  </Button>
                                  <Button
                                    variant="outlined"
                                    disabled={isActive || busyKey !== null}
                                    title={isActive ? "当前激活版本不可删除，请先启用其他版本" : undefined}
                                    aria-label={`删除 ${tool.label} ${installed.version}`}
                                    onClick={() =>
                                      setDeleteTarget({
                                        kind: "version",
                                        toolId: tool.id,
                                        toolLabel: tool.label,
                                        version: installed.version,
                                      })
                                    }
                                  >
                                    <TrashIcon className="size-4" />
                                    删除
                                  </Button>
                                </div>
                              </div>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                </div>
              </section>
            );
          })}
        </div>
      </Card>

      <Card padding="md" role="region" aria-labelledby="environment-models-heading">
        <h2 id="environment-models-heading" className="font-pop-display text-pop-title text-on-surface">
          本地 ASR 模型
        </h2>
        <p className="mt-1 text-pop-label text-on-surface-variant">
          本地 ASR 模型（Whisper / X-ASR / SenseVoice / Qwen3-ASR）；下载安装后可离线使用，删除后需重新下载。
        </p>
        <ul className="mt-4 flex flex-col gap-2">
          {status.models.map((model) => {
            const downloadKey = `download:${model.name}`;
            const kindLabel = asrModelKindLabel(model.kind);
            const languageText = formatModelLanguages(model.languages);
            const metaParts = [
              kindLabel ? `类型：${kindLabel}` : null,
              languageText ? `语言：${languageText}` : null,
              model.license ? `许可：${model.license}` : null,
            ].filter(Boolean);
            return (
              <li
                key={model.name}
                className="flex flex-wrap items-center justify-between gap-3 rounded-field border-2 border-pop-line bg-surface-container-lowest p-3"
              >
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 font-semibold text-on-surface">
                    <span>{model.label}</span>
                    <span className="text-pop-label font-normal text-on-surface-variant">（{model.name}）</span>
                    {model.installed ? (
                      <Chip tone="success" icon={<CheckIcon className="size-3.5" />}>
                        已安装
                      </Chip>
                    ) : (
                      <Chip tone="neutral" icon={<MinusIcon className="size-3.5" />}>
                        未安装
                      </Chip>
                    )}
                  </p>
                  {metaParts.length > 0 ? (
                    <p className="mt-1 text-pop-label text-on-surface-variant">{metaParts.join(" · ")}</p>
                  ) : null}
                  {model.notes ? (
                    <p className="mt-1 text-pop-label text-on-surface-variant">{model.notes}</p>
                  ) : null}
                  <p className="mt-1 text-pop-label text-on-surface-variant">
                    {model.installed
                      ? `已占用 ${formatBytes(model.size_bytes)}`
                      : `下载大小约 ${formatBytes(model.download_bytes)}`}
                    {model.revision ? ` · 修订 ${model.revision}` : ""}
                    {model.installed && model.installed_at ? ` · 安装于 ${model.installed_at}` : ""}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="outlined"
                    loading={busyKey === downloadKey}
                    disabled={busyKey !== null}
                    aria-label={`下载 ${model.label}`}
                    onClick={() =>
                      void runMutation(
                        downloadKey,
                        () => api.downloadModel(model.name),
                        `已下载模型 ${model.label}`,
                      )
                    }
                  >
                    <DownloadIcon className="size-4" />
                    {model.installed ? "重新下载" : "下载"}
                  </Button>
                  {model.installed ? (
                    <Button
                      variant="outlined"
                      disabled={busyKey !== null}
                      aria-label={`删除 ${model.label}`}
                      onClick={() => setDeleteTarget({ kind: "model", name: model.name, label: model.label })}
                    >
                      <TrashIcon className="size-4" />
                      删除
                    </Button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      </Card>

      <Dialog
        open={deleteTarget !== null}
        onClose={() => {
          if (!deleting) {
            setDeleteTarget(null);
          }
        }}
        title={deleteTitle}
        description={deleteDescription}
        footer={
          <>
            <Button variant="outlined" onClick={() => setDeleteTarget(null)} disabled={deleting}>
              取消
            </Button>
            <Button variant="danger" loading={deleting} onClick={() => void confirmDelete()}>
              删除
            </Button>
          </>
        }
      />
    </div>
  );
}
