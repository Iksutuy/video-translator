import { EventEmitter } from "node:events";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

import { describe, expect, it } from "vitest";

import {
  backendOrigin,
  buildBackendEnv,
  buildBackendInvocation,
  findFreePort,
  healthUrl,
  isAllowedNavigation,
  isBackendRunning,
  isExternalHttpUrl,
  resolveRuntimePaths,
  terminateBackendProcess,
  waitForHealth,
  type BackendProcessHandle,
} from "../src/runtime";

describe("desktop runtime path resolution", () => {
  it("resolves packaged resources and the frozen sidecar", () => {
    const paths = resolveRuntimePaths({
      isPackaged: true,
      resourcesPath: "/app/resources",
      repoRoot: "/repo",
      userDataPath: "/user/data",
      platform: "linux",
      env: {},
    });
    expect(paths.backendBin).toBe("/app/resources/backend/vidtrans-backend");
    expect(paths.bundledDir).toBe("/app/resources/ffmpeg");
    expect(paths).not.toHaveProperty("ffmpeg");
    expect(paths).not.toHaveProperty("ffprobe");
    expect(paths.webDist).toBe("/app/resources/web/dist");
    expect(paths.dataDir).toBe("/user/data/data");
    expect(paths.logsDir).toBe("/user/data/logs");
  });

  it("uses .exe names on Windows", () => {
    const paths = resolveRuntimePaths({
      isPackaged: true,
      resourcesPath: "C:/app/resources",
      repoRoot: "C:/repo",
      userDataPath: "C:/user",
      platform: "win32",
      env: {},
    });
    expect(paths.backendBin).toContain("vidtrans-backend.exe");
    expect(paths.bundledDir).toBe("C:/app/resources/ffmpeg");
  });

  it("uses dev resources and env overrides", () => {
    const paths = resolveRuntimePaths({
      isPackaged: false,
      resourcesPath: "/unused",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "linux",
      env: {
        VIDTRANS_BUNDLED_DIR: "/custom/bundle",
        VIDTRANS_BACKEND_BIN: "/custom/backend",
      },
    });
    expect(paths.backendBin).toBe("/custom/backend");
    expect(paths.bundledDir).toBe("/custom/bundle");
    expect(paths.webDist).toBe("/repo/web/dist");
  });
});

describe("desktop backend launch", () => {
  it("builds the packaged serve invocation", () => {
    const paths = resolveRuntimePaths({
      isPackaged: true,
      resourcesPath: "/app/resources",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "linux",
      env: {},
    });
    const invocation = buildBackendInvocation(paths, 43210, "linux");
    expect(invocation.command).toBe("/app/resources/backend/vidtrans-backend");
    expect(invocation.args).toEqual(["serve", "--host", "127.0.0.1", "--port", "43210"]);
  });

  it("falls back to uv in a source checkout", () => {
    const paths = resolveRuntimePaths({
      isPackaged: false,
      resourcesPath: "/unused",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "linux",
      env: {},
    });
    const invocation = buildBackendInvocation(paths, 43210, "linux");
    expect(invocation.command).toBe("uv");
    expect(invocation.args).toEqual([
      "run",
      "vidtrans",
      "serve",
      "--host",
      "127.0.0.1",
      "--port",
      "43210",
    ]);
    expect(invocation.cwd).toBe("/repo");
  });

  it("passes the bundled ffmpeg directory instead of direct binary overrides", () => {
    const root = mkdtempSync(path.join(os.tmpdir(), "vidtrans-desktop-"));
    const webDist = path.join(root, "web-dist");
    const ffmpegDir = path.join(root, "ffmpeg");
    mkdirSync(webDist, { recursive: true });
    mkdirSync(ffmpegDir, { recursive: true });
    writeFileSync(path.join(ffmpegDir, "ffmpeg"), "");
    writeFileSync(path.join(ffmpegDir, "ffprobe"), "");
    const paths = {
      isPackaged: true,
      repoRoot: root,
      dataDir: path.join(root, "data"),
      logsDir: path.join(root, "logs"),
      webDist,
      bundledDir: ffmpegDir,
      backendBin: path.join(root, "backend"),
    };
    const env = buildBackendEnv(paths, 5000, { EXISTING: "1" });
    expect(env.VIDTRANS_WEB_DIST_DIR).toBe(webDist);
    expect(env.VIDTRANS_BUNDLED_DIR).toBe(ffmpegDir);
    expect(env.VIDTRANS_FFMPEG).toBeUndefined();
    expect(env.VIDTRANS_FFPROBE).toBeUndefined();
    expect(env.VIDTRANS_DATA_DIR).toBe(paths.dataDir);
    expect(env.VIDTRANS_PORT).toBe("5000");
    expect(env.EXISTING).toBe("1");
  });

  it("keeps explicit user ffmpeg overrides without injecting bundled paths", () => {
    const paths = {
      isPackaged: true,
      repoRoot: "/repo",
      dataDir: "/data",
      logsDir: "/logs",
      webDist: null,
      bundledDir: null,
      backendBin: "/backend",
    };
    const env = buildBackendEnv(paths, 5000, {
      VIDTRANS_FFMPEG: "/user/ffmpeg",
      VIDTRANS_FFPROBE: "/user/ffprobe",
    });
    expect(env.VIDTRANS_FFMPEG).toBe("/user/ffmpeg");
    expect(env.VIDTRANS_FFPROBE).toBe("/user/ffprobe");
    expect(env.VIDTRANS_BUNDLED_DIR).toBeUndefined();
  });
});

