import type { LanguageOption } from "../api/types";

/** Placeholder shown when a value is missing. */
export const EMPTY_VALUE = "—";

/**
 * Format a duration in seconds as `m:ss` or `h:mm:ss`.
 *
 * @param seconds Duration in seconds (fractional or nullish values are tolerated).
 * @returns Formatted clock-style string, or an em dash when unavailable.
 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return EMPTY_VALUE;
  }
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  if (hours > 0) {
    return `${hours}:${pad(minutes)}:${pad(secs)}`;
  }
  return `${minutes}:${pad(secs)}`;
}

/**
 * Format a byte count using binary units (B / KB / MB / GB).
 *
 * @param bytes Size in bytes.
 * @returns Human-readable size, or an em dash when unavailable.
 */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) {
    return EMPTY_VALUE;
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`;
  }
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[unitIndex]}`;
}

/**
 * Convert a 0..1 progress fraction into a clamped percentage string.
 *
 * @param fraction Progress fraction reported by the API.
 * @returns e.g. `42%`.
 */
export function formatPercent(fraction: number | null | undefined): string {
  if (fraction === null || fraction === undefined || !Number.isFinite(fraction)) {
    return "0%";
  }
  const clamped = Math.min(1, Math.max(0, fraction));
  return `${Math.round(clamped * 100)}%`;
}

/**
 * Format an ISO timestamp in the browser's local time zone (zh-CN, 24h).
 *
 * @param value ISO timestamp or null.
 * @returns Local date-time string, or an em dash when invalid/missing.
 */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return EMPTY_VALUE;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return EMPTY_VALUE;
  }
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

/**
 * Return the local calendar day key (`YYYY-MM-DD`) used to group history cards.
 *
 * @param value ISO timestamp.
 * @returns Day key, or `unknown` for invalid values.
 */
export function formatDateKey(value: string | null | undefined): string {
  if (!value) {
    return "unknown";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "unknown";
  }
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/**
 * Turn a `YYYY-MM-DD` day key into a Chinese heading such as `2026年12月27日`.
 *
 * @param key Day key produced by {@link formatDateKey}.
 * @returns Human-readable heading; `unknown` keys fall back to `较早`.
 */
export function formatDateHeading(key: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key);
  if (!match) {
    return "较早";
  }
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "long", day: "numeric" }).format(date);
}

/**
 * Resolve a language code to the label supplied by `/api/v1/options`.
 *
 * @param code Language code (or `auto` / null).
 * @param languages Language options from the API.
 * @returns Localized label, falling back to the raw code.
 */
export function languageLabel(code: string | null | undefined, languages: LanguageOption[]): string {
  if (!code || code === "auto") {
    return "自动检测";
  }
  return languages.find((language) => language.code === code)?.label ?? code;
}

/**
 * Map a platform identifier to its display name.
 *
 * @param platform `youtube`, `bilibili` or another identifier.
 * @returns Display label.
 */
export function platformLabel(platform: string): string {
  if (platform === "youtube") {
    return "YouTube";
  }
  if (platform === "bilibili") {
    return "哔哩哔哩";
  }
  return platform || EMPTY_VALUE;
}
