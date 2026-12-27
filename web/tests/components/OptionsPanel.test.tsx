import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { OptionsResponse, TaskOptions } from "../../src/api/types";
import { OptionsPanel } from "../../src/components/OptionsPanel";
import { DEFAULT_TASK_OPTIONS, makeOptions } from "../fixtures";

function OptionsHarness({ options, initial = { ...DEFAULT_TASK_OPTIONS } }: { options: OptionsResponse; initial?: TaskOptions }) {
  const [value, setValue] = useState<TaskOptions>(initial);
  return (
    <MemoryRouter>
      <OptionsPanel options={options} value={value} onChange={(patch) => setValue((previous) => ({ ...previous, ...patch }))} />
      <output data-testid="state">{JSON.stringify(value)}</output>
    </MemoryRouter>
  );
}

function readState(): TaskOptions {
  return JSON.parse(screen.getByTestId("state").textContent ?? "{}") as TaskOptions;
}

describe("OptionsPanel", () => {
  it("sources languages, modes and presets from /options and updates state", async () => {
    const user = userEvent.setup();
    render(<OptionsHarness options={makeOptions()} />);

    const target = screen.getByRole("combobox", { name: /目标语言/ });
    expect(within(target).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "简体中文",
      "English",
      "日本語",
    ]);
    await user.selectOptions(target, "en");
    expect(readState().target_language).toBe("en");

    await user.selectOptions(screen.getByRole("combobox", { name: "源语言" }), "ja");
    expect(readState().source_language).toBe("ja");

    await user.selectOptions(screen.getByRole("combobox", { name: "字幕来源" }), "asr");
    expect(readState().subtitle_source).toBe("asr");

    await user.selectOptions(screen.getByRole("combobox", { name: "字幕模式" }), "soft");
    expect(readState().subtitle_mode).toBe("soft");
    // Style preset only applies to hard subtitles.
    expect(screen.getByRole("combobox", { name: "字幕样式" })).toBeDisabled();
    expect(screen.getByText(/仅硬字幕使用样式预设/)).toBeInTheDocument();
  });

  it("disables unavailable ASR providers and shows the reason", async () => {
    const user = userEvent.setup();
    render(<OptionsHarness options={makeOptions()} />);
    const asr = screen.getByRole("combobox", { name: "ASR 方式" });
    const gpuOption = screen.getByRole("option", { name: "本地 GPU（CUDA）（未检测到 CUDA）" });
    expect(gpuOption).toBeDisabled();
    await user.selectOptions(asr, "local_cpu");
    expect(readState().asr_provider).toBe("local_cpu");

    // Selecting "仅平台字幕" disables the ASR selector entirely.
    await user.selectOptions(screen.getByRole("combobox", { name: "字幕来源" }), "captions");
    expect(screen.getByRole("combobox", { name: "ASR 方式" })).toBeDisabled();
    expect(screen.getByText("字幕来源为「仅平台字幕」时不会运行 ASR。")).toBeInTheDocument();
  });

  it("shows the current ASR selection as an error if it becomes unavailable", () => {
    const options = makeOptions({
      asr_providers: [
        { value: "auto", label: "自动", available: true, reason: null },
        { value: "local_gpu", label: "本地 GPU（CUDA）", available: false, reason: "未检测到 CUDA" },
      ],
    });
    render(<OptionsHarness options={options} initial={{ ...DEFAULT_TASK_OPTIONS, asr_provider: "local_gpu" }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("当前选择的 ASR 方式不可用：未检测到 CUDA");
  });

  it("enables dubbing options only when cloud TTS is available", async () => {
    const user = userEvent.setup();
    render(<OptionsHarness options={makeOptions()} />);
    expect(screen.getByRole("combobox", { name: "配音模式" })).toBeEnabled();
    expect(screen.queryByRole("combobox", { name: "配音音色" })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "配音模式" }), "replace");
    expect(readState().dubbing_mode).toBe("replace");
    const voice = screen.getByRole("combobox", { name: "配音音色" });
    expect(within(voice).getByRole("option", { name: "默认音色（alloy）" })).toBeInTheDocument();
    await user.selectOptions(voice, "nova");
    expect(readState().tts_voice).toBe("nova");
    expect(screen.getByRole("spinbutton", { name: "配音语速" })).toBeInTheDocument();

    await user.selectOptions(screen.getByRole("combobox", { name: "配音模式" }), "mix");
    // Advanced TTS fields appear when enabled.
    await user.click(screen.getByRole("button", { name: /高级选项/ }));
    expect(screen.getByLabelText("最大加速倍率")).toBeInTheDocument();
    expect(screen.getByLabelText("原声音量")).toBeInTheDocument();
  });

  it("disables dubbing with an actionable hint when cloud TTS is not configured", () => {
    const options = makeOptions({ tts: { ...makeOptions().tts, available: false, voices: [] } });
    render(<OptionsHarness options={options} />);
    expect(screen.getByRole("combobox", { name: "配音模式" })).toBeDisabled();
    expect(screen.getByText(/云 TTS 未配置/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "设置" })).toHaveAttribute("href", "/settings");
    expect(screen.getByRole("option", { name: "替换原声" })).toBeDisabled();
    expect(screen.queryByRole("combobox", { name: "配音音色" })).not.toBeInTheDocument();
  });

  it("falls back to a manual voice ID field when the voice catalog is empty", async () => {
    const user = userEvent.setup();
    const options = makeOptions({ tts: { ...makeOptions().tts, voices: [], default_voice: "alloy" } });
    render(<OptionsHarness options={options} initial={{ ...DEFAULT_TASK_OPTIONS, dubbing_mode: "replace" }} />);
    const manual = screen.getByLabelText("配音音色 ID");
    await user.type(manual, "custom-voice");
    expect(readState().tts_voice).toBe("custom-voice");
  });

  it("disables unavailable encoders and unconfigured upload backends", () => {
    render(<OptionsHarness options={makeOptions()} />);
    expect(screen.getByRole("option", { name: "NVENC（NVIDIA）（当前环境不可用）" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "VideoToolbox（macOS）（当前环境不可用）" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "S3 兼容存储（未配置）" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "WebDAV（未配置）" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "本地目录" })).toBeEnabled();
  });

  it("reveals advanced model and glossary fields and updates them", async () => {
    const user = userEvent.setup();
    render(<OptionsHarness options={makeOptions()} />);
    expect(screen.queryByLabelText("翻译模型")).not.toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: /高级选项/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await user.type(screen.getByLabelText("翻译模型"), "custom-model");
    expect(readState().translation_model).toBe("custom-model");
    const glossary = screen.getByLabelText("术语表");
    expect(glossary.tagName).toBe("TEXTAREA");
    expect(screen.getByText("0/10000")).toBeInTheDocument();
    await user.type(glossary, "Open Source = 开源");
    expect(readState().glossary).toBe("Open Source = 开源");
    await user.click(toggle);
    expect(screen.queryByLabelText("术语表")).not.toBeInTheDocument();
  });

  it("updates encoder, preset, CRF and upload fields with clamping", async () => {
    const user = userEvent.setup();
    render(<OptionsHarness options={makeOptions()} />);
    await user.selectOptions(screen.getByRole("combobox", { name: "编码器" }), "libx264");
    expect(readState().encoder).toBe("libx264");
    await user.selectOptions(screen.getByRole("combobox", { name: "编码预设" }), "medium");
    expect(readState().encoder_preset).toBe("medium");

    const crf = screen.getByLabelText("CRF 画质");
    fireEvent.change(crf, { target: { value: "99" } });
    expect(readState().crf).toBe(30);
    fireEvent.change(crf, { target: { value: "5" } });
    expect(readState().crf).toBe(16);
    fireEvent.change(crf, { target: { value: "" } });
    expect(readState().crf).toBe(21);

    // The unconfigured WebDAV backend is disabled; the configured local backend stays selectable.
    expect(screen.getByRole("option", { name: "WebDAV（未配置）" })).toBeDisabled();
    await user.selectOptions(screen.getByRole("combobox", { name: "上传目标" }), "local");
    expect(readState().upload_backend).toBe("local");
    await user.type(screen.getByLabelText("上传子目录"), "translations/2026");
    expect(readState().remote_dir).toBe("translations/2026");
  });
});