describe("desktop navigation and health helpers", () => {
  it("restricts navigation to the backend origin", () => {
    const origin = backendOrigin(4321);
    expect(origin).toBe("http://127.0.0.1:4321");
    expect(healthUrl(4321)).toBe("http://127.0.0.1:4321/api/v1/health");
    expect(isAllowedNavigation("http://127.0.0.1:4321/tasks/abc", origin)).toBe(true);
    expect(isAllowedNavigation("http://127.0.0.1:9999/", origin)).toBe(false);
    expect(isAllowedNavigation("https://example.com/", origin)).toBe(false);
    expect(isAllowedNavigation("not a url", origin)).toBe(false);
  });

  it("allocates an unused loopback port", async () => {
    const first = await findFreePort();
    const second = await findFreePort();
    expect(first).toBeGreaterThan(0);
    expect(second).toBeGreaterThan(0);
    expect(first).not.toBe(second);
  });
});

describe("desktop launch edge cases", () => {
  it("uses uv.exe for Windows development runs", () => {
    const paths = resolveRuntimePaths({
      isPackaged: false,
      resourcesPath: "/unused",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "win32",
      env: {},
    });
    const invocation = buildBackendInvocation(paths, 43210, "win32");
    expect(invocation.command).toBe("uv.exe");
    expect(invocation.cwd).toBe("/repo");
  });

  it("honours VIDTRANS_DATA_DIR and keeps explicit env overrides in packaged builds", () => {
    const input = {
      isPackaged: true,
      resourcesPath: "/app/resources",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "win32" as const,
      env: {
        VIDTRANS_DATA_DIR: "D:/vt-data",
        VIDTRANS_FFMPEG: "D:/custom/ffmpeg.exe",
        VIDTRANS_FFPROBE: "D:/custom/ffprobe.exe",
      },
    };
    const paths = resolveRuntimePaths(input);
    expect(paths.dataDir).toBe("D:/vt-data");
    expect(paths.bundledDir).toBe("/app/resources/ffmpeg");
    expect(paths.backendBin).toContain("vidtrans-backend.exe");
    const env = buildBackendEnv(paths, 5000, input.env);
    expect(env.VIDTRANS_FFMPEG).toBe("D:/custom/ffmpeg.exe");
    expect(env.VIDTRANS_FFPROBE).toBe("D:/custom/ffprobe.exe");
    // The fake resources path does not exist, so no bundled directory is injected.
    expect(env.VIDTRANS_BUNDLED_DIR).toBeUndefined();
  });

  it("runs the packaged backend from the data directory once it exists", () => {
    const root = mkdtempSync(path.join(os.tmpdir(), "vidtrans-cwd-"));
    const dataDir = path.join(root, "data");
    mkdirSync(dataDir);
    const paths = resolveRuntimePaths({
      isPackaged: true,
      resourcesPath: "/app/resources",
      repoRoot: "/repo",
      userDataPath: root,
      platform: "linux",
      env: {},
    });
    const invocation = buildBackendInvocation(paths, 43210, "linux");
    expect(invocation.cwd).toBe(dataDir);
  });

  it("fails clearly when a packaged build has no backend binary", () => {
    const paths = {
      isPackaged: true,
      repoRoot: "/repo",
      dataDir: "/tmp/data",
      logsDir: "/tmp/logs",
      webDist: "/app/resources/web/dist",
      bundledDir: "/app/resources/ffmpeg",
      backendBin: null,
    };
    expect(() => buildBackendInvocation(paths, 43210, "linux")).toThrow(
      "打包版本缺少 backend 可执行文件",
    );
  });

  it("does not point the backend at bundled resources that are missing", () => {
    const root = mkdtempSync(path.join(os.tmpdir(), "vidtrans-missing-"));
    const paths = {
      isPackaged: true,
      repoRoot: root,
      dataDir: path.join(root, "data"),
      logsDir: path.join(root, "logs"),
      webDist: path.join(root, "missing-web"),
      bundledDir: path.join(root, "missing-ffmpeg"),
      backendBin: path.join(root, "missing-backend"),
    };
    const env = buildBackendEnv(paths, 5001, {});
    expect(env.VIDTRANS_WEB_DIST_DIR).toBeUndefined();
    expect(env.VIDTRANS_BUNDLED_DIR).toBeUndefined();
    expect(env.VIDTRANS_FFMPEG).toBeUndefined();
    expect(env.VIDTRANS_FFPROBE).toBeUndefined();
  });
});

