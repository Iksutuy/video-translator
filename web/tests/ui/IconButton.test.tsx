import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { IconButton } from "../../src/components/ui/IconButton";

describe("IconButton", () => {
  it("uses the label as accessible name and tooltip, and is a 44px target", () => {
    const onClick = vi.fn();
    render(
      <IconButton label="切换到深色主题" onClick={onClick}>
        <svg viewBox="0 0 24 24" />
      </IconButton>,
    );
    const button = screen.getByRole("button", { name: "切换到深色主题" });
    expect(button).toHaveAttribute("title", "切换到深色主题");
    expect(button.className).toContain("size-11");
    expect(button.className).toContain("rounded-full");
    expect(button.className).toContain("border-pop-line");
    expect(button).toHaveAttribute("type", "button");
  });

  it("fires onClick and supports aria-pressed", async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(
      <IconButton label="显示 API Key" aria-pressed onClick={onClick}>
        <svg viewBox="0 0 24 24" />
      </IconButton>,
    );
    const button = screen.getByRole("button", { name: "显示 API Key" });
    expect(button).toHaveAttribute("aria-pressed", "true");
    await user.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("supports the ghost variant without the hard shadow", () => {
    render(
      <IconButton label="关闭" variant="ghost">
        <svg viewBox="0 0 24 24" />
      </IconButton>,
    );
    const button = screen.getByRole("button", { name: "关闭" });
    expect(button.className).toContain("border-transparent");
    expect(button.className).toContain("shadow-none");
  });
});
