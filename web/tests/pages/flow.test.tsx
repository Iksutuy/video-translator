import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TaskOptions } from "../../src/api/types";
import {
  installMockEventSource,
  makeOptions,
  makeParse,
  makeSucceededTask,
  makeTask,
  mockJson,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

describe("2-click translation flow", () => {
  it("goes from pasted URL to an started task with exactly two clicks and streams progress to completion", async () => {
    const options = makeOptions();
    const parsed = makeParse();
    const queued = makeTask({ id: "flow-1", status: "queued", current_stage: null, progress: 0, stages: [] });
    const running = makeTask({
      id: "flow-1",
      status: "running",
      current_stage: "translate",
      progress: 0.5,
    });
    const finished = makeSucceededTask({ id: "flow-1", title: parsed.title });
    const EventSource = installMockEventSource();
    const fetchMock = stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(parsed);
        }
        if (path === "/api/v1/tasks" && method === "POST") {
          return mockJson(queued, 201);
        }
        if (path === "/api/v1/tasks/flow-1" && method === "GET") {
          return mockJson(running);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");

    // Landing page: URL field is the primary control.
    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();
    const main = within(screen.getByRole("main"));
    expect(main.getByLabelText("云翻译已配置")).toBeInTheDocument();
    expect(main.getByLabelText("云 TTS 可用")).toBeInTheDocument();

    await user.type(screen.getByLabelText("视频链接"), "https://www.youtube.com/watch?v=dQw4w9WgXcQ");

    // Click 1: parse.
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    expect(await screen.findByTestId("parse-result")).toHaveTextContent(parsed.title ?? "");
    expect(screen.getByRole("heading", { name: "字幕来源" })).toBeInTheDocument();

    // Click 2: start.
    await user.click(screen.getByRole("button", { name: /开始翻译/ }));

    await waitFor(() => {
      const created = fetchMock.mock.calls.find(
        ([input, init]) => requestInfo(input, init).path === "/api/v1/tasks" && requestInfo(input, init).method === "POST",
      );
      expect(created).toBeDefined();
    });
    const createCall = fetchMock.mock.calls.find(
      ([input, init]) => requestInfo(input, init).path === "/api/v1/tasks" && requestInfo(input, init).method === "POST",
    )!;
    const createdBody = requestInfo(createCall[0], createCall[1]).body as { url: string; options: TaskOptions };
    expect(createdBody.url).toBe(parsed.url);
    expect(createdBody.options).toMatchObject({
      target_language: "zh-CN",
      subtitle_mode: "hard",
      dubbing_mode: "off",
      tts_voice: null,
    });

    // Client-side navigation to the task detail route.
    await waitFor(
      () => expect(screen.getByRole("heading", { name: parsed.title ?? "" })).toBeInTheDocument(),
      { timeout: 5000 },
    );
    // The detail effect opens the EventSource after the route renders; wait
    // for that effect instead of assuming it finished in the same tick.
    await waitFor(() => expect(EventSource.instances).toHaveLength(1));
    expect(EventSource.instances[0]?.url).toBe("/api/v1/tasks/flow-1/events");

    // Live progress arrives over SSE.
    act(() => {
      EventSource.instances[0]?.open();
      EventSource.instances[0]?.emitUpdate(running);
    });
    await waitFor(() =>
      expect(screen.getByRole("progressbar", { name: "总进度" })).toHaveAttribute("aria-valuenow", "50"),
    );
    expect(screen.getByText("实时更新已连接")).toBeInTheDocument();
    expect(screen.getAllByText("运行中").length).toBeGreaterThanOrEqual(1);

    // Completion stops the stream and exposes artifacts.
    act(() => {
      EventSource.instances[0]?.emitUpdate(finished);
    });
    await waitFor(() => expect(screen.getByRole("link", { name: /成片（含字幕）/ })).toBeInTheDocument());
    expect(screen.getAllByText("已完成").length).toBeGreaterThanOrEqual(1);
    expect(EventSource.instances[0]?.closed).toBe(true);
    expect(EventSource.instances).toHaveLength(1);
    expect(screen.getByLabelText("成片视频预览")).toHaveAttribute(
      "src",
      "/api/v1/tasks/flow-1/artifacts/output.mp4",
    );
  });
});