class FakeBackend extends EventEmitter implements BackendProcessHandle {
  pid: number | undefined = 4242;
  exitCode: number | null = null;
  signalCode: NodeJS.Signals | null = null;
  killCalls: Array<NodeJS.Signals | undefined> = [];

  kill(signal?: NodeJS.Signals): boolean {
    this.killCalls.push(signal);
    return true;
  }

  exit(code: number | null, signal: NodeJS.Signals | null = null): void {
    this.exitCode = code;
    this.signalCode = signal;
    this.emit("exit", code, signal);
  }
}

describe("desktop external links and backend termination", () => {
  it("only treats http(s) URLs as external links", () => {
    expect(isExternalHttpUrl("https://example.com/help")).toBe(true);
    expect(isExternalHttpUrl("http://example.com")).toBe(true);
    expect(isExternalHttpUrl("HTTPS://example.com")).toBe(true);
    expect(isExternalHttpUrl("file:///etc/passwd")).toBe(false);
    expect(isExternalHttpUrl("javascript:alert(1)")).toBe(false);
    expect(isExternalHttpUrl("mailto:help@example.com")).toBe(false);
    expect(isExternalHttpUrl("not a url")).toBe(false);
  });

  it("detects whether the backend process is still running", () => {
    const child = new FakeBackend();
    expect(isBackendRunning(child)).toBe(true);
    expect(isBackendRunning(null)).toBe(false);
    const failed = new FakeBackend();
    failed.pid = undefined;
    expect(isBackendRunning(failed)).toBe(false);
    child.exit(0);
    expect(isBackendRunning(child)).toBe(false);
  });

  it("resolves immediately when there is no live backend", async () => {
    const calls: number[] = [];
    await terminateBackendProcess(null, { killProcess: (pid) => calls.push(pid) });
    const child = new FakeBackend();
    child.exit(0);
    await terminateBackendProcess(child, { killProcess: (pid) => calls.push(pid) });
    expect(calls).toEqual([]);
  });

  it("signals the POSIX process group and resolves when the backend exits", async () => {
    const child = new FakeBackend();
    const signals: Array<[number, NodeJS.Signals]> = [];
    const stopping = terminateBackendProcess(child, {
      platform: "linux",
      graceMs: 1000,
      killProcess: (pid, signal) => {
        signals.push([pid, signal]);
      },
    });
    expect(signals).toEqual([[-4242, "SIGTERM"]]);
    child.exit(0, "SIGTERM");
    await stopping;
    expect(signals).toEqual([[-4242, "SIGTERM"]]);
    expect(child.killCalls).toEqual([]);
  });

  it("escalates to SIGKILL when the backend ignores SIGTERM", async () => {
    const child = new FakeBackend();
    const signals: NodeJS.Signals[] = [];
    await terminateBackendProcess(child, {
      platform: "darwin",
      graceMs: 20,
      killProcess: (_pid, signal) => {
        signals.push(signal);
      },
    });
    expect(signals).toEqual(["SIGTERM", "SIGKILL"]);
  });

  it("falls back to killing the child directly when the group is gone", async () => {
    const child = new FakeBackend();
    const stopping = terminateBackendProcess(child, {
      platform: "linux",
      graceMs: 1000,
      killProcess: () => {
        throw new Error("ESRCH");
      },
    });
    expect(child.killCalls).toEqual(["SIGTERM"]);
    child.exit(0, "SIGTERM");
    await stopping;
  });

  it("uses taskkill /T /F on Windows", async () => {
    const child = new FakeBackend();
    const calls: Array<{ command: string; args: string[] }> = [];
    await terminateBackendProcess(child, {
      platform: "win32",
      spawnSync: (command, args) => {
        calls.push({ command, args });
        return { status: 0 };
      },
    });
    expect(calls).toEqual([{ command: "taskkill", args: ["/pid", "4242", "/T", "/F"] }]);
    expect(child.killCalls).toEqual([]);
  });

  it("falls back to child.kill when taskkill fails on Windows", async () => {
    const child = new FakeBackend();
    await terminateBackendProcess(child, {
      platform: "win32",
      spawnSync: () => ({ status: 1, error: new Error("taskkill failed") }),
    });
    expect(child.killCalls).toEqual([undefined]);
  });
});

