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

/** Model family reported by the runtime ASR catalog. */
export type LocalAsrModelKind = "whisper" | "sherpa_x_asr" | "sherpa_sense_voice" | "sherpa_qwen3_asr";

export interface LocalAsrModel {
  id: string;
  label: string;
  /** Model family; absent on older backends. */
  kind?: LocalAsrModelKind | null;
  /** Short language labels supported by the model, e.g. `["zh", "en"]`. */
  languages?: string[] | null;
  /** Whether the model is already installed locally; absent on older backends. */
  installed?: boolean;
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

/** Cloud provider settings shared by every preset-capable capability. */
export interface CloudProviderIdentity {
  /** Provider preset id (`openai` means a custom OpenAI-compatible endpoint). */
  provider_id: string;
  /** Business workspace id required by some native presets (e.g. Bailian). */
  workspace_id: string;
}

export interface LlmSettings extends CloudProviderIdentity {
  base_url: string;
  api_key: string;
  model: string;
  json_mode: boolean;
  timeout_s: number;
}

export interface AsrCloudSettings extends CloudProviderIdentity {
  base_url: string;
  api_key: string;
  model: string;
}

export interface VoiceCatalogEntry {
  id: string;
  label?: string;
}

export interface TtsCloudSettings extends CloudProviderIdentity {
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
  /** Inference threads (0 = automatic); shared by Whisper `cpu_threads` and sherpa `num_threads`. */
  cpu_threads: number;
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

/** Capabilities that expose provider presets and remote model discovery. */
export type ModelCapability = "llm" | "asr_cloud" | "tts_cloud";

/** One model or voice entry returned by a preset or model-discovery call. */
export interface PresetModelEntry {
  id: string;
  label?: string;
}

/** One provider preset from `GET /api/v1/settings/presets`. */
export interface ProviderPreset {
  id: string;
  label: string;
  protocol: string;
  base_url: string;
  models: PresetModelEntry[];
  default_model: string;
  voices: PresetModelEntry[];
  /** Default TTS voice id when the preset defines one. */
  default_voice?: string;
  /** Extra settings fields the preset requires, e.g. `workspace_id`. */
  fields: string[];
  docs_url: string;
  notes: string;
}

/** `GET /api/v1/settings/presets` response. */
export interface ProviderPresetsResponse {
  llm: ProviderPreset[];
  asr_cloud: ProviderPreset[];
  tts_cloud: ProviderPreset[];
}

/** `POST /api/v1/settings/models` request. */
export interface ModelFetchRequest {
  capability: ModelCapability;
  provider_id: string;
  base_url?: string;
  /** Only sent when the user typed a new key; masked/blank values are omitted. */
  api_key?: string;
  workspace_id?: string;
}

/** `POST /api/v1/settings/models` response. */
export interface ModelFetchResponse {
  models: PresetModelEntry[];
  voices: PresetModelEntry[];
  source: "remote" | "preset";
  warning?: string | null;
}

/** Where a resolved runtime tool/binary came from. */
export type RuntimeSource = "bundled" | "managed" | "env" | "path" | "dev" | "missing" | "system";

/** Structured value reported by the optional CPU preflight check. */
export interface CpuCheckValue {
  /** Logical CPU cores reported by the host. */
  logical_cores: number;
  /** Recommended inference thread count derived from the host CPU. */
  recommended_threads: number;
}

/** Structured value reported by the disk-space check. */
export interface DiskCheckValue {
  /** Filesystem path whose free space was measured. */
  path?: string | null;
  free_bytes: number;
  total_bytes: number;
  /** Minimum free space required to proceed. */
  required_bytes?: number;
}

/** Structured value reported by the memory check. */
export interface MemoryCheckValue {
  available_bytes: number;
  total_bytes: number;
  /** Minimum available memory required to proceed. */
  required_bytes?: number;
}

/** Structured value reported by the CJK font check. */
export interface FontCheckValue {
  /** Requested font family, or a configured flag on older payloads. */
  configured: string | boolean;
  /** Matched family name, match flag, or null when the font was not found. */
  found: string | boolean | null;
  /** Matched font file path, when found. */
  path?: string | null;
  /** True when the configured font was missing and a fallback family was used. */
  fallback?: boolean;
}

/** Value reported by an environment check: a scalar or a structured payload. */
export type EnvironmentCheckValue =
  | string
  | number
  | boolean
  | CpuCheckValue
  | DiskCheckValue
  | MemoryCheckValue
  | FontCheckValue
  | null;

/** One environment check row (`GET /api/v1/environment`). */
export interface EnvironmentCheck {
  name: string;
  label: string;
  ok: boolean;
  required: boolean;
  /** Resolved value reported by the check (version string, boolean flag, structured CPU data, …). */
  value: EnvironmentCheckValue;
  detail: string;
  path: string | null;
  source: RuntimeSource;
  /** False when the check does not apply to this platform/environment; defaults to true. */
  applicable?: boolean;
  /** Repair action for this check, or null/absent when no repair is offered. */
  repair?: EnvironmentRepairAction | null;
}

/** Repair action kinds advertised by an environment check. */
export type EnvironmentRepairKind = "install_tool" | "download_font" | "ensure_dir" | "manual";

/** Repair metadata attached to an environment check. */
export interface EnvironmentRepairAction {
  kind: EnvironmentRepairKind;
  /** Short action label shown on the repair button or manual hint. */
  label: string;
  /** Tool/model/path targeted by the repair, when applicable. */
  target?: string | null;
  /** Additional guidance for manual or fallback repair. */
  hint?: string | null;
}

/** Currently resolved binary for a runtime tool. */
export interface ToolCurrentStatus {
  version: string;
  path: string;
  source: RuntimeSource;
  ok: boolean;
  message: string;
}

/** An installed managed version of a runtime tool. */
export interface InstalledToolVersion {
  version: string;
  path: string;
  size_bytes: number;
  installed_at: string;
}

/** A version offered by the runtime catalog. */
export interface AvailableToolVersion {
  version: string;
  label: string;
  size_bytes: number;
  notes: string;
}

/** One managed runtime tool (yt-dlp, ffmpeg/ffprobe pair). */
export interface EnvironmentTool {
  id: string;
  label: string;
  description: string;
  notes: string;
  current: ToolCurrentStatus;
  active_version: string | null;
  previous_version: string | null;
  installed: InstalledToolVersion[];
  available: AvailableToolVersion[];
}

/** One local ASR model in the runtime catalog. */
export interface EnvironmentModel {
  name: string;
  label: string;
  installed: boolean;
  size_bytes: number;
  download_bytes: number;
  revision: string;
  installed_at: string | null;
  /** Model family; absent on older backends. */
  kind?: string | null;
  /** Short language labels supported by the model, e.g. `["zh", "en"]`. */
  languages?: string[] | null;
  /** License identifier reported by the catalog. */
  license?: string | null;
  /** Free-form catalog notes (family/size hints). */
  notes?: string | null;
}

/** `GET /api/v1/environment` and `GET /api/v1/environment/preflight` response. */
export interface EnvironmentStatus {
  ok: boolean;
  required_ok: boolean;
  checked_at: string;
  platform: string;
  checks: EnvironmentCheck[];
  tools: EnvironmentTool[];
  models: EnvironmentModel[];
}

/** Outcome of one environment repair step. */
export type EnvironmentRepairStatus = "repaired" | "failed" | "manual" | "skipped";

/** One per-check result returned by `POST /api/v1/environment/repair`. */
export interface EnvironmentRepairResult {
  check: string;
  status: EnvironmentRepairStatus;
  message: string;
}

/** `POST /api/v1/environment/repair` response. */
export interface EnvironmentRepairResponse {
  results: EnvironmentRepairResult[];
  status: EnvironmentStatus;
}

/** One log file from `GET /api/v1/diagnostics/logs`. */
export interface DiagnosticLogFile {
  name: string;
  size_bytes: number;
  modified_at: string;
}

/** `GET /api/v1/diagnostics/logs` response. */
export interface DiagnosticLogList {
  dir: string;
  files: DiagnosticLogFile[];
}

/** `GET /api/v1/diagnostics/logs/{name}?tail=N` response. */
export interface DiagnosticLogContent {
  name: string;
  lines: string[];
  total_lines: number;
  truncated: boolean;
}
