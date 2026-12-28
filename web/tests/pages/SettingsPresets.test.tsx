import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  makeOptions,
  makePresets,
  makeSettings,
  mockJson,
  requestInfo,
  stubFetch,
  TEST_SECRET_MASK,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

describe("Settings provider presets and model discovery", () => {
  it("prefills a chosen preset, keeps custom edits and saves provider_id/workspace_id", async () => {
    const settings = makeSettings();
    const putBodies: unknown[] = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          putBodies.push(body);
          return mockJson(settings);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    const presetSelect = within(llm).getByRole("combobox", { name: "服务商预设" });
    await within(llm).findByRole("option", { name: "火山方舟" });
    await user.selectOptions(presetSelect, "volcengine");
    expect(within(llm).getByLabelText("Base URL")).toHaveValue("https://ark.cn-beijing.volces.com/api/v3");
    expect(within(llm).getByLabelText("模型")).toHaveValue("doubao-seed-2-2-turbo-261215");
    const docsLink = within(llm).getByRole("link", { name: /服务商文档/ });
    expect(docsLink).toHaveAttribute("href", "https://www.volcengine.com/docs/82379");
    expect(docsLink).toHaveAttribute("target", "_blank");
    expect(within(llm).queryByLabelText("Workspace ID")).not.toBeInTheDocument();

    // Custom base URL and model remain editable alongside the preset.
    const baseUrl = within(llm).getByLabelText("Base URL");
    await user.clear(baseUrl);
    await user.type(baseUrl, "https://custom.example.test/v1");
    const model = within(llm).getByLabelText("模型");
    await user.clear(model);
    await user.type(model, "custom-model");

    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]).toEqual({
      providers: {
        llm: expect.objectContaining({
          provider_id: "volcengine",
          workspace_id: "",
          base_url: "https://custom.example.test/v1",
          model: "custom-model",
          api_key: TEST_SECRET_MASK,
        }),
      },
    });
  });

  it("shows workspace_id for presets that require it and prefills ASR/TTS models and voices", async () => {
    const settings = makeSettings();
    const fetchBodies: unknown[] = [];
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
        if (path === "/api/v1/settings/models" && method === "POST") {
          fetchBodies.push(body);
          return mockJson({
            models: [{ id: "qwen-audio-3.1-asr-flash", label: "Qwen-Audio-3.1-ASR-Flash" }],
            voices: [],
            source: "preset",
            warning: "原生 ASR 不支持远程拉取，已使用预设列表",
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    await screen.findByRole("region", { name: "云翻译（LLM）" });

    await user.click(screen.getByRole("tab", { name: "云 ASR" }));
    const asr = await screen.findByRole("region", { name: "云 ASR" });
    expect(within(asr).queryByLabelText("Workspace ID")).not.toBeInTheDocument();
    await user.selectOptions(within(asr).getByRole("combobox", { name: "服务商预设" }), "bailian");
    expect(within(asr).getByLabelText("Workspace ID")).toBeInTheDocument();
    expect(within(asr).getByLabelText("Base URL")).toHaveValue("https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com");
    expect(within(asr).getByLabelText("模型")).toHaveValue("qwen-audio-3.1-asr-flash");
    expect(within(asr).getByText(/原生接口，需业务空间 ID/)).toBeInTheDocument();
    await user.type(within(asr).getByLabelText("Workspace ID"), "ws-123");

    await user.click(within(asr).getByRole("button", { name: "自动获取模型" }));
    await waitFor(() => expect(fetchBodies).toHaveLength(1));
    expect(fetchBodies[0]).toEqual({
      capability: "asr_cloud",
      provider_id: "bailian",
      base_url: "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
      workspace_id: "ws-123",
    });
    expect(await within(asr).findByText(/原生 ASR 不支持远程拉取，已使用预设列表/)).toBeInTheDocument();

    await user.click(within(asr).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.asr_cloud).toMatchObject({
      provider_id: "bailian",
      workspace_id: "ws-123",
      base_url: "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
      model: "qwen-audio-3.1-asr-flash",
    });

    await user.click(screen.getByRole("tab", { name: "云 TTS" }));
    const tts = await screen.findByRole("region", { name: "云 TTS" });
    await user.selectOptions(within(tts).getByRole("combobox", { name: "服务商预设" }), "bailian");
    expect(within(tts).getByLabelText("Workspace ID")).toBeInTheDocument();
    expect(within(tts).getByLabelText("Base URL")).toHaveValue("https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com");
    expect(within(tts).getByLabelText("模型")).toHaveValue("qwen-audio-3.1-tts-flash");
    expect(within(tts).getByLabelText("默认音色")).toHaveValue("longanhuan_v3.1");
    expect(within(tts).getByLabelText("音色目录")).toHaveValue(
      "longanhuan_v3.1 | 龙安欢\nlongxiaochun_v3.1 | 龙小淳",
    );
  });

  it("preserves saved values when the saved provider is not in the preset list", async () => {
    const settings = makeSettings();
    settings.providers.llm = {
      ...settings.providers.llm,
      provider_id: "legacy-provider",
      workspace_id: "ws-legacy",
      base_url: "https://legacy.example.test/v1",
      model: "legacy-model",
    };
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
    expect(within(llm).getByRole("combobox", { name: "服务商预设" })).toHaveValue("legacy-provider");
    expect(within(llm).getByLabelText("Base URL")).toHaveValue("https://legacy.example.test/v1");
    expect(within(llm).getByLabelText("模型")).toHaveValue("legacy-model");
    expect(within(llm).queryByRole("link", { name: /服务商文档/ })).not.toBeInTheDocument();

    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.llm).toMatchObject({
      provider_id: "legacy-provider",
      workspace_id: "ws-legacy",
      base_url: "https://legacy.example.test/v1",
      model: "legacy-model",
    });
  });

  it("fetches remote models, offers a model selector and sends a typed key but not the mask", async () => {
    const settings = makeSettings();
    const fetchBodies: unknown[] = [];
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
        if (path === "/api/v1/settings/models" && method === "POST") {
          fetchBodies.push(body);
          return mockJson({
            models: [
              { id: "remote-model-1", label: "Remote Model 1" },
              { id: "remote-model-2" },
            ],
            voices: [],
            source: "remote",
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    await user.click(within(llm).getByRole("button", { name: "自动获取模型" }));
    await waitFor(() => expect(fetchBodies).toHaveLength(1));
    expect(fetchBodies[0]).toEqual({
      capability: "llm",
      provider_id: "openai",
      base_url: "https://llm.example.test/v1",
    });
    expect(await within(llm).findByText(/已从服务端获取 2 个模型/)).toBeInTheDocument();

    const modelSelect = within(llm).getByRole("combobox", { name: "可选模型" });
    await user.selectOptions(modelSelect, "remote-model-2");
    expect(within(llm).getByLabelText("模型")).toHaveValue("remote-model-2");

    const keyInput = within(llm).getByLabelText("API Key");
    await user.clear(keyInput);
    await user.type(keyInput, "sk-typed");
    await user.click(within(llm).getByRole("button", { name: "自动获取模型" }));
    await waitFor(() => expect(fetchBodies).toHaveLength(2));
    expect(fetchBodies[1]).toEqual({
      capability: "llm",
      provider_id: "openai",
      base_url: "https://llm.example.test/v1",
      api_key: "sk-typed",
    });

    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.llm).toMatchObject({
      model: "remote-model-2",
      api_key: "sk-typed",
    });
  });

  it("applies preset fallback voices, shows the warning and keeps saving working", async () => {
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
        if (path === "/api/v1/settings/models" && method === "POST") {
          return mockJson({
            models: [{ id: "tts-fallback-model" }],
            voices: [
              { id: "v-new", label: "新音色" },
              { id: "v-old" },
            ],
            source: "preset",
            warning: "上游不可用，已回退预设列表",
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    await screen.findByRole("region", { name: "云翻译（LLM）" });
    await user.click(screen.getByRole("tab", { name: "云 TTS" }));
    const tts = await screen.findByRole("region", { name: "云 TTS" });
    await user.click(within(tts).getByRole("button", { name: "自动获取模型" }));
    expect(await within(tts).findByText(/已使用预设列表（1 个模型/)).toBeInTheDocument();
    expect(within(tts).getByText(/上游不可用，已回退预设列表/)).toBeInTheDocument();

    const voiceSelect = await within(tts).findByRole("combobox", { name: "可选音色" });
    await user.selectOptions(voiceSelect, "v-new");
    expect(within(tts).getByLabelText("默认音色")).toHaveValue("v-new");

    await user.click(within(tts).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.tts_cloud).toMatchObject({
      default_voice: "v-new",
      voice: "v-new",
    });
  });

  it("keeps editing and saving usable when presets and model discovery fail", async () => {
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
        if (path === "/api/v1/settings/presets" && method === "GET") {
          return mockJson({ code: "internal_error", message: "预设服务不可用" }, 500);
        }
        if (path === "/api/v1/settings/models" && method === "POST") {
          return mockJson({ code: "upstream_error", message: "上游模型列表不可用" }, 502);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    expect(await screen.findByText(/预设列表加载失败：预设服务不可用/)).toBeInTheDocument();
    await user.click(within(llm).getByRole("button", { name: "自动获取模型" }));
    expect(await within(llm).findByText(/上游模型列表不可用/)).toBeInTheDocument();

    const model = within(llm).getByLabelText("模型");
    await user.clear(model);
    await user.type(model, "manual-model");
    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.llm).toMatchObject({ model: "manual-model" });
  });

  it("defaults provider_id/workspace_id for legacy settings saved before presets existed", async () => {
    const settings = makeSettings();
    const legacyLlm: Record<string, unknown> = { ...settings.providers.llm };
    delete legacyLlm.provider_id;
    delete legacyLlm.workspace_id;
    settings.providers.llm = legacyLlm as unknown as (typeof settings.providers)["llm"];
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
    expect(within(llm).getByRole("combobox", { name: "服务商预设" })).toHaveValue("openai");
    expect(within(llm).getByLabelText("Base URL")).toHaveValue("https://llm.example.test/v1");
    expect(within(llm).getByLabelText("模型")).toHaveValue("demo-model");
    await user.click(within(llm).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    expect(putBodies[0]?.providers.llm).toMatchObject({
      provider_id: "openai",
      workspace_id: "",
      base_url: "https://llm.example.test/v1",
      model: "demo-model",
    });
  });

  it("loads provider presets from the backend presets endpoint", async () => {
    const settings = makeSettings();
    let presetCalls = 0;
    const customPresets = makePresets({
      llm: [
        {
          id: "bailian",
          label: "阿里云百炼",
          protocol: "openai",
          base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
          models: [{ id: "qwen3.7-plus", label: "Qwen3.7-Plus" }],
          default_model: "qwen3.7-plus",
          voices: [],
          fields: [],
          docs_url: "https://help.aliyun.com/zh/model-studio/",
          notes: "OpenAI 兼容",
        },
      ],
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings/presets" && method === "GET") {
          presetCalls += 1;
          return mockJson(customPresets);
        }
        return undefined;
      }),
    );
    renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    const presetSelect = within(llm).getByRole("combobox", { name: "服务商预设" });
    expect(await within(llm).findByRole("option", { name: "阿里云百炼" })).toBeInTheDocument();
    expect(presetCalls).toBe(1);
    expect(within(presetSelect).getByRole("option", { name: /自定义/ })).toBeInTheDocument();
  });

  it("shows remote Bailian ASR/TTS models, preset TTS voices and warnings", async () => {
    const settings = makeSettings();
    const fetchBodies: Array<{ capability: string; provider_id: string; workspace_id?: string }> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings/models" && method === "POST") {
          const payload = body as { capability: string; provider_id: string; workspace_id?: string };
          fetchBodies.push(payload);
          if (payload.capability === "asr_cloud") {
            return mockJson({
              models: [
                { id: "qwen-audio-3.1-asr-flash", label: "Qwen-Audio-3.1-ASR-Flash" },
                { id: "qwen3-asr-flash", label: "Qwen3-ASR-Flash" },
              ],
              voices: [],
              source: "remote",
              warning: null,
            });
          }
          return mockJson({
            models: [{ id: "qwen-audio-3.1-tts-flash", label: "Qwen-Audio-3.1-TTS-Flash" }],
            voices: [
              { id: "longanhuan_v3.1", label: "龙安欢" },
              { id: "longxiaochun_v3.1", label: "龙小淳" },
            ],
            source: "remote",
            warning: "音色列表沿用预设（服务端接口不返回音色）",
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    await screen.findByRole("region", { name: "云翻译（LLM）" });

    await user.click(screen.getByRole("tab", { name: "云 ASR" }));
    const asr = await screen.findByRole("region", { name: "云 ASR" });
    expect(
      within(asr).getByText("按当前服务商、地址与密钥拉取模型列表；失败时回退预设列表。"),
    ).toBeInTheDocument();
    await user.selectOptions(within(asr).getByRole("combobox", { name: "服务商预设" }), "bailian");
    await user.type(within(asr).getByLabelText("Workspace ID"), "ws-123");
    await user.click(within(asr).getByRole("button", { name: "自动获取模型" }));
    await waitFor(() => expect(fetchBodies).toHaveLength(1));
    expect(fetchBodies[0]).toEqual({
      capability: "asr_cloud",
      provider_id: "bailian",
      base_url: "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
      workspace_id: "ws-123",
    });
    expect(await within(asr).findByText("已从服务端获取 2 个模型")).toBeInTheDocument();
    const asrModelSelect = await within(asr).findByRole("combobox", { name: "可选模型" });
    expect(within(asrModelSelect).getByRole("option", { name: "Qwen3-ASR-Flash" })).toBeInTheDocument();
    await user.selectOptions(asrModelSelect, "qwen3-asr-flash");
    expect(within(asr).getByLabelText("模型")).toHaveValue("qwen3-asr-flash");
    expect(within(asr).queryByText(/音色来自预设/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "云 TTS" }));
    const tts = await screen.findByRole("region", { name: "云 TTS" });
    expect(
      within(tts).getByText("按当前服务商、地址与密钥获取模型列表；音色沿用预设，失败时回退预设列表。"),
    ).toBeInTheDocument();
    await user.selectOptions(within(tts).getByRole("combobox", { name: "服务商预设" }), "bailian");
    await user.type(within(tts).getByLabelText("Workspace ID"), "ws-123");
    await user.click(within(tts).getByRole("button", { name: "自动获取模型" }));
    await waitFor(() => expect(fetchBodies).toHaveLength(2));
    expect(fetchBodies[1]).toMatchObject({
      capability: "tts_cloud",
      provider_id: "bailian",
      workspace_id: "ws-123",
    });
    expect(
      await within(tts).findByText("已从服务端获取 1 个模型，音色来自预设（2 个）"),
    ).toBeInTheDocument();
    expect(within(tts).getByText(/音色列表沿用预设（服务端接口不返回音色）/)).toBeInTheDocument();
    const voiceSelect = await within(tts).findByRole("combobox", { name: "可选音色" });
    expect(within(tts).getByText("从预设音色列表中选择，或在上方手动填写音色 ID。")).toBeInTheDocument();
    await user.selectOptions(voiceSelect, "longxiaochun_v3.1");
    expect(within(tts).getByLabelText("默认音色")).toHaveValue("longxiaochun_v3.1");
  });

  it("clears previous model discovery results when a re-fetch fails", async () => {
    const settings = makeSettings();
    let attempts = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/settings/models" && method === "POST") {
          attempts += 1;
          if (attempts === 1) {
            return mockJson({
              models: [{ id: "remote-model-1", label: "Remote Model 1" }],
              voices: [],
              source: "remote",
              warning: "首次获取提示",
            });
          }
          return mockJson({ code: "upstream_error", message: "上游模型列表不可用" }, 502);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    await user.click(within(llm).getByRole("button", { name: "自动获取模型" }));
    expect(await within(llm).findByText(/已从服务端获取 1 个模型/)).toBeInTheDocument();
    expect(within(llm).getByText(/首次获取提示/)).toBeInTheDocument();
    expect(await within(llm).findByRole("combobox", { name: "可选模型" })).toBeInTheDocument();

    await user.click(within(llm).getByRole("button", { name: "自动获取模型" }));
    expect(
      await within(llm).findByText(/自动获取模型失败：上游模型列表不可用/),
    ).toBeInTheDocument();
    expect(within(llm).queryByText(/已从服务端获取 1 个模型/)).not.toBeInTheDocument();
    expect(within(llm).queryByText(/首次获取提示/)).not.toBeInTheDocument();
    expect(within(llm).queryByRole("combobox", { name: "可选模型" })).not.toBeInTheDocument();
  });
});
