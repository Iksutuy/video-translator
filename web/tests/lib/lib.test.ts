import { describe, expect, it } from "vitest";

import type { LanguageOption } from "../../src/api/types";
import { cn } from "../../src/lib/cn";
import {
  formatBytes,
  formatDateHeading,
  formatDateKey,
  formatDateTime,
  formatDuration,
  formatPercent,
  languageLabel,
  platformLabel,
} from "../../src/lib/format";
import { clampNumber } from "../../src/lib/numbers";
import { withCurrent } from "../../src/lib/select";
import {
  SECRET_MASK,
  formatVoiceCatalog,
  isMaskedSecret,
  normalizeVoiceCatalog,
  parseVoiceCatalog,
} from "../../src/lib/settings";
import {
  STAGE_LABELS,
  isTaskStatus,
  isTerminalStatus,
  orderStages,
  stageLabel,
} from "../../src/lib/status";

const LANGUAGES: LanguageOption[] = [
  { code: "zh-CN", label: "简体中文" },
  { code: "en", label: "English" },
];

describe("lib/format", () => {
  it("formats durations as m:ss or h:mm:ss", () => {
    expect(formatDuration(0)).toBe("0:00");
    expect(formatDuration(185)).toBe("3:05");
    expect(formatDuration(3661)).toBe("1:01:01");
    expect(formatDuration(null)).toBe("—");
    expect(formatDuration(-1)).toBe("—");
  });

  it("formats bytes with binary units", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1023)).toBe("1023 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(10 * 1024 * 1024)).toBe("10.0 MB");
    expect(formatBytes(150 * 1024 * 1024)).toBe("150 MB");
    expect(formatBytes(null)).toBe("—");
  });

  it("formats progress fractions as clamped percentages", () => {
    expect(formatPercent(0.456)).toBe("46%");
    expect(formatPercent(1.5)).toBe("100%");
    expect(formatPercent(-1)).toBe("0%");
    expect(formatPercent(Number.NaN)).toBe("0%");
  });

  it("formats dates, day keys and headings", () => {
    expect(formatDateTime("2026-12-27T06:00:00+00:00")).toMatch(/2026/);
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("not-a-date")).toBe("—");
    const key = formatDateKey("2026-12-27T12:00:00+00:00");
    expect(key).toMatch(/^2026-12-2[67]$/);
    expect(formatDateKey("nope")).toBe("unknown");
    expect(formatDateHeading("2026-12-27")).toContain("2026");
    expect(formatDateHeading("unknown")).toBe("较早");
  });

  it("resolves language and platform labels", () => {
    expect(languageLabel("en", LANGUAGES)).toBe("English");
    expect(languageLabel("fr", LANGUAGES)).toBe("fr");
    expect(languageLabel(null, LANGUAGES)).toBe("自动检测");
    expect(languageLabel("auto", LANGUAGES)).toBe("自动检测");
    expect(platformLabel("youtube")).toBe("YouTube");
    expect(platformLabel("bilibili")).toBe("哔哩哔哩");
    expect(platformLabel("vimeo")).toBe("vimeo");
    expect(platformLabel("")).toBe("—");
  });
});

describe("lib/settings", () => {
  it("recognises the backend secret mask", () => {
    expect(SECRET_MASK).toBe("••••");
    expect(isMaskedSecret(SECRET_MASK)).toBe(true);
    expect(isMaskedSecret("real-secret")).toBe(false);
    expect(isMaskedSecret("")).toBe(false);
  });

  it("round-trips the voice catalog textarea format", () => {
    const text = "alloy | Alloy\nnova\nbroken-split | Label | Extra\nnova\naurora | 极光";
    const parsed = parseVoiceCatalog(text);
    expect(parsed).toEqual([
      { id: "alloy", label: "Alloy" },
      { id: "nova", label: "nova" },
      { id: "broken-split", label: "Label | Extra" },
      { id: "aurora", label: "极光" },
    ]);
    expect(formatVoiceCatalog(parsed)).toBe("alloy | Alloy\nnova\nbroken-split | Label | Extra\naurora | 极光");
    expect(parseVoiceCatalog("  \n\n ")).toEqual([]);
    expect(formatVoiceCatalog(null)).toBe("");
    expect(normalizeVoiceCatalog(["echo", { id: "", label: "x" }, { id: "fable" }])).toEqual([
      { id: "echo", label: "echo" },
      { id: "fable", label: "fable" },
    ]);
  });
});

describe("lib helpers", () => {
  it("joins class names and drops falsy values", () => {
    expect(cn("a", false, null, undefined, "b")).toBe("a b");
  });

  it("clamps numeric input with fallbacks", () => {
    expect(clampNumber("99", 16, 30, 21)).toBe(30);
    expect(clampNumber("5", 16, 30, 21)).toBe(16);
    expect(clampNumber("", 16, 30, 21)).toBe(21);
    expect(clampNumber("abc", 16, 30, 21)).toBe(21);
    expect(clampNumber("1.5", 1, 2, 1.5)).toBe(1.5);
  });

  it("keeps current select values even when the API list lacks them", () => {
    const options = [{ value: "a", label: "A" }];
    expect(withCurrent(options, "a")).toBe(options);
    expect(withCurrent(options, "b")).toEqual([
      { value: "b", label: "b" },
      { value: "a", label: "A" },
    ]);
    expect(withCurrent(options, null)).toBe(options);
  });

  it("maps task/stage statuses and computes terminal state", () => {
    expect(isTerminalStatus("succeeded")).toBe(true);
    expect(isTerminalStatus("failed")).toBe(true);
    expect(isTerminalStatus("cancelled")).toBe(true);
    expect(isTerminalStatus("running")).toBe(false);
    expect(isTerminalStatus("queued")).toBe(false);
    expect(isTerminalStatus(null)).toBe(false);
    expect(isTaskStatus("running")).toBe(true);
    expect(isTaskStatus("bogus")).toBe(false);
    expect(stageLabel("translate")).toBe("翻译字幕");
    expect(stageLabel("custom")).toBe("custom");
    expect(Object.keys(STAGE_LABELS)).toHaveLength(8);
    const ordered = orderStages([
      { name: "render" },
      { name: "unknown" },
      { name: "prepare" },
      { name: "translate" },
    ]);
    expect(ordered.map((step) => step.name)).toEqual(["prepare", "translate", "render", "unknown"]);
  });
});
