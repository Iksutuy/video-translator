import { spawn, type ChildProcess } from "node:child_process";
import { createWriteStream, mkdirSync, type WriteStream } from "node:fs";
import path from "node:path";

import { app, BrowserWindow, dialog, shell } from "electron";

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
} from "./runtime";

let mainWindow: BrowserWindow | null = null;
let backendProcess: ChildProcess | null = null;
let backendLog: WriteStream | null = null;
let backendReady = false;
let isQuitting = false;
let quitAllowed = false;
let backendStop: Promise<void> | null = null;
let backendStopped = false;
let allowedOrigin: string | null = null;

function appRoot(): string {
  return app.getAppPath();
}

function repoRoot(): string {
  // desktop/dist/main.js -> repository root in source checkouts.
  return path.resolve(__dirname, "..", "..");
}

/** Return a human-readable message for an unknown thrown value. */
function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** Append to the backend log file when the stream is still writable. */
function writeLog(line: string): void {
  if (backendLog && backendLog.writable) {
    backendLog.write(line);
  }
}

/**
 * Open the append-only backend log stream. Logging errors (for example a full
 * disk) are reported to stderr instead of crashing the main process.
 */
function openBackendLog(logPath: string): WriteStream {
  const stream = createWriteStream(logPath, { flags: "a" });
  stream.on("error", (error: Error) => {
    process.stderr.write(`[desktop] backend log error: ${error.message}\n`);
  });
  return stream;
}

/** Hand an http(s) URL to the system browser without throwing on failure. */
function openExternalUrl(url: string): void {
  void shell.openExternal(url).catch((error: unknown) => {
    writeLog(`[desktop] failed to open external URL: ${errorMessage(error)}\n`);
  });
}

/**
 * Restrict in-window navigation (including server redirects) to the local
 * backend origin and send other http(s) links to the system browser.
 */
function attachNavigationGuard(window: BrowserWindow): void {
  const guard = (event: { preventDefault(): void }, url: string): void => {
    if (allowedOrigin && isAllowedNavigation(url, allowedOrigin)) {
      return;
    }
    event.preventDefault();
    if (isExternalHttpUrl(url)) {
      openExternalUrl(url);
    }
  };
  window.webContents.on("will-navigate", guard);
  window.webContents.on("will-redirect", guard);
}

function createWindow(): BrowserWindow {
  const window = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    show: false,
    autoHideMenuBar: true,
    title: "Video Translator",
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  window.once("ready-to-show", () => {
    if (!window.isDestroyed()) {
      window.show();
    }
  });
  attachNavigationGuard(window);
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (isExternalHttpUrl(url)) {
      openExternalUrl(url);
    }
    return { action: "deny" };
  });
  window.on("closed", () => {
    if (mainWindow === window) {
      mainWindow = null;
    }
  });
  void window.loadFile(path.join(appRoot(), "loading.html")).catch((error: unknown) => {
    writeLog(`[desktop] failed to load loading page: ${errorMessage(error)}\n`);
  });

  return window;
}

/**
 * Handle an unexpected backend exit after startup: keep the window open with an
 * error dialog and quit only once the user dismisses it.
 */
function handleBackendExit(code: number | null, signal: NodeJS.Signals | null): void {
  if (isQuitting || !backendReady) {
    return;
  }
  backendReady = false;
  void (async () => {
    try {
      await dialog.showMessageBox({
        type: "error",
        title: "Video Translator",
        message: "后端服务已退出",
        detail: `退出码：${code ?? "无"}，信号：${signal ?? "无"}。请查看日志后重启应用。\n日志：${app.getPath("userData")}/logs/backend.log`,
        buttons: ["确定"],
      });
    } catch (error) {
      writeLog(`[desktop] failed to show backend exit dialog: ${errorMessage(error)}\n`);
    } finally {
      if (!isQuitting) {
        isQuitting = true;
        app.quit();
      }
    }
  })();
}

async function startBackend(): Promise<{ port: number; origin: string }> {
  const paths = resolveRuntimePaths({
    isPackaged: app.isPackaged,
    resourcesPath: process.resourcesPath,
    repoRoot: repoRoot(),
    userDataPath: app.getPath("userData"),
    platform: process.platform,
  });
  mkdirSync(paths.dataDir, { recursive: true });
  mkdirSync(paths.logsDir, { recursive: true });

  const logPath = path.join(paths.logsDir, "backend.log");
  backendLog = openBackendLog(logPath);
  const port = await findFreePort();
  if (isQuitting) {
    throw new Error("应用正在退出");
  }
  const invocation = buildBackendInvocation(paths, port, process.platform);
  const env = buildBackendEnv(paths, port);
  env.VIDTRANS_DESKTOP_PARENT_PID = String(process.pid);
  writeLog(`\n[desktop] starting backend on port ${port}: ${invocation.command} ${invocation.args.join(" ")}\n`);

  const child = spawn(invocation.command, invocation.args, {
    cwd: invocation.cwd,
    env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
    // Own process group on POSIX so quitting can signal the whole tree
    // (uvicorn plus its ffmpeg / yt-dlp children) instead of only the sidecar.
    detached: process.platform !== "win32",
  });
  backendProcess = child;
  child.stdout?.on("data", (chunk: Buffer) => writeLog(chunk.toString("utf8")));
  child.stderr?.on("data", (chunk: Buffer) => writeLog(chunk.toString("utf8")));
  child.once("exit", (code, signal) => {
    if (backendProcess === child) {
      backendProcess = null;
    }
    writeLog(`[desktop] backend exited code=${code ?? "null"} signal=${signal ?? "null"}\n`);
    handleBackendExit(code, signal);
  });
  child.once("error", (error) => {
    writeLog(`[desktop] backend spawn error: ${error.message}\n`);
  });

  await new Promise<void>((resolve, reject) => {
    child.once("spawn", () => resolve());
    child.once("error", (error) => reject(error));
  });

  const origin = backendOrigin(port);
  await waitForHealth(
    healthUrl(port),
    90_000,
    () => isQuitting || child.exitCode !== null || backendProcess === null,
  );
  backendReady = true;
  void logStartupPreflight(origin);
  return { port, origin };
}

