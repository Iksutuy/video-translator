import { describe, expect, it } from "vitest";

import type { EnvironmentCheck, EnvironmentStatus } from "../../src/api/types";
import { failedOptionals, failedRequired, isApplicable, isRepairableCheck } from "../../src/lib/environmentChecks";
import { isReleaseActive, isReleaseInstalled } from "../../src/lib/runtimeTools";
import { makeEnvironment } from "../fixtures";

/** Build a minimal check row for aggregation tests. */
function check(overrides: Partial<EnvironmentCheck> & Pick<EnvironmentCheck, "name">): EnvironmentCheck {
  return {
    label: overrides.name,
    ok: true,
    required: false,
    value: "",
    detail: "",
    path: null,
    source: "system",
    ...overrides,
  };
}

/** Build a status whose checks are exactly the supplied rows. */
function statusWith(checks: EnvironmentCheck[]): EnvironmentStatus {
  return makeEnvironment({ checks });
}

describe("environmentChecks", () => {
  it("treats a missing applicable flag as applicable", () => {
    expect(isApplicable(check({ name: "legacy" }))).toBe(true);
    expect(isApplicable(check({ name: "videotoolbox", applicable: false }))).toBe(false);
  });

  it("collects only applicable failed required checks", () => {
    const status = statusWith([
      check({ name: "ffmpeg", required: true, ok: false }),
      check({ name: "videotoolbox", required: true, ok: false, applicable: false }),
      check({ name: "font", required: true, ok: true }),
      check({ name: "cuda", required: false, ok: false }),
    ]);
    expect(failedRequired(status).map((entry) => entry.name)).toEqual(["ffmpeg"]);
  });

  it("collects only applicable failed optional checks", () => {
    const status = statusWith([
      check({ name: "cuda", ok: false }),
      check({ name: "videotoolbox", ok: false, applicable: false }),
      check({ name: "cpu", ok: true }),
      check({ name: "font", required: true, ok: false }),
    ]);
    expect(failedOptionals(status).map((entry) => entry.name)).toEqual(["cuda"]);
  });

  it("ignores non-applicable failures in the default fixture", () => {
    const status = makeEnvironment();
    expect(failedRequired(status)).toEqual([]);
    expect(failedOptionals(status)).toEqual([]);
  });

  it("treats only applicable failed checks with repair metadata as repairable", () => {
    const repair = { kind: "install_tool" as const, label: "安装受管 ffmpeg", target: "ffmpeg" };
    expect(isRepairableCheck(check({ name: "ffmpeg", required: true, ok: false, repair }))).toBe(true);
    expect(isRepairableCheck(check({ name: "ffmpeg", required: true, ok: true, repair }))).toBe(false);
    expect(
      isRepairableCheck(check({ name: "videotoolbox", ok: false, applicable: false, repair })),
    ).toBe(false);
    expect(isRepairableCheck(check({ name: "ffmpeg", required: true, ok: false, repair: null }))).toBe(false);
    // Manual guidance is still advertised through the repair field.
    expect(
      isRepairableCheck(
        check({
          name: "memory",
          required: true,
          ok: false,
          repair: { kind: "manual", label: "释放可用内存", hint: "可用内存不足" },
        }),
      ),
    ).toBe(true);
  });
});

describe("runtimeTools", () => {
  const tool = makeEnvironment().tools[0];

  it("treats a catalog release as installed only when installed[].version matches", () => {
    expect(isReleaseInstalled(tool, "2026.12.12")).toBe(true);
    expect(isReleaseInstalled(tool, "2026.11.01")).toBe(false);
  });

  it("does not compare a differently formatted current.version", () => {
    const mismatched = {
      ...tool,
      current: { ...tool.current, version: "yt-dlp 2026.11.01 (bundled)" },
      installed: [{ ...tool.installed[0], version: "2026.11.01" }],
    };
    expect(isReleaseInstalled(mismatched, "2026.11.01")).toBe(true);
    const notInstalled = { ...mismatched, installed: [] };
    expect(isReleaseInstalled(notInstalled, "2026.11.01")).toBe(false);
  });

  it("labels active releases from active_version only", () => {
    expect(isReleaseActive(tool, "2026.12.12")).toBe(true);
    expect(isReleaseActive(tool, "2026.11.01")).toBe(false);
  });
});
