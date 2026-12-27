import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { formatDateHeading, formatDateKey } from "../../src/lib/format";
import { makeOptions, makeTask, mockJson, requestInfo, stubFetch, withBootstrap } from "../fixtures";
import { renderApp } from "../test-utils";

describe("History page", () => {
  it("groups tasks by day, shows status cards and pagination, and filters by status", async () => {
    const day1 = makeTask({
      id: "t1",
      title: "第一天的任务",
      status: "succeeded",
      created_at: "2026-12-27T06:00:00+00:00",
      artifacts: [],
    });
    const day2 = makeTask({
      id: "t2",
      title: "更早的任务",
      status: "failed",
      error_message: "翻译失败",
      created_at: "2026-12-26T08:00:00+00:00",
    });
    const page2 = makeTask({
      id: "t3",
      title: "第二页任务",
      status: "running",
      created_at: "2026-12-20T08:00:00+00:00",
    });
    const seen: Array<{ status: string | null; offset: string | null }> = [];
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/tasks" && method === "GET") {
          seen.push({ status: search.get("status"), offset: search.get("offset") });
          expect(search.get("limit")).toBe("10");
          const status = search.get("status");
          const offset = Number(search.get("offset") ?? "0");
          if (status === "failed") {
            return mockJson({ items: [day2], total: 1, limit: 10, offset: 0 });
          }
          if (offset === 10) {
            return mockJson({ items: [page2], total: 25, limit: 10, offset: 10 });
          }
          return mockJson({ items: [day1, day2], total: 25, limit: 10, offset: 0 });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/history");
    expect(await screen.findByRole("heading", { name: "任务历史" })).toBeInTheDocument();
    expect(await screen.findByText("第一天的任务")).toBeInTheDocument();
    expect(screen.getByText("更早的任务")).toBeInTheDocument();
    expect(screen.getByText("共 25 个任务")).toBeInTheDocument();

    // Date headings are derived from the local day of created_at.
    expect(
      screen.getByRole("heading", { name: formatDateHeading(formatDateKey(day1.created_at)) }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: formatDateHeading(formatDateKey(day2.created_at)) }),
    ).toBeInTheDocument();

    expect(screen.getByRole("link", { name: /查看任务：第一天的任务（已完成）/ })).toHaveAttribute("href", "/tasks/t1");
    expect(screen.getByRole("link", { name: /查看任务：更早的任务（失败）/ })).toHaveAttribute("href", "/tasks/t2");
    expect(screen.getByText("翻译失败")).toBeInTheDocument();
    expect(screen.getByText("第 1 / 3 页 · 共 25 个任务")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "下一页" }));
    expect(await screen.findByText("第二页任务")).toBeInTheDocument();
    expect(screen.getByText("第 2 / 3 页 · 共 25 个任务")).toBeInTheDocument();
    expect(seen.at(-1)).toEqual({ status: null, offset: "10" });

    // Changing the status filter resets pagination to offset 0.
    await user.click(screen.getByRole("tab", { name: "失败" }));
    await waitFor(() => expect(screen.getByText("共 1 个任务")).toBeInTheDocument());
    expect(screen.getByText("更早的任务")).toBeInTheDocument();
    expect(screen.queryByText("第二页任务")).not.toBeInTheDocument();
    expect(screen.queryByText("第一天的任务")).not.toBeInTheDocument();
    expect(seen.at(-1)).toEqual({ status: "failed", offset: "0" });
    expect(screen.getByRole("tabpanel")).toHaveTextContent("更早的任务");
  });

  it("shows an empty state with a CTA when there are no tasks", async () => {
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks" && method === "GET") {
          return mockJson({ items: [], total: 0, limit: 10, offset: 0 });
        }
        return undefined;
      }),
    );
    renderApp("/history");
    expect(await screen.findByText("还没有任务")).toBeInTheDocument();
    const cta = screen.getByRole("link", { name: "去译制台" });
    expect(cta).toHaveAttribute("href", "/");
    expect(screen.queryByText(/第 1 \//)).not.toBeInTheDocument();
  });

  it("shows a retryable error state when the list request fails", async () => {
    let attempts = 0;
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks" && method === "GET") {
          attempts += 1;
          if (attempts === 1) {
            return mockJson({ code: "internal_error", message: "数据库不可用" }, 500);
          }
          return mockJson({ items: [makeTask({ id: "t9", title: "重试后的任务" })], total: 1, limit: 10, offset: 0 });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/history");
    expect(await screen.findByText("无法加载任务列表")).toBeInTheDocument();
    expect(screen.getByText("数据库不可用")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /重试/ }));
    expect(await screen.findByText("重试后的任务")).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it("shows a loading state before the first response resolves", async () => {
    let release: () => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      release = () => resolve(mockJson({ items: [], total: 0, limit: 10, offset: 0 }));
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/tasks" && method === "GET") {
          return pending;
        }
        return undefined;
      }),
    );
    renderApp("/history");
    expect(await screen.findByText("正在加载任务历史…")).toBeInTheDocument();
    release();
    expect(await screen.findByText("还没有任务")).toBeInTheDocument();
  });

  it("hides stale results while a new filter is loading", async () => {
    let releaseFilter: () => void = () => undefined;
    const filterPending = new Promise<Response>((resolve) => {
      releaseFilter = () =>
        resolve(
          mockJson({
            items: [makeTask({ id: "t-failed", title: "失败任务", status: "failed", error_message: "boom" })],
            total: 1,
            limit: 10,
            offset: 0,
          }),
        );
    });
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method, search } = requestInfo(url, init);
        if (path === "/api/v1/tasks" && method === "GET") {
          if (search.get("status") === "failed") {
            return filterPending;
          }
          return mockJson({
            items: [makeTask({ id: "t-all", title: "旧任务", status: "succeeded" })],
            total: 1,
            limit: 10,
            offset: 0,
          });
        }
        return undefined;
      }),
    );
    const { user } = renderApp("/history");
    expect(await screen.findByText("旧任务")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "失败" }));
    await waitFor(() => expect(screen.queryByText("旧任务")).not.toBeInTheDocument());
    expect(screen.getByText("正在加载任务历史…")).toBeInTheDocument();
    releaseFilter();
    expect(await screen.findByText("失败任务")).toBeInTheDocument();
  });
});
