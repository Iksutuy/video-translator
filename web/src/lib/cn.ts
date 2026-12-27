/**
 * Join conditional class names without pulling in a runtime dependency.
 *
 * @param values Class names or falsy values to skip.
 * @returns A single space-separated class string.
 */
export function cn(...values: Array<string | false | null | undefined>): string {
  return values.filter(Boolean).join(" ");
}
