import type { TtsVoice, VoiceCatalogEntry } from "../api/types";

/** Mask returned by the backend in place of stored secrets. Must match SECRET_MASK on the server. */
export const SECRET_MASK = "••••";

/**
 * Whether a provider field value is the server-generated secret mask.
 *
 * @param value Input value.
 * @returns True when the value is exactly the secret mask.
 */
export function isMaskedSecret(value: string): boolean {
  return value === SECRET_MASK;
}

/**
 * Normalise the `voice_catalog` setting (strings or `{id,label}` objects) to a list of voices.
 *
 * @param catalog Raw catalog value from `/api/v1/settings`.
 * @returns Normalised voice entries with non-empty ids.
 */
export function normalizeVoiceCatalog(catalog: Array<VoiceCatalogEntry | string> | null | undefined): TtsVoice[] {
  if (!Array.isArray(catalog)) {
    return [];
  }
  const voices: TtsVoice[] = [];
  for (const entry of catalog) {
    if (typeof entry === "string") {
      const id = entry.trim();
      if (id) {
        voices.push({ id, label: id });
      }
      continue;
    }
    if (entry && typeof entry === "object") {
      const id = String(entry.id ?? "").trim();
      if (id) {
        voices.push({ id, label: String(entry.label ?? id) });
      }
    }
  }
  return voices;
}

/**
 * Serialise the voice catalog to the textarea format (`id` or `id | 标签`, one per line).
 *
 * @param catalog Raw catalog value from `/api/v1/settings`.
 * @returns Textarea content.
 */
export function formatVoiceCatalog(catalog: Array<VoiceCatalogEntry | string> | null | undefined): string {
  return normalizeVoiceCatalog(catalog)
    .map((voice) => (voice.label && voice.label !== voice.id ? `${voice.id} | ${voice.label}` : voice.id))
    .join("\n");
}

/**
 * Parse the textarea voice catalog format back into the API shape.
 *
 * @param text One voice per line: `id` or `id | 标签`.
 * @returns Deduplicated `{id, label}` entries in input order.
 */
export function parseVoiceCatalog(text: string): TtsVoice[] {
  const seen = new Set<string>();
  const voices: TtsVoice[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) {
      continue;
    }
    const [rawId, ...rest] = line.split("|");
    const id = rawId.trim();
    if (!id || seen.has(id)) {
      continue;
    }
    seen.add(id);
    const label = rest.join("|").trim() || id;
    voices.push({ id, label });
  }
  return voices;
}
