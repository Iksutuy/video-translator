import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { Select } from "../../src/components/ui/Select";

const OPTIONS = [
  { value: "zh-CN", label: "简体中文" },
  { value: "en", label: "English" },
  { value: "ja", label: "日本語" },
  { value: "gpu", label: "本地 GPU（未检测到 CUDA）", disabled: true },
];

function ControlledSelect({ withError = false }: { withError?: boolean }) {
  const [value, setValue] = useState("zh-CN");
  return (
    <Select
      label="目标语言"
      value={value}
      onChange={setValue}
      options={OPTIONS}
      helperText="选择字幕的目标语言"
      error={withError ? "请选择目标语言" : null}
    />
  );
}

describe("Select", () => {
  it("renders options from props and updates the value", async () => {
    const user = userEvent.setup();
    render(<ControlledSelect />);
    const select = screen.getByLabelText("目标语言");
    expect(select).toHaveValue("zh-CN");
    expect(screen.getAllByRole("option")).toHaveLength(4);
    expect(screen.getByRole("option", { name: "本地 GPU（未检测到 CUDA）" })).toBeDisabled();
    expect(select).toHaveAccessibleDescription("选择字幕的目标语言");
    expect(select.className).toContain("border-outline");
    await user.selectOptions(select, "en");
    expect(select).toHaveValue("en");
  });

  it("wires errors through aria-invalid, aria-describedby and an alert", () => {
    render(<ControlledSelect withError />);
    const select = screen.getByLabelText("目标语言");
    expect(select).toHaveAttribute("aria-invalid", "true");
    expect(select).toHaveAccessibleDescription("请选择目标语言");
    expect(select.className).toContain("border-error");
    expect(screen.getByRole("alert")).toHaveTextContent("请选择目标语言");
    expect(screen.queryByText("选择字幕的目标语言")).not.toBeInTheDocument();
  });

  it("renders a disabled placeholder option and supports controlled empty values", () => {
    render(<Select label="上传目标" options={OPTIONS} placeholder="请选择" defaultValue="" onChange={() => undefined} />);
    const placeholder = screen.getByRole("option", { name: "请选择" });
    expect(placeholder).toBeDisabled();
    expect(placeholder).toHaveValue("");
  });
});