describe("desktop backend health polling", () => {
  function listen(handler: http.RequestListener): Promise<{ server: http.Server; port: number }> {
    return new Promise((resolve) => {
      const server = http.createServer(handler);
      server.listen(0, "127.0.0.1", () => {
        const address = server.address();
        if (address && typeof address === "object") {
          resolve({ server, port: address.port });
        }
      });
    });
  }

  async function closeServer(server: http.Server): Promise<void> {
    server.closeAllConnections();
    await new Promise<void>((resolve) => {
      server.close(() => resolve());
    });
  }

  it("resolves once /api/v1/health returns 200", async () => {
    const { server, port } = await listen((_request, response) => {
      response.statusCode = 200;
      response.end("ok");
    });
    try {
      await waitForHealth(healthUrl(port), 2000, () => false);
    } finally {
      await closeServer(server);
    }
  });

  it("rejects immediately when the backend aborts", async () => {
    await expect(
      waitForHealth("http://127.0.0.1:1/api/v1/health", 2000, () => true),
    ).rejects.toThrow("后端进程已退出");
  });

  it("reports the last health error when the deadline passes", async () => {
    const { server, port } = await listen((_request, response) => {
      response.statusCode = 503;
      response.end("nope");
    });
    try {
      await expect(waitForHealth(healthUrl(port), 80, () => false)).rejects.toThrow(
        "后端启动超时：健康检查返回 HTTP 503",
      );
    } finally {
      await closeServer(server);
    }
  });
});
