import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useTaskEvents } from "../../src/hooks/useTaskEvents";
import {
  installMockEventSource,
  makeSucceededTask,
  makeTask,
  mockJson,
  requestInfo,
  stubFetch,
} from "../fixtures";

describe("useTaskEvents", () => {
  it("loads the task, applies SSE updates and stops at a terminal status", async () => {
    const EventSource = installMockEventSource();
    const running = makeTask();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        return mockJson(running);
      }
      return undefined;
    });

    const { result } = renderHook(() => useTaskEvents("task-1"));
    await waitFor(() => expect(result.current.task?.id).toBe("task-1"));
    expect(result.current.connection).toBe("connecting");
    expect(EventSource.instances).toHaveLength(1);
    expect(EventSource.instances[0]?.url).toBe("/api/v1/tasks/task-1/events");

    act(() => {
      EventSource.instances[0]?.open();
    });
    expect(result.current.connection).toBe("open");

    act(() => {
      EventSource.instances[0]?.emitUpdate(makeTask({ progress: 0.8, current_stage: "render" }));
    });
    expect(result.current.task?.progress).toBe(0.8);
    expect(result.current.connection).toBe("open");

    act(() => {
      EventSource.instances[0]?.emitUpdate(makeSucceededTask());
    });
    expect(result.current.task?.status).toBe("succeeded");
    expect(result.current.connection).toBe("closed");
    expect(EventSource.instances[0]?.closed).toBe(true);
    expect(EventSource.instances).toHaveLength(1);
  });

  it("ignores malformed update payloads and reports a readable error", async () => {
    const EventSource = installMockEventSource();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        return mockJson(makeTask());
      }
      return undefined;
    });
    const { result } = renderHook(() => useTaskEvents("task-1"));
    await waitFor(() => expect(result.current.task).not.toBeNull());
    // Emit a non-JSON payload through the same listener path.
    const source = EventSource.instances[0]!;
    const broken = { data: "{not-json" } as MessageEvent<string>;
    const listeners = (source as unknown as { listeners: Map<string, Set<(event: Event) => void>> }).listeners;
    act(() => {
      listeners.get("update")?.forEach((listener) => listener(broken as unknown as Event));
    });
    expect(result.current.error).toContain("无法解析");
    // The next valid update clears the error.
    act(() => {
      source.emitUpdate(makeTask({ progress: 0.7 }));
    });
    expect(result.current.error).toBeNull();
    expect(result.current.task?.progress).toBe(0.7);
  });

  it("reconnects with backoff after an error while the task is non-terminal", async () => {
    vi.useFakeTimers();
    const EventSource = installMockEventSource();
    const running = makeTask();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        return mockJson(running);
      }
      return undefined;
    });

    const { result } = renderHook(() => useTaskEvents("task-1"));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.task?.id).toBe("task-1");
    expect(EventSource.instances).toHaveLength(1);

    act(() => {
      EventSource.instances[0]?.emitError();
    });
    expect(result.current.connection).toBe("reconnecting");
    expect(EventSource.instances[0]?.closed).toBe(true);

    act(() => {
      vi.advanceTimersByTime(999);
    });
    expect(EventSource.instances).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(EventSource.instances).toHaveLength(2);
    expect(result.current.connection).toBe("reconnecting");

    // A second consecutive failure (no successful open in between) doubles the delay (2s).
    act(() => {
      EventSource.instances[1]?.emitError();
    });
    act(() => {
      vi.advanceTimersByTime(1999);
    });
    expect(EventSource.instances).toHaveLength(2);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(EventSource.instances).toHaveLength(3);

    // Once the stream opens again, updates flow and the backoff resets.
    act(() => {
      EventSource.instances[2]?.open();
    });
    expect(result.current.connection).toBe("open");
    act(() => {
      EventSource.instances[2]?.emitUpdate(makeTask({ progress: 0.95 }));
    });
    expect(result.current.task?.progress).toBe(0.95);
    act(() => {
      EventSource.instances[2]?.emitError();
    });
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(EventSource.instances).toHaveLength(4);
  });

  it("does not open a duplicate stream when the initial GET resolves during a pending reconnect", async () => {
    vi.useFakeTimers();
    const EventSource = installMockEventSource();
    let resolveGet: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      resolveGet = resolve;
    });
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        return pending;
      }
      return undefined;
    });

    const { result } = renderHook(() => useTaskEvents("task-1"));
    expect(EventSource.instances).toHaveLength(1);
    act(() => {
      EventSource.instances[0]?.emitError();
    });
    expect(EventSource.instances[0]?.closed).toBe(true);
    expect(result.current.connection).toBe("reconnecting");

    // The first GET resolves (non-terminal) while the 1s reconnect timer is
    // still pending; it must replace the failed stream without arming a second one.
    await act(async () => {
      resolveGet(mockJson(makeTask()));
      for (let index = 0; index < 10; index += 1) {
        await Promise.resolve();
      }
    });
    expect(result.current.task?.id).toBe("task-1");
    expect(EventSource.instances).toHaveLength(2);
    expect(EventSource.instances[1]?.closed).toBe(false);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(EventSource.instances).toHaveLength(2);
    expect(EventSource.instances[1]?.closed).toBe(false);
  });

  it("does not reconnect after a terminal snapshot even when the stream errors", async () => {
    vi.useFakeTimers();
    const EventSource = installMockEventSource();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        return mockJson(makeSucceededTask());
      }
      return undefined;
    });
    const { result } = renderHook(() => useTaskEvents("task-1"));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.task?.status).toBe("succeeded");
    expect(result.current.connection).toBe("closed");
    const first = EventSource.instances[0]!;
    expect(first.closed).toBe(true);
    act(() => {
      first.emitError();
      vi.advanceTimersByTime(30_000);
    });
    expect(EventSource.instances).toHaveLength(1);
    expect(result.current.connection).toBe("closed");
  });

  it("restarts the stream when a retried task becomes active again", async () => {
    const EventSource = installMockEventSource();
    const failed = makeSucceededTask({ status: "failed", error_code: "x", error_message: "boom" });
    const queued = makeTask({ status: "queued", current_stage: null, progress: 0, stages: [] });
    let getCount = 0;
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/task-1" && method === "GET") {
        getCount += 1;
        return mockJson(getCount === 1 ? failed : queued);
      }
      return undefined;
    });
    const { result } = renderHook(() => useTaskEvents("task-1"));
    await waitFor(() => expect(result.current.task?.status).toBe("failed"));
    expect(result.current.connection).toBe("closed");
    expect(EventSource.instances).toHaveLength(1);

    act(() => {
      result.current.applyTask(queued);
    });
    await waitFor(() => expect(EventSource.instances).toHaveLength(2));
    expect(result.current.task?.status).toBe("queued");
    expect(getCount).toBeGreaterThanOrEqual(2);
  });

  it("surfaces the initial load error", async () => {
    installMockEventSource();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/tasks/missing" && method === "GET") {
        return mockJson({ code: "not_found", message: "任务不存在" }, 404);
      }
      return undefined;
    });
    const { result } = renderHook(() => useTaskEvents("missing"));
    await waitFor(() => expect(result.current.error).toBe("任务不存在"));
    expect(result.current.task).toBeNull();
  });
});
