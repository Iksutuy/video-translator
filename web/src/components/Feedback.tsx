import type { ReactNode } from "react";

import { cn } from "../lib/cn";
import { WarningIcon } from "./icons";
import { Halftone, Starburst } from "./PopDecor";
import { Skeleton } from "./ui/Skeleton";

/**
 * Loading state: screen-reader status text plus three halftone skeleton blocks.
 *
 * @param props.label Announced loading text.
 */
export function LoadingState({ label = "加载中…", className }: { label?: string; className?: string }): React.JSX.Element {
  return (
    <div role="status" aria-live="polite" className={cn("flex w-full flex-col gap-3", className)}>
      <span className="sr-only">{label}</span>
      <Skeleton className="h-8 w-1/2" />
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-4 w-2/3" />
    </div>
  );
}

/**
 * Inline error notice (`role="alert"`) with an icon, the backend message and an
 * optional actionable hint + retry button.
 *
 * @param props.title Short headline.
 * @param props.message Error detail.
 * @param props.hint Next-step guidance.
 * @param props.action Optional action node (e.g. a retry Button).
 */
export function ErrorNotice({
  title,
  message,
  hint,
  action,
  className,
}: {
  title: string;
  message: string;
  hint?: string;
  action?: ReactNode;
  className?: string;
}): React.JSX.Element {
  return (
    <div
      role="alert"
      className={cn(
        "flex items-start gap-3 rounded-card border-2 border-pop-line bg-error-container p-4 text-on-error-container shadow-pop-card",
        className,
      )}
    >
      <WarningIcon className="mt-0.5 size-5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{title}</p>
        <p className="mt-0.5 break-words text-pop-label leading-pop-normal">{message}</p>
        {hint ? <p className="mt-1 text-pop-label leading-pop-normal">{hint}</p> : null}
        {action ? <div className="mt-3">{action}</div> : null}
      </div>
    </div>
  );
}

/**
 * Empty state with a decorative starburst + halftone panel and optional CTA.
 *
 * @param props.title Headline.
 * @param props.description Explanation of what will appear here.
 * @param props.action Optional CTA node.
 */
export function EmptyState({
  title,
  description,
  action,
  className,
}: {
  title: string;
  description: string;
  action?: ReactNode;
  className?: string;
}): React.JSX.Element {
  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-card border-2 border-pop-line bg-surface-container-low p-6 text-center shadow-pop-card sm:p-10",
        className,
      )}
    >
      <Halftone className="pointer-events-none absolute inset-0 opacity-60" />
      <div className="relative mx-auto flex max-w-md flex-col items-center gap-3">
        <Starburst className="size-16 text-pop-yellow" />
        <h2 className="font-pop-display text-pop-title text-on-surface">{title}</h2>
        <p className="text-pop-label leading-pop-normal text-on-surface-variant">{description}</p>
        {action}
      </div>
    </div>
  );
}
