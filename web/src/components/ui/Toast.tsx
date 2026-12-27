import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { cn } from "../../lib/cn";
import { CheckIcon, CloseIcon, InfoIcon, WarningIcon } from "../icons";
import { IconButton } from "./IconButton";

/** Toast visual tones. Errors never auto-dismiss. */
export type ToastTone = "info" | "success" | "error";

/** Options accepted by `toast(message, options)`. */
export interface ToastOptions {
  tone?: ToastTone;
  /** Optional bold headline shown above the message. */
  title?: string;
  /** Auto-dismiss delay for non-error toasts (default 5000ms). */
  durationMs?: number;
}

interface ToastRecord {
  id: number;
  message: string;
  tone: ToastTone;
  title?: string;
}

/** Value exposed by {@link useToast}. */
export interface ToastContextValue {
  /** Show a toast and return its id. */
  toast: (message: string, options?: ToastOptions) => number;
  /** Dismiss a toast by id. */
  dismiss: (id: number) => void;
}

/** Auto-dismiss delay for non-error toasts. */
export const DEFAULT_TOAST_DURATION_MS = 5000;

export const ToastContext = createContext<ToastContextValue | null>(null);

const TONE_CLASSES: Record<ToastTone, string> = {
  info: "border-pop-line bg-inverse-surface text-inverse-on-surface",
  success: "border-pop-line bg-success-container text-on-success-container",
  error: "border-pop-line bg-error-container text-on-error-container",
};

function ToastIcon({ tone }: { tone: ToastTone }): React.JSX.Element {
  if (tone === "success") {
    return <CheckIcon className="size-5" />;
  }
  if (tone === "error") {
    return <WarningIcon className="size-5" />;
  }
  return <InfoIcon className="size-5" />;
}

/**
 * Toast provider and live region. Info/success toasts auto-dismiss (5s default)
 * and use `role="status"`; error toasts stay until dismissed and use
 * `role="alert"`. The close button keeps a 44×44 target.
 */
export function ToastProvider({ children }: { children: ReactNode }): React.JSX.Element {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const nextIdRef = useRef(1);
  const timersRef = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
    setToasts((current) => current.filter((item) => item.id !== id));
  }, []);

  const toast = useCallback((message: string, options?: ToastOptions): number => {
    const id = nextIdRef.current;
    nextIdRef.current += 1;
    const tone = options?.tone ?? "info";
    setToasts((current) => [...current, { id, message, tone, title: options?.title }]);
    if (tone !== "error") {
      const duration = options?.durationMs ?? DEFAULT_TOAST_DURATION_MS;
      const timer = setTimeout(() => {
        timersRef.current.delete(id);
        setToasts((current) => current.filter((item) => item.id !== id));
      }, duration);
      timersRef.current.set(id, timer);
    }
    return id;
  }, []);

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      timers.forEach((timer) => clearTimeout(timer));
      timers.clear();
    };
  }, []);

  const value = useMemo<ToastContextValue>(() => ({ toast, dismiss }), [toast, dismiss]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-20 z-50 flex flex-col items-center gap-2 px-4 md:bottom-6 md:items-end md:px-6">
        {toasts.map((item) => (
          <div
            key={item.id}
            role={item.tone === "error" ? "alert" : "status"}
            aria-atomic="true"
            className={cn(
              "pointer-events-auto flex w-full max-w-sm items-start gap-3 rounded-card border-2 p-4 shadow-pop-card",
              TONE_CLASSES[item.tone],
            )}
          >
            <span aria-hidden="true" className="mt-0.5 shrink-0">
              <ToastIcon tone={item.tone} />
            </span>
            <div className="min-w-0 flex-1">
              {item.title ? <p className="font-semibold">{item.title}</p> : null}
              <p className="break-words text-pop-label leading-pop-normal">{item.message}</p>
            </div>
            <IconButton label="关闭通知" variant="ghost" onClick={() => dismiss(item.id)}>
              <CloseIcon className="size-4" />
            </IconButton>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

/**
 * Access the toast API. Must be called inside {@link ToastProvider}.
 *
 * @returns `toast` and `dismiss` functions.
 * @throws Error when used outside a ToastProvider.
 */
export function useToast(): ToastContextValue {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error("useToast must be used within a ToastProvider");
  }
  return context;
}
