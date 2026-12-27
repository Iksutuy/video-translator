import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { installMockEventSource, makeOptions, mockJson, requestInfo, stubFetch } from "../fixtures";
import { renderApp } from "../test-utils";

describe("Auth gate and Login", () => {
  it("shows the login screen when auth is enabled and no session exists, then bootstraps after login", async () => {
    let authenticated = false;
    installMockEventSource();
    const fetchMock = stubFetch((url, init) => {
      const { path, method, body } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: true, authenticated });
      }
      if (path === "/api/v1/auth/login" && method === "POST") {
        const password = (body as { password: string }).password;
        if (password === "correct-horse") {
          authenticated = true;
          return mockJson({ ok: true });
        }
        return mockJson({ code: "invalid_password", message: "密码错误" }, 401);
      }
      if (path === "/api/v1/options" && method === "GET") {
        if (!authenticated) {
          return mockJson({ code: "unauthorized", message: "请先登录" }, 401);
        }
        return mockJson(makeOptions());
      }
      return undefined;
    });
    const { user } = renderApp("/");

    expect(await screen.findByText("需要登录后继续")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).not.toBeInTheDocument();

    const password = screen.getByLabelText("访问密码");
    await user.type(password, "wrong");
    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("密码错误");
    expect(screen.getByLabelText("访问密码")).toBeInTheDocument();

    await user.clear(password);
    await user.type(password, "correct-horse");
    await user.click(screen.getByRole("button", { name: "登录" }));
    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();

    const authCalls = fetchMock.mock.calls.filter(
      ([input, init]) => requestInfo(input, init).path === "/api/v1/auth/status",
    );
    expect(authCalls.length).toBeGreaterThanOrEqual(2);
    const optionsCalls = fetchMock.mock.calls.filter(
      ([input, init]) => requestInfo(input, init).path === "/api/v1/options",
    );
    expect(optionsCalls.length).toBeGreaterThanOrEqual(1);
  });

  it("drops back to login when any API call returns 401", async () => {
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        return mockJson({ code: "unauthorized", message: "请先登录" }, 401);
      }
      return undefined;
    });
    renderApp("/");
    expect(await screen.findByText("需要登录后继续")).toBeInTheDocument();
    expect(screen.getByLabelText("访问密码")).toBeInTheDocument();
  });

  it("shows a connection error screen when the auth/status request fails and allows retry", async () => {
    let attempts = 0;
    installMockEventSource();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        attempts += 1;
        if (attempts === 1) {
          return mockJson({ code: "internal_error", message: "服务启动中" }, 500);
        }
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        return mockJson(makeOptions());
      }
      return undefined;
    });
    const { user } = renderApp("/");
    expect(await screen.findByText("无法连接译制台")).toBeInTheDocument();
    expect(screen.getByText("服务启动中")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByRole("heading", { name: "粘贴链接，把视频译成你的语言" })).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it("renders a not-found page for unknown client routes inside the shell", async () => {
    installMockEventSource();
    stubFetch((url, init) => {
      const { path, method } = requestInfo(url, init);
      if (path === "/api/v1/auth/status" && method === "GET") {
        return mockJson({ auth_enabled: false, authenticated: true });
      }
      if (path === "/api/v1/options" && method === "GET") {
        return mockJson(makeOptions());
      }
      return undefined;
    });
    renderApp("/no-such-page");
    expect(await screen.findByText("页面不存在")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "返回译制台" })).toHaveAttribute("href", "/");
  });
});
