import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, getErrorMessage } from "../api/client";
import type { LanguageOption, ParseResponse, TaskOptions } from "../api/types";
import { useApp } from "../app/AppContext";
import { CapabilityBadges } from "../components/CapabilityBadges";
import { ErrorNotice } from "../components/Feedback";
import {
  CaptionsIcon,
  CheckIcon,
  ClockIcon,
  GlobeIcon,
  PlayIcon,
  SparklesIcon,
  WarningIcon,
} from "../components/icons";
import { OptionsPanel } from "../components/OptionsPanel";
import { Halftone, Starburst } from "../components/PopDecor";
import { UrlForm } from "../components/UrlForm";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { Chip } from "../components/ui/Chip";
import { useToast } from "../components/ui/Toast";
import { isLocalModelSelectionActive } from "../lib/asrModels";
import { formatDuration, languageLabel, platformLabel } from "../lib/format";

/** Maximum number of caption language chips shown per kind before truncation. */
const MAX_CAPTION_CHIPS = 6;

/** Summary of caption availability for the parsed video. */
function CaptionChips({
  parsed,
  options,
}: {
  parsed: ParseResponse;
  options: LanguageOption[];
}): React.JSX.Element {
  const manual = parsed.manual_subtitles ?? [];
  const automatic = parsed.automatic_captions ?? [];
  const manualShown = manual.slice(0, MAX_CAPTION_CHIPS);
  const automaticShown = automatic.slice(0, MAX_CAPTION_CHIPS);
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {manualShown.map((code) => (
        <Chip key={`manual-${code}`} tone="success" icon={<CheckIcon className="size-3.5" />}>
          人工字幕 {languageLabel(code, options)}
        </Chip>
      ))}
      {manual.length > manualShown.length ? (
        <Chip tone="neutral">人工字幕 +{manual.length - manualShown.length}</Chip>
      ) : null}
      {automaticShown.map((code) => (
        <Chip key={`auto-${code}`} tone="neutral" icon={<CaptionsIcon className="size-3.5" />}>
          自动字幕 {languageLabel(code, options)}
        </Chip>
      ))}
      {automatic.length > automaticShown.length ? (
        <Chip tone="neutral">自动字幕 +{automatic.length - automaticShown.length}</Chip>
      ) : null}
      {manual.length === 0 && automatic.length === 0 ? (
        <Chip tone="warning" icon={<WarningIcon className="size-3.5" />}>
          未检测到平台字幕，将按 ASR 方式识别
        </Chip>
      ) : null}
    </div>
  );
}

/**
 * Home page — the 2-click flow:
 * 1. Paste a YouTube / Bilibili URL and press 「解析链接」.
 * 2. Review the parsed metadata + option panels and press 「开始翻译」.
 *
 * The URL field is the largest control on the first screen; options only appear
 * after a successful parse; capabilities (cloud LLM/ASR/TTS, GPU, local ASR) are
 * always visible.
 */
