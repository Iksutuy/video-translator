import { describe, expect, it } from "vitest";

import type { LanguageOption, TaskOptions } from "../../src/api/types";
import { cn } from "../../src/lib/cn";
import {
  formatBytes,
  formatCheckValue,
  formatDateHeading,
  formatDateKey,
  formatDateTime,
  formatDuration,
  formatPercent,
  languageLabel,
  platformLabel,
} from "../../src/lib/format";
import { clampNumber } from "../../src/lib/numbers";
import {
  formatAsrModelMeta,
  isCloudAsrAvailable,
  isLocalModelSelectionActive,
  isSherpaModelKind,
} from "../../src/lib/asrModels";
import { withCurrent } from "../../src/lib/select";
import {
  SECRET_MASK,
  formatVoiceCatalog,
  isMaskedSecret,
  normalizeProviderSettings,
  normalizeVoiceCatalog,
  parseVoiceCatalog,
} from "../../src/lib/settings";
import { DEFAULT_TASK_OPTIONS, makeOptions, makeSettings } from "../fixtures";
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

  it("formats scalar and structured environment check values safely", () => {
    expect(formatCheckValue("6.1.1")).toBe("6.1.1");
    expect(formatCheckValue(2)).toBe("2");
    expect(formatCheckValue(true)).toBe("true");
    expect(formatCheckValue(null)).toBe("");
    expect(formatCheckValue({ logical_cores: 8, recommended_threads: 6 })).toBe(
      "CPU 逻辑核心：8 · 推荐线程：6",
    );
    expect(
      formatCheckValue({
        path: "/data",
        free_bytes: Math.round(12.3 * 1024 ** 3),
        total_bytes: 64 * 1024 ** 3,
        required_bytes: 2 * 1024 ** 3,
      }),
    ).toBe("可用 12.3 GB / 总计 64.0 GB · 路径：/data · 需要 2.0 GB");
    expect(
      formatCheckValue({
        available_bytes: 6 * 1024 ** 3,
        total_bytes: 16 * 1024 ** 3,
        required_bytes: 1 * 1024 ** 3,
      }),
    ).toBe("可用 6.0 GB / 总计 16.0 GB · 需要 1.0 GB");
    expect(
      formatCheckValue({
        configured: "Noto Sans CJK SC",
        found: "Noto Sans CJK SC",
        path: "/usr/share/fonts/x.ttc",
        fallback: false,
      }),
    ).toBe("配置字体：Noto Sans CJK SC · 已找到：Noto Sans CJK SC · 路径：/usr/share/fonts/x.ttc");
    expect(
      formatCheckValue({
        configured: "Missing Font",
        found: "Fallback",
        path: "/tmp/f.ttf",
        fallback: true,
      }),
    ).toBe("配置字体：Missing Font · 已找到：Fallback · 路径：/tmp/f.ttf · 使用回退字体");
    expect(formatCheckValue({ unexpected: "shape" } as never)).toBe("unexpected：shape");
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

  it("normalizes missing or out-of-range local_asr.cpu_threads", () => {
    const providers = makeSettings().providers;
    const legacy = {
      ...providers,
      local_asr: { device: "auto", model: "small", compute_type: "auto" },
    } as unknown as typeof providers;
    expect(normalizeProviderSettings(legacy).local_asr.cpu_threads).toBe(0);
    expect(
      normalizeProviderSettings({
        ...providers,
        local_asr: { ...providers.local_asr, cpu_threads: 99 },
      }).local_asr.cpu_threads,
    ).toBe(64);
    expect(
      normalizeProviderSettings({
        ...providers,
        local_asr: { ...providers.local_asr, cpu_threads: 8 },
      }).local_asr.cpu_threads,
    ).toBe(8);
  });
});

describe("lib/asrModels", () => {
  it("formats model kind and languages", () => {
    expect(formatAsrModelMeta({ kind: "sherpa_sense_voice", languages: ["zh", "en"] })).toBe(
      "SenseVoice · zh / en",
    );
    expect(formatAsrModelMeta({ kind: "whisper", languages: null })).toBe("Whisper");
    expect(formatAsrModelMeta({})).toBeNull();
    expect(isSherpaModelKind("sherpa_x_asr")).toBe(true);
    expect(isSherpaModelKind("sherpa_qwen3_asr")).toBe(true);
    expect(isSherpaModelKind("whisper")).toBe(false);
    expect(isSherpaModelKind(null)).toBe(false);
  });

  it("detects cloud ASR availability and active local model selection", () => {
    const base = makeOptions();
    expect(isCloudAsrAvailable(base)).toBe(true);
    const noCloud = makeOptions({ capabilities: { ...base.capabilities, cloud_asr_configured: false } });
    expect(isCloudAsrAvailable(noCloud)).toBe(false);
    const cloudUnavailable = makeOptions({
      asr_providers: base.asr_providers.map((provider) =>
        provider.value === "cloud" ? { ...provider, available: false, reason: "未配置" } : provider,
      ),
    });
    expect(isCloudAsrAvailable(cloudUnavailable)).toBe(false);

    expect(isLocalModelSelectionActive(base, { ...DEFAULT_TASK_OPTIONS, asr_provider: "local_cpu" })).toBe(true);
    expect(isLocalModelSelectionActive(base, { ...DEFAULT_TASK_OPTIONS, asr_provider: "local_gpu" })).toBe(true);
    expect(isLocalModelSelectionActive(base, { ...DEFAULT_TASK_OPTIONS, asr_provider: "auto" })).toBe(false);
    expect(
      isLocalModelSelectionActive(base, {
        ...DEFAULT_TASK_OPTIONS,
        asr_provider: "cloud",
        asr_model: "sensevoice-small",
      } as TaskOptions),
    ).toBe(false);
    expect(isLocalModelSelectionActive(noCloud, { ...DEFAULT_TASK_OPTIONS, asr_provider: "auto" })).toBe(true);
    expect(
      isLocalModelSelectionActive(noCloud, {
        ...DEFAULT_TASK_OPTIONS,
        asr_provider: "auto",
        subtitle_source: "captions",
      }),
    ).toBe(false);
    expect(
      isLocalModelSelectionActive(base, {
        ...DEFAULT_TASK_OPTIONS,
        asr_provider: "local_cpu",
        subtitle_source: "captions",
      }),
    ).toBe(false);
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
