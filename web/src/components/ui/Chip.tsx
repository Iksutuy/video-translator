import type { HTMLAttributes, ReactNode } from "react";

import type { TaskStatus } from "../../api/types";
import { cn } from "../../lib/cn";
import { TASK_STATUS_LABELS } from "../../lib/status";
import { CheckIcon, ClockIcon, PauseIcon, SpinnerIcon, WarningIcon } from "../icons";

/** Colour tones available to {@link Chip}. Semantics follow the Pop Material status map. */
export type ChipTone =
  | "neutral"
  | "primary"
  | "secondary"
  | "tertiary"
  | "success"
  | "warning"
  | "error"
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "pink"
  | "cyan"
  | "yellow"
  | "red";

/** Props for {@link Chip}. */
export interface ChipProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: ChipTone;
  /** Decorative icon rendered before the text. */
  icon?: ReactNode;
}

const TONE_CLASSES: Record<ChipTone, string> = {
  neutral: "border-pop-line bg-surface-container-high text-on-surface",
  primary: "border-pop-line bg-primary-container text-on-primary-container",
  secondary: "border-pop-line bg-secondary-container text-on-secondary-container",
  tertiary: "border-pop-line bg-tertiary-container text-on-tertiary-container",
  success: "border-pop-line bg-success-container text-on-success-container",
  warning: "border-pop-line bg-warning-container text-on-warning-container",
  error: "border-pop-line bg-error-container text-on-error-container",
  queued: "border-pop-line bg-secondary-container text-on-secondary-container",
  running: "border-pop-line bg-tertiary-container text-on-tertiary-container",
  succeeded: "border-pop-line bg-success-container text-on-success-container",
  failed: "border-pop-line bg-error-container text-on-error-container",
  cancelled: "border-pop-line bg-surface-container-high text-on-surface-variant",
  pink: "border-pop-ink bg-pop-pink text-on-pop-pink",
  cyan: "border-pop-ink bg-pop-cyan text-on-pop-cyan",
  yellow: "border-pop-ink bg-pop-yellow text-on-pop-yellow",
  red: "border-pop-ink bg-pop-red text-on-pop-red",
};

/**
 * Pill chip / badge with an ink border. Pop tones always use the ink text
 * colour (`on-pop-*`); status tones use the M3 role pairs.
 */
export function Chip({ tone = "neutral", icon, children, className, ...rest }: ChipProps): React.JSX.Element {
  return (
    <span
      className={cn(
        "inline-flex min-h-8 items-center gap-1.5 rounded-pill border-2 px-3 py-1 text-pop-label font-semibold leading-pop-tight",
        TONE_CLASSES[tone],
        className,
      )}
      {...rest}
    >
      {icon ? <span aria-hidden="true" className="inline-flex items-center">{icon}</span> : null}
      <span>{children}</span>
    </span>
  );
}

const STATUS_ICON_CLASSES = "size-3.5";

/**
 * Build the status icon (decorative). Colour is never the only signal: the
 * chip also renders the status label text.
 */
function StatusIcon({ status }: { status: TaskStatus }): React.JSX.Element {
  switch (status) {
    case "queued":
      return <ClockIcon className={STATUS_ICON_CLASSES} />;
    case "running":
      return <SpinnerIcon className={cn(STATUS_ICON_CLASSES, "motion-safe:animate-spin")} />;
    case "succeeded":
      return <CheckIcon className={STATUS_ICON_CLASSES} />;
    case "failed":
      return <WarningIcon className={STATUS_ICON_CLASSES} />;
    case "cancelled":
      return <PauseIcon className={STATUS_ICON_CLASSES} />;
  }
}

/**
 * Status chip for a task: maps queued / running / succeeded / failed /
 * cancelled to their M3 role pair, adds a matching icon and always shows the
 * status text.
 */
export function StatusChip({ status, className }: { status: TaskStatus; className?: string }): React.JSX.Element {
  return (
    <Chip tone={status} icon={<StatusIcon status={status} />} className={className}>
      {TASK_STATUS_LABELS[status]}
    </Chip>
  );
}