export function Home(): React.JSX.Element {
  const { options } = useApp();
  const navigate = useNavigate();
  const { toast } = useToast();
  const [url, setUrl] = useState("");
  const [parsing, setParsing] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);
  const [parsed, setParsed] = useState<ParseResponse | null>(null);
  const [failedThumbnailUrl, setFailedThumbnailUrl] = useState<string | null>(null);
  const [taskOptions, setTaskOptions] = useState<TaskOptions>(options.defaults);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const subtitleModeLabel =
    options.subtitle_modes.find((mode) => mode.value === taskOptions.subtitle_mode)?.label ?? taskOptions.subtitle_mode;

  const handleUrlChange = (next: string) => {
    setUrl(next);
    setParseError(null);
    setCreateError(null);
    if (parsed && next !== parsed.url) {
      setParsed(null);
    }
  };

  const handleParse = async () => {
    const trimmed = url.trim();
    if (!trimmed) {
      setParseError("请先粘贴 YouTube 或哔哩哔哩视频链接");
      return;
    }
    if (parsing) {
      return;
    }
    setParsing(true);
    setParseError(null);
    setCreateError(null);
    try {
      const result = await api.parse(trimmed);
      setParsed(result);
      setFailedThumbnailUrl(null);
      setUrl(result.url);
      setTaskOptions({
        ...options.defaults,
        ...result.recommended_options,
        dubbing_mode: options.tts.available ? result.recommended_options.dubbing_mode : "off",
      });
      toast("解析成功，请确认选项后点击「开始翻译」", { tone: "success" });
    } catch (error) {
      setParsed(null);
      setParseError(getErrorMessage(error));
    } finally {
      setParsing(false);
    }
  };

  const handleStart = async () => {
    if (!parsed || creating) {
      return;
    }
    const selectedAsr = options.asr_providers.find((provider) => provider.value === taskOptions.asr_provider);
    if (taskOptions.subtitle_source !== "captions" && selectedAsr && !selectedAsr.available) {
      setCreateError(`所选 ASR 方式不可用：${selectedAsr.reason ?? "请改选其他方式"}`);
      return;
    }
    setCreating(true);
    setCreateError(null);
    try {
      const payload: TaskOptions = {
        ...taskOptions,
        // Only send a task-level local model when the local-model selection is
        // active; otherwise a stale/catalog id would become a cloud ASR override.
        asr_model: isLocalModelSelectionActive(options, taskOptions) ? taskOptions.asr_model : null,
        dubbing_mode: options.tts.available ? taskOptions.dubbing_mode : "off",
        tts_voice: options.tts.available && taskOptions.dubbing_mode !== "off" ? taskOptions.tts_voice : null,
      };
      const task = await api.createTask(parsed.url, payload);
      toast("任务已创建，正在进入任务详情", { tone: "success" });
      navigate(`/tasks/${encodeURIComponent(task.id)}`);
    } catch (error) {
      setCreateError(getErrorMessage(error));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <section
        aria-labelledby="home-hero-heading"
        className="relative overflow-hidden rounded-card border-2 border-pop-line bg-pop-pink text-on-pop-pink shadow-pop-card"
      >
        <Halftone className="pointer-events-none absolute inset-0 opacity-70" />
        <Starburst className="pointer-events-none absolute -right-6 -top-6 size-32 text-pop-yellow sm:size-44" />
        <div className="relative flex flex-col gap-3 p-5 sm:p-8">
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone="yellow" icon={<SparklesIcon className="size-3.5" />}>
              Pop Material · 本地译制台
            </Chip>
            <Chip tone="cyan" icon={<CheckIcon className="size-3.5" />}>
              解析一次，一键开始
            </Chip>
          </div>
          <h1 id="home-hero-heading" className="max-w-2xl font-pop-display text-pop-display leading-pop-tight">
            粘贴链接，把视频译成你的语言
          </h1>
          <p className="max-w-2xl text-pop-body leading-pop-normal">
            YouTube / 哔哩哔哩 → 平台字幕或 ASR → LLM 翻译 → 可选配音 → 压制与上传，全程本地可控。
          </p>
        </div>
      </section>

      <Card padding="md" className="relative z-10 -mt-10 mx-2 sm:mx-6">
        <UrlForm value={url} onChange={handleUrlChange} onParse={() => void handleParse()} loading={parsing} error={parseError} />
        <div className="mt-4 border-t-2 border-pop-line pt-4">
          <CapabilityBadges options={options} />
        </div>
      </Card>

      {parsed ? (
        <Card accent="cyan" padding="md" aria-labelledby="parse-result-heading" data-testid="parse-result">
          <div className="flex flex-col gap-4 sm:flex-row">
            {parsed.thumbnail_url && failedThumbnailUrl !== parsed.thumbnail_url ? (
              <img
                src={parsed.thumbnail_url}
                alt={`${parsed.title ?? "视频"} 封面`}
                loading="lazy"
                referrerPolicy="no-referrer"
                className="h-32 w-full rounded-field border-2 border-pop-line object-cover sm:w-56"
                onError={() => {
                  // Remember the failed URL in state so the decorative fallback
                  // renders and the next parse gets a fresh <img> element.
                  setFailedThumbnailUrl(parsed.thumbnail_url);
                }}
              />
            ) : (
              <div
                aria-hidden="true"
                className="pop-halftone flex h-32 w-full items-center justify-center rounded-field border-2 border-pop-line bg-surface-container-high sm:w-56"
              >
                <Starburst className="size-14 text-pop-pink" />
              </div>
            )}
            <div className="min-w-0 flex-1">
              <h2 id="parse-result-heading" className="break-words font-pop-display text-pop-title text-on-surface">
                {parsed.title ?? "未命名视频"}
              </h2>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Chip tone="secondary" icon={<GlobeIcon className="size-3.5" />}>
                  {platformLabel(parsed.platform)}
                </Chip>
                <Chip tone="neutral" icon={<ClockIcon className="size-3.5" />}>
                  {formatDuration(parsed.duration_s)}
                </Chip>
                <Chip tone="primary" icon={<CaptionsIcon className="size-3.5" />}>
                  源语言：{languageLabel(parsed.source_language, options.languages)}
                </Chip>
                {parsed.uploader ? <Chip tone="neutral">{parsed.uploader}</Chip> : null}
              </div>
              <CaptionChips parsed={parsed} options={options.languages} />
            </div>
          </div>
        </Card>
      ) : null}

      {parsed ? (
        <OptionsPanel
          options={options}
          value={taskOptions}
          onChange={(patch) => setTaskOptions((previous) => ({ ...previous, ...patch }))}
        />
      ) : null}

      {createError ? (
        <ErrorNotice
          title="创建任务失败"
          message={createError}
          hint="请检查设置中的 LLM / ASR 配置、网络连接，或上传 Cookie 后重试。"
        />
      ) : null}

      {parsed ? (
        <div className="sticky bottom-20 z-20 md:bottom-4" data-testid="start-bar">
          <Card padding="md" className="bg-surface-container-lowest">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <p className="break-words font-semibold text-on-surface">准备就绪：{parsed.title ?? "未命名视频"}</p>
                <p className="text-pop-label text-on-surface-variant">
                  已解析 {formatDuration(parsed.duration_s)} · 目标语言{" "}
                  {languageLabel(taskOptions.target_language, options.languages)} · {subtitleModeLabel}
                </p>
              </div>
              <Button size="lg" loading={creating} onClick={() => void handleStart()} className="sm:shrink-0">
                <PlayIcon className="size-5" />
                开始翻译
              </Button>
            </div>
          </Card>
        </div>
      ) : null}
    </div>
  );
}
