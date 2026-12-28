import type { EnvironmentCheck, EnvironmentStatus } from "../api/types";

/**
 * Decide whether an environment check applies to the current host.
 * Older backends omit `applicable`; a missing value is treated as applicable.
 *
 * @param check Environment check row.
 * @returns `false` only when the backend explicitly marks the check inapplicable.
 */
export function isApplicable(check: EnvironmentCheck): boolean {
  return check.applicable !== false;
}

/**
 * Determine whether a check failed, applies here, and advertises a repair
 * action (including manual guidance). Passing and non-applicable checks never
 * count as repairable, even if a payload carries stale repair metadata.
 *
 * @param check Environment check row.
 * @returns `true` when the check can offer a repair or manual-repair hint.
 */
export function isRepairableCheck(check: EnvironmentCheck): boolean {
  return isApplicable(check) && !check.ok && check.repair != null;
}

/**
 * Collect required checks that apply to this host and did not pass.
 *
 * @param status Environment status (or preflight payload).
 * @returns Failed applicable required checks in payload order.
 */
export function failedRequired(status: EnvironmentStatus): EnvironmentCheck[] {
  return status.checks.filter((check) => check.required && isApplicable(check) && !check.ok);
}

/**
 * Collect optional checks that apply to this host and did not pass.
 * Non-applicable checks (for example VideoToolbox on non-macOS hosts) are excluded.
 *
 * @param status Environment status (or preflight payload).
 * @returns Failed applicable optional checks in payload order.
 */
export function failedOptionals(status: EnvironmentStatus): EnvironmentCheck[] {
  return status.checks.filter((check) => !check.required && isApplicable(check) && !check.ok);
}
