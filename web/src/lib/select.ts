import type { SelectOption } from "../components/ui/Select";

/**
 * Prepend the current value to a `<select>` option list when the API list no
 * longer contains it, so a controlled select never silently displays a
 * different option. Used for every option list sourced from `/options` or
 * `/settings`.
 *
 * @param options Options from the API.
 * @param current Current state value.
 * @returns Options that include `current` (unchanged when already present).
 */
export function withCurrent(options: SelectOption[], current: string | null | undefined): SelectOption[] {
  if (!current || options.some((option) => option.value === current)) {
    return options;
  }
  return [{ value: current, label: current }, ...options];
}
