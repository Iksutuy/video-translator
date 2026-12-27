import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, getErrorMessage } from "../api/client";
import type { TaskDetail, TaskStatus } from "../api/types";
import { EmptyState, ErrorNotice, LoadingState } from "../components/Feedback";
import { RefreshIcon } from "../components/icons";
import { TaskCard } from "../components/TaskCard";
import { Button, buttonClassName } from "../components/ui/Button";
import { Tabs, tabId, type TabItem } from "../components/ui/Tabs";
import { formatDateHeading, formatDateKey } from "../lib/format";

/** Number of tasks fetched per page. */
const PAGE_SIZE = 10;

/** Filter value combining the API status filter with an "all" option. */
type FilterValue = "all" | TaskStatus;

const FILTER_ITEMS: TabItem[] = [
  { id: "all", label: "全部" },
  { id: "queued", label: "排队中" },
  { id: "running", label: "运行中" },
  { id: "succeeded", label: "已完成" },
  { id: "failed", label: "失败" },
  { id: "cancelled", label: "已取消" },
];

/**
 * Task history page: status filter tabs, date-grouped task cards, pagination
 * (previous / next), manual refresh, and explicit loading / empty / error
 * states. Results are announced via an `aria-live` status line.
 */
export function History(): React.JSX.Element {
  const [filter, setFilter] = useState<FilterValue>("all");
  const [offset, setOffset] = useState(0);
  const [tasks, setTasks] = useState<TaskDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .listTasks({ status: filter === "all" ? null : filter, limit: PAGE_SIZE, offset })
      .then((response) => {
        if (cancelled) {
          return;
        }
        setTasks(response.items);
        setTotal(response.total);
      })
      .catch((loadError: unknown) => {
        if (!cancelled) {
          setError(getErrorMessage(loadError));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [filter, offset, reloadToken]);

  const groups = useMemo(() => {
    const byDay = new Map<string, TaskDetail[]>();
    for (const task of tasks) {
      const key = formatDateKey(task.created_at);
      const existing = byDay.get(key);
      if (existing) {
        existing.push(task);
      } else {
        byDay.set(key, [task]);
      }
    }
    return Array.from(byDay.entries()).sort(([left], [right]) => (left < right ? 1 : left > right ? -1 : 0));
  }, [tasks]);

  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasPrevious = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  /**
   * Drop the currently rendered rows and totals before a filter or page change
   * so the loading skeleton is shown instead of stale results from the previous
   * query (which would otherwise sit under the new tab / page label).
   */
  const resetResults = () => {
    setTasks([]);
    setTotal(0);
  };

  const handleFilterChange = (next: string) => {
    const value = next as FilterValue;
    if (value === filter) {
      return;
    }
    setFilter(value);
    setOffset(0);
    resetResults();
  };

  const handlePageChange = (next: number) => {
    if (next === offset) {
      return;
    }
    setOffset(next);
    resetResults();
  };

  return (
    <div className="flex flex-col gap-4">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-pop-display text-pop-headline leading-pop-tight text-on-surface">任务历史</h1>
          <p className="mt-1 max-w-2xl text-pop-body leading-pop-normal text-on-surface-variant">
            按日期查看每一次译制任务；点击卡片进入详情查看进度、日志与产物。
          </p>
        </div>
        <Button variant="outlined" loading={loading} onClick={() => setReloadToken((value) => value + 1)}>
          <RefreshIcon className="size-4" />
          刷新
        </Button>
      </header>

      <Tabs
        items={FILTER_ITEMS}
        value={filter}
        onChange={handleFilterChange}
        ariaLabel="按状态筛选任务"
        idBase="history-filter"
        panelId="history-panel"
      />

      <div
        id="history-panel"
        role="tabpanel"
        aria-labelledby={tabId("history-filter", filter)}
        aria-busy={loading || undefined}
        className="flex flex-col gap-4"
      >
        <p role="status" aria-live="polite" className="text-pop-label text-on-surface-variant">
          {loading && tasks.length === 0 ? "正在加载任务…" : `共 ${total} 个任务`}
        </p>

        {error ? (
          <ErrorNotice
            title="无法加载任务列表"
            message={error}
            hint="请确认后端正在运行后重试。"
            action={
              <Button variant="outlined" onClick={() => setReloadToken((value) => value + 1)}>
                <RefreshIcon className="size-4" />
                重试
              </Button>
            }
          />
        ) : null}

        {loading && tasks.length === 0 && !error ? <LoadingState label="正在加载任务历史…" /> : null}

        {!loading && !error && tasks.length === 0 ? (
          <EmptyState
            title={filter === "all" ? "还没有任务" : "没有符合条件的任务"}
            description={
              filter === "all"
                ? "回到译制台粘贴视频链接，开始第一次译制。"
                : "换一个状态筛选，或者回到译制台创建新任务。"
            }
            action={
              <Link to="/" className={buttonClassName({ variant: "filled" })}>
                去译制台
              </Link>
            }
          />
        ) : null}

        {tasks.length > 0
          ? groups.map(([dayKey, dayTasks]) => (
              <section key={dayKey} aria-label={formatDateHeading(dayKey)} className="flex flex-col gap-2">
                <h2 className="font-pop-display text-pop-title text-on-surface">{formatDateHeading(dayKey)}</h2>
                <ul className="grid gap-3 md:grid-cols-2">
                  {dayTasks.map((task) => (
                    <TaskCard key={task.id} task={task} />
                  ))}
                </ul>
              </section>
            ))
          : null}

        {total > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-card border-2 border-pop-line bg-surface-container-low p-3 shadow-pop">
            <span className="text-pop-label text-on-surface-variant">
              第 {page} / {pageCount} 页 · 共 {total} 个任务
            </span>
            <div className="flex gap-2">
              <Button
                variant="outlined"
                disabled={!hasPrevious || loading}
                onClick={() => handlePageChange(Math.max(0, offset - PAGE_SIZE))}
              >
                上一页
              </Button>
              <Button
                variant="outlined"
                disabled={!hasNext || loading}
                onClick={() => handlePageChange(offset + PAGE_SIZE)}
              >
                下一页
              </Button>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
