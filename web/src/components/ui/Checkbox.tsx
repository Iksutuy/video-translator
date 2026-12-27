import { useId, type InputHTMLAttributes, type ReactNode } from "react";

import { cn } from "../../lib/cn";

/** Props for {@link Checkbox}. */
export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  /** Label rendered next to the box; the whole row is clickable (≥44×44 target). */
  label: ReactNode;
  /** Optional helper text below the label. */
  helperText?: ReactNode;
}

/**
 * Native checkbox with a ≥44×44 clickable label row. Uses the theme's primary
 * accent colour and inherits the global secondary focus ring.
 */
export function Checkbox({ label, helperText, id, className, disabled, ...rest }: CheckboxProps): React.JSX.Element {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const helperId = helperText ? `${inputId}-helper` : undefined;
  return (
    <label
      htmlFor={inputId}
      className={cn(
        "inline-flex min-h-11 cursor-pointer items-start gap-3 text-pop-body text-on-surface",
        disabled && "cursor-not-allowed opacity-60",
        className,
      )}
    >
      <input
        id={inputId}
        type="checkbox"
        className="mt-1 size-5 shrink-0 cursor-pointer accent-primary disabled:cursor-not-allowed"
        disabled={disabled}
        aria-describedby={helperId}
        {...rest}
      />
      <span className="flex flex-col gap-0.5">
        <span className="font-semibold leading-pop-normal">{label}</span>
        {helperText ? (
          <span id={helperId} className="text-pop-label font-normal text-on-surface-variant">
            {helperText}
          </span>
        ) : null}
      </span>
    </label>
  );
}
