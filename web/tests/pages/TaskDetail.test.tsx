import { act, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  installMockEventSource,
  makeOptions,
  makeStages,
  makeSucceededTask,
  makeTask,
  mockJson,
  mockText,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

function findRequest(fetchMock: ReturnType<typeof stubFetch>, path: string, method: string) {
  return fetchMock.mock.calls.find(([input, init]) => {
    const info = requestInfo(input, init);
    return info.path === path && info.method === method;
  });
}

describe("TaskDetail page", () => {
  it("shows live SSE updates, stage panel, artifacts, upload results and logs; stops at terminal", async () => {
    const EventSource = installMockEventSource();
    const running = makeTask({
      artifacts: [{ name: "translated.srt", size: 2048 }],
      result: {},
    });
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/tasks/task-1" && method === "GET") {
          return mockJson(running);
        }
        if (path === "/api/v1/tasks/task-1/logs" && method === "GET") {
          expect(search.get("tail")).toBe("200");
          return mockText("[info] 下载完成\n[info] 正在翻译");
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/tasks/task-1");

    await waitFor(
      () => expect(screen.getByRole("heading", { name: "示例视频：Pop Material 演示" })).toBeInTheDocument(),
      { timeout: 5000 },
    );
    expect(screen.getAllByText("运行中").length).toBeGreaterThanOrEqual(1);
    await waitFor(() => expect(screen.getByText("阶段进度")).toBeInTheDocument(), {
      timeout: 5000,
    });
    expect(screen.getByText("翻译字幕")).toBeInTheDocument();
    // Status and current stage are polite live regions so screen readers hear
    // task transitions without polling the progress bar.
    expect(
      screen.getByText(
        (_content, element) =>
          element?.getAttribute("role") === "status" && (element.textContent ?? "") === "任务状态：运行中",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("当前阶段：翻译字幕")).toHaveAttribute("role", "status");
    expect(screen.getByRole("progressbar", { name: "总进度" })).toHaveAttribute("aria-valuenow", "45");
    expect(screen.getByRole("link", { name: /translated\.srt/ })).toHaveAttribute(
      "href",
      "/api/v1/tasks/task-1/artifacts/translated.srt",
    );

    const source = EventSource.instances[0]!;
    expect(source.url).toBe("/api/v1/tasks/task-1/events");

    act(() => {
      source.open();
      source.emitUpdate(
        makeTask({
          progress: 0.8,
          current_stage: "render",
          stages: makeStages({ translate: { status: "succeeded", progress: 1 }, render: { status: "running", progress: 0.5 } }),
        }),
      );
    });
    await waitFor(() => expect(screen.getByRole("progressbar", { name: "总进度" })).toHaveAttribute("aria-valuenow", "80"));
    expect(screen.getByText("实时更新已连接")).toBeInTheDocument();
    expect(screen.getByText("压制视频")).toBeInTheDocument();

    // Expand logs and check the tail text.
    await user.click(screen.getByRole("button", { name: "展开日志" }));
    await waitFor(() => expect(screen.getByLabelText("任务日志")).toHaveTextContent("[info] 正在翻译"));
    expect(findRequest(fetchMock, "/api/v1/tasks/task-1/logs", "GET")).toBeDefined();

    // Terminal snapshot: succeeded with artifacts and upload results.
    act(() => {
      source.emitUpdate(makeSucceededTask());
    });
    await waitFor(() => expect(screen.getAllByText("已完成").length).toBeGreaterThanOrEqual(1));
    expect(screen.getByText("任务已结束，实时更新已停止")).toBeInTheDocument();
    expect(source.closed).toBe(true);
    expect(EventSource.instances).toHaveLength(1);

    const video = screen.getByLabelText("成片视频预览");
    expect(video).toHaveAttribute("src", "/api/v1/tasks/task-1/artifacts/output.mp4");
    expect(video).toHaveAttribute("poster", "/api/v1/thumbnails/task-1");
    expect(screen.getByRole("link", { name: /成片（含字幕）/ })).toHaveAttribute(
      "href",
      "/api/v1/tasks/task-1/artifacts/output.mp4",
    );
    expect(screen.getByRole("link", { name: /译文 SRT/ })).toHaveAttribute("download", "translated.srt");

    expect(screen.getByText("上传结果")).toBeInTheDocument();
    expect(screen.getByText("本地目录")).toBeInTheDocument();
    expect(screen.getByText("/data/out/示例视频.zh-CN.mp4")).toBeInTheDocument();
  });

  it("cancels a running task and shows the cancel-requested state", async () => {
    const EventSource = installMockEventSource();
    const running = makeTask({ id: "task-2", status: "running", cancel_requested: false });
    const requested = makeTask({ id: "task-2", status: "running", cancel_requested: true });
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks/task-2" && method === "GET") {
          return mockJson(running);
        }
        if (path === "/api/v1/tasks/task-2/cancel" && method === "POST") {
          return mockJson(requested);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/tasks/task-2");
    const cancelButton = await screen.findByRole("button", { name: "取消任务" });
    await user.click(cancelButton);
    expect(await screen.findByText("已请求取消")).toBeInTheDocument();
    expect(findRequest(fetchMock, "/api/v1/tasks/task-2/cancel", "POST")).toBeDefined();
    const requestedButton = screen.getByRole("button", { name: "正在取消…" });
    expect(requestedButton).toBeDisabled();
    expect(EventSource.instances).toHaveLength(1);
  });

  it("shows the failure details and retries a failed task into the queue", async () => {
    const EventSource = installMockEventSource();
    const failed = makeTask({
      id: "task-3",
      status: "failed",
      error_code: "llm_error",
      error_message: "翻译失败：配额不足",
      current_stage: "translate",
      finished_at: "2026-12-27T06:05:00+00:00",
      stages: makeStages({ translate: { status: "failed", progress: 0.2, message: "翻译失败" } }),
    });
    const queued = makeTask({
      id: "task-3",
      status: "queued",
      current_stage: null,
      progress: 0,
      error_code: null,
      error_message: null,
      attempt: 2,
      stages: [],
    });
    let getCount = 0;
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks/task-3" && method === "GET") {
          getCount += 1;
          return mockJson(getCount === 1 ? failed : queued);
        }
        if (path === "/api/v1/tasks/task-3/retry" && method === "POST") {
          return mockJson(queued);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/tasks/task-3");
    expect(await screen.findByText("任务失败（llm_error）")).toBeInTheDocument();
    expect(screen.getByText("翻译失败：配额不足")).toBeInTheDocument();
    expect(screen.getByText(/已完成的阶段会复用/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "重试任务" }));
    await waitFor(() => expect(screen.getAllByText("排队中").length).toBeGreaterThanOrEqual(1));
    expect(findRequest(fetchMock, "/api/v1/tasks/task-3/retry", "POST")).toBeDefined();
    await waitFor(() => expect(EventSource.instances).toHaveLength(2));
    expect(screen.getByText("第 2 次尝试")).toBeInTheDocument();
  });

  it("shows a not-found error state with recovery actions", async () => {
    installMockEventSource();
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks/missing" && method === "GET") {
          return mockJson({ code: "not_found", message: "任务不存在" }, 404);
        }
        return undefined;
      }),
    );
    renderApp("/tasks/missing");
    expect(await screen.findByText("无法加载任务")).toBeInTheDocument();
    expect(screen.getByText("任务不存在")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /重新加载/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "返回任务列表" })).toHaveAttribute("href", "/history");
  });
});
