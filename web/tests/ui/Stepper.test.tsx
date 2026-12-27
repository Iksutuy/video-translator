import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Stepper, type StepperStep } from "../../src/components/ui/Stepper";

const STEPS: StepperStep[] = [
  { name: "prepare", status: "succeeded", progress: 1 },
  { name: "download", status: "succeeded", progress: 1 },
  { name: "translate", status: "running", progress: 0.4, message: "正在翻译第 3/10 批字幕" },
  { name: "tts", status: "skipped", message: "配音已关闭" },
  { name: "render", status: "pending", progress: 0 },
  { name: "mystery", status: "failed", message: "未知阶段" },
];

describe("Stepper", () => {
  it("renders numbered stages with Chinese labels, status text and icons", () => {
    render(<Stepper steps={STEPS} currentStage="translate" />);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(6);
    expect(screen.getByText("准备")).toBeInTheDocument();
    expect(screen.getByText("下载视频")).toBeInTheDocument();
    expect(screen.getByText("翻译字幕")).toBeInTheDocument();
    expect(screen.getByText("生成配音")).toBeInTheDocument();
    expect(screen.getByText("mystery")).toBeInTheDocument();
    expect(screen.getByText("进行中")).toBeInTheDocument();
    expect(screen.getAllByText("已完成").length).toBe(2);
    expect(screen.getByText("已跳过")).toBeInTheDocument();
    expect(screen.getByText("失败")).toBeInTheDocument();
  });

  it("marks the active stage with aria-current and shows its progress bar", () => {
    render(<Stepper steps={STEPS} currentStage="translate" />);
    const activeItem = screen.getByText("翻译字幕").closest("li");
    expect(activeItem).not.toBeNull();
    expect(activeItem).toHaveAttribute("aria-current", "step");
    expect(activeItem).toHaveAttribute("data-status", "running");
    expect(within(activeItem as HTMLElement).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
    expect(screen.getByText("正在翻译第 3/10 批字幕")).toBeInTheDocument();
    // Active stage gets the starburst decoration behind its numbered sticker.
    expect(activeItem?.querySelector("svg polygon")).not.toBeNull();

    const prepareItem = screen.getByText("准备").closest("li");
    expect(prepareItem).not.toHaveAttribute("aria-current");
    expect(prepareItem).toHaveAttribute("data-status", "succeeded");
  });

  it("shows statuses for skipped and cancelled rows without progress bars", () => {
    render(
      <Stepper
        steps={[
          { name: "tts", status: "skipped", message: "配音已关闭" },
          { name: "render", status: "cancelled", message: "用户取消" },
        ]}
      />,
    );
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
    expect(screen.getByText("已跳过")).toBeInTheDocument();
    expect(screen.getByText("已取消")).toBeInTheDocument();
    expect(screen.getByText("用户取消")).toBeInTheDocument();
  });
});
