import { mkdtempSync } from "node:fs";
import os from "node:os";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => {
  class Emitter {
    private listeners = new Map<string, Array<(...args: any[]) => void>>();

    on(event: string, listener: (...args: any[]) => void) {
      const list = this.listeners.get(event) ?? [];
      list.push(listener);
      this.listeners.set(event, list);
      return this;
    }

    once(event: string, listener: (...args: any[]) => void) {
      const wrapper = (...args: any[]) => {
        this.off(event, wrapper);
        listener(...args);
      };
      return this.on(event, wrapper);
    }

    off(event: string, listener: (...args: any[]) => void) {
      const list = this.listeners.get(event);
      if (list) {
        this.listeners.set(
          event,
          list.filter((item) => item !== listener),
        );
      }
    }

    emit(event: string, ...args: any[]) {
      for (const listener of [...(this.listeners.get(event) ?? [])]) {
        listener(...args);
      }
    }

    listenerCount(event: string) {
      return this.listeners.get(event)?.length ?? 0;
    }
  }

  class MockWebContents extends Emitter {
    loadURLCalls: string[] = [];
    windowOpenHandler: ((details: { url: string }) => { action: string }) | null = null;

    async loadURL(url: string) {
      this.loadURLCalls.push(url);
    }

    setWindowOpenHandler(handler: (details: { url: string }) => { action: string }) {
      this.windowOpenHandler = handler;
    }
  }

  class MockBrowserWindow extends Emitter {
    static instances: MockBrowserWindow[] = [];
    webContents = new MockWebContents();
    loadFileCalls: string[] = [];
    showCalls = 0;
    focusCalls = 0;
    minimized = false;
    destroyed = false;

    constructor(_options: unknown) {
      super();
      MockBrowserWindow.instances.push(this);
    }

    static getAllWindows(): MockBrowserWindow[] {
      return [...MockBrowserWindow.instances];
    }

    loadFile = async (file: string) => {
      this.loadFileCalls.push(file);
    };

    loadURL = async (url: string) => {
      await this.webContents.loadURL(url);
    };

    show = () => {
      this.showCalls += 1;
    };

    focus = () => {
      this.focusCalls += 1;
    };

    restore = () => {
      this.minimized = false;
    };

    isMinimized = () => this.minimized;

    isDestroyed = () => this.destroyed;

    closeForTest() {
      this.destroyed = true;
      const index = MockBrowserWindow.instances.indexOf(this);
      if (index >= 0) {
        MockBrowserWindow.instances.splice(index, 1);
      }
      this.emit("closed");
    }
  }

  class MockChild extends Emitter {
    pid: number | undefined = 4242;
    exitCode: number | null = null;
    signalCode: NodeJS.Signals | null = null;
    stdout = new Emitter();
    stderr = new Emitter();
    killCalls: Array<NodeJS.Signals | undefined> = [];

    kill = (signal?: NodeJS.Signals) => {
      this.killCalls.push(signal);
      return true;
    };

    exit(code: number | null, signal: NodeJS.Signals | null = null) {
      this.exitCode = code;
      this.signalCode = signal;
      this.emit("exit", code, signal);
    }
  }

  const state = {
    userData: "",
    windows: MockBrowserWindow.instances,
    children: [] as MockChild[],
    spawnCalls: [] as Array<{
      command: string;
      args: string[];
      options: Record<string, unknown>;
    }>,
    spawnSyncCalls: [] as Array<{ command: string; args: string[] }>,
    appHandlers: new Map<string, Array<(...args: any[]) => void>>(),
    errorBoxes: [] as Array<{ title: string; content: string }>,
    messageBoxes: [] as Array<Record<string, unknown>>,
    resolveMessageBox: null as null | ((value: { response: number }) => void),
    openExternalUrls: [] as string[],
    appQuitCalls: 0,
    appUserModelIds: [] as string[],
  };

  const app = {
    isPackaged: false,
    requestSingleInstanceLock: () => true,
    on(event: string, handler: (...args: any[]) => void) {
      const list = state.appHandlers.get(event) ?? [];
      list.push(handler);
      state.appHandlers.set(event, list);
    },
    whenReady: () => Promise.resolve(),
    quit: () => {
      state.appQuitCalls += 1;
    },
    isReady: () => true,
    getAppPath: () => "/app",
    getPath: (name: string) => (name === "userData" ? state.userData : "/tmp"),
    setAppUserModelId: (id: string) => {
      state.appUserModelIds.push(id);
    },
  };

  const dialog = {
    showErrorBox: (title: string, content: string) => {
      state.errorBoxes.push({ title, content });
    },
    showMessageBox: (options: Record<string, unknown>) => {
      state.messageBoxes.push(options);
      return new Promise<{ response: number }>((resolve) => {
        state.resolveMessageBox = resolve;
      });
    },
  };

  const shell = {
    openExternal: (url: string) => {
      state.openExternalUrls.push(url);
      return Promise.resolve();
    },
  };

  const runtime = {
    findFreePort: vi.fn(async () => 43210),
    waitForHealth: vi.fn(async () => undefined),
  };

  const defaultSpawn = (
    command: string,
    args: string[],
    options: Record<string, unknown>,
  ): MockChild => {
    const child = new MockChild();
    state.children.push(child);
    state.spawnCalls.push({ command, args, options });
    queueMicrotask(() => {
      child.emit("spawn");
    });
    return child;
  };

  const spawn = vi.fn(defaultSpawn);

  const spawnSync = (command: string, args: string[]) => {
    state.spawnSyncCalls.push({ command, args });
    return {
      status: 0,
      pid: 1,
      output: [],
      stdout: Buffer.alloc(0),
      stderr: Buffer.alloc(0),
      signal: null,
    };
  };

  return {
    Emitter,
    MockWebContents,
    MockBrowserWindow,
    MockChild,
    state,
    app,
    dialog,
    shell,
    runtime,
    defaultSpawn,
    spawn,
    spawnSync,
  };
});

