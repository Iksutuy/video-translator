import { Link } from "react-router-dom";

import type { TaskDetail } from "../api/types";
import { formatDateTime, formatDuration, platformLabel } from "../lib/format";
import { STATUS_ACCENTS, TASK_STATUS_LABELS } from "../lib/status";
import { ClockIcon, GlobeIcon } from "./icons";
import { Card } from "./ui/Card";
import { StatusChip } from "./ui/Chip";
import { Progress } from "./ui/Progress";

/**
 * History list card for one task: story-strip accent by status, title, status
 * chip (text + icon), platform, duration, creation time, live mini progress for
 * active tasks and the failure message for failed ones. The whole card is a
 * link to the task detail page.
 */
export function TaskCard({ task }: { task: TaskDetail }): React.JSX.Element {
  const title = task.title ?? "未命名视频";
  const active = task.status === "queued" || task.status === "running";
  return (
    <li>
      <Link
        to={`/tasks/${encodeURIComponent(task.id)}`}
        aria-label={`查看任务：${title}（${TASK_STATUS_LABELS[task.status]}）`}
        className="block rounded-card"
      >
        <Card accent={STATUS_ACCENTS[task.status]} interactive padding="md">
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <h3 className="min-w-0 flex-1 break-words font-pop-display text-pop-title leading-pop-tight text-on-surface">
                {title}
              </h3>
              <StatusChip status={task.status} />
            </div>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-pop-label text-on-surface-variant">
              <span className="inline-flex items-center gap-1">
                <GlobeIcon className="size-4" />
                {platformLabel(task.platform)}
              </span>
              <span className="inline-flex items-center gap-1">
                <ClockIcon className="size-4" />
                {formatDuration(task.duration_s)}
              </span>
              <span>创建于 {formatDateTime(task.created_at)}</span>
            </div>
            {active ? (
              <Progress
                value={Math.round(Math.min(1, Math.max(0, task.progress)) * 100)}
                size="sm"
                showValue={false}
                active={task.status === "running"}
              />
            ) : null}
            {task.status === "failed" && task.error_message ? (
              <p className="break-words text-pop-label font-semibold text-error">{task.error_message}</p>
            ) : null}
          </div>
        </Card>
      </Link>
    </li>
  );
}
