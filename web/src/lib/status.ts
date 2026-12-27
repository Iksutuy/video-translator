import type { StageStatus, TaskStatus } from "../api/types";

/** User-facing labels for task statuses. */
export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  queued: "排队中",
  running: "运行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

/** User-facing labels for pipeline stages. Unknown stages fall back to their raw name. */
export const STAGE_LABELS: Record<string, string> = {
  prepare: "准备",
  download: "下载视频",
  source: "获取字幕",
  translate: "翻译字幕",
  tts: "生成配音",
  render: "压制视频",
  upload: "上传产物",
  finalize: "收尾",
};

/** User-facing labels for stage statuses. */
export const STAGE_STATUS_LABELS: Record<StageStatus, string> = {
  pending: "等待中",
  running: "进行中",
  succeeded: "已完成",
  failed: "失败",
  skipped: "已跳过",
  cancelled: "已取消",
};

/** Canonical stage order used when a task snapshot is missing stage rows. */
export const STAGE_ORDER = [
  "prepare",
  "download",
  "source",
  "translate",
  "tts",
  "render",
  "upload",
  "finalize",
] as const;

/** Accent strip colours available to task cards. */
export type StatusAccent = "pink" | "cyan" | "yellow" | "red" | "none";

/** Story-strip accent for each task status (status is also shown as text/icon). */
export const STATUS_ACCENTS: Record<TaskStatus, StatusAccent> = {
  queued: "cyan",
  running: "yellow",
  succeeded: "pink",
  failed: "red",
  cancelled: "none",
};

/**
 * Whether a task status is terminal (no more SSE updates or polling needed).
 *
 * @param status Task status string from the API.
 * @returns True for succeeded / failed / cancelled.
 */
export function isTerminalStatus(status: string | null | undefined): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

/**
 * Resolve a stage name to its display label.
 *
 * @param name Stage name.
 * @returns Chinese label, or the raw name when unknown.
 */
export function stageLabel(name: string): string {
  return STAGE_LABELS[name] ?? name;
}

/**
 * Sort stage snapshots into the canonical pipeline order, appending unknowns.
 *
 * @param names Stage names present in a task snapshot.
 * @returns Ordered stage names.
 */
export function orderStages<T extends { name: string }>(stages: T[]): T[] {
  const rank = (name: string) => {
    const index = (STAGE_ORDER as readonly string[]).indexOf(name);
    return index === -1 ? STAGE_ORDER.length : index;
  };
  return [...stages].sort((a, b) => rank(a.name) - rank(b.name));
}

/**
 * Validate that a string is a known task status (used for URL/filter inputs).
 *
 * @param value Raw value.
 * @returns True when the value is a TaskStatus.
 */
export function isTaskStatus(value: string | null | undefined): value is TaskStatus {
  return value === "queued" || value === "running" || value === "succeeded" || value === "failed" || value === "cancelled";
}