vi.mock("electron", () => ({
  app: mocks.app,
  BrowserWindow: mocks.MockBrowserWindow,
  dialog: mocks.dialog,
  shell: mocks.shell,
}));

vi.mock("node:child_process", () => ({
  spawn: mocks.spawn,
  spawnSync: mocks.spawnSync,
}));

vi.mock("../src/runtime", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../src/runtime")>();
  return {
    ...actual,
    findFreePort: mocks.runtime.findFreePort,
    waitForHealth: mocks.runtime.waitForHealth,
  };
});

const ORIGIN = "http://127.0.0.1:43210/";
const originalPlatform = process.platform;
const SIGNALS = ["SIGINT", "SIGTERM"] as const;

let killSpy: ReturnType<typeof vi.spyOn>;
let baselineSignalListeners = new Map<string, Set<(...args: any[]) => void>>();

function appHandlers(event: string): Array<(...args: any[]) => void> {
  return mocks.state.appHandlers.get(event) ?? [];
}

async function loadMain(): Promise<void> {
  vi.resetModules();
  await import("../src/main");
  await vi.waitFor(() => {
    expect(mocks.state.windows.length).toBeGreaterThan(0);
  });
}

async function waitForOrigin(windowIndex = 0): Promise<void> {
  await vi.waitFor(() => {
    expect(mocks.state.windows[windowIndex]?.webContents.loadURLCalls).toContain(ORIGIN);
  });
}

function navigationEvent(): { prevented: boolean; preventDefault: () => void } {
  return {
    prevented: false,
    preventDefault() {
      this.prevented = true;
    },
  };
}

