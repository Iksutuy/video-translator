import type { StageStatus } from "../../api/types";
import { cn } from "../../lib/cn";
import { STAGE_STATUS_LABELS, stageLabel } from "../../lib/status";
import { CheckIcon, ClockIcon, PauseIcon, SpinnerIcon, WarningIcon } from "../icons";
import { Starburst } from "../PopDecor";
import { Progress } from "./Progress";

/** One stage snapshot rendered by {@link Stepper}. */
export interface StepperStep {
  name: string;
  status: StageStatus;
  progress?: number;
  message?: string | null;
}

/** Props for {@link Stepper}. */
export interface StepperProps {
  steps: StepperStep[];
  /** Stage currently highlighted as active (in addition to `running` rows). */
  currentStage?: string | null;
  className?: string;
}

const STICKER_CLASSES: Record<StageStatus, string> = {
  pending: "bg-surface-container-high text-on-surface-variant",
  running: "bg-tertiary-container text-on-tertiary-container",
  succeeded: "bg-success-container text-on-success-container",
  failed: "bg-error-container text-on-error-container",
  skipped: "bg-surface-container text-on-surface-variant",
  cancelled: "bg-surface-container-high text-on-surface-variant",
};

const STATUS_TEXT_CLASSES: Record<StageStatus, string> = {
  pending: "text-on-surface-variant",
  running: "text-tertiary",
  succeeded: "text-success",
  failed: "text-error",
  skipped: "text-on-surface-variant",
  cancelled: "text-on-surface-variant",
};

/** Decorative icon matching a stage status; the status label is always shown as text. */
function StageStatusIcon({ status }: { status: StageStatus }): React.JSX.Element {
  switch (status) {
    case "running":
      return <SpinnerIcon className="size-4 motion-safe:animate-spin" />;
    case "succeeded":
      return <CheckIcon className="size-4" />;
    case "failed":
      return <WarningIcon className="size-4" />;
    case "cancelled":
    case "skipped":
      return <PauseIcon className="size-4" />;
    default:
      return <ClockIcon className="size-4" />;
  }
}

/**
 * Vertical pipeline stepper: numbered ink stickers connected by a line, with a
 * starburst highlight on the active stage. Every row shows its status icon and
 * label text, so state is not conveyed by colour alone.
 */
export function Stepper({ steps, currentStage, className }: StepperProps): React.JSX.Element {
  return (
    <ol role="list" className={cn("flex flex-col", className)}>
      {steps.map((step, index) => {
        const active =
          step.status === "running" || (step.name === currentStage && step.status === "pending");
        const stageProgress =
          typeof step.progress === "number" && Number.isFinite(step.progress)
            ? Math.min(1, Math.max(0, step.progress)) * 100
            : 0;
        return (
          <li
            key={step.name}
            aria-current={active ? "step" : undefined}
            data-stage={step.name}
            data-status={step.status}
            className="relative flex gap-3 pb-4 last:pb-0"
          >
            <div className="relative flex shrink-0 flex-col items-center">
              <span className="relative inline-flex size-10 items-center justify-center">
                {active ? <Starburst className="absolute -inset-1 size-12 text-tertiary" /> : null}
                <span
                  className={cn(
                    "relative inline-flex size-10 items-center justify-center rounded-full border-2 border-pop-line font-pop-display text-pop-label shadow-pop",
                    STICKER_CLASSES[step.status],
                  )}
                >
                  {index + 1}
                </span>
              </span>
              {index < steps.length - 1 ? (
                <span aria-hidden="true" className="mt-1 w-0.5 flex-1 bg-pop-line" />
              ) : null}
            </div>
            <div className="min-w-0 flex-1 pt-1">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-semibold text-on-surface">{stageLabel(step.name)}</span>
                <span
                  className={cn(
                    "inline-flex items-center gap-1 text-pop-label font-semibold",
                    STATUS_TEXT_CLASSES[step.status],
                  )}
                >
                  <StageStatusIcon status={step.status} />
                  {STAGE_STATUS_LABELS[step.status]}
                </span>
              </div>
              {step.message ? <p className="mt-1 break-words text-pop-label text-on-surface-variant">{step.message}</p> : null}
              {step.status === "running" ? (
                <Progress className="mt-2" value={stageProgress} size="sm" showValue={false} active />
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
