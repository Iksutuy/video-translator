/**
 * TypeScript mirrors of the backend API contract (see src/vidtrans/api/deps.py,
 * schemas.py and routers/*). `/api/v1/options` is the single runtime source of
 * languages, modes, presets, encoders, upload backends, TTS voices and defaults;
 * the literal unions below only describe the frozen wire format.
 */

export type TaskStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export type StageStatus = "pending" | "running" | "succeeded" | "failed" | "skipped" | "cancelled";

export type StageName =
  | "prepare"
  | "download"
  | "source"
  | "translate"
  | "tts"
  | "render"
  | "upload"
  | "finalize";

export type SubtitleSource = "auto" | "captions" | "asr";

export type AsrProviderName = "auto" | "cloud" | "local_gpu" | "local_cpu";

export type SubtitleMode = "hard" | "soft";

export type DubbingMode = "off" | "replace" | "mix";

export type EncoderName = "auto" | "libx264" | "h264_nvenc" | "h264_videotoolbox";

export type EncoderPreset = "fast" | "medium";

export type UploadBackend = "local" | "s3" | "webdav";

export type CookieSite = "youtube" | "bilibili";

export type TestProviderName = "llm" | "asr_cloud" | "tts_cloud" | "upload" | "local_asr";

/** Per-task options snapshot (matches `vidtrans.domain.options.TaskOptions`). */
export interface TaskOptions {
  source_language: string | null;
  target_language: string;
  subtitle_source: SubtitleSource;
  asr_provider: AsrProviderName;
  asr_model: string | null;
  translation_model: string | null;
  glossary: string;
  subtitle_mode: SubtitleMode;
  style_preset: string;
  encoder: EncoderName;
  max_height: number;
  encoder_preset: EncoderPreset;
  crf: number;
  dubbing_mode: DubbingMode;
  tts_voice: string | null;
  tts_speed: number;
  tts_mix_original_volume: number;
  tts_max_tempo: number;
  tts_overlap_warn_ms: number;
  upload_backend: UploadBackend | null;
  remote_dir: string;
}

export interface LanguageOption {
  code: string;
  label: string;
}

export interface DescribedOption {
  value: string;
  label: string;
  description?: string | null;
}

export interface AsrProviderOption {
  value: AsrProviderName;
  label: string;
  available: boolean;
  reason?: string | null;
}

export interface LocalAsrModel {
  id: string;
  label: string;
}

export interface StylePresetOption {
  id: string;
  label: string;
  description: string;
}

export interface EncoderOption {
  value: EncoderName;
  label: string;
  available: boolean;
}

export interface UploadBackendOption {
  value: UploadBackend;
  label: string;
  configured: boolean;
}

export interface TtsVoice {
  id: string;
  label: string;
}

export interface TtsCapabilities {
  available: boolean;
  voices: TtsVoice[];
  default_voice: string | null;
  max_tempo: number;
  mix_original_volume: number;
  overlap_warn_ms: number;
}

export interface Capabilities {
  cuda_available: boolean;
  hardware_encoders: string[];
  cloud_asr_configured: boolean;
  cloud_tts_configured: boolean;
  llm_configured: boolean;
  local_asr_available: boolean;
  auth_enabled: boolean;
}

/** `GET /api/v1/options` response. */
export interface OptionsResponse {
  languages: LanguageOption[];
  defaults: TaskOptions;
  subtitle_sources: DescribedOption[];
  subtitle_modes: DescribedOption[];
  dubbing_modes: DescribedOption[];
  asr_providers: AsrProviderOption[];
  local_asr_models: LocalAsrModel[];
  style_presets: StylePresetOption[];
  encoders: EncoderOption[];
  upload_backends: UploadBackendOption[];
  tts: TtsCapabilities;
  capabilities: Capabilities;
}

/** `POST /api/v1/parse` response. */
export interface ParseResponse {
  platform: string;
  url: string;
  title: string | null;
  duration_s: number | null;
  thumbnail_url: string | null;
  source_language: string | null;
  uploader: string | null;
  max_height: number | null;
  manual_subtitles: string[];
  automatic_captions: string[];
  recommended_options: TaskOptions;
}

export interface TaskStage {
  name: string;
  status: StageStatus;
  progress: number;
  message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface TaskArtifact {
  name: string;
  size: number;
}

export interface UploadRecord {
  backend: string;
  location: string;
  size_bytes: number;
  elapsed_s: number;
}

export interface TaskResult {
  manifest?: {
    stages?: Record<string, { files?: Record<string, string>; meta?: Record<string, unknown> }>;
  };
  uploads?: UploadRecord[];
}

/** Task detail returned by create / get / cancel / retry and SSE `update` events. */
export interface TaskDetail {
  id: string;
  source_url: string;
  platform: string;
  title: string | null;
  duration_s: number | null;
  status: TaskStatus;
  current_stage: string | null;
  progress: number;
  error_code: string | null;
  error_message: string | null;
  cancel_requested: boolean;
  options: TaskOptions;
  attempt: number;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  artifacts: TaskArtifact[];
  result: TaskResult;
  stages: TaskStage[];
}

/** `GET /api/v1/tasks` response. */
export interface TaskListResponse {
  items: TaskDetail[];
  total: number;
  limit: number;
  offset: number;
}

export interface HealthResponse {
  status: string;
  version: string;
}

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
}

export interface LlmSettings {
  base_url: string;
  api_key: string;
  model: string;
  json_mode: boolean;
  timeout_s: number;
}

export interface AsrCloudSettings {
  base_url: string;
  api_key: string;
  model: string;
}

export interface VoiceCatalogEntry {
  id: string;
  label?: string;
}

export interface TtsCloudSettings {
  base_url: string;
  api_key: string;
  model: string;
  voice_catalog: Array<VoiceCatalogEntry | string>;
  default_voice: string;
  response_format: string;
  voice: string;
}

export interface LocalAsrSettings {
  device: string;
  model: string;
  compute_type: string;
}

export interface UploadProviderSettings {
  backend: UploadBackend;
  local: { root: string };
  s3: {
    endpoint_url: string;
    region: string;
    access_key: string;
    secret_key: string;
    bucket: string;
    prefix: string;
    path_style: boolean;
  };
  webdav: {
    base_url: string;
    username: string;
    password: string;
    root_path: string;
  };
}

export interface ProviderSettings {
  llm: LlmSettings;
  asr_cloud: AsrCloudSettings;
  tts_cloud: TtsCloudSettings;
  local_asr: LocalAsrSettings;
  upload: UploadProviderSettings;
}

export interface CookieState {
  configured: boolean;
}

export interface SettingsLimits {
  max_duration_s: number;
  max_upload_bytes: number;
  max_tts_duration_s: number;
}

/** `GET /api/v1/settings` and `PUT /api/v1/settings` response (secrets masked). */
export interface SettingsResponse {
  providers: ProviderSettings;
  cookies: Record<CookieSite, CookieState>;
  limits: SettingsLimits;
}

export interface ProviderTestResult {
  ok: boolean;
  message: string;
}

export interface CookieMutationResult {
  ok: boolean;
  site: CookieSite;
  configured: boolean;
}
