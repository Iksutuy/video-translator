import { useState } from "react";
import { Link } from "react-router-dom";

import type {
  AsrProviderName,
  DubbingMode,
  EncoderName,
  EncoderPreset,
  OptionsResponse,
  SubtitleMode,
  SubtitleSource,
  TaskOptions,
  UploadBackend,
} from "../api/types";
import {
  isCloudAsrAvailable,
  isLocalModelSelectionActive,
  isSherpaModelKind,
} from "../lib/asrModels";
import { cn } from "../lib/cn";
import { clampNumber } from "../lib/numbers";
import { withCurrent } from "../lib/select";
import { CaptionsIcon, ChevronDownIcon, MicIcon, SlidersIcon, VideoIcon } from "./icons";
import { Card } from "./ui/Card";
import { Select, type SelectOption } from "./ui/Select";
import { TextField } from "./ui/TextField";

/** Props for {@link OptionsPanel}. */
export interface OptionsPanelProps {
  /** `/api/v1/options` response — the only source for languages, modes, presets, encoders and backends. */
  options: OptionsResponse;
  /** Current task options snapshot. */
  value: TaskOptions;
  /** Apply a partial update to the options snapshot. */
  onChange: (patch: Partial<TaskOptions>) => void;
}

const ADVANCED_PANEL_ID = "advanced-options-panel";

/** Encoder presets are a frozen wire enum (not part of `/options`). */
const ENCODER_PRESET_OPTIONS: SelectOption[] = [
  { value: "fast", label: "快速（fast）" },
  { value: "medium", label: "均衡（medium）" },
];

/** CRF bounds enforced by the backend TaskOptions validator. */
const CRF_MIN = 16;
const CRF_MAX = 30;

/**
 * Per-task options editor, split into three comic-panel cards (字幕来源 /
 * 翻译与配音 / 输出与上传) plus a collapsible 高级 section (翻译模型、术语表、
 * TTS 策略). Every option is sourced from `/options` or a frozen wire enum, and
 * unavailable ASR providers, encoders and upload backends are disabled with a
 * visible reason. When a local ASR provider is selected, the 字幕来源 card also
 * shows a task-level 本地 ASR 模型 selector (`asr_model`, empty = follow settings).
 */
