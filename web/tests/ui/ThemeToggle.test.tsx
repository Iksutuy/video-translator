import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ThemeToggle } from "../../src/components/ThemeToggle";
import {
  THEME_STORAGE_KEY,
  ThemeProvider,
  applyThemePreference,
  readStoredPreference,
  resolveTheme,
  useTheme,
} from "../../src/hooks/useTheme";

/** Stub matchMedia with a controllable dark-mode result and change listeners. */
function stubMatchMedia(initialDark: boolean) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const state = { matches: initialDark };
  const mql = {
    get matches() {
      return state.matches;
    },
    media: "(prefers-color-scheme: dark)",
    onchange: null,
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.add(listener);
    },
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.delete(listener);
    },
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  };
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => mql as unknown as MediaQueryList),
  );
  return {
    emit(dark: boolean) {
      state.matches = dark;
      listeners.forEach((listener) => listener({ matches: dark } as MediaQueryListEvent));
    },
  };
}

function ThemeHarness() {
  const theme = useTheme();
  return (
    <div>
      <ThemeToggle />
      <output data-testid="resolved">{theme.resolved}</output>
      <output data-testid="preference">{theme.preference}</output>
      <button type="button" onClick={() => theme.setPreference("system")}>
        跟随系统
      </button>
    </div>
  );
}

describe("useTheme + ThemeToggle", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.removeAttribute("data-theme");
  });

  it("follows the system dark preference until toggled, then persists explicit light", async () => {
    stubMatchMedia(true);
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("dark");
    expect(screen.getByTestId("preference")).toHaveTextContent("system");
    expect(document.documentElement).not.toHaveAttribute("data-theme");

    const toggle = screen.getByRole("button", { name: "切换到浅色主题" });
    await user.click(toggle);
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
    expect(screen.getByTestId("preference")).toHaveTextContent("light");
    expect(screen.getByRole("button", { name: "切换到深色主题" })).toBeInTheDocument();
  });

  it("persists the explicit theme across remounts even when the system is dark", () => {
    stubMatchMedia(true);
    window.localStorage.setItem(THEME_STORAGE_KEY, "light");
    const { unmount } = render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    unmount();

    document.documentElement.removeAttribute("data-theme");
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
  });

  it("lets an explicit dark preference override a light system setting", () => {
    stubMatchMedia(false);
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("dark");
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  });

  it("reacts to system preference changes while in system mode", () => {
    const media = stubMatchMedia(false);
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
    act(() => {
      media.emit(true);
    });
    expect(screen.getByTestId("resolved")).toHaveTextContent("dark");
    expect(document.documentElement).not.toHaveAttribute("data-theme");
    act(() => {
      media.emit(false);
    });
    expect(screen.getByTestId("resolved")).toHaveTextContent("light");
  });

  it("can switch back to following the system", async () => {
    stubMatchMedia(true);
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    await user.click(screen.getByRole("button", { name: "切换到浅色主题" }));
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    await user.click(screen.getByRole("button", { name: "跟随系统" }));
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("system");
    expect(document.documentElement).not.toHaveAttribute("data-theme");
    expect(screen.getByTestId("resolved")).toHaveTextContent("dark");
  });

  it("exposes pure helpers for preference resolution and application", () => {
    expect(resolveTheme("system", "dark")).toBe("dark");
    expect(resolveTheme("light", "dark")).toBe("light");
    expect(resolveTheme("dark", "light")).toBe("dark");

    applyThemePreference("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    applyThemePreference("system");
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
    applyThemePreference("light");
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");

    window.localStorage.setItem(THEME_STORAGE_KEY, "bogus");
    expect(readStoredPreference()).toBe("system");
  });

  it("keeps the document theme attribute in sync with the stored preference before React mounts", () => {
    // index.html applies an explicit stored theme before first paint.
    window.localStorage.setItem(THEME_STORAGE_KEY, "dark");
    document.documentElement.setAttribute("data-theme", "dark");
    stubMatchMedia(false);
    render(
      <ThemeProvider>
        <ThemeHarness />
      </ThemeProvider>,
    );
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  });
});
