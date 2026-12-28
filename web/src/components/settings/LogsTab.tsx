import { useEffect, useState } from "react";

import { api, diagnosticLogDownloadUrl, getErrorMessage } from "../../api/client";
import type { DiagnosticLogContent, DiagnosticLogList } from "../../api/types";
import { cn } from "../../lib/cn";
import { formatBytes } from "../../lib/format";
import { DownloadIcon, RefreshIcon } from "../icons";
import { ErrorNotice, LoadingState } from "../Feedback";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";

/**
 * 日志与诊断 tab: lists files from `GET /api/v1/diagnostics/logs`, loads the
 * last 500 lines of the selected file via
 * `GET /api/v1/diagnostics/logs/{name}?tail=500`, renders them in a `<pre>`
 * and offers a plain-text download link. File selection defaults to the first
 * file and survives refreshes when that file still exists.
 */
export function LogsTab(): React.JSX.Element {
  const [list, setList] = useState<DiagnosticLogList | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [content, setContent] = useState<DiagnosticLogContent | null>(null);
  const [contentLoading, setContentLoading] = useState(false);
  const [contentError, setContentError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setListLoading(true);
    setListError(null);
    api
      .listDiagnosticLogs()
      .then((data) => {
        if (cancelled) {
          return;
        }
        setList(data);
        setSelectedName((previous) => {
          if (previous && data.files.some((file) => file.name === previous)) {
            return previous;
          }
          return data.files[0]?.name ?? null;
        });
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setListError(getErrorMessage(error));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setListLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  useEffect(() => {
    if (!selectedName) {
      setContent(null);
      setContentError(null);
      return;
    }
    let cancelled = false;
    setContentLoading(true);
    setContentError(null);
    api
      .readDiagnosticLog(selectedName, 500)
      .then((data) => {
        if (!cancelled) {
          setContent(data);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setContent(null);
          setContentError(getErrorMessage(error));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setContentLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedName, reloadToken]);

  const refresh = () => setReloadToken((value) => value + 1);

  return (
    <div className="flex flex-col gap-5">
      <Card padding="md" role="region" aria-labelledby="settings-logs-heading">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="settings-logs-heading" className="font-pop-display text-pop-title text-on-surface">
              日志与诊断
            </h2>
            <p className="mt-1 text-pop-label text-on-surface-variant">
              查看最近的运行日志；日志已脱敏，不包含密钥与 Cookie。目录：{list?.dir ?? "—"}
            </p>
          </div>
          <Button variant="outlined" loading={listLoading} onClick={refresh}>
            <RefreshIcon className="size-4" />
            刷新
          </Button>
        </div>

        {listLoading && !list ? <LoadingState className="mt-4" label="正在读取日志列表…" /> : null}
        {listError && !list ? (
          <ErrorNotice
            className="mt-4"
            title="无法读取日志列表"
            message={listError}
            hint="请确认后端服务可用后重试。"
            action={
              <Button variant="outlined" onClick={refresh}>
                <RefreshIcon className="size-4" />
                重试
              </Button>
            }
          />
        ) : null}
        {listError && list ? (
          <ErrorNotice
            className="mt-4"
            title="日志列表刷新失败"
            message={listError}
            hint="当前显示的是上一次成功读取的列表。"
          />
        ) : null}

        {list ? (
          list.files.length === 0 ? (
            <p className="mt-4 text-pop-label text-on-surface-variant">暂无日志文件。</p>
          ) : (
            <ul className="mt-4 flex flex-col gap-2" aria-label="日志文件列表">
              {list.files.map((file) => {
                const selected = file.name === selectedName;
                return (
                  <li key={file.name}>
                    <button
                      type="button"
                      aria-label={`${file.name}，${formatBytes(file.size_bytes)}`}
                      aria-pressed={selected}
                      onClick={() => setSelectedName(file.name)}
                      className={cn(
                        "flex w-full flex-wrap items-center justify-between gap-2 rounded-field border-2 px-3 py-2 text-left transition",
                        selected
                          ? "border-pop-line bg-primary-container text-on-primary-container"
                          : "border-pop-line bg-surface-container-lowest text-on-surface hover:bg-surface-container-high",
                      )}
                    >
                      <span className="break-all font-semibold">{file.name}</span>
                      <span className="text-pop-label">
                        {formatBytes(file.size_bytes)} · {file.modified_at}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )
        ) : null}
      </Card>

      {selectedName ? (
        <Card padding="md" role="region" aria-labelledby="settings-log-content-heading">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2
                id="settings-log-content-heading"
                className="break-all font-pop-display text-pop-title text-on-surface"
              >
                {selectedName}
              </h2>
              {content ? (
                <p className="mt-1 text-pop-label text-on-surface-variant">
                  共 {content.total_lines} 行
                  {content.truncated ? `，仅显示最后 ${content.lines.length} 行` : ""}
                </p>
              ) : null}
            </div>
            <a
              href={diagnosticLogDownloadUrl(selectedName)}
              download
              className="inline-flex min-h-11 items-center gap-1 text-pop-label font-semibold text-secondary underline"
            >
              <DownloadIcon className="size-4" />
              下载
            </a>
          </div>
          <div className="mt-3">
            {contentLoading ? (
              <p role="status" className="text-pop-label text-on-surface-variant">
                正在读取日志…
              </p>
            ) : null}
            {contentError ? (
              <ErrorNotice
                title="无法读取日志内容"
                message={contentError}
                action={
                  <Button variant="outlined" onClick={refresh}>
                    重试
                  </Button>
                }
              />
            ) : null}
            {content && !contentLoading ? (
              <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-all rounded-field border-2 border-pop-line bg-surface-container-lowest p-3 font-pop-mono text-pop-caption leading-pop-normal text-on-surface">
                {content.lines.join("\n")}
              </pre>
            ) : null}
          </div>
        </Card>
      ) : null}
    </div>
  );
}