beforeEach(() => {
  vi.resetModules();
  Object.defineProperty(process, "platform", { value: "linux", configurable: true });
  delete process.env.VIDTRANS_DATA_DIR;
  (globalThis as Record<string, unknown>).__dirname = path.join(process.cwd(), "src");

  mocks.state.userData = mkdtempSync(path.join(os.tmpdir(), "vidtrans-main-"));
  mocks.state.windows.length = 0;
  mocks.state.children.length = 0;
  mocks.state.spawnCalls.length = 0;
  mocks.state.spawnSyncCalls.length = 0;
  mocks.state.appHandlers.clear();
  mocks.state.errorBoxes.length = 0;
  mocks.state.messageBoxes.length = 0;
  mocks.state.resolveMessageBox = null;
  mocks.state.openExternalUrls.length = 0;
  mocks.state.appQuitCalls = 0;
  mocks.state.appUserModelIds.length = 0;

  mocks.runtime.findFreePort.mockReset().mockResolvedValue(43210);
  mocks.runtime.waitForHealth.mockReset().mockResolvedValue(undefined);
  mocks.spawn.mockReset().mockImplementation(mocks.defaultSpawn);

  killSpy = vi.spyOn(process, "kill").mockImplementation((() => true) as never);
  baselineSignalListeners = new Map(
    SIGNALS.map((signal) => [signal, new Set(process.listeners(signal) as never)]),
  );
});

afterEach(() => {
  for (const signal of SIGNALS) {
    const baseline = baselineSignalListeners.get(signal) ?? new Set();
    for (const listener of process.listeners(signal) as Array<(...args: any[]) => void>) {
      if (!baseline.has(listener)) {
        process.removeListener(signal, listener as never);
      }
    }
  }
  killSpy.mockRestore();
  vi.restoreAllMocks();
  Object.defineProperty(process, "platform", { value: originalPlatform, configurable: true });
});

