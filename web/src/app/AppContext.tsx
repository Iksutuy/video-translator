import { createContext, useContext } from "react";

import type { OptionsResponse } from "../api/types";

/** Shared app-level data available to pages and the shell. */
export interface AppContextValue {
  /** Frozen `/api/v1/options` contract (single source for languages, modes, defaults, capabilities). */
  options: OptionsResponse;
  /** Re-fetch `/options` (used after settings changes / login). */
  refreshOptions: () => Promise<void>;
  /** Re-fetch `/environment/preflight` after environment changes (optional in tests). */
  refreshPreflight?: () => Promise<void>;
  /** Clear the session and return the app to the login screen. */
  logout: () => Promise<void>;
}

export const AppContext = createContext<AppContextValue | null>(null);

/**
 * Access app-level options and auth actions. Must be used inside the provider
 * rendered by the authenticated app shell.
 *
 * @returns Options, `refreshOptions`, optional `refreshPreflight` and `logout`.
 * @throws Error when used outside the app provider.
 */
export function useApp(): AppContextValue {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error("useApp must be used within the AppContext provider");
  }
  return context;
}
