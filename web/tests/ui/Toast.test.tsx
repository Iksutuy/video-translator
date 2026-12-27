import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ToastProvider, useToast } from "../../src/components/ui/Toast";

function ToastHarness() {
  const { toast } = useToast();
  return (
    <div>
      <button type="button" onClick={() => toast("任务已创建", { tone: "success" })}>
        显示成功
      </button>
      <button type="button" onClick={() => toast("保存失败", { tone: "error", title: "出错了" })}>
        显示错误
      </button>
    </div>
  );
}

function renderToasts() {
  return render(
    <ToastProvider>
      <ToastHarness />
    </ToastProvider>,
  );
}

describe("Toast", () => {
  it("shows info/success toasts as status and auto-dismisses after 5s", () => {
    vi.useFakeTimers();
    renderToasts();
    fireEvent.click(screen.getByRole("button", { name: "显示成功" }));
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("任务已创建");
    act(() => {
      vi.advanceTimersByTime(4999);
    });
    expect(screen.getByRole("status")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("keeps error toasts as alerts until dismissed", () => {
    vi.useFakeTimers();
    renderToasts();
    fireEvent.click(screen.getByRole("button", { name: "显示错误" }));
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("出错了");
    expect(alert).toHaveTextContent("保存失败");
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByRole("alert")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "关闭通知" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("throws a helpful error when useToast is used outside the provider", () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(() => render(<ToastHarness />)).toThrow("useToast must be used within a ToastProvider");
    consoleError.mockRestore();
  });
});
