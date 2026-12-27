import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

/** User-selected theme mode. `system` follows `prefers-color-scheme`. */
export type ThemePreference = "system" | "light" | "dark";

/** Theme actually applied to the document. */
export type ResolvedTheme = "light" | "dark";

/** localStorage key used to persist the preference. */
export const THEME_STORAGE_KEY = "vidtrans.theme";

/** Media query that mirrors the CSS `prefers-color-scheme: dark` fallback. */
export const DARK_MEDIA_QUERY = "(prefers-color-scheme: dark)";

export interface ThemeContextValue {
  /** Stored preference (`system` by default). */
  preference: ThemePreference;
  /** Concrete theme currently applied. */
  resolved: ResolvedTheme;
  /** Alias of `resolved` for consumers that expect a `theme` field. */
  theme: ResolvedTheme;
  /** Persist and apply a new preference. */
  setPreference: (preference: ThemePreference) => void;
  /** Persist and apply an explicit light/dark theme. */
  setTheme: (theme: ResolvedTheme) => void;
  /** Flip between explicit light and dark themes. */
  toggle: () => void;
  /** Alias of `toggle`. */
  toggleTheme: () => void;
}

export const ThemeContext = createContext<ThemeContextValue | null>(null);

/**
 * Read the persisted theme preference from localStorage.
 *
 * @returns Stored preference, or `system` when absent/invalid/unavailable.
 */
export function readStoredPreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === "light" || stored === "dark" || stored === "system") {
      return stored;
    }
  } catch {
    /* storage unavailable (private mode / tests) */
  }
  return "system";
}

/**
 * Resolve the effective theme from the preference and the current system theme.
 *
 * @param preference Stored preference.
 * @param systemTheme Current `prefers-color-scheme` result.
 * @returns `light` or `dark`.
 */
export function resolveTheme(preference: ThemePreference, systemTheme: ResolvedTheme): ResolvedTheme {
  return preference === "system" ? systemTheme : preference;
}

/**
 * Apply a preference to the root element.
 *
 * Explicit light/dark set `data-theme` so `[data-theme=...]` rules override the
 * dark media query; `system` removes the attribute so the media fallback works.
 *
 * @param preference Preference to apply.
 */
export function applyThemePreference(preference: ThemePreference): void {
  const root = document.documentElement;
  if (preference === "system") {
    root.removeAttribute("data-theme");
  } else {
    root.setAttribute("data-theme", preference);
  }
}

/** Safely read the current system colour scheme (false when matchMedia is missing). */
function readSystemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return "light";
  }
  try {
    return window.matchMedia(DARK_MEDIA_QUERY).matches ? "dark" : "light";
  } catch {
    return "light";
  }
}

/**
 * Theme provider: persists the preference, applies it to `<html>` and keeps
 * `system` mode in sync with the OS colour scheme.
 *
 * @param props.children React subtree that may call {@link useTheme}.
 */
export function ThemeProvider({ children }: { children: ReactNode }): React.JSX.Element {
  const [preference, setPreferenceState] = useState<ThemePreference>(() => readStoredPreference());
  const [systemTheme, setSystemTheme] = useState<ResolvedTheme>(() => readSystemTheme());

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    let query: MediaQueryList;
    try {
      query = window.matchMedia(DARK_MEDIA_QUERY);
    } catch {
      return;
    }
    const handleChange = (event: MediaQueryListEvent) => {
      setSystemTheme(event.matches ? "dark" : "light");
    };
    if (typeof query.addEventListener === "function") {
      query.addEventListener("change", handleChange);
      return () => query.removeEventListener("change", handleChange);
    }
    // Older Safari fallback.
    if (typeof query.addListener === "function") {
      query.addListener(handleChange);
      return () => query.removeListener(handleChange);
    }
    return undefined;
  }, []);

  const resolved = resolveTheme(preference, systemTheme);

  useEffect(() => {
    applyThemePreference(preference);
  }, [preference]);

  const setPreference = useCallback((next: ThemePreference) => {
    setPreferenceState(next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      /* storage unavailable: keep the in-memory preference */
    }
  }, []);

  const toggle = useCallback(() => {
    setPreference(resolved === "dark" ? "light" : "dark");
  }, [resolved, setPreference]);

  const setTheme = useCallback((theme: ResolvedTheme) => setPreference(theme), [setPreference]);

  const value = useMemo<ThemeContextValue>(
    () => ({ preference, resolved, theme: resolved, setPreference, setTheme, toggle, toggleTheme: toggle }),
    [preference, resolved, setPreference, setTheme, toggle],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

/**
 * Access the active theme context. Must be called inside {@link ThemeProvider}.
 *
 * @returns Theme preference, resolved theme and mutators.
 * @throws Error when used outside a ThemeProvider.
 */
export function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error("useTheme must be used within a ThemeProvider");
  }
  return context;
}
