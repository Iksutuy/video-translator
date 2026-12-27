import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { AppContext } from "../../src/app/AppContext";
import { AppShell } from "../../src/components/AppShell";
import { ToastProvider } from "../../src/components/ui/Toast";
import { ThemeProvider } from "../../src/hooks/useTheme";
import { makeOptions } from "../fixtures";

function renderShell(options = makeOptions(), logout = vi.fn(async () => undefined)) {
  const refreshOptions = vi.fn(async () => undefined);
  render(
    <MemoryRouter>
      <ThemeProvider>
        <ToastProvider>
          <AppContext.Provider value={{ options, refreshOptions, logout }}>
            <AppShell>
              <h1>页面内容</h1>
            </AppShell>
          </AppContext.Provider>
        </ToastProvider>
      </ThemeProvider>
    </MemoryRouter>,
  );
  return { logout, refreshOptions };
}

describe("AppShell", () => {
  it("renders the skip link, header nav, mobile bottom tabs and main region", () => {
    renderShell();
    expect(screen.getByRole("link", { name: "跳到主要内容" })).toHaveAttribute("href", "#main");
    expect(screen.getByRole("main")).toHaveAttribute("id", "main");
    expect(screen.getByRole("heading", { name: "页面内容" })).toBeInTheDocument();

    const topNav = screen.getByRole("navigation", { name: "主导航" });
    expect(topNav).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "译制台首页" })).toHaveAttribute("href", "/");

    const bottomNav = screen.getByRole("navigation", { name: "底部导航" });
    expect(bottomNav).toBeInTheDocument();
    for (const name of ["译制台", "任务", "设置"]) {
      const links = screen.getAllByRole("link", { name: new RegExp(`^${name}$`) });
      expect(links.length).toBeGreaterThanOrEqual(1);
    }
    for (const link of screen.getAllByRole("link", { name: "任务" })) {
      expect(link).toHaveAttribute("href", "/history");
    }
    for (const link of screen.getAllByRole("link", { name: "设置" })) {
      expect(link).toHaveAttribute("href", "/settings");
    }
  });

  it("shows compact capability badges with accessible state labels", () => {
    renderShell();
    const capabilities = screen.getByRole("list", { name: "能力状态" });
    expect(capabilities).toBeInTheDocument();
    expect(screen.getByLabelText("云翻译已配置")).toBeInTheDocument();
    expect(screen.getByLabelText("云 ASR 已配置")).toBeInTheDocument();
    expect(screen.getByLabelText("本地 GPU 未检测到")).toBeInTheDocument();
    expect(screen.getByText("云翻译")).toBeInTheDocument();
    expect(screen.getByText("GPU")).toBeInTheDocument();
  });

  it("always renders the theme toggle and only offers logout when auth is enabled", async () => {
    const user = userEvent.setup();
    renderShell();
    expect(screen.getByRole("button", { name: /切换到.*主题/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "退出登录" })).not.toBeInTheDocument();

    cleanup();
    const { logout } = renderShell(
      makeOptions({ capabilities: { ...makeOptions().capabilities, auth_enabled: true } }),
    );
    const logoutButton = screen.getByRole("button", { name: "退出登录" });
    await user.click(logoutButton);
    expect(logout).toHaveBeenCalledTimes(1);
  });
});
