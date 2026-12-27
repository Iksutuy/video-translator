/**
 * Parse a numeric text field, clamp it to [min, max] and fall back for empty or
 * invalid input. Used by numeric option/settings fields so state always stays
 * within the backend-validated range.
 *
 * @param raw Raw input string.
 * @param min Lower bound (inclusive).
 * @param max Upper bound (inclusive).
 * @param fallback Value used when the input is empty or not a finite number.
 * @returns A finite number within [min, max].
 */
export function clampNumber(raw: string, min: number, max: number, fallback: number): number {
  if (raw.trim() === "") {
    return fallback;
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, parsed));
}
