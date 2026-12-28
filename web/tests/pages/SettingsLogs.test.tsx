import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  makeDiagnosticLogContent,
  makeDiagnosticLogs,
  makeOptions,
  makeSettings,
  mockJson,
  requestInfo,
  stubFetch,
  withBootstrap,
} from "../fixtures";
import { renderApp } from "../test-utils";

describe("Settings logs tab", () => {
  it("lists log files, loads the selected tail into a pre, downloads and refreshes", async () => {
    const logs = makeDiagnosticLogs();
    const logRequests: Array<{ path: string; tail: string | null }> = [];
    let listGets = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/diagnostics/logs" && method === "GET") {
          listGets += 1;
          return mockJson(logs);
        }
        if (path.startsWith("/api/v1/diagnostics/logs/") && method === "GET") {
          const name = path.slice("/api/v1/diagnostics/logs/".length);
          logRequests.push({ path, tail: search.get("tail") });
          return mockJson(
            makeDiagnosticLogContent(name, {
              lines: [`line one of ${name}`, `line two of ${name}`],
              total_lines: 12,
              truncated: true,
            }),
          );
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=logs");
    const firstFile = await screen.findByRole("button", { name: /^app\.jsonl，/ });
    expect(screen.getByRole("button", { name: /^app\.jsonl\.1，/ })).toBeInTheDocument();
    expect(screen.getByText(/\/data\/logs/)).toBeInTheDocument();

    // First file is selected automatically, with tail=500.
    const pre = (await screen.findByText(/line one of app\.jsonl/)).closest("pre");
    expect(pre?.tagName).toBe("PRE");
    expect(pre).toHaveTextContent("line one of app.jsonl");
    expect(pre).toHaveTextContent("line two of app.jsonl");
    expect(logRequests[0]).toEqual({ path: "/api/v1/diagnostics/logs/app.jsonl", tail: "500" });
    expect(screen.getByText(/共 12 行/)).toBeInTheDocument();
    expect(screen.getByText(/仅显示最后 2 行/)).toBeInTheDocument();

    const downloadLink = screen.getByRole("link", { name: /下载/ });
    expect(downloadLink).toHaveAttribute("href", "/api/v1/diagnostics/logs/app.jsonl/download");

    // Selecting another file loads its content and updates the download link.
    await user.click(screen.getByRole("button", { name: /^app\.jsonl\.1，/ }));
    await waitFor(() => expect(logRequests).toHaveLength(2));
    expect(logRequests[1]).toEqual({ path: "/api/v1/diagnostics/logs/app.jsonl.1", tail: "500" });
    expect(await screen.findByText(/line one of app\.jsonl\.1/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /下载/ })).toHaveAttribute(
      "href",
      "/api/v1/diagnostics/logs/app.jsonl.1/download",
    );
    expect(firstFile).toBeInTheDocument();

    // Refresh reloads both the file list and the selected content.
    const beforeRefreshLogs = logRequests.length;
    await user.click(screen.getByRole("button", { name: /刷新/ }));
    await waitFor(() => expect(listGets).toBe(2));
    await waitFor(() => expect(logRequests.length).toBeGreaterThan(beforeRefreshLogs));
  });

  it("shows a list error with retry and a content error without losing the file list", async () => {
    let listAttempts = 0;
    let contentAttempts = 0;
    const logs = makeDiagnosticLogs();
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/diagnostics/logs" && method === "GET") {
          listAttempts += 1;
          if (listAttempts === 1) {
            return mockJson({ code: "internal_error", message: "日志目录不可读" }, 500);
          }
          return mockJson(logs);
        }
        if (path.startsWith("/api/v1/diagnostics/logs/") && method === "GET") {
          contentAttempts += 1;
          if (path.endsWith("/app.jsonl") && contentAttempts === 1) {
            return mockJson({ code: "internal_error", message: "日志读取失败" }, 500);
          }
          const name = path.slice("/api/v1/diagnostics/logs/".length);
          return mockJson(makeDiagnosticLogContent(name, { lines: [`content of ${name}`], total_lines: 1 }));
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/settings?tab=logs");
    expect(await screen.findByText("无法读取日志列表")).toBeInTheDocument();
    expect(screen.getByText("日志目录不可读")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByRole("button", { name: /^app\.jsonl，/ })).toBeInTheDocument();
    expect(await screen.findByText("日志读取失败")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^app\.jsonl\.1，/ }));
    expect(await screen.findByText("content of app.jsonl.1")).toBeInTheDocument();
    const pre = screen.getByText("content of app.jsonl.1").closest("pre");
    expect(within(pre as HTMLElement).getByText("content of app.jsonl.1")).toBeInTheDocument();
  });
});
