import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { Dialog } from "../../src/components/ui/Dialog";

function DialogHarness() {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        打开对话框
      </button>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="删除 Cookie"
        description="删除后需要重新上传"
        footer={
          <>
            <button type="button" onClick={() => setOpen(false)}>
              取消
            </button>
            <button type="button" onClick={() => setOpen(false)}>
              确认删除
            </button>
          </>
        }
      >
        <p>对话框正文</p>
      </Dialog>
    </div>
  );
}

describe("Dialog", () => {
  it("renders nothing while closed", () => {
    render(<Dialog open={false} onClose={() => undefined} title="隐藏" />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("opens as a modal with title/description, focuses the panel and traps Tab", async () => {
    const user = userEvent.setup();
    render(<DialogHarness />);
    await user.click(screen.getByRole("button", { name: "打开对话框" }));
    const dialog = screen.getByRole("dialog", { name: "删除 Cookie" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAccessibleDescription("删除后需要重新上传");
    expect(dialog).toHaveFocus();

    // First Tab lands on the close button, then footer buttons, then wraps.
    await user.tab();
    expect(screen.getByRole("button", { name: "关闭对话框" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "取消" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "确认删除" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("button", { name: "关闭对话框" })).toHaveFocus();
    await user.tab({ shift: true });
    expect(screen.getByRole("button", { name: "确认删除" })).toHaveFocus();
  });

  it("closes on Escape and restores focus to the trigger", async () => {
    const user = userEvent.setup();
    render(<DialogHarness />);
    const trigger = screen.getByRole("button", { name: "打开对话框" });
    await user.click(trigger);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("closes when the scrim backdrop is pressed", async () => {
    const user = userEvent.setup();
    render(<DialogHarness />);
    await user.click(screen.getByRole("button", { name: "打开对话框" }));
    fireEvent.mouseDown(screen.getByTestId("dialog-backdrop"));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "打开对话框" })).toHaveFocus();
  });
});
