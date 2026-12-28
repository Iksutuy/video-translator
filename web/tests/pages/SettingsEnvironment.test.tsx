import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { formatBytes } from "../../src/lib/format";
import {
  type MockHandler,
  makeEnvironment,
  makeOptions,
  makeSettings,
  mockJson,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderApp, renderAppWithLocation } from "../test-utils";

describe("Settings environment tab", () => {
  it("shows checks, tool versions and local ASR model status with sizes", async () => {
    const environment = makeEnvironment();
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(environment);
        }
        return undefined;
      }),
    );
    renderApp("/settings?tab=environment");
    expect(await screen.findByRole("tab", { name: "运行环境" })).toHaveAttribute("aria-selected", "true");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    expect(within(checks).getByText("ffmpeg / ffprobe")).toBeInTheDocument();
    expect(within(checks).getByText("yt-dlp")).toBeInTheDocument();
    expect(within(checks).getByText(/linux-x64/)).toBeInTheDocument();
    // Optional CPU check renders its structured value and system source without `[object Object]`.
    expect(within(checks).getByText("CPU")).toBeInTheDocument();
    expect(within(checks).getByText(/CPU 逻辑核心：8 · 推荐线程：6/)).toBeInTheDocument();
    expect(within(checks).getByText(/来源：系统/)).toBeInTheDocument();
    expect(within(checks).queryByText(/\[object Object\]/)).not.toBeInTheDocument();

    const diskRow = within(checks).getByText("磁盘空间").closest("li") as HTMLElement;
    expect(
      within(diskRow).getByText(/可用 12\.3 GB \/ 总计 64\.0 GB · 路径：\/data · 需要 2\.0 GB/),
    ).toBeInTheDocument();
    const memoryRow = within(checks).getByText("内存").closest("li") as HTMLElement;
    expect(within(memoryRow).getByText(/可用 6\.0 GB \/ 总计 16\.0 GB · 需要 1\.0 GB/)).toBeInTheDocument();
    const fontRow = within(checks).getByText("CJK 字体").closest("li") as HTMLElement;
    expect(
      within(fontRow).getByText(/配置字体：Noto Sans CJK SC · 已找到：Noto Sans CJK SC · 路径：/),
    ).toBeInTheDocument();

    const ytdlp = await screen.findByRole("region", { name: "yt-dlp" });
    expect(within(ytdlp).getByText(/当前版本：2026\.12\.12/)).toBeInTheDocument();
    expect(within(ytdlp).getByText(/来源：PATH/)).toBeInTheDocument();
    expect(within(ytdlp).getByText(/上一稳定版/)).toBeInTheDocument();
    expect(within(ytdlp).getByRole("button", { name: "安装 yt-dlp 2026.11.01" })).toBeInTheDocument();
    expect(within(ytdlp).getByRole("button", { name: "yt-dlp 2026.12.12 已安装（当前激活）" })).toBeDisabled();
    expect(within(ytdlp).getByRole("button", { name: "启用 yt-dlp 2026.12.12" })).toBeDisabled();
    // The active version cannot be deleted (the backend rejects it with 400).
    expect(within(ytdlp).getByRole("button", { name: "删除 yt-dlp 2026.12.12" })).toBeDisabled();

    const ffmpeg = await screen.findByRole("region", { name: "ffmpeg / ffprobe" });
    expect(within(ffmpeg).getByRole("button", { name: /回滚到 6\.0\.0/ })).toBeInTheDocument();
    expect(within(ffmpeg).getByRole("button", { name: "启用 ffmpeg / ffprobe 6.0.0" })).toBeEnabled();
    expect(within(ffmpeg).getByRole("button", { name: "删除 ffmpeg / ffprobe 6.0.0" })).toBeEnabled();

    const models = await screen.findByRole("region", { name: "本地 ASR 模型" });
    const tinyRow = within(models).getByText("Tiny").closest("li") as HTMLElement;
    expect(within(tinyRow).getByText("已安装")).toBeInTheDocument();
    expect(within(tinyRow).getByText(new RegExp(formatBytes(75_000_000)))).toBeInTheDocument();
    const mediumRow = within(models).getByText("Medium").closest("li") as HTMLElement;
    expect(within(mediumRow).getByText("未安装")).toBeInTheDocument();
    expect(within(mediumRow).getByText(new RegExp(formatBytes(1_500_000_000)))).toBeInTheDocument();

    // New sherpa models list kind, languages, license and download size.
    const xasrRow = within(models).getByText("X-ASR 中英（带标点）").closest("li") as HTMLElement;
    expect(within(xasrRow).getByText("类型：X-ASR · 语言：zh / en · 许可：Apache-2.0")).toBeInTheDocument();
    expect(within(xasrRow).getByText("中英 Zipformer transducer，带标点 int8")).toBeInTheDocument();
    expect(within(xasrRow).getByText(new RegExp(formatBytes(136_396_739)))).toBeInTheDocument();
    expect(within(models).getByText("SenseVoice Small")).toBeInTheDocument();
    expect(within(models).getByText("Qwen3-ASR 0.6B")).toBeInTheDocument();
    expect(within(models).getByText("Large v3 Turbo")).toBeInTheDocument();
  });

  it("calls tool/model endpoints with Chinese confirmations, refreshes and updates the view", async () => {
    const environment = makeEnvironment();
    const calls: Array<{ path: string; method: string; body: unknown }> = [];
    let environmentGets = 0;
    let optionGets = 0;
    const environmentRefreshQueries: Array<string | null> = [];
    const preflightRefreshQueries: Array<string | null> = [];
    const route: MockHandler = (url, init) => {
      const { path, method, search, body } = requestInfo(url, init);
      if (path === "/api/v1/settings" && method === "GET") {
        return mockJson(makeSettings());
      }
      if (path === "/api/v1/environment" && method === "GET") {
        environmentGets += 1;
        environmentRefreshQueries.push(search.get("refresh"));
        return mockJson(environment);
      }
        if (path === "/api/v1/environment/tools/yt-dlp/install" && method === "POST") {
          calls.push({ path, method, body });
          const version = (body as { version: string }).version;
          // Install does not auto-activate; the new version appears as installed only.
          if (!environment.tools[0].installed.some((entry) => entry.version === version)) {
            environment.tools[0].installed = [
              ...environment.tools[0].installed,
              {
                version,
                path: `/data/runtimes/yt-dlp/${version}/yt-dlp`,
                size_bytes: 30_000_000,
                installed_at: "2026-12-28T00:00:00+00:00",
              },
            ];
          }
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/tools/yt-dlp/activate" && method === "POST") {
          calls.push({ path, method, body });
          const version = (body as { version: string }).version;
          environment.tools[0].active_version = version;
          environment.tools[0].current = {
            ...environment.tools[0].current,
            version,
            source: "managed",
          };
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/tools/ffmpeg/rollback" && method === "POST") {
          calls.push({ path, method, body });
          environment.tools[1].active_version = "6.0.0";
          environment.tools[1].current = { ...environment.tools[1].current, version: "6.0.0" };
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/tools/yt-dlp/versions/2026.12.12" && method === "DELETE") {
          calls.push({ path, method, body });
          environment.tools[0].installed = environment.tools[0].installed.filter(
            (entry) => entry.version !== "2026.12.12",
          );
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/models/medium/download" && method === "POST") {
          calls.push({ path, method, body });
          environment.models = environment.models.map((model) =>
            model.name === "medium"
              ? { ...model, installed: true, size_bytes: 1_500_000_000, installed_at: "2026-12-28T00:00:00+00:00" }
              : model,
          );
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/models/tiny" && method === "DELETE") {
          calls.push({ path, method, body });
          environment.models = environment.models.map((model) =>
            model.name === "tiny" ? { ...model, installed: false, size_bytes: 0, installed_at: null } : model,
          );
          return mockJson(environment);
        }
        return undefined;
    };
    stubFetch((url, init) => {
      const { path, method, search } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        optionGets += 1;
        return mockJson(makeOptions());
      }
      if (path === "/api/v1/environment/preflight" && method === "GET") {
        preflightRefreshQueries.push(search.get("refresh"));
        return mockJson(environment);
      }
      return route(url, init);
    });
    const { user } = renderApp("/settings?tab=environment");
    const ytdlp = await screen.findByRole("region", { name: "yt-dlp" });
    expect(await within(ytdlp).findByText(/当前版本：2026\.12\.12/)).toBeInTheDocument();
    const initialGets = environmentGets;

    await user.click(within(ytdlp).getByRole("button", { name: "安装 yt-dlp 2026.11.01" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({
      path: "/api/v1/environment/tools/yt-dlp/install",
      method: "POST",
      body: { version: "2026.11.01" },
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 1));
    // Install does not auto-activate: the active version stays, the new version gets an 启用 button.
    expect(within(ytdlp).getByRole("button", { name: "yt-dlp 2026.11.01 已安装" })).toBeDisabled();
    expect(await within(ytdlp).findByRole("button", { name: "启用 yt-dlp 2026.11.01" })).toBeEnabled();
    expect(within(ytdlp).getByText(/当前版本：2026\.12\.12/)).toBeInTheDocument();
    expect(within(ytdlp).getByRole("button", { name: "删除 yt-dlp 2026.12.12" })).toBeDisabled();

    await user.click(within(ytdlp).getByRole("button", { name: "启用 yt-dlp 2026.11.01" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]).toEqual({
      path: "/api/v1/environment/tools/yt-dlp/activate",
      method: "POST",
      body: { version: "2026.11.01" },
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 2));
    expect(await within(ytdlp).findByText(/当前版本：2026\.11\.01/)).toBeInTheDocument();

    const ffmpeg = screen.getByRole("region", { name: "ffmpeg / ffprobe" });
    await user.click(within(ffmpeg).getByRole("button", { name: /回滚到 6\.0\.0/ }));
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls[2]).toMatchObject({
      path: "/api/v1/environment/tools/ffmpeg/rollback",
      method: "POST",
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 3));

    // Destructive version delete requires confirmation (non-active version).
    await user.click(within(ytdlp).getByRole("button", { name: "删除 yt-dlp 2026.12.12" }));
    const versionDialog = await screen.findByRole("dialog", { name: "删除 yt-dlp 2026.12.12？" });
    await user.click(within(versionDialog).getByRole("button", { name: "取消" }));
    expect(calls).toHaveLength(3);
    await user.click(within(ytdlp).getByRole("button", { name: "删除 yt-dlp 2026.12.12" }));
    const versionDialogAgain = await screen.findByRole("dialog", { name: "删除 yt-dlp 2026.12.12？" });
    await user.click(within(versionDialogAgain).getByRole("button", { name: "删除" }));
    await waitFor(() => expect(calls).toHaveLength(4));
    expect(calls[3]).toMatchObject({
      path: "/api/v1/environment/tools/yt-dlp/versions/2026.12.12",
      method: "DELETE",
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 4));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Model download.
    const models = screen.getByRole("region", { name: "本地 ASR 模型" });
    await user.click(within(models).getByRole("button", { name: "下载 Medium" }));
    await waitFor(() => expect(calls).toHaveLength(5));
    expect(calls[4]).toMatchObject({
      path: "/api/v1/environment/models/medium/download",
      method: "POST",
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 5));
    const mediumRow = within(models).getByText("Medium").closest("li") as HTMLElement;
    expect(await within(mediumRow).findByText("已安装")).toBeInTheDocument();

    // Model delete with confirmation.
    const tinyRow = within(models).getByText("Tiny").closest("li") as HTMLElement;
    await user.click(within(tinyRow).getByRole("button", { name: "删除 Tiny" }));
    const modelDialog = await screen.findByRole("dialog", { name: "删除本地 ASR 模型 Tiny？" });
    await user.click(within(modelDialog).getByRole("button", { name: "删除" }));
    await waitFor(() => expect(calls).toHaveLength(6));
    expect(calls[5]).toMatchObject({
      path: "/api/v1/environment/models/tiny",
      method: "DELETE",
    });
    await waitFor(() => expect(environmentGets).toBe(initialGets + 6));
    expect(await within(tinyRow).findByText("未安装")).toBeInTheDocument();
    // Every mutation force-refreshes environment status and notifies the shell to reload options/preflight.
    expect(environmentRefreshQueries[0]).toBeNull();
    expect(environmentRefreshQueries).toHaveLength(initialGets + 6);
    expect(environmentRefreshQueries.slice(1).every((value) => value === "1")).toBe(true);
    expect(preflightRefreshQueries[0]).toBeNull();
    expect(preflightRefreshQueries).toHaveLength(1 + 6);
    expect(preflightRefreshQueries.slice(1).every((value) => value === "1")).toBe(true);
    expect(optionGets).toBe(1 + 6);
  });

  it("shows loading failures with a retry and optional-check warnings", async () => {
    let attempts = 0;
    const optionalFailed = makeEnvironment({
      checks: makeEnvironment().checks.map((check) =>
        check.name === "videotoolbox"
          ? { ...check, ok: false, applicable: true, detail: "VideoToolbox 不可用，将使用 CPU" }
          : check,
      ),
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          attempts += 1;
          if (attempts === 1) {
            return mockJson({ code: "internal_error", message: "环境读取失败" }, 500);
          }
          return mockJson(optionalFailed);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    expect(await screen.findByText("无法加载运行环境")).toBeInTheDocument();
    expect(screen.getByText("环境读取失败")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByRole("heading", { name: "环境检查" })).toBeInTheDocument();
    expect(screen.getByText(/可选检查未通过/)).toBeInTheDocument();
    expect(screen.getByText(/VideoToolbox 不可用，将使用 CPU/)).toBeInTheDocument();
  });

  it("does not flag non-applicable checks and forces refresh + shell reload on explicit refresh", async () => {
    const environment = makeEnvironment();
    const refreshQueries: Array<string | null> = [];
    const preflightQueries: Array<string | null> = [];
    let optionGets = 0;
    stubFetch((url, init) => {
      const { path, method, search } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        optionGets += 1;
        return mockJson(makeOptions());
      }
      if (path === "/api/v1/environment/preflight" && method === "GET") {
        preflightQueries.push(search.get("refresh"));
        return mockJson(environment);
      }
      if (path === "/api/v1/settings" && method === "GET") {
        return mockJson(makeSettings());
      }
      if (path === "/api/v1/environment" && method === "GET") {
        refreshQueries.push(search.get("refresh"));
        return mockJson(environment);
      }
      return undefined;
    });
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    const videoToolboxRow = within(checks).getByText("VideoToolbox").closest("li") as HTMLElement;
    expect(within(videoToolboxRow).getByText("不适用 / 无需修复")).toBeInTheDocument();
    expect(within(videoToolboxRow).getByText(/不支持 VideoToolbox/)).toBeInTheDocument();
    expect(within(videoToolboxRow).queryByText("未通过")).not.toBeInTheDocument();
    expect(within(videoToolboxRow).queryByText("警告")).not.toBeInTheDocument();
    const cudaRow = within(checks).getByText("CUDA").closest("li") as HTMLElement;
    expect(within(cudaRow).getByText("不适用 / 无需修复")).toBeInTheDocument();
    expect(within(checks).queryByText(/可选检查未通过/)).not.toBeInTheDocument();
    expect(within(checks).queryByText(/必需环境检查未通过/)).not.toBeInTheDocument();
    expect(within(checks).getByRole("button", { name: "一键补全环境" })).toBeDisabled();

    expect(refreshQueries).toEqual([null]);
    expect(optionGets).toBe(1);
    expect(preflightQueries).toEqual([null]);
    await user.click(within(checks).getByRole("button", { name: "刷新" }));
    await waitFor(() => expect(refreshQueries).toEqual([null, "1"]));
    await waitFor(() => expect(preflightQueries).toEqual([null, "1"]));
    await waitFor(() => expect(optionGets).toBe(2));
  });

  it("disables mutation controls while a manual refresh is in flight", async () => {
    const base = makeEnvironment();
    const environment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: base.checks.map((entry) =>
        entry.name === "ffmpeg"
          ? {
              ...entry,
              ok: false,
              value: "",
              detail: "未找到 ffmpeg",
              path: "",
              source: "missing" as const,
              repair: { kind: "install_tool" as const, label: "安装受管 ffmpeg", target: "ffmpeg" },
            }
          : entry,
      ),
    });
    let environmentGets = 0;
    let releaseRefresh: () => void = () => undefined;
    const pendingRefresh = new Promise<Response>((resolve) => {
      releaseRefresh = () => resolve(mockJson(environment));
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          environmentGets += 1;
          return environmentGets === 1 ? mockJson(environment) : pendingRefresh;
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    const ffmpeg = await screen.findByRole("region", { name: "ffmpeg / ffprobe" });
    const oneClick = within(checks).getByRole("button", { name: "一键补全环境" });
    const repairButton = within(checks).getByRole("button", {
      name: "安装受管 ffmpeg：ffmpeg / ffprobe",
    });
    const deleteVersionButton = within(ffmpeg).getByRole("button", {
      name: "删除 ffmpeg / ffprobe 6.0.0",
    });
    expect(oneClick).toBeEnabled();
    expect(repairButton).toBeEnabled();
    expect(deleteVersionButton).toBeEnabled();

    await user.click(within(checks).getByRole("button", { name: "刷新" }));
    await waitFor(() =>
      expect(within(checks).getByRole("button", { name: "刷新" })).toHaveAttribute("aria-busy", "true"),
    );
    expect(oneClick).toBeDisabled();
    expect(repairButton).toBeDisabled();
    expect(deleteVersionButton).toBeDisabled();
    expect(within(ffmpeg).getByRole("button", { name: "启用 ffmpeg / ffprobe 6.0.0" })).toBeDisabled();

    releaseRefresh();
    await waitFor(() => expect(oneClick).toBeEnabled());
    expect(repairButton).toBeEnabled();
    expect(deleteVersionButton).toBeEnabled();
  });

  it("runs one-click repair with partial failure, shows aria-live results and force-refreshes preflight", async () => {
    const base = makeEnvironment();
    const failedChecks = base.checks.map((entry) => {
      if (entry.name === "ffmpeg") {
        return {
          ...entry,
          ok: false,
          value: "",
          detail: "未找到 ffmpeg",
          path: "",
          source: "missing" as const,
          repair: { kind: "install_tool" as const, label: "安装受管 ffmpeg", target: "ffmpeg" },
        };
      }
      if (entry.name === "font") {
        return {
          ...entry,
          ok: false,
          value: "",
          detail: "未找到 CJK 字体",
          path: "",
          source: "missing" as const,
          repair: {
            kind: "download_font" as const,
            label: "下载并安装 Noto Sans CJK SC 字体",
            target: "Noto Sans CJK SC",
          },
        };
      }
      return entry;
    });
    let currentEnvironment = makeEnvironment({ ok: false, required_ok: false, checks: failedChecks });
    const repairedEnvironment = makeEnvironment({
      ok: true,
      required_ok: false,
      checks: failedChecks.map((entry) =>
        entry.name === "ffmpeg"
          ? {
              ...entry,
              ok: true,
              value: "6.1.1",
              detail: "",
              path: "/usr/bin/ffmpeg",
              source: "path" as const,
              repair: null,
            }
          : entry,
      ),
    });
    let releaseRepair: () => void = () => undefined;
    const pendingRepair = new Promise<Response>((resolve) => {
      releaseRepair = () =>
        resolve(
          mockJson({
            results: [
              { check: "ffmpeg", status: "repaired", message: "已安装并启用受管 ffmpeg" },
              { check: "font", status: "failed", message: "字体下载校验失败，请稍后重试" },
            ],
            status: repairedEnvironment,
          }),
        );
    });
    const repairCalls: Array<{ path: string; method: string; body: unknown }> = [];
    const environmentRefreshes: Array<string | null> = [];
    const preflightRefreshes: Array<string | null> = [];
    let optionGets = 0;
    const route: MockHandler = (url, init) => {
      const { path, method, search, body } = requestInfo(url, init);
      if (path === "/api/v1/settings" && method === "GET") {
        return mockJson(makeSettings());
      }
      if (path === "/api/v1/environment" && method === "GET") {
        environmentRefreshes.push(search.get("refresh"));
        return mockJson(currentEnvironment);
      }
      if (path === "/api/v1/environment/preflight" && method === "GET") {
        preflightRefreshes.push(search.get("refresh"));
        return mockJson(makeEnvironment());
      }
      if (path === "/api/v1/environment/repair" && method === "POST") {
        repairCalls.push({ path, method, body });
        currentEnvironment = repairedEnvironment;
        return pendingRepair;
      }
      return undefined;
    };
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        optionGets += 1;
        return mockJson(makeOptions());
      }
      return route(url, init);
    });
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    const repairAll = within(checks).getByRole("button", { name: "一键补全环境" });
    await user.click(repairAll);
    expect(repairCalls).toHaveLength(1);
    expect(repairCalls[0]).toEqual({
      path: "/api/v1/environment/repair",
      method: "POST",
      body: { check: null },
    });
    await waitFor(() => expect(repairAll).toBeDisabled());
    expect(repairAll).toHaveAttribute("aria-busy", "true");
    expect(
      within(checks).getByRole("button", { name: "安装受管 ffmpeg：ffmpeg / ffprobe" }),
    ).toBeDisabled();
    expect(within(checks).getByRole("button", { name: "刷新" })).toBeDisabled();

    releaseRepair();
    const panelHeading = await within(checks).findByText("修复结果");
    const panel = panelHeading.closest("[aria-live='polite']") as HTMLElement;
    expect(panel).not.toBeNull();
    expect(within(panel).getByText("ffmpeg / ffprobe")).toBeInTheDocument();
    expect(within(panel).getByText("已修复")).toBeInTheDocument();
    expect(within(panel).getByText("已安装并启用受管 ffmpeg")).toBeInTheDocument();
    expect(within(panel).getByText("CJK 字体")).toBeInTheDocument();
    expect(within(panel).getByText("修复失败")).toBeInTheDocument();
    expect(within(panel).getByText("字体下载校验失败，请稍后重试")).toBeInTheDocument();

    // The repair response already carried fresh status; only a cached revalidation GET is issued.
    await waitFor(() => expect(environmentRefreshes).toEqual([null, null]));
    await waitFor(() => expect(preflightRefreshes).toEqual([null, "1"]));
    await waitFor(() => expect(optionGets).toBe(2));
    await waitFor(() => expect(repairAll).toBeEnabled());
    expect(repairAll).not.toHaveAttribute("aria-busy");
    // The failed per-check result and the required-check alert both stay visible.
    expect(within(checks).getByText(/必需环境检查未通过/)).toBeInTheDocument();
  });

  it("repairs a single check by name, clears its repair affordance after success and shows manual guidance without a fake action", async () => {
    const base = makeEnvironment();
    const failedChecks = base.checks.map((entry) => {
      if (entry.name === "yt_dlp") {
        return {
          ...entry,
          ok: false,
          value: "",
          detail: "未找到 yt-dlp",
          path: "",
          source: "missing" as const,
          repair: { kind: "install_tool" as const, label: "安装受管 yt-dlp", target: "yt-dlp" },
        };
      }
      if (entry.name === "memory") {
        return {
          ...entry,
          ok: false,
          detail: "可用内存不足",
          repair: {
            kind: "manual" as const,
            label: "释放可用内存",
            hint: "可用内存不足，请关闭占用内存的程序后重试。",
          },
        };
      }
      return entry;
    });
    const failedEnvironment = makeEnvironment({ ok: false, required_ok: false, checks: failedChecks });
    const repairedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: failedChecks.map((entry) =>
        entry.name === "yt_dlp"
          ? {
              ...entry,
              ok: true,
              value: "2026.12.12",
              detail: "受管 yt-dlp 已就绪",
              path: "/data/runtimes/yt-dlp/2026.12.12/yt-dlp",
              source: "managed" as const,
              repair: null,
            }
          : entry,
      ),
    });
    let currentEnvironment = failedEnvironment;
    let releaseRepair: () => void = () => undefined;
    const pendingRepair = new Promise<Response>((resolve) => {
      releaseRepair = () =>
        resolve(
          mockJson({
            results: [{ check: "yt_dlp", status: "repaired", message: "已安装并启用受管 yt-dlp" }],
            status: repairedEnvironment,
          }),
        );
    });
    const repairBodies: unknown[] = [];
    const environmentRefreshes: Array<string | null> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          environmentRefreshes.push(search.get("refresh"));
          return mockJson(currentEnvironment);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          repairBodies.push(body);
          currentEnvironment = repairedEnvironment;
          return pendingRepair;
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checksRegion = await screen.findByRole("region", { name: "环境检查" });
    const memoryRow = within(checksRegion).getByText("内存").closest("li") as HTMLElement;
    expect(within(memoryRow).getByText(/手动修复：释放可用内存/)).toBeInTheDocument();
    expect(
      within(memoryRow).getByText(/可用内存不足，请关闭占用内存的程序后重试/),
    ).toBeInTheDocument();
    expect(within(memoryRow).queryByRole("button")).not.toBeInTheDocument();

    const repairButton = within(checksRegion).getByRole("button", {
      name: "安装受管 yt-dlp：yt-dlp",
    });
    await user.click(repairButton);
    expect(repairBodies).toEqual([{ check: "yt_dlp" }]);
    await waitFor(() => expect(repairButton).toBeDisabled());
    expect(within(checksRegion).getByRole("button", { name: "一键补全环境" })).toBeDisabled();
    releaseRepair();

    const panelHeading = await within(checksRegion).findByText("修复结果");
    const panel = panelHeading.closest("[aria-live='polite']") as HTMLElement;
    expect(within(panel).getByText("yt-dlp")).toBeInTheDocument();
    expect(within(panel).getByText("已修复")).toBeInTheDocument();
    expect(within(panel).getByText("已安装并启用受管 yt-dlp")).toBeInTheDocument();
    await waitFor(() => expect(environmentRefreshes).toEqual([null, null]));
    const ytdlpRow = within(checksRegion).getByText(/受管 yt-dlp 已就绪/).closest("li") as HTMLElement;
    expect(within(ytdlpRow).getByText("通过")).toBeInTheDocument();
    // Successful refresh returns repair:null and ok:true, so the row no longer offers repair.
    expect(
      within(checksRegion).queryByRole("button", { name: "安装受管 yt-dlp：yt-dlp" }),
    ).not.toBeInTheDocument();
    await waitFor(() =>
      expect(within(checksRegion).getByRole("button", { name: "一键补全环境" })).toBeEnabled(),
    );
  });

  it("surfaces repair request errors and still refreshes environment status", async () => {
    const failedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: makeEnvironment().checks.map((entry) =>
        entry.name === "ffmpeg"
          ? {
              ...entry,
              ok: false,
              value: "",
              detail: "未找到 ffmpeg",
              path: "",
              source: "missing" as const,
              repair: { kind: "install_tool" as const, label: "安装受管 ffmpeg", target: "ffmpeg" },
            }
          : entry,
      ),
    });
    const refreshQueries: Array<string | null> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          refreshQueries.push(search.get("refresh"));
          return mockJson(failedEnvironment);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          return mockJson({ code: "internal_error", message: "修复执行失败" }, 500);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    await user.click(within(checks).getByRole("button", { name: "一键补全环境" }));
    expect((await screen.findAllByText("修复执行失败")).length).toBeGreaterThan(0);
    await waitFor(() => expect(refreshQueries).toContain("1"));
    expect(within(checks).queryByText("修复结果")).not.toBeInTheDocument();
  });

  it("disables install for installed catalog releases without comparing current.version", async () => {
    const base = makeEnvironment();
    const tools = base.tools.map((tool) => {
      if (tool.id === "yt-dlp") {
        return {
          ...tool,
          // current.version matches a catalog entry, but nothing is installed: still installable.
          current: { ...tool.current, version: "2026.12.12" },
          active_version: null,
          previous_version: null,
          installed: [],
        };
      }
      if (tool.id === "ffmpeg") {
        return {
          ...tool,
          // Real `ffmpeg -version` output differs from the catalog version; installed[].version decides.
          current: { ...tool.current, version: "ffmpeg version 6.1.1-static" },
          active_version: "6.1.1",
          installed: [
            {
              version: "6.1.1",
              path: "/data/runtimes/ffmpeg/6.1.1/ffmpeg",
              size_bytes: 78_000_000,
              installed_at: "2026-12-27T00:00:00+00:00",
            },
          ],
          available: [
            { version: "6.1.1", label: "latest", size_bytes: 78_000_000, notes: "最新稳定版" },
            { version: "6.2.0", label: "next", size_bytes: 80_000_000, notes: "新版本" },
          ],
        };
      }
      return tool;
    });
    const environment = makeEnvironment({ tools });
    const posts: Array<{ path: string; body: unknown }> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(environment);
        }
        if (path.startsWith("/api/v1/environment/") && method === "POST") {
          posts.push({ path, body });
          return mockJson(environment);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const ffmpeg = await screen.findByRole("region", { name: "ffmpeg / ffprobe" });
    const installedButton = within(ffmpeg).getByRole("button", {
      name: "ffmpeg / ffprobe 6.1.1 已安装（当前激活）",
    });
    expect(installedButton).toBeDisabled();
    expect(installedButton).toHaveTextContent("已安装（当前激活）");
    expect(within(ffmpeg).getByRole("button", { name: "安装 ffmpeg / ffprobe 6.2.0" })).toBeEnabled();
    await user.click(installedButton);
    expect(posts).toHaveLength(0);

    const ytdlp = await screen.findByRole("region", { name: "yt-dlp" });
    // current.version equals the catalog version, but no managed copy is installed.
    expect(within(ytdlp).getByRole("button", { name: "安装 yt-dlp 2026.12.12" })).toBeEnabled();
  });

  it("never renders repair controls or manual hints on passing rows", async () => {
    const environment = makeEnvironment({
      checks: makeEnvironment().checks.map((entry) => {
        if (entry.name === "ffmpeg") {
          return {
            ...entry,
            repair: { kind: "install_tool" as const, label: "安装受管 ffmpeg", target: "ffmpeg" },
          };
        }
        if (entry.name === "memory") {
          return {
            ...entry,
            repair: { kind: "manual" as const, label: "释放可用内存", hint: "可用内存不足" },
          };
        }
        return entry;
      }),
    });
    let repairCalls = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          repairCalls += 1;
          return mockJson({ results: [], status: environment });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    const ffmpegRow = within(checks).getByText("ffmpeg / ffprobe").closest("li") as HTMLElement;
    expect(within(ffmpegRow).queryAllByRole("button")).toHaveLength(0);
    expect(within(ffmpegRow).queryByText(/修复/)).not.toBeInTheDocument();
    const memoryRow = within(checks).getByText("内存").closest("li") as HTMLElement;
    expect(within(memoryRow).queryAllByRole("button")).toHaveLength(0);
    expect(within(memoryRow).queryByText(/手动修复/)).not.toBeInTheDocument();
    const oneClick = within(checks).getByRole("button", { name: "一键补全环境" });
    expect(oneClick).toBeDisabled();
    await user.click(oneClick);
    expect(repairCalls).toBe(0);
    expect(within(checks).queryByText("修复结果")).not.toBeInTheDocument();
    // The aria-live results region stays mounted even with no results.
    expect(checks.querySelector('[aria-live="polite"]')).not.toBeNull();
  });

  it("disables one-click repair when only optional applicable checks advertise repairs", async () => {
    const environment = makeEnvironment({
      checks: makeEnvironment().checks.map((entry) =>
        entry.name === "cpu"
          ? {
              ...entry,
              ok: false,
              detail: "CPU 探测异常",
              repair: {
                kind: "manual" as const,
                label: "手动检查 CPU",
                hint: "请检查 CPU 可用性后重新检查",
              },
            }
          : entry,
      ),
    });
    let repairCalls = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(environment);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          repairCalls += 1;
          return mockJson({ results: [], status: environment });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    expect(within(checks).getByText(/可选检查未通过：CPU/)).toBeInTheDocument();
    const oneClick = within(checks).getByRole("button", { name: "一键补全环境" });
    expect(oneClick).toBeDisabled();
    expect(oneClick).toHaveAttribute("title", "没有可一键补全的必需环境项");
    await user.click(oneClick);
    expect(repairCalls).toBe(0);
    expect(screen.queryByText(/没有需要处理的环境项/)).not.toBeInTheDocument();
  });

  it("reports manual/skipped repair results and empty-result copy accurately", async () => {
    const failedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: makeEnvironment().checks.map((entry) =>
        entry.name === "memory"
          ? {
              ...entry,
              ok: false,
              detail: "可用内存不足",
              repair: {
                kind: "manual" as const,
                label: "释放可用内存",
                hint: "可用内存不足，请关闭占用内存的程序后重试。",
              },
            }
          : entry,
      ),
    });
    const responses = [
      {
        results: [
          { check: "memory", status: "manual", message: "可用内存不足，请关闭占用内存的程序后重试。" },
          { check: "disk", status: "skipped", message: "磁盘空间检查已跳过" },
        ],
        status: failedEnvironment,
      },
      { results: [], status: failedEnvironment },
    ];
    let responseIndex = 0;
    const repairBodies: unknown[] = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(failedEnvironment);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          repairBodies.push(body);
          const response = responses[responseIndex];
          responseIndex += 1;
          return mockJson(response);
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    const oneClick = within(checks).getByRole("button", { name: "一键补全环境" });
    await user.click(oneClick);
    const panelHeading = await within(checks).findByText("修复结果");
    const panel = panelHeading.closest("[aria-live='polite']") as HTMLElement;
    expect(within(panel).getByText("内存")).toBeInTheDocument();
    expect(within(panel).getByText("需手动处理")).toBeInTheDocument();
    expect(within(panel).getByText("磁盘空间")).toBeInTheDocument();
    expect(within(panel).getByText("已跳过")).toBeInTheDocument();
    expect(within(panel).queryByText("已修复")).not.toBeInTheDocument();
    expect(
      await screen.findByText("没有自动修复项，请按提示手动处理"),
    ).toBeInTheDocument();
    await waitFor(() => expect(oneClick).toBeEnabled());

    await user.click(oneClick);
    expect(
      await within(checks).findByText("没有可自动处理的环境项。"),
    ).toBeInTheDocument();
    expect(within(checks).queryByText("没有需要处理的环境项。")).not.toBeInTheDocument();
    expect(await screen.findByText("没有可自动处理的环境项")).toBeInTheDocument();
    expect(repairBodies).toEqual([{ check: null }, { check: null }]);
  });

  it("keeps the fresh repair status and shows a non-destructive error when cached revalidation fails", async () => {
    const base = makeEnvironment();
    const failedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: base.checks.map((entry) =>
        entry.name === "yt_dlp"
          ? {
              ...entry,
              ok: false,
              value: "",
              detail: "未找到 yt-dlp",
              path: "",
              source: "missing" as const,
              repair: { kind: "install_tool" as const, label: "安装受管 yt-dlp", target: "yt-dlp" },
            }
          : entry,
      ),
    });
    const freshEnvironment = makeEnvironment({
      checks: base.checks.map((entry) =>
        entry.name === "yt_dlp"
          ? {
              ...entry,
              ok: true,
              value: "2026.12.12",
              detail: "受管 yt-dlp 已就绪",
              path: "/data/runtimes/yt-dlp/2026.12.12/yt-dlp",
              source: "managed" as const,
              repair: null,
            }
          : entry,
      ),
    });
    let environmentGets = 0;
    const refreshQueries: Array<string | null> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          environmentGets += 1;
          refreshQueries.push(search.get("refresh"));
          if (environmentGets === 1) {
            return mockJson(failedEnvironment);
          }
          return mockJson({ code: "internal_error", message: "刷新环境失败" }, 500);
        }
        if (path === "/api/v1/environment/repair" && method === "POST") {
          return mockJson({
            results: [{ check: "yt_dlp", status: "repaired", message: "已安装并启用受管 yt-dlp" }],
            status: freshEnvironment,
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=environment");
    const checks = await screen.findByRole("region", { name: "环境检查" });
    await user.click(within(checks).getByRole("button", { name: "安装受管 yt-dlp：yt-dlp" }));
    expect(await within(checks).findByText("修复结果")).toBeInTheDocument();
    expect(await within(checks).findByText(/受管 yt-dlp 已就绪/)).toBeInTheDocument();
    expect(await screen.findByText("刷新环境失败")).toBeInTheDocument();
    expect(screen.getByText("刷新运行环境失败")).toBeInTheDocument();
    const ytdlpRow = within(checks).getByText(/受管 yt-dlp 已就绪/).closest("li") as HTMLElement;
    expect(within(ytdlpRow).getByText("通过")).toBeInTheDocument();
    expect(within(checks).getByRole("heading", { name: "环境检查" })).toBeInTheDocument();
    expect(refreshQueries).toEqual([null, null]);
  });
});

