import type { AvailableToolVersion, EnvironmentTool } from "../api/types";

/** A catalog release entry or a raw version string. */
type ReleaseLike = Pick<AvailableToolVersion, "version"> | string;

/** Extract the version string from a catalog entry or raw version. */
function releaseVersion(version: ReleaseLike): string {
  return typeof version === "string" ? version : version.version;
}

/**
 * Determine whether a catalog release is already present in `tool.installed`.
 * Only `installed[].version` is compared: `tool.current.version` may use a
 * different display format (for example raw `ffmpeg -version` output) and must
 * not be used for install-button state.
 *
 * @param tool Runtime tool with its installed managed versions.
 * @param version Catalog entry or raw version string to check.
 * @returns `true` when the exact version is in `installed[].version`.
 */
export function isReleaseInstalled(
  tool: Pick<EnvironmentTool, "installed">,
  version: ReleaseLike,
): boolean {
  const target = releaseVersion(version);
  return tool.installed.some((installed) => installed.version === target);
}

/**
 * Determine whether a catalog release is the active managed version.
 * `active_version` is used only for display labels; install availability is
 * decided by {@link isReleaseInstalled}.
 *
 * @param tool Runtime tool with its active managed version.
 * @param version Catalog entry or raw version string to check.
 * @returns `true` when `tool.active_version` equals the release version.
 */
export function isReleaseActive(
  tool: Pick<EnvironmentTool, "active_version">,
  version: ReleaseLike,
): boolean {
  return tool.active_version === releaseVersion(version);
}
