import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import path from "node:path";

/** Paths and launch details resolved for the desktop shell. */
export interface RuntimePaths {
  isPackaged: boolean;
  repoRoot: string;
  dataDir: string;
  logsDir: string;
  webDist: string | null;
  /**
   * Directory holding bundled ffmpeg/ffprobe binaries (or null in source
   * checkouts without `VIDTRANS_BUNDLED_DIR`). The backend resolves managed
   * versions first and falls back to this directory.
   */
  bundledDir: string | null;
  backendBin: string | null;
}

/** Inputs used by {@link resolveRuntimePaths}; keeps the function testable. */
export interface ResolveInput {
  isPackaged: boolean;
  resourcesPath: string;
  repoRoot: string;
  userDataPath: string;
  platform: NodeJS.Platform;
  env?: NodeJS.ProcessEnv;
}

/** Command used to start the Python backend. */
export interface BackendInvocation {
  command: string;
  args: string[];
  cwd: string;
}

const HOST = "127.0.0.1";
const SIDECAR_NAME = "vidtrans-backend";

/**
 * Resolve bundled resources, data directory and backend executable.
 *
 * Packaged builds read everything from Electron's resources directory; source
 * checkouts use the repository's `web/dist`, `VIDTRANS_BUNDLED_DIR`, PATH
 * ffmpeg or explicit env overrides. No concrete ffmpeg/ffprobe binary paths
 * are resolved or injected here so the backend's managed-tool resolution wins.
 */
export function resolveRuntimePaths(input: ResolveInput): RuntimePaths {
  const env = input.env ?? process.env;
  const exeSuffix = input.platform === "win32" ? ".exe" : "";
  const dataDir = env.VIDTRANS_DATA_DIR || path.join(input.userDataPath, "data");
  const logsDir = path.join(input.userDataPath, "logs");

  if (input.isPackaged) {
    const resources = input.resourcesPath;
    const ffmpegDir = path.join(resources, "ffmpeg");
    return {
      isPackaged: true,
      repoRoot: input.repoRoot,
      dataDir,
      logsDir,
      webDist: path.join(resources, "web", "dist"),
      bundledDir: ffmpegDir,
      backendBin: path.join(resources, "backend", `${SIDECAR_NAME}${exeSuffix}`),
    };
  }

  return {
    isPackaged: false,
    repoRoot: input.repoRoot,
    dataDir,
    logsDir,
    webDist: env.VIDTRANS_WEB_DIST_DIR || path.join(input.repoRoot, "web", "dist"),
    bundledDir: env.VIDTRANS_BUNDLED_DIR || null,
    backendBin: env.VIDTRANS_BACKEND_BIN || null,
  };
}

/**
 * Build the backend command line.
 *
 * Packaged builds execute the frozen sidecar with `serve`; development uses an
 * explicit binary when provided, otherwise `uv run vidtrans`.
 */
export function buildBackendInvocation(
  paths: RuntimePaths,
  port: number,
  platform: NodeJS.Platform,
): BackendInvocation {
  const serveArgs = ["serve", "--host", HOST, "--port", String(port)];
  if (paths.backendBin) {
    return {
      command: paths.backendBin,
      args: serveArgs,
      cwd: existsSync(paths.dataDir) ? paths.dataDir : paths.repoRoot,
    };
  }
  if (paths.isPackaged) {
    throw new Error("打包版本缺少 backend 可执行文件");
  }
  return {
    command: platform === "win32" ? "uv.exe" : "uv",
    args: ["run", "vidtrans", ...serveArgs],
    cwd: paths.repoRoot,
  };
}

/**
 * Environment for the backend process: persistent user data, bundled SPA and
 * the bundled ffmpeg directory. User-provided provider keys and explicit
 * ffmpeg/ffprobe overrides are inherited untouched; concrete bundled binary
 * paths are not injected so managed tool versions take precedence.
 */
export function buildBackendEnv(
  paths: RuntimePaths,
  port: number,
  baseEnv: NodeJS.ProcessEnv = process.env,
): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = { ...baseEnv };
  env.VIDTRANS_DATA_DIR = paths.dataDir;
  env.VIDTRANS_HOST = HOST;
  env.VIDTRANS_PORT = String(port);
  if (paths.webDist && existsSync(paths.webDist)) {
    env.VIDTRANS_WEB_DIST_DIR = paths.webDist;
  }
  if (paths.bundledDir && existsSync(paths.bundledDir)) {
    env.VIDTRANS_BUNDLED_DIR = paths.bundledDir;
  }
  env.PYTHONUNBUFFERED = "1";
  return env;
}

/** Return the health endpoint for a given backend port. */
export function healthUrl(port: number): string {
  return `http://${HOST}:${port}/api/v1/health`;
}

/** Return the origin the desktop window is allowed to navigate within. */
export function backendOrigin(port: number): string {
  return `http://${HOST}:${port}`;
}

