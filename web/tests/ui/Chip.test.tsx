import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TaskStatus } from "../../src/api/types";
import { Chip, StatusChip } from "../../src/components/ui/Chip";

describe("Chip", () => {
  it("renders a pill with ink line and optional decorative icon", () => {
    render(
      <Chip tone="pink" icon={<svg viewBox="0 0 24 24" />}>
        NEW
      </Chip>,
    );
    const chip = screen.getByText("NEW").parentElement;
    expect(chip?.className).toContain("rounded-pill");
    expect(chip?.className).toContain("border-2");
    expect(chip?.className).toContain("bg-pop-pink");
    expect(chip?.className).toContain("text-on-pop-pink");
    expect(chip?.className).toContain("border-pop-ink");
    const icon = chip?.querySelector("svg");
    expect(icon?.closest('[aria-hidden="true"]')).not.toBeNull();
  });

  it.each<[TaskStatus, string, string]>([
    ["queued", "排队中", "bg-secondary-container"],
    ["running", "运行中", "bg-tertiary-container"],
    ["succeeded", "已完成", "bg-success-container"],
    ["failed", "失败", "bg-error-container"],
    ["cancelled", "已取消", "bg-surface-container-high"],
  ])("maps %s to its M3 role pair, status text and icon", (status, label, backgroundClass) => {
    render(<StatusChip status={status} />);
    const text = screen.getByText(label);
    const chip = text.parentElement;
    expect(chip?.className).toContain(backgroundClass);
    expect(chip?.className).toContain("border-pop-line");
    const icon = chip?.querySelector("svg");
    expect(icon).not.toBeNull();
    expect(icon?.getAttribute("aria-hidden")).toBe("true");
  });

  it("keeps running and successful chips visually distinct via text, not only colour", () => {
    render(
      <>
        <StatusChip status="running" />
        <StatusChip status="succeeded" />
      </>,
    );
    expect(screen.getByText("运行中")).toBeInTheDocument();
    expect(screen.getByText("已完成")).toBeInTheDocument();
    const runningChip = screen.getByText("运行中").parentElement;
    expect(runningChip?.querySelector("svg")?.getAttribute("class")).toContain("animate-spin");
  });
});
