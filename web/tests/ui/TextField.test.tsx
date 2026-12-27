import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { TextField } from "../../src/components/ui/TextField";

function ControlledField(props: {
  helperText?: string;
  maxLength?: number;
  showCount?: boolean;
  required?: boolean;
  multiline?: boolean;
}) {
  const [value, setValue] = useState("");
  return <TextField label="视频链接" value={value} onChange={setValue} {...props} />;
}

describe("TextField", () => {
  it("associates the label, helper text and value", async () => {
    const user = userEvent.setup();
    render(<ControlledField helperText="支持 YouTube 与哔哩哔哩" />);
    const input = screen.getByLabelText("视频链接");
    expect(input).toHaveAccessibleDescription("支持 YouTube 与哔哩哔哩");
    expect(input.className).toContain("border-outline");
    expect(input.className).toContain("rounded-field");
    expect(input.className).toContain("min-h-11");
    await user.type(input, "https://example.test/v");
    expect(input).toHaveValue("https://example.test/v");
  });

  it("renders error state with aria-invalid, warning icon, alert role and linked description", () => {
    render(<TextField label="视频链接" value="" onChange={() => undefined} helperText="帮助" error="链接无效" />);
    const input = screen.getByLabelText("视频链接");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("链接无效");
    expect(input.className).toContain("border-error");
    expect(input.className).not.toContain("border-outline");
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("链接无效");
    expect(alert.querySelector("svg")).not.toBeNull();
    expect(screen.queryByText("帮助")).not.toBeInTheDocument();
  });

  it("supports a multiline textarea with character counter", async () => {
    const user = userEvent.setup();
    render(<ControlledField maxLength={10} showCount multiline />);
    const textarea = screen.getByLabelText("视频链接");
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea).toHaveAttribute("maxlength", "10");
    expect(screen.getByText("0/10")).toBeInTheDocument();
    await user.type(textarea, "abc");
    expect(screen.getByText("3/10")).toBeInTheDocument();
  });

  it("marks required fields in the label and on the control", () => {
    render(<TextField label="目标语言" required value="zh-CN" onChange={() => undefined} />);
    const input = screen.getByLabelText(/目标语言/);
    expect(input).toBeRequired();
    expect(input).toHaveAttribute("aria-required", "true");
    expect(screen.getByText("（必填）")).toBeInTheDocument();
  });

  it("forwards change values as strings and supports the lg size", () => {
    const onChange = vi.fn();
    render(<TextField label="搜索" size="lg" onChange={onChange} />);
    const input = screen.getByLabelText("搜索");
    expect(input.className).toContain("min-h-14");
    fireEvent.change(input, { target: { value: "abc" } });
    expect(onChange).toHaveBeenLastCalledWith("abc");
  });
});
