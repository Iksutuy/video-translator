import { spawn, spawnSync, type ChildProcess } from "node:child_process";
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
  resolveRuntimePaths,
  waitForHealth,
} from "./runtime";

let mainWindow: BrowserWindow | null = null;
let backendProcess: ChildProcess | null = null;
let backendLog: WriteStream | null = null;
let backendReady = false;
let isQuitting = false;
let allowedOrigin: string | null = null;

function appRoot(): string {
  return app.getAppPath();
}

function repoRoot(): string {
  // desktop/dist/main.js -> repository root in source checkouts.
  return path.resolve(__dirname, "..", "..");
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

  window.once("ready-to-show", () => window.show());
  void window.loadFile(path.join(appRoot(), "loading.html"));

  window.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith("https://") || url.startsWith("http://")) {
      void shell.openExternal(url);
    }
    return { action: "deny" };
  });

  window.on("closed", () => {
    mainWindow = null;
  });

  return window;
}

function writeLog(line: string): void {
  backendLog?.write(line);
}

function attachNavigationGuard(window: BrowserWindow): void {
  window.webContents.on("will-navigate", (event, url) => {
    if (allowedOrigin && isAllowedNavigation(url, allowedOrigin)) {
      return;
    }
    event.preventDefault();
    if (url.startsWith("https://") || url.startsWith("http://")) {
      void shell.openExternal(url);
    }
  });
}

function handleBackendExit(code: number | null, signal: NodeJS.Signals | null): void {
  if (isQuitting || !backendReady) {
    return;
  }
  void dialog.showMessageBox({
    type: "error",
    title: "Video Translator",
    message: "后端服务已退出",
    detail: `退出码：${code ?? "无"}，信号：${signal ?? "无"}。请查看日志后重启应用。\n日志：${app.getPath("userData")}/logs/backend.log`,
    buttons: ["确定"],
  });
  app.quit();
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
  backendLog = createWriteStream(logPath, { flags: "a" });
  const port = await findFreePort();
  const invocation = buildBackendInvocation(paths, port, process.platform);
  const env = buildBackendEnv(paths, port);
  env.VIDTRANS_DESKTOP_PARENT_PID = String(process.pid);
  writeLog(`\n[desktop] starting backend on port ${port}: ${invocation.command} ${invocation.args.join(" ")}\n`);

  const child = spawn(invocation.command, invocation.args, {
    cwd: invocation.cwd,
    env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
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
  return { port, origin };
}

function terminateBackend(): void {
  const child = backendProcess;
  backendProcess = null;
  if (child && child.exitCode === null) {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true });
    } else {
      child.kill("SIGTERM");
      const timer = setTimeout(() => {
        if (child.exitCode === null) {
          child.kill("SIGKILL");
        }
      }, 1500);
      timer.unref();
    }
  }
  backendLog?.end();
  backendLog = null;
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) {
        mainWindow.restore();
      }
      mainWindow.focus();
    }
  });

  app.on("before-quit", () => {
    isQuitting = true;
    terminateBackend();
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") {
      app.quit();
    }
  });

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      mainWindow = createWindow();
      if (allowedOrigin) {
        void mainWindow.loadURL(`${allowedOrigin}/`);
      }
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
      if (!mainWindow) {
        return;
      }
      attachNavigationGuard(mainWindow);
      await mainWindow.loadURL(`${origin}/`);
      mainWindow.show();
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      writeLog(`[desktop] startup failed: ${message}\n`);
      if (!isQuitting) {
        dialog.showErrorBox(
          "Video Translator 启动失败",
          `${message}\n\n日志：${app.getPath("userData")}/logs/backend.log`,
        );
      }
      isQuitting = true;
      terminateBackend();
      app.quit();
    }
  });
}
