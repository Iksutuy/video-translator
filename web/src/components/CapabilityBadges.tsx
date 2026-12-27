import type { OptionsResponse } from "../api/types";
import { cn } from "../lib/cn";
import { CaptionsIcon, CheckIcon, CloudIcon, CpuIcon, MicIcon, MinusIcon } from "./icons";
import { Chip } from "./ui/Chip";

interface CapabilityItem {
  key: string;
  /** Full state text (always used in the full variant and as accessible name). */
  label: string;
  /** Short label for the compact header variant. */
  short: string;
  available: boolean;
  icon: React.ReactNode;
}

function buildItems(options: Pick<OptionsResponse, "capabilities" | "tts">): CapabilityItem[] {
  const capabilities = options.capabilities;
  const iconClass = "size-3.5";
  return [
    {
      key: "llm",
      label: capabilities.llm_configured ? "云翻译已配置" : "云翻译未配置",
      short: "云翻译",
      available: capabilities.llm_configured,
      icon: <CloudIcon className={iconClass} />,
    },
    {
      key: "asr",
      label: capabilities.cloud_asr_configured ? "云 ASR 已配置" : "云 ASR 未配置",
      short: "云 ASR",
      available: capabilities.cloud_asr_configured,
      icon: <CaptionsIcon className={iconClass} />,
    },
    {
      key: "tts",
      label: options.tts.available ? "云 TTS 可用" : "云 TTS 未配置",
      short: "云 TTS",
      available: options.tts.available,
      icon: <MicIcon className={iconClass} />,
    },
    {
      key: "gpu",
      label: capabilities.cuda_available ? "本地 GPU 可用" : "本地 GPU 未检测到",
      short: "GPU",
      available: capabilities.cuda_available,
      icon: <CpuIcon className={iconClass} />,
    },
    {
      key: "local_asr",
      label: capabilities.local_asr_available ? "本地 ASR 可用" : "本地 ASR 不可用",
      short: "本地 ASR",
      available: capabilities.local_asr_available,
      icon: <CpuIcon className={iconClass} />,
    },
  ];
}

const COMPACT_KEYS = ["llm", "asr", "gpu"];

/**
 * Capability summary (cloud translation / cloud ASR / cloud TTS / local GPU /
 * local ASR). Each chip carries an icon (check vs dash) plus an accessible
 * state label, so availability is never conveyed by colour alone.
 *
 * @param props.options Options payload containing capabilities and TTS state.
 * @param props.compact Show only 云翻译 / 云 ASR / GPU with short labels for the header.
 */
export function CapabilityBadges({
  options,
  compact = false,
  className,
}: {
  options: Pick<OptionsResponse, "capabilities" | "tts">;
  compact?: boolean;
  className?: string;
}): React.JSX.Element {
  const items = buildItems(options);
  const visible = compact ? items.filter((item) => COMPACT_KEYS.includes(item.key)) : items;
  return (
    <ul aria-label="能力状态" className={cn("flex flex-wrap items-center gap-1.5", className)}>
      {visible.map((item) => (
        <li key={item.key}>
          <Chip
            tone={item.available ? "success" : "neutral"}
            icon={item.available ? <CheckIcon className="size-3.5" /> : <MinusIcon className="size-3.5" />}
            aria-label={item.label}
            title={item.label}
            className={compact ? "px-2" : undefined}
          >
            {compact ? item.short : item.label}
          </Chip>
        </li>
      ))}
    </ul>
  );
}
