import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  makeEnvironment,
  makeOptions,
  makeSettings,
  mockJson,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderAppWithLocation } from "../test-utils";

const HOME_HEADING = "粘贴链接，把视频译成你的语言";

describe("Startup preflight gate", () => {
  it("blocks on failed required checks and lets the user open the environment settings tab", async () => {
    const failedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: [
        {
          name: "ffmpeg",
          label: "ffmpeg / ffprobe",
          ok: false,
          required: true,
          value: "",
          detail: "未找到 ffmpeg 可执行文件",
          path: "",
          source: "missing",
        },
        {
          name: "yt-dlp",
          label: "yt-dlp",
          ok: true,
          required: true,
          value: "2026.12.12",
          detail: "",
          path: "/usr/bin/yt-dlp",
          source: "path",
        },
        {
          name: "cuda",
          label: "CUDA（本地 GPU ASR）",
          ok: false,
          required: false,
          value: "",
          detail: "未检测到 CUDA",
          path: "",
          source: "missing",
        },
        {
          name: "cpu",
          label: "CPU",
          ok: false,
          required: false,
          value: { logical_cores: 4, recommended_threads: 8 },
          detail: "",
          path: null,
          source: "system",
        },
      ],
    });
    let preflightCalls = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/environment/preflight" && method === "GET") {
          preflightCalls += 1;
          return mockJson(failedEnvironment);
        }
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/environment" && method === "GET") {
          return mockJson(failedEnvironment);
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/");
    expect(await screen.findByRole("heading", { name: "运行环境检查未通过" })).toBeInTheDocument();
    expect(screen.getByText("ffmpeg / ffprobe")).toBeInTheDocument();
    expect(screen.getByText(/未找到 ffmpeg 可执行文件/)).toBeInTheDocument();
    expect(screen.getByText(/可选检查未通过/)).toBeInTheDocument();
    expect(screen.getByText(/CUDA（本地 GPU ASR）/)).toBeInTheDocument();
    expect(screen.getByText(/CPU 逻辑核心：4 · 推荐线程：8/)).toBeInTheDocument();
    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: HOME_HEADING })).not.toBeInTheDocument();
    expect(preflightCalls).toBe(1);

    await user.click(screen.getByRole("button", { name: "前往设置" }));
    expect(await screen.findByRole("tab", { name: "运行环境" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("location")).toHaveTextContent("/settings?tab=environment");
    expect(await screen.findByRole("heading", { name: "环境检查" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "运行环境检查未通过" })).not.toBeInTheDocument();
  });

  it("rechecks from the gate and allows the app once required checks pass", async () => {
    let preflightCalls = 0;
    const failedEnvironment = makeEnvironment({
      ok: false,
      required_ok: false,
      checks: makeEnvironment().checks.map((check) =>
        check.name === "ffmpeg" ? { ...check, ok: false, detail: "未找到 ffmpeg" } : check,
      ),
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/environment/preflight" && method === "GET") {
          preflightCalls += 1;
          return mockJson(preflightCalls === 1 ? failedEnvironment : makeEnvironment());
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/");
    expect(await screen.findByRole("heading", { name: "运行环境检查未通过" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重新检查" }));
    expect(await screen.findByRole("heading", { name: HOME_HEADING })).toBeInTheDocument();
    expect(preflightCalls).toBe(2);
    expect(screen.getByTestId("location")).toHaveTextContent("/");
  });

  it("does not block the app when the preflight request fails", async () => {
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/environment/preflight" && method === "GET") {
          return mockJson({ code: "internal_error", message: "预检暂时不可用" }, 500);
        }
        return undefined;
      }),
    );
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    renderAppWithLocation("/");
    expect(await screen.findByRole("heading", { name: HOME_HEADING })).toBeInTheDocument();
    expect(screen.queryByText("运行环境检查未通过")).not.toBeInTheDocument();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it("shows a non-blocking warning when only optional checks fail", async () => {
    const optionalFailed = makeEnvironment({
      checks: makeEnvironment().checks.map((check) =>
        check.name === "cuda" ? { ...check, ok: false, detail: "未检测到 CUDA" } : check,
      ),
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/environment/preflight" && method === "GET") {
          return mockJson(optionalFailed);
        }
        return undefined;
      }),
    );
    renderAppWithLocation("/");
    expect(await screen.findByRole("heading", { name: HOME_HEADING })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "运行环境检查未通过" })).not.toBeInTheDocument();
    expect(screen.getByText(/可选环境检查未通过/)).toBeInTheDocument();
    expect(screen.getByText(/CUDA（本地 GPU ASR）/)).toBeInTheDocument();
  });

  it("does not block startup when only the optional CPU check fails", async () => {
    const cpuFailed = makeEnvironment({
      checks: makeEnvironment().checks.map((check) =>
        check.name === "cpu"
          ? {
              ...check,
              ok: false,
              value: { logical_cores: 4, recommended_threads: 8 },
              detail: "",
              path: null,
              source: "system",
            }
          : check,
      ),
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/environment/preflight" && method === "GET") {
          return mockJson(cpuFailed);
        }
        return undefined;
      }),
    );
    renderAppWithLocation("/");
    expect(await screen.findByRole("heading", { name: HOME_HEADING })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "运行环境检查未通过" })).not.toBeInTheDocument();
    expect(screen.getByText(/可选环境检查未通过：CPU/)).toBeInTheDocument();
  });
});
