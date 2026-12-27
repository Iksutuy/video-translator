import { vi } from "vitest";

import type {
  OptionsResponse,
  ParseResponse,
  ProviderSettings,
  SettingsResponse,
  TaskDetail,
  TaskOptions,
  TaskStage,
} from "../src/api/types";

/** Default per-task options matching the backend TaskOptions defaults. */
export const DEFAULT_TASK_OPTIONS: TaskOptions = {
  source_language: null,
  target_language: "zh-CN",
  subtitle_source: "auto",
  asr_provider: "auto",
  asr_model: null,
  translation_model: null,
  glossary: "",
  subtitle_mode: "hard",
  style_preset: "standard",
  encoder: "auto",
  max_height: 1080,
  encoder_preset: "fast",
  crf: 21,
  dubbing_mode: "off",
  tts_voice: null,
  tts_speed: 1,
  tts_mix_original_volume: 0.15,
  tts_max_tempo: 1.5,
  tts_overlap_warn_ms: 200,
  upload_backend: null,
  remote_dir: "",
};

/** Build a complete `/api/v1/options` payload with optional shallow/deep overrides. */
export function makeOptions(overrides: Partial<OptionsResponse> = {}): OptionsResponse {
  const base: OptionsResponse = {
    languages: [
      { code: "zh-CN", label: "简体中文" },
      { code: "en", label: "English" },
      { code: "ja", label: "日本語" },
    ],
    defaults: { ...DEFAULT_TASK_OPTIONS },
    subtitle_sources: [
      { value: "auto", label: "自动（人工字幕 → 自动字幕 → ASR）", description: "最省心，优先使用平台字幕" },
      { value: "captions", label: "仅平台字幕", description: "没有字幕时任务失败" },
      { value: "asr", label: "强制 ASR", description: "忽略平台字幕，按 ASR 选择识别" },
    ],
    subtitle_modes: [
      { value: "hard", label: "硬字幕（烧录，需重编码）" },
      { value: "soft", label: "软字幕（封装，速度快）" },
    ],
    dubbing_modes: [
      { value: "off", label: "关闭配音" },
      { value: "replace", label: "替换原声" },
      { value: "mix", label: "混合原声" },
    ],
    asr_providers: [
      { value: "auto", label: "自动（云优先，其次本地 GPU / CPU）", available: true, reason: null },
      { value: "cloud", label: "云 ASR", available: true, reason: null },
      { value: "local_gpu", label: "本地 GPU（CUDA）", available: false, reason: "未检测到 CUDA" },
      { value: "local_cpu", label: "本地 CPU", available: true, reason: null },
    ],
    local_asr_models: [
      { id: "tiny", label: "tiny（最快，低准确率）" },
      { id: "base", label: "base" },
      { id: "small", label: "small（默认 CPU 推荐）" },
    ],
    style_presets: [
      { id: "standard", label: "标准", description: "白字黑边，适配大多数视频" },
      { id: "large", label: "大号", description: "更大字号，适合移动端观看" },
      { id: "minimal", label: "极简", description: "细描边、低遮挡" },
    ],
    encoders: [
      { value: "auto", label: "自动（GPU 优先）", available: true },
      { value: "libx264", label: "libx264（CPU）", available: true },
      { value: "h264_nvenc", label: "NVENC（NVIDIA）", available: false },
      { value: "h264_videotoolbox", label: "VideoToolbox（macOS）", available: false },
    ],
    upload_backends: [
      { value: "local", label: "本地目录", configured: true },
      { value: "s3", label: "S3 兼容存储", configured: false },
      { value: "webdav", label: "WebDAV", configured: false },
    ],
    tts: {
      available: true,
      voices: [
        { id: "alloy", label: "Alloy" },
        { id: "nova", label: "Nova" },
      ],
      default_voice: "alloy",
      max_tempo: 1.5,
      mix_original_volume: 0.15,
      overlap_warn_ms: 200,
    },
    capabilities: {
      cuda_available: false,
      hardware_encoders: [],
      cloud_asr_configured: true,
      cloud_tts_configured: true,
      llm_configured: true,
      local_asr_available: true,
      auth_enabled: false,
    },
  };
  return {
    ...base,
    ...overrides,
    tts: { ...base.tts, ...(overrides.tts ?? {}) },
    capabilities: { ...base.capabilities, ...(overrides.capabilities ?? {}) },
  };
}