/**
 * Record the backend's startup environment preflight in the desktop log.
 * This is diagnostics only: the SPA shows the interactive gate, and a failed
 * or unauthorised request must never block the window from loading.
 */
async function logStartupPreflight(origin: string): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15_000);
  try {
    const response = await fetch(`${origin}/api/v1/environment/preflight`, {
      signal: controller.signal,
    });
    if (!response.ok) {
      writeLog(`[desktop] startup preflight unavailable status=${response.status}\n`);
      return;
    }
    const payload = (await response.json()) as {
      ok?: boolean;
      required_ok?: boolean;
      checks?: Array<{ name?: string; ok?: boolean }>;
    };
    const failed = (payload.checks ?? [])
      .filter((check) => check.ok === false)
      .map((check) => check.name ?? "unknown")
      .join(",");
    writeLog(
      `[desktop] startup preflight required_ok=${String(payload.required_ok)} ok=${String(payload.ok)} failed=${failed || "none"}\n`,
    );
  } catch (error) {
    writeLog(`[desktop] startup preflight error: ${errorMessage(error)}\n`);
  } finally {
    clearTimeout(timer);
  }
}

/** Close the backend log stream exactly once. */
function closeBackendLog(): void {
  const log = backendLog;
  backendLog = null;
  log?.end();
}

/**
 * Stop the backend (and its process tree) once and remember the shutdown
 * promise so repeated quit requests wait for the same termination.
 */
function stopBackend(): Promise<void> {
  if (backendStop) {
    return backendStop;
  }
  const child = backendProcess;
  backendProcess = null;
  if (!isBackendRunning(child)) {
    backendStopped = true;
    closeBackendLog();
    backendStop = Promise.resolve();
    return backendStop;
  }
  backendStop = terminateBackendProcess(child).finally(() => {
    backendStopped = true;
    closeBackendLog();
  });
  return backendStop;
}

/**
 * Load the local SPA into a window and show it. Closing the window while the
 * load is still pending is treated as a normal close, not a startup failure.
 */
async function loadAppWindow(window: BrowserWindow, origin: string): Promise<void> {
  if (window.isDestroyed()) {
    return;
  }
  try {
    await window.loadURL(`${origin}/`);
  } catch (error) {
    if (window.isDestroyed() || mainWindow !== window) {
      // The window was closed while the SPA was still loading.
      return;
    }
    throw error;
  }
  if (!window.isDestroyed()) {
    window.show();
  }
}

/** Focus the existing window; returns false when there is no live window. */
function focusExistingWindow(): boolean {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return false;
  }
  if (mainWindow.isMinimized()) {
    mainWindow.restore();
  }
  mainWindow.focus();
  return true;
}

/** Create the main window and load the SPA when the backend origin is known. */
function createMainWindow(): void {
  if (!app.isReady()) {
    return;
  }
  mainWindow = createWindow();
  if (allowedOrigin) {
    void loadAppWindow(mainWindow, allowedOrigin).catch((error: unknown) => {
      const message = errorMessage(error);
      writeLog(`[desktop] failed to load app window: ${message}\n`);
      if (!isQuitting) {
        dialog.showErrorBox(
          "Video Translator 无法加载界面",
          `${message}\n\n日志：${app.getPath("userData")}/logs/backend.log`,
        );
      }
    });
  }
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!focusExistingWindow()) {
      createMainWindow();
    }
  });

  app.on("before-quit", (event) => {
    isQuitting = true;
    if (quitAllowed) {
      return;
    }
    const stopping = backendStop !== null && !backendStopped;
    if (isBackendRunning(backendProcess) || stopping) {
      event.preventDefault();
      void stopBackend().then(() => {
        if (!quitAllowed) {
          quitAllowed = true;
          app.quit();
        }
      });
      return;
    }
    void stopBackend();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      app.quit();
    }
  });

  // The backend runs in its own process group on POSIX, so terminal signals
  // must trigger the normal quit path (which stops the whole group) instead
  // of relying on the default signal delivery to children.
  for (const signal of ["SIGINT", "SIGTERM"] as const) {
    process.on(signal, () => {
      if (!isQuitting) {
        app.quit();
      }
    });
  }

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createMainWindow();
    }
  });

  void app.whenReady().then(async () => {
    if (process.platform === "win32") {
      app.setAppUserModelId("com.videotranslator.desktop");
    }
    mainWindow = createWindow();
    try {
      const { origin } = await startBackend();
      allowedOrigin = origin;
      const window = mainWindow;
      if (!window || window.isDestroyed()) {
        return;
      }
      await loadAppWindow(window, origin);
    } catch (error) {
      const message = errorMessage(error);
      writeLog(`[desktop] startup failed: ${message}\n`);
      if (!isQuitting) {
        dialog.showErrorBox(
          "Video Translator 启动失败",
          `${message}\n\n日志：${app.getPath("userData")}/logs/backend.log`,
        );
      }
      isQuitting = true;
      backendReady = false;
      await stopBackend();
      if (!quitAllowed) {
        app.quit();
      }
    }
  });
}
