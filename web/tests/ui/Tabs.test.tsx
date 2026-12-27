import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Tabs, tabId } from "../../src/components/ui/Tabs";

const ITEMS = [
  { id: "all", label: "全部" },
  { id: "running", label: "运行中" },
  { id: "failed", label: "失败" },
];

function TabsHarness({ onChange }: { onChange?: (id: string) => void } = {}) {
  const [value, setValue] = useState("all");
  return (
    <div>
      <Tabs
        items={ITEMS}
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange?.(next);
        }}
        ariaLabel="按状态筛选"
        idBase="history-filter"
        panelId="history-panel"
      />
      <div id="history-panel" role="tabpanel" aria-labelledby={tabId("history-filter", value)}>
        当前：{value}
      </div>
    </div>
  );
}

describe("Tabs", () => {
  it("renders a tablist with roving tabindex and panel wiring", () => {
    render(<TabsHarness />);
    expect(screen.getByRole("tablist", { name: "按状态筛选" })).toBeInTheDocument();
    const all = screen.getByRole("tab", { name: "全部" });
    const running = screen.getByRole("tab", { name: "运行中" });
    expect(all).toHaveAttribute("aria-selected", "true");
    expect(all).toHaveAttribute("tabindex", "0");
    expect(all).toHaveAttribute("aria-controls", "history-panel");
    expect(running).toHaveAttribute("aria-selected", "false");
    expect(running).toHaveAttribute("tabindex", "-1");
    expect(all.className).toContain("bg-primary-container");
    expect(running.className).not.toContain("bg-primary-container");
  });

  it("selects tabs via click and updates the panel label", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<TabsHarness onChange={onChange} />);
    await user.click(screen.getByRole("tab", { name: "失败" }));
    expect(onChange).toHaveBeenCalledWith("failed");
    expect(screen.getByRole("tab", { name: "失败" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("当前：failed");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "history-filter-tab-failed");
  });

  it("moves selection with ArrowRight / ArrowLeft / Home / End", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<TabsHarness onChange={onChange} />);
    const all = screen.getByRole("tab", { name: "全部" });
    all.focus();
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("running");
    expect(screen.getByRole("tab", { name: "运行中" })).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("failed");
    await user.keyboard("{ArrowRight}");
    expect(onChange).toHaveBeenLastCalledWith("all");
    await user.keyboard("{End}");
    expect(onChange).toHaveBeenLastCalledWith("failed");
    await user.keyboard("{Home}");
    expect(onChange).toHaveBeenLastCalledWith("all");
    await user.keyboard("{ArrowLeft}");
    expect(onChange).toHaveBeenLastCalledWith("failed");
  });
});
