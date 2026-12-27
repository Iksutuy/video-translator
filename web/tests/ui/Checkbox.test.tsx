import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Checkbox } from "../../src/components/ui/Checkbox";

describe("Checkbox", () => {
  it("toggles via the label and calls onChange", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<Checkbox label="JSON 模式" helperText="要求模型输出严格 JSON" onChange={onChange} />);
    const checkbox = screen.getByRole("checkbox", { name: /JSON 模式/ });
    expect(checkbox).not.toBeChecked();
    expect(checkbox).toHaveAccessibleDescription("要求模型输出严格 JSON");
    await user.click(screen.getByText("JSON 模式"));
    expect(checkbox).toBeChecked();
    expect(onChange).toHaveBeenCalledTimes(1);
  });

  it("supports controlled usage and disabled state", async () => {
    const user = userEvent.setup();
    function Controlled() {
      const [checked, setChecked] = useState(true);
      return <Checkbox label="路径风格访问" checked={checked} onChange={(event) => setChecked(event.target.checked)} />;
    }
    const { unmount } = render(<Controlled />);
    const checkbox = screen.getByRole("checkbox", { name: "路径风格访问" });
    expect(checkbox).toBeChecked();
    await user.click(checkbox);
    expect(checkbox).not.toBeChecked();
    unmount();

    render(<Checkbox label="禁用选项" disabled />);
    expect(screen.getByRole("checkbox", { name: "禁用选项" })).toBeDisabled();
  });
});
