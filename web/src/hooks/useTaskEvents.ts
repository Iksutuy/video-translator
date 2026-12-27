import { useCallback, useEffect, useRef, useState } from "react";

import { api, getErrorMessage, taskEventsUrl } from "../api/client";
import type { TaskDetail } from "../api/types";
import { isTerminalStatus } from "../lib/status";

/** State of the SSE connection used for live task progress. */
export type TaskConnectionState = "connecting" | "open" | "reconnecting" | "closed";

export interface UseTaskEventsResult {
  /** Latest task snapshot (from the initial GET and SSE updates). */
  task: TaskDetail | null;
  /** Current live-connection state. */
  connection: TaskConnectionState;
  /** Last load / stream error, cleared on the next successful update. */
  error: string | null;
  /** Apply a snapshot returned by cancel/retry without waiting for SSE. */
  applyTask: (task: TaskDetail) => void;
  /** Force a fresh GET + stream (used by error-state retry buttons). */
  reload: () => void;
}

/** Initial reconnect delay; doubles per consecutive failure. */
const RECONNECT_BASE_MS = 1000;
/** Upper bound for reconnect backoff. */
const RECONNECT_MAX_MS = 15000;

/**
 * Load a task and stream live updates over SSE.
 *
 * Behaviour:
 * - Fetches `GET /tasks/{id}` immediately, then listens on
 *   `GET /tasks/{id}/events` (`event: update` carries a full task snapshot).
 * - Closes the stream once the task reaches a terminal status
 *   (succeeded / failed / cancelled) and never reconnects after that.
 * - On `error` while still non-terminal, closes the stream and reconnects with
 *   capped exponential backoff (1s, 2s, 4s ... 15s).
 * - `applyTask` accepts snapshots from cancel/retry actions; when a retried
 *   task becomes active again the stream is reopened automatically.
 *
 * @param taskId Task id from the route (undefined disables the hook).
 * @returns Snapshot, connection state, error and control helpers.
 */
export function useTaskEvents(taskId: string | undefined): UseTaskEventsResult {
  const [task, setTask] = useState<TaskDetail | null>(null);
  const [connection, setConnection] = useState<TaskConnectionState>("connecting");
  const [error, setError] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);
  const taskRef = useRef<TaskDetail | null>(null);
  const taskIdRef = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (!taskId) {
      taskIdRef.current = undefined;
      taskRef.current = null;
      setTask(null);
      setConnection("closed");
      setError(null);
      return;
    }

    // Reset local state only when navigating to a different task; a retry
    // restart keeps the current snapshot until fresh data arrives.
    if (taskIdRef.current !== taskId) {
      taskIdRef.current = taskId;
      taskRef.current = null;
      setTask(null);
      setConnection("connecting");
    }

    let disposed = false;
    let source: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    let receivedEvent = false;

    const closeSource = () => {
      if (source) {
        source.close();
        source = null;
      }
    };

    /** Cancel a pending backoff timer so at most one reconnect can ever be armed. */
    const clearRetryTimer = () => {
      if (retryTimer !== null) {
        clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const publish = (snapshot: TaskDetail) => {
      taskRef.current = snapshot;
      setTask(snapshot);
    };

    const scheduleReconnect = () => {
      if (disposed) {
        return;
      }
      if (taskRef.current && isTerminalStatus(taskRef.current.status)) {
        setConnection("closed");
        return;
      }
      attempt += 1;
      setConnection("reconnecting");
      const delay = Math.min(RECONNECT_BASE_MS * 2 ** (attempt - 1), RECONNECT_MAX_MS);
      clearRetryTimer();
      retryTimer = setTimeout(() => {
        retryTimer = null;
        openStream();
      }, delay);
    };

    const handleUpdate = (current: EventSource, event: Event) => {
      if (disposed || source !== current) {
        return;
      }
      receivedEvent = true;
      attempt = 0;
      setError(null);
      setConnection("open");
      let snapshot: TaskDetail;
      try {
        snapshot = JSON.parse(String((event as MessageEvent<string>).data)) as TaskDetail;
      } catch {
        setError("收到无法解析的任务更新，请刷新页面重试");
        return;
      }
      publish(snapshot);
      if (isTerminalStatus(snapshot.status)) {
        closeSource();
        setConnection("closed");
      }
    };

    const openStream = () => {
      if (disposed) {
        return;
      }
      if (taskRef.current && isTerminalStatus(taskRef.current.status)) {
        clearRetryTimer();
        setConnection("closed");
        return;
      }
      // Never stack two streams: a pending reconnect timer (or an existing
      // stream) is superseded by this explicit open.
      if (source) {
        clearRetryTimer();
        return;
      }
      clearRetryTimer();
      setConnection(attempt === 0 ? "connecting" : "reconnecting");
      let current: EventSource;
      try {
        current = new EventSource(taskEventsUrl(taskId));
      } catch {
        scheduleReconnect();
        return;
      }
      source = current;
      current.onopen = () => {
        if (disposed || source !== current) {
          return;
        }
        attempt = 0;
        setConnection("open");
      };
      current.addEventListener("update", ((event: Event) => handleUpdate(current, event)) as EventListener);
      // Some EventSource polyfills / tests dispatch unnamed `message` events; treat them as updates.
      current.onmessage = ((event: MessageEvent<string>) => handleUpdate(current, event as Event)) as typeof current.onmessage;
      current.addEventListener("error", () => {
        if (disposed || source !== current) {
          return;
        }
        closeSource();
        if (taskRef.current && isTerminalStatus(taskRef.current.status)) {
          setConnection("closed");
          return;
        }
        scheduleReconnect();
      });
    };

    setError(null);
    void api
      .getTask(taskId)
      .then((snapshot) => {
        if (disposed || receivedEvent) {
          return;
        }
        publish(snapshot);
        if (isTerminalStatus(snapshot.status)) {
          closeSource();
          setConnection("closed");
        } else if (!source) {
          // A reload found a task that became active again (e.g. retried in
          // another tab); open the stream now that we know it is non-terminal.
          openStream();
        }
      })
      .catch((loadError: unknown) => {
        if (!disposed) {
          setError(getErrorMessage(loadError));
        }
      });

    openStream();

    return () => {
      disposed = true;
      closeSource();
      if (retryTimer) {
        clearTimeout(retryTimer);
      }
    };
    // `generation` restarts the stream after a retry; `taskId` switches tasks.
  }, [taskId, generation]);

  const applyTask = useCallback((next: TaskDetail) => {
    const previous = taskRef.current;
    const wasTerminal = previous !== null && isTerminalStatus(previous.status);
    taskRef.current = next;
    setTask(next);
    setError(null);
    if (wasTerminal && !isTerminalStatus(next.status)) {
      setGeneration((value) => value + 1);
    }
  }, []);

  const reload = useCallback(() => {
    setGeneration((value) => value + 1);
  }, []);

  return { task, connection, error, applyTask, reload };
}