describe("Settings local ASR tab", () => {
  it("shows installed state in the model picker and links to the environment tab", async () => {
    const environment = makeEnvironment({
      models: makeEnvironment().models.map((model) => {
        if (model.name === "small") {
          return { ...model, installed: true, size_bytes: 483_000_000 };
        }
        if (model.name === "base") {
          return { ...model, installed: false, size_bytes: 0 };
        }
        return model;
      }),
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(environment);
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/settings?tab=local");
    const local = await screen.findByRole("region", { name: "本地 ASR" });
    const modelSelect = within(local).getByRole("combobox", { name: "默认模型" });
    expect(await within(modelSelect).findByRole("option", { name: /small（默认 CPU 推荐）（已安装）/ })).toBeInTheDocument();
    expect(within(modelSelect).getByRole("option", { name: "base（未安装）" })).toBeInTheDocument();
    expect(within(modelSelect).getByRole("option", { name: "X-ASR 中英（带标点）（未安装）" })).toBeInTheDocument();
    expect(within(modelSelect).getByRole("option", { name: "Qwen3-ASR 0.6B（未安装）" })).toBeInTheDocument();
    expect(within(local).getByText(new RegExp(formatBytes(483_000_000)))).toBeInTheDocument();
    expect(within(local).getByText("模型信息：Whisper · 多语言")).toBeInTheDocument();
    expect(within(local).getByText(/默认模型 Small 已安装/).closest("[aria-live='polite']")).not.toBeNull();

    await user.selectOptions(modelSelect, "sensevoice-small");
    expect(await within(local).findByText("模型信息：SenseVoice · zh / en / ja / ko / yue")).toBeInTheDocument();
    expect(
      within(local).getByText("sherpa 模型仅使用 CPU 推理；设备选择仅对 Whisper 生效。"),
    ).toBeInTheDocument();
    expect(
      within(local).getByText("sherpa 模型仅使用 CPU 推理，compute_type 仅对 Whisper 生效。"),
    ).toBeInTheDocument();

    await user.click(within(local).getByRole("button", { name: "前往运行环境" }));
    expect(await screen.findByRole("tab", { name: "运行环境" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("location")).toHaveTextContent("/settings?tab=environment");
    expect(await screen.findByRole("heading", { name: "环境检查" })).toBeInTheDocument();
  });

  it("clamps the inference thread count and saves local_asr.cpu_threads", async () => {
    const settings = makeSettings();
    const putBodies: unknown[] = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(makeEnvironment());
        }
        if (path === "/api/v1/settings" && method === "PUT") {
          putBodies.push(body);
          return mockJson(settings);
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/settings?tab=local");
    const local = await screen.findByRole("region", { name: "本地 ASR" });
    const threads = within(local).getByRole("spinbutton", { name: "推理线程数" }) as HTMLInputElement;
    expect(threads.value).toBe("0");
    expect(threads).toHaveAttribute("min", "0");
    expect(threads).toHaveAttribute("max", "64");
    expect(threads).toHaveAttribute("step", "1");
    expect(
      within(local).getByText(/0 = 自动；同时用于 Whisper cpu_threads 与 sherpa num_threads/),
    ).toBeInTheDocument();

    fireEvent.change(threads, { target: { value: "100" } });
    expect(threads.value).toBe("64");
    fireEvent.change(threads, { target: { value: "-3" } });
    expect(threads.value).toBe("0");
    fireEvent.change(threads, { target: { value: "" } });
    expect(threads.value).toBe("0");
    fireEvent.change(threads, { target: { value: "1.6" } });
    expect(threads.value).toBe("2");
    fireEvent.change(threads, { target: { value: "8" } });
    expect(threads.value).toBe("8");

    await user.click(within(local).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    const body = putBodies[0] as {
      providers: {
        local_asr: { cpu_threads: number; device: string; model: string; compute_type: string };
      };
    };
    expect(body.providers.local_asr).toMatchObject({
      device: "auto",
      model: "small",
      compute_type: "auto",
      cpu_threads: 8,
    });
  });

  it("shows managed-download guidance for an uninstalled model instead of auto-download copy", async () => {
    const settings = makeSettings();
    settings.providers.local_asr = {
      ...settings.providers.local_asr,
      model: "qwen3-asr-0.6b",
      cpu_threads: 0,
    };
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(makeEnvironment());
        }
        return undefined;
      }),
    );
    renderAppWithLocation("/settings?tab=local");
    const local = await screen.findByRole("region", { name: "本地 ASR" });
    expect(await within(local).findByText(/默认模型 Qwen3-ASR 0\.6B 未安装/)).toBeInTheDocument();
    expect(within(local).getByText(/请到「运行环境」下载/)).toBeInTheDocument();
    expect(within(local).queryByText(/首次使用会自动下载/)).not.toBeInTheDocument();
  });

  it("does not claim automatic download for an unknown model", async () => {
    const settings = makeSettings();
    settings.providers.local_asr = {
      ...settings.providers.local_asr,
      model: "mystery-model",
      cpu_threads: 0,
    };
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(settings);
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(makeEnvironment());
        }
        return undefined;
      }),
    );
    renderAppWithLocation("/settings?tab=local");
    const local = await screen.findByRole("region", { name: "本地 ASR" });
    expect(await within(local).findByText(/当前默认模型未在运行环境目录中/)).toBeInTheDocument();
    const status = within(local)
      .getByText(/当前默认模型未在运行环境目录中/)
      .closest("[aria-live='polite']") as HTMLElement;
    expect(status).toHaveTextContent("Whisper 缺少本地文件时可能自动下载");
    expect(within(local).queryByText(/首次使用会自动下载/)).not.toBeInTheDocument();
  });
});