export function OptionsPanel({ options, value, onChange }: OptionsPanelProps): React.JSX.Element {
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const ttsAvailable = options.tts.available;
  const dubbingEnabled = value.dubbing_mode !== "off";

  const sourceLanguageOptions: SelectOption[] = [
    { value: "auto", label: "自动检测" },
    ...options.languages.map((language) => ({ value: language.code, label: language.label })),
  ];
  const targetLanguageOptions = withCurrent(
    options.languages.map((language) => ({ value: language.code, label: language.label })),
    value.target_language,
  );
  const subtitleSourceOptions = withCurrent(
    options.subtitle_sources.map((source) => ({ value: source.value, label: source.label })),
    value.subtitle_source,
  );
  const selectedSource = options.subtitle_sources.find((source) => source.value === value.subtitle_source);

  const asrDisabled = value.subtitle_source === "captions";
  const selectedAsr = options.asr_providers.find((provider) => provider.value === value.asr_provider);
  const asrProviderOptions = options.asr_providers.map((provider) => ({
    value: provider.value,
    label: provider.available ? provider.label : `${provider.label}（${provider.reason ?? "不可用"}）`,
    disabled: !provider.available && provider.value !== value.asr_provider,
  }));
  const asrError =
    !asrDisabled && selectedAsr && !selectedAsr.available
      ? `当前选择的 ASR 方式不可用：${selectedAsr.reason ?? "请改选其他方式"}`
      : null;
  const asrHelper = asrDisabled
    ? "字幕来源为「仅平台字幕」时不会运行 ASR。"
    : "自动 = 云 ASR 已配置 → 本地 GPU → 本地 CPU；不可用的方式已禁用并标注原因。";
  const cloudAsrAvailable = isCloudAsrAvailable(options);
  const localModelActive = isLocalModelSelectionActive(options, value);
  const showLocalModel =
    value.asr_provider === "local_cpu" ||
    value.asr_provider === "local_gpu" ||
    (value.asr_provider === "auto" && !cloudAsrAvailable);
  const modelOptions: SelectOption[] = [
    { value: "", label: "跟随设置" },
    ...options.local_asr_models.map((model) => ({
      value: model.id,
      label: model.installed === false ? `${model.label}（未安装）` : model.label,
      disabled: model.installed === false,
    })),
  ];
  const localModelOptions = withCurrent(modelOptions, value.asr_model ?? "");
  const selectedLocalModel = options.local_asr_models.find((model) => model.id === value.asr_model);
  const sherpaCpuHint = value.asr_provider === "local_gpu" && isSherpaModelKind(selectedLocalModel?.kind);
  /**
   * Update the ASR provider. Switching to cloud, or to auto when cloud ASR is
   * available, clears `asr_model` so a local model id is never forwarded to
   * cloud ASR as a cloud model override. Local providers, and auto when cloud
   * is unavailable (so the local fallback runs), keep the current selection.
   */
  const handleAsrProviderChange = (next: string) => {
    const provider = next as AsrProviderName;
    const usesLocalModel =
      provider === "local_cpu" ||
      provider === "local_gpu" ||
      (provider === "auto" && !cloudAsrAvailable);
    onChange(usesLocalModel ? { asr_provider: provider } : { asr_provider: provider, asr_model: null });
  };

  const dubbingOptions = options.dubbing_modes.map((mode) => ({
    value: mode.value,
    label: mode.label,
    disabled: mode.value !== "off" && !ttsAvailable,
  }));
  const dubbingError =
    !ttsAvailable && dubbingEnabled ? "云 TTS 未配置，无法开启配音；请先到设置中配置云 TTS。" : null;

  const styleDisabled = value.subtitle_mode === "soft";
  const selectedStyle = options.style_presets.find((preset) => preset.id === value.style_preset);
  const styleOptions = withCurrent(
    options.style_presets.map((preset) => ({ value: preset.id, label: preset.label })),
    value.style_preset,
  );

  const encoderOptions = options.encoders.map((encoder) => ({
    value: encoder.value,
    label: encoder.available ? encoder.label : `${encoder.label}（当前环境不可用）`,
    disabled: !encoder.available && encoder.value !== value.encoder,
  }));
  const uploadOptions: SelectOption[] = [
    { value: "", label: "跟随设置（默认）" },
    ...options.upload_backends.map((backend) => ({
      value: backend.value,
      label: backend.configured ? backend.label : `${backend.label}（未配置）`,
      disabled: !backend.configured && backend.value !== value.upload_backend,
    })),
  ];
  const uploadHelper = options.upload_backends.every((backend) => backend.configured)
    ? "默认使用设置页选择的存储后端。"
    : "未配置的目标已禁用并标注；可在设置中配置 S3 / WebDAV。";

  const selectedDubbing = options.dubbing_modes.find((mode) => mode.value === value.dubbing_mode);
  const ttsHint = ttsAvailable
    ? dubbingEnabled
      ? "开启配音会调用云 TTS，耗时更长并可能产生费用。"
      : "配音默认关闭；开启后会额外生成配音轨并混入成片。"
    : "云 TTS 未配置，配音不可用。";

  return (
    <section aria-label="任务选项" className="flex flex-col gap-4">
      <Card accent="cyan" padding="md" aria-labelledby="options-source-heading">
        <div className="flex items-center gap-2">
          <span className="inline-flex size-8 items-center justify-center rounded-full border-2 border-pop-line bg-secondary-container text-on-secondary-container">
            <CaptionsIcon className="size-4" />
          </span>
          <h2 id="options-source-heading" className="font-pop-display text-pop-title text-on-surface">
            字幕来源
          </h2>
        </div>
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <Select
            label="源语言"
            value={value.source_language ?? "auto"}
            onChange={(next) => onChange({ source_language: next === "auto" ? null : next })}
            options={sourceLanguageOptions}
            helperText="不确定时保持自动检测。"
          />
          <Select
            label="目标语言"
            value={value.target_language}
            onChange={(next) => onChange({ target_language: next })}
            options={targetLanguageOptions}
            required
          />
          <Select
            label="字幕来源"
            value={value.subtitle_source}
            onChange={(next) => onChange({ subtitle_source: next as SubtitleSource })}
            options={subtitleSourceOptions}
            helperText={selectedSource?.description ?? undefined}
          />
          <Select
            label="ASR 方式"
            value={value.asr_provider}
            onChange={handleAsrProviderChange}
            options={asrProviderOptions}
            disabled={asrDisabled}
            error={asrError}
            helperText={asrHelper}
          />
          {showLocalModel ? (
            <Select
              label="本地 ASR 模型"
              value={value.asr_model ?? ""}
              onChange={(next) => onChange({ asr_model: next === "" ? null : next })}
              options={localModelOptions}
              disabled={!localModelActive}
              helperText={
                <>
                  仅本地 ASR 生效；未安装模型请先在设置 → 运行环境下载。
                  {sherpaCpuHint ? (
                    <span className="mt-1 block font-semibold">
                      sherpa 模型仅使用 CPU 推理；「本地 GPU」方式会回退 CPU，compute_type 不适用。
                    </span>
                  ) : null}
                </>
              }
            />
          ) : null}
        </div>
      </Card>

      <Card accent="pink" padding="md" aria-labelledby="options-translate-heading">
        <div className="flex items-center gap-2">
          <span className="inline-flex size-8 items-center justify-center rounded-full border-2 border-pop-line bg-primary-container text-on-primary-container">
            <MicIcon className="size-4" />
          </span>
          <h2 id="options-translate-heading" className="font-pop-display text-pop-title text-on-surface">
            翻译与配音
          </h2>
        </div>
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <Select
            label="配音模式"
            value={value.dubbing_mode}
            onChange={(next) => onChange({ dubbing_mode: next as DubbingMode })}
            options={dubbingOptions}
            disabled={!ttsAvailable}
            error={dubbingError}
            helperText={
              ttsAvailable ? (
                <>
                  {selectedDubbing ? `${selectedDubbing.label}。` : ""}
                  {ttsHint}
                </>
              ) : (
                <>
                  云 TTS 未配置，配音不可用。请先到{" "}
                  <Link to="/settings" className="font-semibold underline">
                    设置
                  </Link>{" "}
                  中配置云 TTS。
                </>
              )
            }
          />
          {dubbingEnabled && ttsAvailable ? (
            options.tts.voices.length > 0 ? (
              <Select
                label="配音音色"
                value={value.tts_voice ?? ""}
                onChange={(next) => onChange({ tts_voice: next === "" ? null : next })}
                options={[
                  {
                    value: "",
                    label: options.tts.default_voice ? `默认音色（${options.tts.default_voice}）` : "默认音色",
                  },
                  ...options.tts.voices.map((voice) => ({ value: voice.id, label: voice.label })),
                ]}
                helperText="音色目录来自设置中的云 TTS 配置。"
              />
            ) : (
              <TextField
                label="配音音色 ID"
                value={value.tts_voice ?? ""}
                onChange={(next) => onChange({ tts_voice: next.trim() === "" ? null : next.trim() })}
                placeholder={options.tts.default_voice ?? "留空使用默认音色"}
                helperText="尚未配置音色目录，可手动填写 voice ID，或在设置中维护音色目录。"
              />
            )
          ) : null}
          {dubbingEnabled && ttsAvailable ? (
            <TextField
              label="配音语速"
              type="number"
              min={0.5}
              max={2}
              step={0.05}
              value={String(value.tts_speed)}
              onChange={(next) => onChange({ tts_speed: clampNumber(next, 0.5, 2, 1) })}
              helperText="0.5 – 2.0 倍速；字幕时间轴不会被配音改变。"
            />
          ) : null}
          {!ttsAvailable ? (
            <div className="rounded-field border-2 border-outline bg-surface-container-high p-3 text-pop-label text-on-surface-variant md:col-span-2">
              当前云 TTS 不可用：配音相关选项已禁用。TTS 未配置时仍可正常完成字幕、翻译与压制。
            </div>
          ) : null}
        </div>
      </Card>

      <Card accent="yellow" padding="md" aria-labelledby="options-output-heading">
        <div className="flex items-center gap-2">
          <span className="inline-flex size-8 items-center justify-center rounded-full border-2 border-pop-line bg-tertiary-container text-on-tertiary-container">
            <VideoIcon className="size-4" />
          </span>
          <h2 id="options-output-heading" className="font-pop-display text-pop-title text-on-surface">
            输出与上传
          </h2>
        </div>
        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <Select
            label="字幕模式"
            value={value.subtitle_mode}
            onChange={(next) => onChange({ subtitle_mode: next as SubtitleMode })}
            options={withCurrent(
              options.subtitle_modes.map((mode) => ({ value: mode.value, label: mode.label })),
              value.subtitle_mode,
            )}
            helperText="硬字幕会重编码视频；软字幕只封装字幕轨，速度更快。"
          />
          <Select
            label="字幕样式"
            value={value.style_preset}
            onChange={(next) => onChange({ style_preset: next })}
            options={styleOptions}
            disabled={styleDisabled}
            helperText={
              styleDisabled
                ? "仅硬字幕使用样式预设；当前为软字幕。"
                : (selectedStyle?.description ?? "硬字幕的字体与描边样式。")
            }
          />
          <Select
            label="编码器"
            value={value.encoder}
            onChange={(next) => onChange({ encoder: next as EncoderName })}
            options={withCurrent(encoderOptions, value.encoder)}
            helperText="自动优先使用可用的硬件编码器，失败时会显式回退到 libx264。"
          />
          <Select
            label="编码预设"
            value={value.encoder_preset}
            onChange={(next) => onChange({ encoder_preset: next as EncoderPreset })}
            options={ENCODER_PRESET_OPTIONS}
            helperText="快速 = 更快出片；均衡 = 更高质量。"
          />
          <TextField
            label="CRF 画质"
            type="number"
            min={CRF_MIN}
            max={CRF_MAX}
            step={1}
            value={String(value.crf)}
            onChange={(next) => onChange({ crf: clampNumber(next, CRF_MIN, CRF_MAX, 21) })}
            helperText="16 – 30，数值越小画质越高、文件越大。"
          />
          <Select
            label="上传目标"
            value={value.upload_backend ?? ""}
            onChange={(next) => onChange({ upload_backend: next === "" ? null : (next as UploadBackend) })}
            options={uploadOptions}
            helperText={uploadHelper}
          />
          <TextField
            label="上传子目录"
            value={value.remote_dir}
            onChange={(next) => onChange({ remote_dir: next })}
            placeholder="例如：translations/2026"
            helperText="可选；S3 / WebDAV 上传时附加在配置的根路径之后。"
            maxLength={256}
            className="md:col-span-2"
          />
        </div>
      </Card>

      <Card padding="none" aria-label="高级选项">
        <div className="p-4 sm:p-5">
          <button
            type="button"
            aria-expanded={advancedOpen}
            aria-controls={ADVANCED_PANEL_ID}
            onClick={() => setAdvancedOpen((open) => !open)}
            className="flex min-h-11 w-full items-center justify-between gap-3 rounded-field text-left"
          >
            <span className="inline-flex flex-wrap items-center gap-2 font-semibold text-on-surface">
              <SlidersIcon className="size-5" />
              高级选项
              <span className="text-pop-label font-normal text-on-surface-variant">翻译模型 · 术语表 · TTS 策略</span>
            </span>
            <ChevronDownIcon className={cn("size-5 transition-transform", advancedOpen && "rotate-180")} />
          </button>
          {advancedOpen ? (
            <div id={ADVANCED_PANEL_ID} className="mt-4 grid gap-4 md:grid-cols-2">
              <TextField
                label="翻译模型"
                value={value.translation_model ?? ""}
                onChange={(next) => onChange({ translation_model: next.trim() === "" ? null : next.trim() })}
                placeholder="留空使用设置中的 LLM 模型"
                helperText="覆盖本次任务使用的模型名称。"
              />
              {dubbingEnabled && ttsAvailable ? (
                <>
                  <TextField
                    label="最大加速倍率"
                    type="number"
                    min={1}
                    max={2}
                    step={0.05}
                    value={String(value.tts_max_tempo)}
                    onChange={(next) => onChange({ tts_max_tempo: clampNumber(next, 1, 2, 1.5) })}
                    helperText="配音比字幕时隙长时的最大加速倍数（1.0 – 2.0）。"
                  />
                  {value.dubbing_mode === "mix" ? (
                    <TextField
                      label="原声音量"
                      type="number"
                      min={0}
                      max={1}
                      step={0.05}
                      value={String(value.tts_mix_original_volume)}
                      onChange={(next) => onChange({ tts_mix_original_volume: clampNumber(next, 0, 1, 0.15) })}
                      helperText="混合原声时保留的音量（0 – 1）。"
                    />
                  ) : null}
                </>
              ) : null}
              <TextField
                className="md:col-span-2"
                label="术语表"
                multiline
                rows={4}
                maxLength={10000}
                showCount
                value={value.glossary}
                onChange={(next) => onChange({ glossary: next })}
                placeholder="每行一条术语，例如：Open Source = 开源"
                helperText="术语表会随字幕一起发送给翻译模型，用于统一专有名词译法。"
              />
            </div>
          ) : null}
        </div>
      </Card>
    </section>
  );
}
