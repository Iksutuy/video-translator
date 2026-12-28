import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { formatBytes } from "../../src/lib/format";
import {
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

    const ytdlp = await screen.findByRole("region", { name: "yt-dlp" });
    expect(within(ytdlp).getByText(/当前版本：2026\.12\.12/)).toBeInTheDocument();
    expect(within(ytdlp).getByText(/来源：PATH/)).toBeInTheDocument();
    expect(within(ytdlp).getByText(/上一稳定版/)).toBeInTheDocument();
    expect(within(ytdlp).getByRole("button", { name: "安装 yt-dlp 2026.11.01" })).toBeInTheDocument();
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
  });

  it("calls tool/model endpoints with Chinese confirmations, refreshes and updates the view", async () => {
    const environment = makeEnvironment();
    const calls: Array<{ path: string; method: string; body: unknown }> = [];
    let environmentGets = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, body } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          environmentGets += 1;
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
      }),
    );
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
  });

  it("shows loading failures with a retry and optional-check warnings", async () => {
    let attempts = 0;
    const optionalFailed = makeEnvironment({
      checks: makeEnvironment().checks.map((check) =>
        check.name === "cuda" ? { ...check, ok: false, detail: "未检测到 CUDA，将使用 CPU" } : check,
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
    expect(screen.getByText(/未检测到 CUDA，将使用 CPU/)).toBeInTheDocument();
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
    expect(within(local).getByText(new RegExp(formatBytes(483_000_000)))).toBeInTheDocument();

    await user.click(within(local).getByRole("button", { name: "前往运行环境" }));
    expect(await screen.findByRole("tab", { name: "运行环境" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("location")).toHaveTextContent("/settings?tab=environment");
    expect(await screen.findByRole("heading", { name: "环境检查" })).toBeInTheDocument();
  });
});
