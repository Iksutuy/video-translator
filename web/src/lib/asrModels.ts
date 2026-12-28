import type { LocalAsrModelKind, OptionsResponse, TaskOptions } from "../api/types";

/** Display labels for ASR model families reported by the runtime catalog. */
const ASR_MODEL_KIND_LABELS: Record<LocalAsrModelKind, string> = {
  whisper: "Whisper",
  sherpa_x_asr: "X-ASR",
  sherpa_sense_voice: "SenseVoice",
  sherpa_qwen3_asr: "Qwen3-ASR",
};

/**
 * Resolve an ASR model family identifier to its display label.
 *
 * @param kind Raw `kind` field from `/options` or `/environment`.
 * @returns Known family label, the raw value when unknown, or `null` when absent.
 */
export function asrModelKindLabel(kind?: string | null): string | null {
  if (!kind || kind.trim() === "") {
    return null;
  }
  return ASR_MODEL_KIND_LABELS[kind as LocalAsrModelKind] ?? kind;
}

/**
 * Format a model's short language labels for display.
 *
 * @param languages Short labels such as `["zh", "en"]`.
 * @returns Labels joined with `" / "`, or `null` when none are present.
 */
export function formatModelLanguages(languages?: string[] | null): string | null {
  if (!Array.isArray(languages)) {
    return null;
  }
  const labels = languages.filter((language) => typeof language === "string" && language.trim() !== "");
  return labels.length > 0 ? labels.join(" / ") : null;
}

/**
 * Format the compact family/language summary shown for a local ASR model.
 *
 * @param model Model entry with optional `kind` and `languages` metadata.
 * @returns Summary such as `"SenseVoice · zh / en"`, or `null` when both fields are absent.
 */
export function formatAsrModelMeta(model: {
  kind?: string | null;
  languages?: string[] | null;
}): string | null {
  const parts = [asrModelKindLabel(model.kind), formatModelLanguages(model.languages)].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : null;
}

/**
 * Whether a catalog model family is a sherpa-onnx model, which always runs
 * inference on the CPU (Whisper-only settings such as `compute_type` do not apply).
 *
 * @param kind Raw model family identifier.
 * @returns True for `sherpa_*` families.
 */
export function isSherpaModelKind(kind?: string | null): boolean {
  return typeof kind === "string" && kind.startsWith("sherpa_");
}

/** Subset of `/options` needed to decide whether cloud ASR can serve a task. */
type CloudAsrOptions = Pick<OptionsResponse, "capabilities" | "asr_providers">;

/**
 * Whether cloud ASR is usable for task routing. The capability flag is
 * authoritative; the `cloud` provider entry is also checked as a fallback so a
 * stale capability flag cannot route an `auto` task to an unavailable provider.
 *
 * @param options `/options` response (or the relevant subset).
 * @returns True when cloud ASR is configured and available.
 */
export function isCloudAsrAvailable(options: CloudAsrOptions): boolean {
  if (options.capabilities.cloud_asr_configured === false) {
    return false;
  }
  const cloudProvider = options.asr_providers.find((provider) => provider.value === "cloud");
  return cloudProvider ? cloudProvider.available : true;
}

/**
 * Whether the task-level local ASR model selection applies to the current
 * task options. Local providers always use it; `auto` only uses it when cloud
 * ASR is unavailable and the local fallback will run; captions never run ASR.
 *
 * @param options `/options` response (or the relevant subset).
 * @param value Current task options (provider + subtitle source).
 * @returns True when `asr_model` should be shown/sent for this task.
 */
export function isLocalModelSelectionActive(
  options: CloudAsrOptions,
  value: Pick<TaskOptions, "asr_provider" | "subtitle_source">,
): boolean {
  if (value.subtitle_source === "captions") {
    return false;
  }
  if (value.asr_provider === "local_cpu" || value.asr_provider === "local_gpu") {
    return true;
  }
  return value.asr_provider === "auto" && !isCloudAsrAvailable(options);
}