/** Default stage snapshots for a running task. */
export function makeStages(overrides: Partial<Record<TaskStage["name"], Partial<TaskStage>>> = {}): TaskStage[] {
  const names: TaskStage["name"][] = [
    "prepare",
    "download",
    "source",
    "translate",
    "tts",
    "render",
    "upload",
    "finalize",
  ];
  const statusMap: Record<string, TaskStage["status"]> = {
    prepare: "succeeded",
    download: "succeeded",
    source: "succeeded",
    translate: "running",
    tts: "pending",
    render: "pending",
    upload: "pending",
    finalize: "pending",
  };
  return names.map((name) => ({
    name,
    status: statusMap[name] ?? "pending",
    progress: statusMap[name] === "succeeded" ? 1 : name === "translate" ? 0.4 : 0,
    message: name === "translate" ? "正在翻译第 3/10 批字幕" : null,
    started_at: null,
    finished_at: null,
    ...(overrides[name] ?? {}),
  }));
}

/** Build a `TaskDetail` payload with sensible running defaults. */
export function makeTask(overrides: Partial<TaskDetail> = {}): TaskDetail {
  return {
    id: "task-1",
    source_url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    platform: "youtube",
    title: "示例视频：Pop Material 演示",
    duration_s: 185,
    status: "running",
    current_stage: "translate",
    progress: 0.45,
    error_code: null,
    error_message: null,
    cancel_requested: false,
    options: { ...DEFAULT_TASK_OPTIONS },
    attempt: 1,
    created_at: "2026-12-27T06:00:00+00:00",
    started_at: "2026-12-27T06:00:05+00:00",
    finished_at: null,
    artifacts: [],
    result: {},
    stages: makeStages(),
    ...overrides,
  };
}

/** Build a successful task with artifacts and upload results. */
export function makeSucceededTask(overrides: Partial<TaskDetail> = {}): TaskDetail {
  const stages = makeStages({
    translate: { status: "succeeded", progress: 1, message: null },
    tts: { status: "skipped", progress: 0, message: "配音已关闭" },
    render: { status: "succeeded", progress: 1, message: "硬字幕压制完成" },
    upload: { status: "succeeded", progress: 1, message: "已上传到本地目录" },
    finalize: { status: "succeeded", progress: 1, message: null },
  });
  return makeTask({
    status: "succeeded",
    current_stage: "finalize",
    progress: 1,
    finished_at: "2026-12-27T06:10:00+00:00",
    stages,
    artifacts: [
      { name: "output.mp4", size: 10 * 1024 * 1024 },
      { name: "translated.srt", size: 4096 },
      { name: "translated.vtt", size: 4096 },
    ],
    result: {
      uploads: [{ backend: "local", location: "/data/out/示例视频.zh-CN.mp4", size_bytes: 10 * 1024 * 1024, elapsed_s: 1.2 }],
    },
    ...overrides,
  });
}

/** Build a `POST /api/v1/parse` response. */
export function makeParse(overrides: Partial<ParseResponse> = {}): ParseResponse {
  return {
    platform: "youtube",
    url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    title: "示例视频：Pop Material 演示",
    duration_s: 185,
    thumbnail_url: null,
    source_language: "en",
    uploader: "Demo Channel",
    max_height: 1080,
    manual_subtitles: ["en"],
    automatic_captions: ["en", "ja"],
    recommended_options: { ...DEFAULT_TASK_OPTIONS },
    ...overrides,
  };
}

/** Secret mask used by the backend (matches `SECRET_MASK`). */
export const TEST_SECRET_MASK = "••••";

/** Build masked settings matching `GET /api/v1/settings`. */
export function makeSettings(overrides: Partial<SettingsResponse> = {}): SettingsResponse {
  const providers: ProviderSettings = {
    llm: {
      base_url: "https://llm.example.test/v1",
      api_key: TEST_SECRET_MASK,
      model: "demo-model",
      json_mode: true,
      timeout_s: 120,
    },
    asr_cloud: {
      base_url: "https://asr.example.test/v1",
      api_key: TEST_SECRET_MASK,
      model: "whisper-demo",
    },
    tts_cloud: {
      base_url: "https://tts.example.test/v1",
      api_key: TEST_SECRET_MASK,
      model: "tts-demo",
      voice_catalog: [{ id: "alloy", label: "Alloy" }],
      default_voice: "alloy",
      response_format: "mp3",
      voice: "",
    },
    local_asr: { device: "auto", model: "small", compute_type: "auto" },
    upload: {
      backend: "local",
      local: { root: "/data/out" },
      s3: {
        endpoint_url: "",
        region: "",
        access_key: "",
        secret_key: "",
        bucket: "",
        prefix: "",
        path_style: false,
      },
      webdav: { base_url: "", username: "", password: "", root_path: "" },
    },
  };
  return {
    providers,
    cookies: { youtube: { configured: false }, bilibili: { configured: false } },
    limits: { max_duration_s: 7200, max_upload_bytes: 2 * 1024 * 1024 * 1024, max_tts_duration_s: 7200 },
    ...overrides,
  };
}

