import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  makeOptions,
  makeSettings,
  mockJson,
  requestInfo,
  stubFetch,
  TEST_SECRET_MASK,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

describe("Settings page", () => {
  it("masks secrets, preserves the mask on save and tests the saved configuration", async () => {
    const settings = makeSettings();
    const putBodies: unknown[] = [];
    let putCount = 0;
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          putCount += 1;
          putBodies.push(body);
          return mockJson(settings);
        }
        if (path === "/api/v1/settings/test" && method === "POST") {
          return mockJson({ ok: true, message: "连接成功" });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    expect(await screen.findByRole("heading", { level: 1, name: "设置" })).toBeInTheDocument();

    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    const keyInput = within(llm).getByLabelText("API Key") as HTMLInputElement;
    expect(keyInput).toHaveAttribute("type", "password");
    expect(keyInput).toHaveValue(TEST_SECRET_MASK);
    expect(within(llm).getByText(/已保存的密钥以掩码显示/)).toBeInTheDocument();
    expect(within(llm).getByText(/密钥已配置，当前显示为掩码/)).toBeInTheDocument();

    // Reveal toggle works and keeps the mask value.
    await user.click(within(llm).getByRole("button", { name: "显示API Key" }));
    expect(keyInput).toHaveAttribute("type", "text");
    expect(keyInput).toHaveValue(TEST_SECRET_MASK);
    expect(within(llm).getByRole("button", { name: "隐藏API Key" })).toBeInTheDocument();

    // Save sends the mask back unchanged; the backend preserves the stored secret.
    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]).toEqual({
      providers: {
        llm: expect.objectContaining({
          base_url: "https://llm.example.test/v1",
          api_key: TEST_SECRET_MASK,
          model: "demo-model",
          json_mode: true,
        }),
      },
    });
    expect(await screen.findByText("云翻译（LLM）已保存")).toBeInTheDocument();

    // Test connection saves first, then calls /settings/test with the provider key.
    await user.click(within(llm).getByRole("button", { name: "测试连接" }));
    await waitFor(() => expect(putCount).toBe(2));
    expect(await within(llm).findByText("连接成功")).toBeInTheDocument();
    const testCall = fetchMock.mock.calls.find(
      ([input, init]) => requestInfo(input, init).path === "/api/v1/settings/test",
    );
    expect(testCall).toBeDefined();
    expect(requestInfo(testCall![0], testCall![1]).body).toEqual({ provider: "llm" });

    // Other providers stay masked and independent (each has its own sub-tab).
    await user.click(screen.getByRole("tab", { name: "云 TTS" }));
    const tts = await screen.findByRole("region", { name: "云 TTS" });
    expect((within(tts).getByLabelText("API Key") as HTMLInputElement).value).toBe(TEST_SECRET_MASK);
    expect(within(tts).getByLabelText("音色目录")).toHaveValue("alloy | Alloy");
    expect(within(tts).getByLabelText("默认音色")).toHaveValue("alloy");
    await user.click(screen.getByRole("tab", { name: "云 ASR" }));
    const asr = await screen.findByRole("region", { name: "云 ASR" });
    expect(within(asr).getByLabelText("模型")).toHaveValue("whisper-demo");
  });

  it("surfaces provider test failures and save errors", async () => {
    const settings = makeSettings();
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          return mockJson({ code: "validation_error", message: "base_url 不能为空" }, 400);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    await user.click(within(llm).getByRole("button", { name: "保存" }));
    expect(await within(llm).findByText("base_url 不能为空")).toBeInTheDocument();
    expect(within(llm).getByRole("alert")).toHaveTextContent("base_url 不能为空");
  });

  it("uploads and deletes cookie files through multipart and confirmation dialog", async () => {
    let cookies = { youtube: { configured: false }, bilibili: { configured: false } };
    const fetchMock = stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings({ cookies }));
        }
        if (path === "/api/v1/settings/cookies/youtube" && method === "PUT") {
          cookies = { ...cookies, youtube: { configured: true } };
          return mockJson({ ok: true, site: "youtube", configured: true });
        }
        if (path === "/api/v1/settings/cookies/youtube" && method === "DELETE") {
          cookies = { ...cookies, youtube: { configured: false } };
          return mockJson({ ok: true, site: "youtube", configured: false });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=storage");
    const cookieRegion = await screen.findByRole("region", { name: "Cookie" });
    const youtube = within(cookieRegion).getByRole("region", { name: "YouTube" });
    expect(within(youtube).getByText("未配置")).toBeInTheDocument();

    const uploadButton = within(youtube).getByRole("button", { name: /上传 Cookie/ });
    expect(uploadButton).toBeDisabled();

    const file = new File(
      ["# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tname\tvalue\n"],
      "cookies.txt",
      { type: "text/plain" },
    );
    await user.upload(within(youtube).getByLabelText("选择 YouTube Cookie 文件"), file);
    expect(uploadButton).toBeEnabled();
    await user.click(uploadButton);
    await waitFor(() => expect(within(youtube).getByText("已配置")).toBeInTheDocument());

    const uploadCall = fetchMock.mock.calls.find(
      ([input, init]) =>
        requestInfo(input, init).path === "/api/v1/settings/cookies/youtube" &&
        requestInfo(input, init).method === "PUT",
    );
    expect(uploadCall).toBeDefined();
    const form = uploadCall![1]?.body;
    expect(form).toBeInstanceOf(FormData);
    const sentFile = (form as FormData).get("file");
    expect(sentFile).toBeInstanceOf(File);
    expect((sentFile as File).name).toBe("cookies.txt");

    await user.click(within(youtube).getByRole("button", { name: /删除 Cookie/ }));
    const dialog = await screen.findByRole("dialog", { name: "删除 YouTube Cookie？" });
    await user.click(within(dialog).getByRole("button", { name: "删除 Cookie" }));
    await waitFor(() => expect(within(youtube).getByText("未配置")).toBeInTheDocument());
    expect(
      fetchMock.mock.calls.some(
        ([input, init]) =>
          requestInfo(input, init).path === "/api/v1/settings/cookies/youtube" &&
          requestInfo(input, init).method === "DELETE",
      ),
    ).toBe(true);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps cookie configuration after switching settings tabs", async () => {
    let cookies = { youtube: { configured: false }, bilibili: { configured: false } };
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings({ cookies }));
        }
        if (path === "/api/v1/settings/cookies/youtube" && method === "PUT") {
          cookies = { ...cookies, youtube: { configured: true } };
          return mockJson({ ok: true, site: "youtube", configured: true });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=storage");
    const cookieRegion = await screen.findByRole("region", { name: "Cookie" });
    const youtube = within(cookieRegion).getByRole("region", { name: "YouTube" });
    const file = new File(["# Netscape HTTP Cookie File\n"], "cookies.txt", { type: "text/plain" });
    await user.upload(within(youtube).getByLabelText("选择 YouTube Cookie 文件"), file);
    await user.click(within(youtube).getByRole("button", { name: /上传 Cookie/ }));
    await waitFor(() => expect(within(youtube).getByText("已配置")).toBeInTheDocument());

    await user.click(screen.getByRole("tab", { name: "模型服务" }));
    await user.click(screen.getByRole("tab", { name: "下载与上传" }));

    const restored = await screen.findByRole("region", { name: "Cookie" });
    const restoredYoutube = within(restored).getByRole("region", { name: "YouTube" });
    expect(within(restoredYoutube).getByText("已配置")).toBeInTheDocument();
    expect(within(restoredYoutube).getByRole("button", { name: /删除 Cookie/ })).toBeEnabled();
  });

  it("shows the theme controls, service limits and a retry state on load failure", async () => {
    let attempts = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          attempts += 1;
          if (attempts === 1) {
            return mockJson({ code: "internal_error", message: "设置读取失败" }, 500);
          }
          return mockJson(makeSettings());
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    expect(await screen.findByText("无法加载设置")).toBeInTheDocument();
    expect(screen.getByText("设置读取失败")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByRole("region", { name: "云翻译（LLM）" })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "外观与账户" }));
    expect(await screen.findByRole("heading", { name: "外观与账户" })).toBeInTheDocument();
    expect(screen.getByText(/服务限制：视频最长 120 分钟/)).toBeInTheDocument();
    expect(within(screen.getByRole("main")).getByRole("button", { name: /切换到.*主题/ })).toBeInTheDocument();
    expect(screen.getByText(/当前主题：/)).toBeInTheDocument();
  });

  it("switches upload backend fields and keeps secret masks in the payload", async () => {
    const settings = makeSettings();
    settings.providers.upload.backend = "webdav";
    const putBodies: Array<{ providers: Record<string, Record<string, unknown>> }> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          putBodies.push(body as { providers: Record<string, Record<string, unknown>> });
          return mockJson(settings);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=storage");
    const upload = await screen.findByRole("region", { name: "上传" });
    // WebDAV is selected: its fields are visible, S3 fields are hidden.
    expect(within(upload).getByLabelText("Base URL")).toBeInTheDocument();
    expect(within(upload).getByLabelText("根路径")).toBeInTheDocument();
    expect(within(upload).queryByLabelText("Bucket")).not.toBeInTheDocument();

    await user.selectOptions(within(upload).getByRole("combobox", { name: "默认上传后端" }), "s3");
    expect(within(upload).getByLabelText("Bucket")).toBeInTheDocument();
    expect(within(upload).queryByLabelText("根路径")).not.toBeInTheDocument();

    // Enter a new Secret Key and save: the typed value is sent for the edited field.
    await user.type(within(upload).getByLabelText("Secret Key"), "new-secret");
    await user.click(within(upload).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    const uploadPayload = putBodies[0]!.providers.upload as {
      backend: string;
      s3: { secret_key: string; access_key: string };
      webdav: { password: string };
    };
    expect(uploadPayload.backend).toBe("s3");
    expect(uploadPayload.s3.secret_key).toBe("new-secret");
    expect(uploadPayload.s3.access_key).toBe("");
    expect(uploadPayload.webdav.password).toBe("");
  });

  it("keeps telling the user that a cleared secret field still preserves the stored key", async () => {
    const settings = makeSettings();
    const putBodies: Array<{ providers: Record<string, Record<string, unknown>> }> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          putBodies.push(body as { providers: Record<string, Record<string, unknown>> });
          return mockJson(settings);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    const keyInput = within(llm).getByLabelText("API Key") as HTMLInputElement;
    expect(keyInput).toHaveValue(TEST_SECRET_MASK);

    await user.clear(keyInput);
    expect(keyInput).toHaveValue("");
    // A blank field is sent as-is and the backend preserves the stored key, so
    // the helper must not claim that no key is configured.
    expect(within(llm).getByText(/留空会保留原密钥/)).toBeInTheDocument();
    expect(within(llm).queryByText(/尚未配置密钥/)).not.toBeInTheDocument();

    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.llm?.api_key).toBe("");
    await waitFor(() => expect(keyInput).toHaveValue(TEST_SECRET_MASK));
    expect(within(llm).getByText(/已保存的密钥以掩码显示/)).toBeInTheDocument();
  });
});