/** Only the local backend origin may be shown inside the app window. */
export function isAllowedNavigation(target: string, allowedOrigin: string): boolean {
  try {
    return new URL(target).origin === new URL(allowedOrigin).origin;
  } catch {
    return false;
  }
}

/**
 * Whether a URL is a regular http(s) link that should open in the system
 * browser instead of being loaded inside the app window. Other schemes
 * (file:, javascript:, mailto:, ...) are rejected without handing them to the
 * OS.
 */
export function isExternalHttpUrl(target: string): boolean {
  try {
    const { protocol } = new URL(target);
    return protocol === "http:" || protocol === "https:";
  } catch {
    return false;
  }
}

/** Minimal view of the backend child process needed to stop it. */
export interface BackendProcessHandle {
  pid?: number;
  exitCode: number | null;
  signalCode: NodeJS.Signals | null;
  kill(signal?: NodeJS.Signals): boolean;
  once(event: "exit", listener: () => void): unknown;
}

/** Whether the spawned backend process is still alive. */
export function isBackendRunning(child: BackendProcessHandle | null): boolean {
  return Boolean(
    child && child.pid !== undefined && child.exitCode === null && child.signalCode === null,
  );
}

/** Injection points for {@link terminateBackendProcess}; defaults use real OS APIs. */
export interface TerminateBackendOptions {
  platform?: NodeJS.Platform;
  graceMs?: number;
  spawnSync?: (command: string, args: string[]) => { status?: number | null; error?: Error };
  killProcess?: (pid: number, signal: NodeJS.Signals) => void;
}

/**
 * Stop the backend and any child processes it spawned (ffmpeg, yt-dlp).
 *
 * Windows kills the whole tree synchronously with `taskkill /T /F`. On POSIX
 * the sidecar is spawned as its own process group (see main.ts), so the whole
 * group receives SIGTERM and is escalated to SIGKILL after `graceMs`. The
 * returned promise resolves on process exit or when the grace period ends, so
 * the shell can wait briefly for a graceful shutdown without hanging on a
 * wedged worker.
 */
export function terminateBackendProcess(
  child: BackendProcessHandle | null,
  options: TerminateBackendOptions = {},
): Promise<void> {
  if (child === null || !isBackendRunning(child)) {
    return Promise.resolve();
  }
  const pid = child.pid as number;
  const platform = options.platform ?? process.platform;
  const graceMs = options.graceMs ?? 3000;
  const runSync: (command: string, args: string[]) => { status?: number | null; error?: Error } =
    options.spawnSync ??
    ((command, args) => spawnSync(command, args, { windowsHide: true }));
  const killProcess =
    options.killProcess ??
    ((targetPid: number, signal: NodeJS.Signals) => {
      process.kill(targetPid, signal);
    });

  if (platform === "win32") {
    const result = runSync("taskkill", ["/pid", String(pid), "/T", "/F"]);
    if (result.error || result.status !== 0) {
      try {
        child.kill();
      } catch {
        // The process is already gone.
      }
    }
    return Promise.resolve();
  }

  const signalTree = (signal: NodeJS.Signals): void => {
    try {
      killProcess(-pid, signal);
    } catch {
      try {
        child.kill(signal);
      } catch {
        // The process is already gone.
      }
    }
  };

  return new Promise<void>((resolve) => {
    let settled = false;
    const finish = (): void => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(() => {
      if (isBackendRunning(child)) {
        signalTree("SIGKILL");
      }
      finish();
    }, graceMs);
    timer.unref();
    child.once("exit", finish);
    signalTree("SIGTERM");
  });
}

/** Find an unused loopback port for the backend. */
export async function findFreePort(host: string = HOST): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, host, () => {
      const address = server.address();
      if (address && typeof address === "object") {
        const port = address.port;
        server.close(() => resolve(port));
      } else {
        server.close(() => reject(new Error("无法分配本地端口")));
      }
    });
  });
}

function checkHealth(url: string, timeoutMs: number): Promise<void> {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      res.resume();
      if (res.statusCode === 200) {
        resolve();
      } else {
        reject(new Error(`健康检查返回 HTTP ${res.statusCode ?? "?"}`));
      }
    });
    req.on("timeout", () => req.destroy(new Error("健康检查超时")));
    req.on("error", reject);
  });
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Poll `/api/v1/health` until ready, the backend exits, or the deadline passes.
 */
export async function waitForHealth(
  url: string,
  timeoutMs: number,
  isAborted: () => boolean,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  let lastError: Error | null = null;
  while (Date.now() < deadline) {
    if (isAborted()) {
      throw new Error("后端进程已退出");
    }
    try {
      await checkHealth(url, 2000);
      return;
    } catch (error) {
      lastError = error instanceof Error ? error : new Error(String(error));
    }
    await sleep(300);
  }
  throw new Error(`后端启动超时：${lastError?.message ?? "未知错误"}`);
}