/** Construct a JSON `Response`-like object for fetch mocks. */
export function mockJson(body: unknown, status = 200): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => text,
    headers: new Headers({ "Content-Type": "application/json" }),
  } as unknown as Response;
}

/** Construct a plain-text `Response`-like object for fetch mocks (task logs). */
export function mockText(text: string, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => {
      throw new Error("not json");
    },
    text: async () => text,
    headers: new Headers({ "Content-Type": "text/plain" }),
  } as unknown as Response;
}

/** Handler used by {@link stubFetch}. Return a mocked Response (or undefined to trigger the 404 fallback). */
export type MockHandler = (url: string, init: RequestInit) => Response | undefined | Promise<Response | undefined>;

/**
 * Stub global fetch with a handler receiving the request URL and init.
 *
 * @param handler Route handler.
 * @returns The vi.fn mock so tests can inspect calls.
 */
export function stubFetch(handler: MockHandler) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const response = await handler(String(input), init ?? {});
    if (!response) {
      return mockJson({ code: "not_mocked", message: `Unmocked request: ${String(input)}` }, 404);
    }
    return response;
  });
  vi.stubGlobal("fetch", mock);
  return mock;
}

/** Extract pathname + method from a fetch mock call. */
export function requestInfo(input: RequestInfo | URL, init: RequestInit | undefined): { path: string; method: string; search: URLSearchParams; body: unknown } {
  const url = new URL(String(input), "http://localhost");
  let body: unknown;
  if (typeof init?.body === "string") {
    try {
      body = JSON.parse(init.body);
    } catch {
      body = init.body;
    }
  }
  return { path: url.pathname, method: (init?.method ?? "GET").toUpperCase(), search: url.searchParams, body };
}

/**
 * Wrap a handler with the standard auth/options bootstrap responses used by
 * `<App />` on every render.
 */
export function withBootstrap(options: OptionsResponse, handler: MockHandler): MockHandler {
  return (url, init) => {
    const { path, method } = requestInfo(url, init);
    if (path === "/api/v1/auth/status" && method === "GET") {
      return mockJson({ auth_enabled: false, authenticated: true });
    }
    if (path === "/api/v1/options" && method === "GET") {
      return mockJson(options);
    }
    return handler(url, init);
  };
}

type Listener = (event: Event) => void;

/**
 * Minimal EventSource mock: records instances, supports `update` listeners and
 * manual open/error/update emission.
 */
export class MockEventSource {
  static instances: MockEventSource[] = [];

  readonly url: string;
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closed = false;
  private readonly listeners = new Map<string, Set<Listener>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: EventListenerOrEventListenerObject | null): void {
    if (!listener) {
      return;
    }
    const fn: Listener =
      typeof listener === "function" ? listener : (event) => listener.handleEvent(event);
    const set = this.listeners.get(type) ?? new Set<Listener>();
    set.add(fn);
    this.listeners.set(type, set);
  }

  removeEventListener(type: string, listener: EventListenerOrEventListenerObject | null): void {
    if (!listener) {
      return;
    }
    const set = this.listeners.get(type);
    if (!set) {
      return;
    }
    for (const existing of set) {
      if (typeof listener === "function" ? existing === listener : false) {
        set.delete(existing);
      }
    }
  }

  close(): void {
    this.closed = true;
  }

  /** Fire the `open` event. */
  open(): void {
    if (this.closed) {
      return;
    }
    this.onopen?.(new Event("open"));
  }

  /** Fire an `update` event carrying a full task snapshot. */
  emitUpdate(task: TaskDetail): void {
    if (this.closed) {
      return;
    }
    const event = { data: JSON.stringify(task) } as MessageEvent<string>;
    this.listeners.get("update")?.forEach((listener) => listener(event));
  }

  /** Fire an `error` event. */
  emitError(): void {
    if (this.closed) {
      return;
    }
    const event = new Event("error");
    this.listeners.get("error")?.forEach((listener) => listener(event));
    this.onerror?.(event);
  }
}

/**
 * Install {@link MockEventSource} as the global EventSource implementation and
 * reset recorded instances.
 */
export function installMockEventSource(): typeof MockEventSource {
  MockEventSource.instances = [];
  vi.stubGlobal("EventSource", MockEventSource);
  return MockEventSource;
}