describe("desktop shell lifecycle", () => {
  it("starts the backend in its own process group and loads the local origin", async () => {
    await loadMain();
    await waitForOrigin();

    expect(mocks.state.spawnCalls).toHaveLength(1);
    const [spawnCall] = mocks.state.spawnCalls;
    expect(spawnCall.args).toEqual([
      "run",
      "vidtrans",
      "serve",
      "--host",
      "127.0.0.1",
      "--port",
      "43210",
    ]);
    expect(spawnCall.options.detached).toBe(true);
    const env = spawnCall.options.env as NodeJS.ProcessEnv;
    expect(env.VIDTRANS_DESKTOP_PARENT_PID).toBe(String(process.pid));
    expect(mocks.state.windows[0].showCalls).toBeGreaterThan(0);
  });

  it("guards navigation on windows recreated after macOS activate", async () => {
    await loadMain();
    await waitForOrigin();

    const first = mocks.state.windows[0];
    first.closeForTest();
    expect(mocks.state.windows).toHaveLength(0);

    appHandlers("activate")[0]();
    await vi.waitFor(() => {
      expect(mocks.state.windows).toHaveLength(1);
    });
    const second = mocks.state.windows[0];
    await waitForOrigin();
    expect(second.webContents.listenerCount("will-navigate")).toBe(1);
    expect(second.webContents.listenerCount("will-redirect")).toBe(1);

    const external = navigationEvent();
    second.webContents.emit("will-navigate", external, "https://example.com/help");
    expect(external.prevented).toBe(true);
    expect(mocks.state.openExternalUrls).toEqual(["https://example.com/help"]);

    const local = navigationEvent();
    second.webContents.emit("will-navigate", local, "http://127.0.0.1:43210/tasks/1");
    expect(local.prevented).toBe(false);

    const redirect = navigationEvent();
    second.webContents.emit("will-redirect", redirect, "https://evil.example/");
    expect(redirect.prevented).toBe(true);
    expect(mocks.state.openExternalUrls).toContain("https://evil.example/");

    const blocked = navigationEvent();
    second.webContents.emit("will-navigate", blocked, "file:///etc/passwd");
    expect(blocked.prevented).toBe(true);
    expect(mocks.state.openExternalUrls).not.toContain("file:///etc/passwd");
  });

  it("recreates and focuses the window on second-instance", async () => {
    await loadMain();
    await waitForOrigin();
    const first = mocks.state.windows[0];
    first.minimized = true;

    appHandlers("second-instance")[0]();
    expect(first.focusCalls).toBe(1);
    expect(first.minimized).toBe(false);

    first.closeForTest();
    appHandlers("second-instance")[0]();
    await vi.waitFor(() => {
      expect(mocks.state.windows).toHaveLength(1);
    });
    await waitForOrigin();
    expect(mocks.state.windows[0].webContents.listenerCount("will-navigate")).toBe(1);
  });

  it("shows the backend exit dialog and quits only after it is dismissed", async () => {
    await loadMain();
    await waitForOrigin();
    const child = mocks.state.children[0];

    child.exit(1, null);
    await vi.waitFor(() => {
      expect(mocks.state.messageBoxes).toHaveLength(1);
    });
    expect(mocks.state.messageBoxes[0].message).toBe("后端服务已退出");
    expect(String(mocks.state.messageBoxes[0].detail)).toContain("退出码：1");
    expect(mocks.state.appQuitCalls).toBe(0);

    mocks.state.resolveMessageBox?.({ response: 0 });
    await vi.waitFor(() => {
      expect(mocks.state.appQuitCalls).toBe(1);
    });
  });

  it("waits for the backend to stop before quitting", async () => {
    await loadMain();
    await waitForOrigin();
    const child = mocks.state.children[0];
    const beforeQuit = appHandlers("before-quit")[0];

    const first = navigationEvent();
    beforeQuit(first);
    expect(first.prevented).toBe(true);
    expect(mocks.state.appQuitCalls).toBe(0);
    expect(killSpy.mock.calls).toContainEqual([-4242, "SIGTERM"]);

    child.exit(0, "SIGTERM");
    await vi.waitFor(() => {
      expect(mocks.state.appQuitCalls).toBe(1);
    });

    const second = navigationEvent();
    beforeQuit(second);
    expect(second.prevented).toBe(false);
  });

  it("reports startup failures, stops the backend and quits", async () => {
    mocks.runtime.waitForHealth.mockRejectedValueOnce(new Error("健康检查失败"));
    await loadMain();
    await vi.waitFor(() => {
      expect(mocks.state.errorBoxes).toHaveLength(1);
    });

    expect(mocks.state.errorBoxes[0].title).toBe("Video Translator 启动失败");
    expect(mocks.state.errorBoxes[0].content).toContain("健康检查失败");
    expect(killSpy.mock.calls).toContainEqual([-4242, "SIGTERM"]);
    expect(mocks.state.appQuitCalls).toBe(0);

    mocks.state.children[0].exit(0, "SIGTERM");
    await vi.waitFor(() => {
      expect(mocks.state.appQuitCalls).toBe(1);
    });
  });

  it("reports spawn errors with the log path and quits", async () => {
    mocks.spawn.mockImplementationOnce(() => {
      const child = new mocks.MockChild();
      child.pid = undefined;
      mocks.state.children.push(child);
      queueMicrotask(() => {
        child.emit("error", new Error("spawn ENOENT"));
      });
      return child;
    });
    await loadMain();
    await vi.waitFor(() => {
      expect(mocks.state.errorBoxes).toHaveLength(1);
    });
    expect(mocks.state.errorBoxes[0].content).toContain("spawn ENOENT");
    expect(mocks.state.errorBoxes[0].content).toContain("logs/backend.log");
    await vi.waitFor(() => {
      expect(mocks.state.appQuitCalls).toBe(1);
    });
    expect(killSpy).not.toHaveBeenCalled();
  });

  it("quits when all windows close on non-macOS platforms", async () => {
    await loadMain();
    await waitForOrigin();
    appHandlers("window-all-closed")[0]();
    expect(mocks.state.appQuitCalls).toBe(1);
  });
});
