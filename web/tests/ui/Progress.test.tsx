import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Progress } from "../../src/components/ui/Progress";

describe("Progress", () => {
  it("exposes progressbar semantics with label and value", () => {
    render(<Progress value={45.4} label="总进度" />);
    const bar = screen.getByRole("progressbar", { name: "总进度" });
    expect(bar).toHaveAttribute("aria-valuemin", "0");
    expect(bar).toHaveAttribute("aria-valuemax", "100");
    expect(bar).toHaveAttribute("aria-valuenow", "45");
    expect(bar).toHaveAttribute("aria-valuetext", "45%");
    expect(screen.getByText("45%")).toBeInTheDocument();
    expect(screen.getByTestId("progress-fill")).toHaveStyle({ width: "45.4%" });
  });

  it("clamps values outside 0..100", () => {
    const { rerender } = render(<Progress value={150} label="进度" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getByTestId("progress-fill")).toHaveStyle({ width: "100%" });
    rerender(<Progress value={-20} label="进度" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "0");
    expect(screen.getByTestId("progress-fill")).toHaveStyle({ width: "0%" });
    rerender(<Progress value={Number.NaN} label="进度" />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "0");
  });

  it("animates stripes only when active and supports tones and sizes", () => {
    const { rerender } = render(<Progress value={30} active tone="success" size="sm" showValue={false} />);
    const fill = screen.getByTestId("progress-fill");
    expect(fill.className).toContain("bg-success");
    expect(fill.className).toContain("pop-stripes-overlay");
    expect(fill.className).toContain("pop-stripes-active");
    expect(screen.getByRole("progressbar").className).toContain("h-3");
    expect(screen.queryByText("30%")).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-label", "进度");

    rerender(<Progress value={30} tone="error" />);
    expect(screen.getByTestId("progress-fill").className).toContain("bg-error");
    expect(screen.getByTestId("progress-fill").className).not.toContain("pop-stripes-active");
  });
});
