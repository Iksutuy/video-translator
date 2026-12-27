import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Button, buttonClassName, type ButtonVariant } from "../../src/components/ui/Button";

describe("Button", () => {
  it("renders a filled button with ink border, hard shadow and 44px target", () => {
    render(<Button>开始翻译</Button>);
    const button = screen.getByRole("button", { name: "开始翻译" });
    expect(button).toHaveAttribute("type", "button");
    expect(button).toHaveAttribute("data-variant", "filled");
    expect(button.className).toContain("bg-primary");
    expect(button.className).toContain("text-on-primary");
    expect(button.className).toContain("border-pop-line");
    expect(button.className).toContain("shadow-pop");
    expect(button.className).toContain("min-h-11");
    expect(button.className).toContain("rounded-pill");
  });

  it.each<[ButtonVariant, string[]]>([
    ["filled", ["bg-primary", "text-on-primary"]],
    ["tonal", ["bg-primary-container", "text-on-primary-container"]],
    ["outlined", ["bg-surface-container-lowest", "text-on-surface"]],
    ["text", ["bg-transparent", "text-primary", "shadow-none"]],
    ["danger", ["bg-error", "text-on-error"]],
  ])("maps the %s variant to semantic token classes", (variant, expected) => {
    render(<Button variant={variant}>按钮</Button>);
    const button = screen.getByRole("button", { name: "按钮" });
    expect(button).toHaveAttribute("data-variant", variant);
    for (const className of expected) {
      expect(button.className).toContain(className);
    }
  });

  it("calls onClick and can act as a submit button", async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(
      <Button type="submit" onClick={onClick}>
        提交
      </Button>,
    );
    const button = screen.getByRole("button", { name: "提交" });
    expect(button).toHaveAttribute("type", "submit");
    await user.click(button);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  it("does not call onClick while disabled", async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(
      <Button disabled onClick={onClick}>
        禁用
      </Button>,
    );
    const button = screen.getByRole("button", { name: "禁用" });
    expect(button).toBeDisabled();
    await user.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("keeps label width, sets aria-busy and disables while loading", async () => {
    const onClick = vi.fn();
    const user = userEvent.setup();
    render(
      <Button loading onClick={onClick}>
        保存
      </Button>,
    );
    const button = screen.getByRole("button", { name: "保存" });
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("aria-busy", "true");
    const label = screen.getByText("保存");
    expect(label.className).toContain("opacity-0");
    expect(label.className).not.toContain("invisible");
    expect(button).toHaveAccessibleName("保存");
    expect(button.querySelector("svg")).not.toBeNull();
    await user.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("exposes a link-compatible class helper", () => {
    const classes = buttonClassName({ variant: "outlined", size: "lg", block: true, className: "extra" });
    expect(classes).toContain("bg-surface-container-lowest");
    expect(classes).toContain("min-h-12");
    expect(classes).toContain("w-full");
    expect(classes).toContain("extra");
    expect(buttonClassName({ variant: "text" })).not.toContain("hover:shadow-pop-card");
  });
});
