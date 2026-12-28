import { screen, within } from "@testing-library/react";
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
import { renderAppWithLocation } from "../test-utils";

describe("Settings tabs", () => {
  it("selects the tab from ?tab= and writes the query param when switching", async () => {
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        if (path === "/api/v1/diagnostics/logs" && method === "GET") {
          return mockJson(makeDiagnosticLogs());
        }
        if (path === "/api/v1/diagnostics/logs/app.jsonl" && method === "GET") {
          return mockJson(makeDiagnosticLogContent("app.jsonl"));
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/settings?tab=logs");
    expect(await screen.findByRole("tab", { name: "日志与诊断" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("button", { name: /^app\.jsonl，/ })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/settings?tab=logs");

    await user.click(screen.getByRole("tab", { name: "外观与账户" }));
    expect(await screen.findByRole("heading", { name: "外观与账户" })).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/settings?tab=general");
    expect(screen.getByRole("tab", { name: "外观与账户" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("tab", { name: "LLM" })).not.toBeInTheDocument();
  });

  it("falls back to the models tab for missing or unknown ?tab= values", async () => {
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        return undefined;
      }),
    );
    const first = renderAppWithLocation("/settings?tab=does-not-exist");
    expect(await screen.findByRole("tab", { name: "模型服务" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "云翻译（LLM）" })).toBeInTheDocument();
    first.unmount();

    renderAppWithLocation("/settings");
    expect(await screen.findByRole("tab", { name: "模型服务" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "云翻译（LLM）" })).toBeInTheDocument();
  });

  it("switches model sub-tabs and keeps unsaved drafts across top-level tabs", async () => {
    stubFetch(
      withBootstrap(makeOptions(), (url, init) => {
        const { path, method } = requestInfo(url, init);
        if (path === "/api/v1/settings" && method === "GET") {
          return mockJson(makeSettings());
        }
        return undefined;
      }),
    );
    const { user } = renderAppWithLocation("/settings?tab=models");
    const llm = await screen.findByRole("region", { name: "云翻译（LLM）" });
    const baseUrl = within(llm).getByLabelText("Base URL");
    await user.clear(baseUrl);
    await user.type(baseUrl, "https://draft.example.test/v1");

    await user.click(screen.getByRole("tab", { name: "云 ASR" }));
    expect(await screen.findByRole("region", { name: "云 ASR" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "云翻译（LLM）" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "云 TTS" }));
    expect(await screen.findByRole("region", { name: "云 TTS" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "下载与上传" }));
    expect(await screen.findByRole("region", { name: "上传" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Cookie" })).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "模型服务" }));
    await user.click(screen.getByRole("tab", { name: "LLM" }));
    const llmAgain = await screen.findByRole("region", { name: "云翻译（LLM）" });
    expect(within(llmAgain).getByLabelText("Base URL")).toHaveValue("https://draft.example.test/v1");
  });
});
