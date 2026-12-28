import { useCallback, useEffect, useMemo, useState } from "react";
import { Route, Routes, useNavigate } from "react-router-dom";

import { ApiError, api, getErrorMessage, setUnauthorizedHandler } from "./api/client";
import type { EnvironmentStatus, OptionsResponse } from "./api/types";
import { AppContext, type AppContextValue } from "./app/AppContext";
import { AppShell } from "./components/AppShell";
import { EnvironmentGate } from "./components/EnvironmentGate";
import { ErrorNotice, LoadingState } from "./components/Feedback";
import { WarningIcon } from "./components/icons";
import { Button } from "./components/ui/Button";
import { ToastProvider } from "./components/ui/Toast";
import { ThemeProvider } from "./hooks/useTheme";
import { failedOptionals } from "./lib/environmentChecks";
import { History } from "./pages/History";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { NotFound } from "./pages/NotFound";
import { Settings } from "./pages/Settings";
import { TaskDetail } from "./pages/TaskDetail";

type GateState = "loading" | "login" | "error" | "preflight" | "ready";

/**
 * Auth + data gate:
 * 1. `GET /auth/status` — show the login screen when auth is enabled and the
 *    session is missing.
 * 2. `GET /options` — load the frozen options/capabilities contract.
 * 3. `GET /environment/preflight` — block on `required_ok === false` with the
 *    environment gate. Request failures are non-blocking (logged to console).
 * Any later HTTP 401 (via the API client's unauthorized hook) drops back to the
 * login screen and clears cached options.
 */
function AppRoot(): React.JSX.Element {
  const navigate = useNavigate();
  const [gate, setGate] = useState<GateState>("loading");
  const [options, setOptions] = useState<OptionsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [preflight, setPreflight] = useState<EnvironmentStatus | null>(null);
  const [rechecking, setRechecking] = useState(false);

  const bootstrap = useCallback(async () => {
    setGate("loading");
    setError(null);
    setPreflight(null);
    try {
      const status = await api.authStatus();
      if (status.auth_enabled && !status.authenticated) {
        setGate("login");
        return;
      }
      // Fetch options and the environment preflight in parallel after auth is resolved.
      const [optionsResult, preflightResult] = await Promise.allSettled([
        api.getOptions(),
        api.getPreflight(),
      ]);
      if (optionsResult.status === "rejected") {
        throw optionsResult.reason;
      }
      setOptions(optionsResult.value);
      if (preflightResult.status === "fulfilled") {
        const result = preflightResult.value;
        setPreflight(result);
        if (result.required_ok === false) {
          setGate("preflight");
          return;
        }
      } else {
        const preflightError = preflightResult.reason;
        if (preflightError instanceof ApiError && preflightError.status === 401) {
          setGate("login");
          return;
        }
        // Preflight is best-effort at startup: never block on request failure.
        console.warn(`环境预检暂不可用：${getErrorMessage(preflightError)}`);
      }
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

  /** Refresh the startup preflight snapshot after environment mutations, bypassing the backend cache. */
  const refreshPreflight = useCallback(async () => {
    try {
      setPreflight(await api.getPreflight(true));
    } catch (preflightError) {
      console.warn(`环境预检暂不可用：${getErrorMessage(preflightError)}`);
    }
  }, []);

  const logout = useCallback(async () => {
    await api.logout();
    setOptions(null);
    setGate("login");
  }, []);

  /** Re-run the preflight from the gate (forced); only `required_ok === false` keeps blocking. */
  const handleRecheck = useCallback(async () => {
    setRechecking(true);
    try {
      const result = await api.getPreflight(true);
      setPreflight(result);
      if (result.required_ok !== false) {
        setGate("ready");
      }
    } catch (recheckError) {
      console.warn(`环境预检暂不可用：${getErrorMessage(recheckError)}`);
      setGate("ready");
    } finally {
      setRechecking(false);
    }
  }, []);

  /** Allow the app and send the user to the environment tab to fix missing tools. */
  const handleGoSettings = useCallback(() => {
    setGate("ready");
    navigate("/settings?tab=environment");
  }, [navigate]);

  const contextValue = useMemo<AppContextValue | null>(
    () => (options ? { options, refreshOptions, refreshPreflight, logout } : null),
    [options, refreshOptions, refreshPreflight, logout],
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

  if (gate === "preflight" && preflight && preflight.required_ok === false) {
    return (
      <EnvironmentGate
        status={preflight}
        rechecking={rechecking}
        onRecheck={() => void handleRecheck()}
        onGoSettings={handleGoSettings}
      />
    );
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

  const optionalFailures = preflight ? failedOptionals(preflight) : [];

  return (
    <AppContext.Provider value={contextValue}>
      <AppShell>
        {optionalFailures.length > 0 ? (
          <div
            role="status"
            className="mb-4 flex items-start gap-2 rounded-field border-2 border-pop-line bg-warning-container p-3 text-on-warning-container"
          >
            <WarningIcon className="mt-0.5 size-5 shrink-0" />
            <p className="text-pop-label leading-pop-normal">
              可选环境检查未通过：{optionalFailures.map((check) => check.label || check.name).join("、")}
              。可在「设置 → 运行环境」查看详情。
            </p>
          </div>
        ) : null}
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
 * Root application component: theme + toast providers, auth gate, startup
 * environment preflight, app shell and client-side routes (`/`, `/tasks/:id`,
 * `/history`, `/settings`). The backend serves `web/dist/index.html` for every
 * non-API path, so plain BrowserRouter deep links work in production.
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
