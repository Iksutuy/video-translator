import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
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
  resolveRuntimePaths,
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
    expect(paths.ffmpeg).toBe("/app/resources/ffmpeg/ffmpeg");
    expect(paths.ffprobe).toBe("/app/resources/ffmpeg/ffprobe");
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
    expect(paths.ffmpeg).toContain("ffmpeg.exe");
    expect(paths.ffprobe).toContain("ffprobe.exe");
  });

  it("uses dev resources and env overrides", () => {
    const paths = resolveRuntimePaths({
      isPackaged: false,
      resourcesPath: "/unused",
      repoRoot: "/repo",
      userDataPath: "/user",
      platform: "linux",
      env: {
        VIDTRANS_FFMPEG: "/custom/ffmpeg",
        VIDTRANS_BACKEND_BIN: "/custom/backend",
      },
    });
    expect(paths.backendBin).toBe("/custom/backend");
    expect(paths.ffmpeg).toBe("/custom/ffmpeg");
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

  it("points the backend at bundled web and ffmpeg resources", () => {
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
      ffmpeg: path.join(ffmpegDir, "ffmpeg"),
      ffprobe: path.join(ffmpegDir, "ffprobe"),
      backendBin: path.join(root, "backend"),
    };
    const env = buildBackendEnv(paths, 5000, { EXISTING: "1" });
    expect(env.VIDTRANS_WEB_DIST_DIR).toBe(webDist);
    expect(env.VIDTRANS_FFMPEG).toBe(paths.ffmpeg);
    expect(env.VIDTRANS_FFPROBE).toBe(paths.ffprobe);
    expect(env.VIDTRANS_DATA_DIR).toBe(paths.dataDir);
    expect(env.VIDTRANS_PORT).toBe("5000");
    expect(env.EXISTING).toBe("1");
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
