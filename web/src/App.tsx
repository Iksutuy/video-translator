import { useCallback, useEffect, useMemo, useState } from "react";
import { Route, Routes } from "react-router-dom";

import { ApiError, api, getErrorMessage, setUnauthorizedHandler } from "./api/client";
import type { OptionsResponse } from "./api/types";
import { AppContext, type AppContextValue } from "./app/AppContext";
import { AppShell } from "./components/AppShell";
import { ErrorNotice, LoadingState } from "./components/Feedback";
import { Button } from "./components/ui/Button";
import { ToastProvider } from "./components/ui/Toast";
import { ThemeProvider } from "./hooks/useTheme";
import { History } from "./pages/History";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { NotFound } from "./pages/NotFound";
import { Settings } from "./pages/Settings";
import { TaskDetail } from "./pages/TaskDetail";

type GateState = "loading" | "login" | "error" | "ready";

/**
 * Auth + data gate:
 * 1. `GET /auth/status` — show the login screen when auth is enabled and the
 *    session is missing.
 * 2. `GET /options` — load the frozen options/capabilities contract.
 * Any later HTTP 401 (via the API client's unauthorized hook) drops back to the
 * login screen and clears cached options.
 */
function AppRoot(): React.JSX.Element {
  const [gate, setGate] = useState<GateState>("loading");
  const [options, setOptions] = useState<OptionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const bootstrap = useCallback(async () => {
    setGate("loading");
    setError(null);
    try {
      const status = await api.authStatus();
      if (status.auth_enabled && !status.authenticated) {
        setGate("login");
        return;
      }
      const response = await api.getOptions();
      setOptions(response);
      setGate("ready");
    } catch (bootstrapError) {
      if (bootstrapError instanceof ApiError && bootstrapError.status === 401) {
        setGate("login");
        return;
      }
      setError(getErrorMessage(bootstrapError));
      setGate("error");
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setOptions(null);
      setGate("login");
    });
    void bootstrap();
    return () => setUnauthorizedHandler(null);
  }, [bootstrap]);

  const refreshOptions = useCallback(async () => {
    const response = await api.getOptions();
    setOptions(response);
  }, []);

  const logout = useCallback(async () => {
    await api.logout();
    setOptions(null);
    setGate("login");
  }, []);

  const contextValue = useMemo<AppContextValue | null>(
    () => (options ? { options, refreshOptions, logout } : null),
    [options, refreshOptions, logout],
  );

  if (gate === "loading") {
    return (
      <main className="mx-auto flex min-h-dvh w-full max-w-2xl flex-col justify-center px-4">
        <LoadingState label="正在连接译制台服务…" />
      </main>
    );
  }

  if (gate === "login") {
    return <Login onSuccess={() => void bootstrap()} />;
  }

  if (gate === "error" || !contextValue) {
    return (
      <main className="mx-auto flex min-h-dvh w-full max-w-2xl flex-col justify-center gap-4 px-4">
        <ErrorNotice
          title="无法连接译制台"
          message={error ?? "服务暂时不可用"}
          hint="请确认已在项目目录运行 vidtrans serve，然后重试。"
          action={<Button onClick={() => void bootstrap()}>重试</Button>}
        />
      </main>
    );
  }

  return (
    <AppContext.Provider value={contextValue}>
      <AppShell>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/tasks/:id" element={<TaskDetail />} />
          <Route path="/history" element={<History />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </AppShell>
    </AppContext.Provider>
  );
}

/**
 * Root application component: theme + toast providers, auth gate, app shell and
 * client-side routes (`/`, `/tasks/:id`, `/history`, `/settings`). The backend
 * serves `web/dist/index.html` for every non-API path, so plain BrowserRouter
 * deep links work in production.
 */
export function App(): React.JSX.Element {
  return (
    <ThemeProvider>
      <ToastProvider>
        <AppRoot />
      </ToastProvider>
    </ThemeProvider>
  );
}
