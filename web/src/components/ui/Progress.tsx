import { cn } from "../../lib/cn";

/** Props for {@link Progress}. */
export interface ProgressProps {
  /** Progress percentage (0–100); values outside the range are clamped. */
  value: number;
  /** Visible label and default accessible name. */
  label?: string;
  /** Show the rounded percentage next to the label. */
  showValue?: boolean;
  /** Animate stripes while work is in progress; omit in terminal states. */
  active?: boolean;
  tone?: "primary" | "success" | "error";
  size?: "sm" | "md";
  className?: string;
}

const TONE_CLASSES: Record<NonNullable<ProgressProps["tone"]>, string> = {
  primary: "bg-primary",
  success: "bg-success",
  error: "bg-error",
};

/**
 * Linear progress bar with `role="progressbar"` semantics. The fill can show
 * animated stripes (disabled automatically under `prefers-reduced-motion`).
 */
export function Progress({
  value,
  label,
  showValue = true,
  active = false,
  tone = "primary",
  size = "md",
  className,
}: ProgressProps): React.JSX.Element {
  const clamped = Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : 0;
  const rounded = Math.round(clamped);
  return (
    <div className={cn("flex w-full flex-col gap-1.5", className)}>
      {label || showValue ? (
        <div className="flex items-baseline justify-between gap-3">
          {label ? <span className="text-pop-label font-semibold text-on-surface">{label}</span> : <span />}
          {showValue ? <span className="font-pop-display text-pop-label text-on-surface">{rounded}%</span> : null}
        </div>
      ) : null}
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={rounded}
        aria-valuetext={`${rounded}%`}
        aria-label={label ?? "进度"}
        className={cn(
          "relative w-full overflow-hidden rounded-pill border-2 border-pop-line bg-surface-container-high",
          size === "sm" ? "h-3" : "h-4",
        )}
      >
        <div
          className={cn(
            "relative h-full overflow-hidden rounded-pill transition-all",
            TONE_CLASSES[tone],
            active && "pop-stripes-overlay pop-stripes-active",
          )}
          style={{ width: `${clamped}%` }}
          data-testid="progress-fill"
        />
      </div>
    </div>
  );
}
