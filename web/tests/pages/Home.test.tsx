import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TaskOptions } from "../../src/api/types";
import {
  DEFAULT_TASK_OPTIONS,
  installMockEventSource,
  makeOptions,
  makeParse,
  makeTask,
  mockJson,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

const URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";

function findRequest(fetchMock: ReturnType<typeof stubFetch>, path: string, method: string) {
  return fetchMock.mock.calls.find(([input, init]) => {
    const info = requestInfo(input, init);
    return info.path === path && info.method === method;
  });
}

describe("Home page", () => {
  it("parses a URL, shows metadata, options and capabilities, then creates a task with the chosen options", async () => {
    const options = makeOptions();
    const parsed = makeParse();
    const created = makeTask({ id: "task-9", status: "queued", current_stage: null, progress: 0, stages: [] });
    installMockEventSource();
    const fetchMock = stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(parsed);
        }
        if (path === "/api/v1/tasks" && method === "POST") {
          return mockJson(created, 201);
        }
        if (path === "/api/v1/tasks/task-9" && method === "GET") {
          return mockJson(created);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");

    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();
    const main = within(screen.getByRole("main"));
    expect(main.getByLabelText("云翻译已配置")).toBeInTheDocument();
    expect(main.getByLabelText("云 ASR 已配置")).toBeInTheDocument();
    expect(main.getByLabelText("云 TTS 可用")).toBeInTheDocument();
    expect(main.getByLabelText("本地 GPU 未检测到")).toBeInTheDocument();
    expect(main.getByLabelText("本地 ASR 可用")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /开始翻译/ })).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));

    const parseCall = findRequest(fetchMock, "/api/v1/parse", "POST");
    expect(parseCall).toBeDefined();
    expect(requestInfo(parseCall![0], parseCall![1]).body).toEqual({ url: URL });

    expect(await screen.findByTestId("parse-result")).toHaveTextContent("示例视频：Pop Material 演示");
    expect(screen.getByText("YouTube")).toBeInTheDocument();
    expect(screen.getByText("3:05")).toBeInTheDocument();
    expect(screen.getByText("人工字幕 English")).toBeInTheDocument();
    expect(screen.getByText("自动字幕 日本語")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "字幕来源" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "翻译与配音" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "输出与上传" })).toBeInTheDocument();

    // Pick options: target language, dubbing mode + voice, advanced model.
    await user.selectOptions(screen.getByRole("combobox", { name: /目标语言/ }), "en");
    await user.selectOptions(screen.getByRole("combobox", { name: "配音模式" }), "replace");
    await user.selectOptions(screen.getByRole("combobox", { name: "配音音色" }), "nova");
    await user.selectOptions(screen.getByRole("combobox", { name: "ASR 方式" }), "local_cpu");
    await user.selectOptions(screen.getByRole("combobox", { name: "本地 ASR 模型" }), "sensevoice-small");
    await user.click(screen.getByRole("button", { name: /高级选项/ }));
    await user.type(screen.getByLabelText("翻译模型"), "custom-model");

    await user.click(screen.getByRole("button", { name: /开始翻译/ }));

    await waitFor(() => {
      expect(findRequest(fetchMock, "/api/v1/tasks", "POST")).toBeDefined();
    });
    const createCall = findRequest(fetchMock, "/api/v1/tasks", "POST")!;
    const body = requestInfo(createCall[0], createCall[1]).body as { url: string; options: TaskOptions };
    expect(body.url).toBe(parsed.url);
    expect(body.options.target_language).toBe("en");
    expect(body.options.dubbing_mode).toBe("replace");
    expect(body.options.tts_voice).toBe("nova");
    expect(body.options.translation_model).toBe("custom-model");
    expect(body.options.subtitle_mode).toBe("hard");
    expect(body.options.asr_provider).toBe("local_cpu");
    expect(body.options.asr_model).toBe("sensevoice-small");

    // Navigation goes to the client-side task detail route.
    await waitFor(
      () => expect(screen.getByRole("heading", { name: "示例视频：Pop Material 演示" })).toBeInTheDocument(),
      { timeout: 5000 },
    );
    await waitFor(() => expect(screen.getByText("阶段进度")).toBeInTheDocument(), {
      timeout: 5000,
    });
  });

  it("creates a cloud task with asr_model cleared after switching away from a local model", async () => {
    const options = makeOptions();
    const parsed = makeParse();
    const created = makeTask({ id: "task-10", status: "queued", current_stage: null, progress: 0, stages: [] });
    installMockEventSource();
    const fetchMock = stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(parsed);
        }
        if (path === "/api/v1/tasks" && method === "POST") {
          return mockJson(created, 201);
        }
        if (path === "/api/v1/tasks/task-10" && method === "GET") {
          return mockJson(created);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    expect(await screen.findByTestId("parse-result")).toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "ASR 方式" }), "local_cpu");
    await user.selectOptions(screen.getByRole("combobox", { name: "本地 ASR 模型" }), "sensevoice-small");
    await user.selectOptions(screen.getByRole("combobox", { name: "字幕来源" }), "asr");
    await user.selectOptions(screen.getByRole("combobox", { name: "ASR 方式" }), "cloud");
    expect(screen.queryByRole("combobox", { name: "本地 ASR 模型" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /开始翻译/ }));
    await waitFor(() => {
      expect(findRequest(fetchMock, "/api/v1/tasks", "POST")).toBeDefined();
    });
    const createCall = findRequest(fetchMock, "/api/v1/tasks", "POST")!;
    const body = requestInfo(createCall[0], createCall[1]).body as { options: TaskOptions };
    expect(body.options.asr_provider).toBe("cloud");
    expect(body.options.asr_model).toBeNull();
    expect(body.options.subtitle_source).toBe("asr");
  });

  it("sanitizes a stale non-catalog asr_model to null when auto ASR can use cloud", async () => {
    const options = makeOptions();
    const parsed = makeParse({
      recommended_options: {
        ...DEFAULT_TASK_OPTIONS,
        asr_provider: "auto",
        asr_model: "legacy-local-model",
      },
    });
    const created = makeTask({ id: "task-11", status: "queued", current_stage: null, progress: 0, stages: [] });
    installMockEventSource();
    const fetchMock = stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(parsed);
        }
        if (path === "/api/v1/tasks" && method === "POST") {
          return mockJson(created, 201);
        }
        if (path === "/api/v1/tasks/task-11" && method === "GET") {
          return mockJson(created);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    expect(await screen.findByTestId("parse-result")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "本地 ASR 模型" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /开始翻译/ }));
    await waitFor(() => {
      expect(findRequest(fetchMock, "/api/v1/tasks", "POST")).toBeDefined();
    });
    const createCall = findRequest(fetchMock, "/api/v1/tasks", "POST")!;
    const body = requestInfo(createCall[0], createCall[1]).body as { options: TaskOptions };
    expect(body.options.asr_provider).toBe("auto");
    expect(body.options.asr_model).toBeNull();
  });

  it("shows an actionable error when parsing fails and hides the option/start sections", async () => {
    const options = makeOptions();
    installMockEventSource();
    stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson({ code: "invalid_url", message: "仅支持 YouTube 或哔哩哔哩链接" }, 400);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" });
    await user.type(screen.getByLabelText("视频链接"), "https://example.com/video");
    await user.click(screen.getByRole("button", { name: /解析链接/ }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("仅支持 YouTube 或哔哩哔哩链接");
    expect(screen.getByLabelText("视频链接")).toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByRole("button", { name: /开始翻译/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "字幕来源" })).not.toBeInTheDocument();
    expect(screen.getByText(/请先在「设置」上传 Cookie/)).toBeInTheDocument();
  });

  it("validates an empty URL before calling the API", async () => {
    installMockEventSource();
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), () => undefined),
    );
    const { user } = renderApp("/");
    await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" });
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("请先粘贴 YouTube 或哔哩哔哩视频链接");
    expect(findRequest(fetchMock, "/api/v1/parse", "POST")).toBeUndefined();
  });

  it("shows the create error and keeps the start bar when task creation fails", async () => {
    const options = makeOptions();
    installMockEventSource();
    stubFetch(
      withBootstrap(options, (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(makeParse());
        }
        if (path === "/api/v1/tasks" && method === "POST") {
          return mockJson({ code: "config_error", message: "LLM 未配置" }, 400);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" });
    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    await screen.findByTestId("parse-result");
    await user.click(screen.getByRole("button", { name: /开始翻译/ }));
    expect(await screen.findByText("创建任务失败")).toBeInTheDocument();
    expect(screen.getByText("LLM 未配置")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /开始翻译/ })).toBeInTheDocument();
  });

  it("clears the parse result when the URL is edited", async () => {
    installMockEventSource();
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          return mockJson(makeParse());
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" });
    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    await screen.findByTestId("parse-result");
    await user.type(screen.getByLabelText("视频链接"), "x");
    expect(screen.queryByTestId("parse-result")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /开始翻译/ })).not.toBeInTheDocument();
  });

  it("recovers the thumbnail preview after a failed image and a new parse", async () => {
    installMockEventSource();
    const first = makeParse({ thumbnail_url: "https://i.ytimg.com/vi/broken/hq.jpg" });
    const second = makeParse({
      url: "https://www.youtube.com/watch?v=ok",
      title: "第二个视频",
      thumbnail_url: "https://i.ytimg.com/vi/ok/hq.jpg",
    });
    let parseCount = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/parse" && method === "POST") {
          parseCount += 1;
          return mockJson(parseCount === 1 ? first : second);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/");
    await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" });
    await user.type(screen.getByLabelText("视频链接"), URL);
    await user.click(screen.getByRole("button", { name: /解析链接/ }));

    const firstImage = await screen.findByAltText("示例视频：Pop Material 演示 封面");
    fireEvent.error(firstImage);
    await waitFor(() => expect(screen.queryByAltText("示例视频：Pop Material 演示 封面")).not.toBeInTheDocument());

    await user.clear(screen.getByLabelText("视频链接"));
    await user.type(screen.getByLabelText("视频链接"), "https://www.youtube.com/watch?v=ok");
    await user.click(screen.getByRole("button", { name: /解析链接/ }));
    expect(await screen.findByAltText("第二个视频 封面")).toBeVisible();
  });
});
