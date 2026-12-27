import { useId, type ReactNode, type SelectHTMLAttributes } from "react";

import { cn } from "../../lib/cn";
import { ChevronDownIcon, WarningIcon } from "../icons";

/** One option rendered inside {@link Select}. */
export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

/** Props for {@link Select}. Native `<select>` keeps keyboard and screen-reader support. */
export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "value" | "defaultValue" | "onChange" | "size"> {
  /** Visible label and accessible name. */
  label: string;
  /** Options from `/api/v1/options` (never hardcoded in pages). */
  options: SelectOption[];
  helperText?: ReactNode;
  error?: string | null;
  /** Current value for controlled usage. */
  value?: string;
  /** Initial value for uncontrolled usage. */
  defaultValue?: string;
  /** Called with the selected value on change. */
  onChange?: (value: string) => void;
  /** Optional disabled placeholder option rendered first. */
  placeholder?: string;
  /** Classes applied to the outer wrapper. */
  className?: string;
}

/**
 * Pop Material select: native `<select>` with an outline border, a 44×44
 * minimum target and an ink chevron. Errors are wired through `aria-invalid`
 * and `aria-describedby` with a text + icon message.
 */
export function Select({
  label,
  options,
  helperText,
  error,
  value,
  defaultValue,
  onChange,
  placeholder,
  id,
  className,
  required,
  disabled,
  ...rest
}: SelectProps): React.JSX.Element {
  const generatedId = useId();
  const selectId = id ?? generatedId;
  const errorId = `${selectId}-error`;
  const helperId = `${selectId}-helper`;
  const controlled = value !== undefined;
  const describedBy = error ? errorId : helperText ? helperId : undefined;

  return (
    <div className={cn("flex w-full flex-col gap-1.5", className)}>
      <label htmlFor={selectId} className="text-pop-label font-semibold text-on-surface">
        {label}
        {required ? (
          <>
            <span aria-hidden="true" className="ml-0.5 text-error">
              *
            </span>
            <span className="sr-only">（必填）</span>
          </>
        ) : null}
      </label>
      <div className="relative">
        <select
          id={selectId}
          className={cn(
            "min-h-11 w-full appearance-none rounded-field border-2 bg-surface-container-lowest px-4 py-2 pr-10 text-pop-body text-on-surface transition disabled:cursor-not-allowed disabled:opacity-60",
            error ? "border-error" : "border-outline focus-visible:border-secondary",
          )}
          value={controlled ? value : undefined}
          defaultValue={controlled ? undefined : defaultValue}
          onChange={(event) => onChange?.(event.target.value)}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy}
          aria-required={required || undefined}
          required={required}
          disabled={disabled}
          {...rest}
        >
          {placeholder ? (
            <option value="" disabled>
              {placeholder}
            </option>
          ) : null}
          {options.map((option) => (
            <option key={option.value} value={option.value} disabled={option.disabled}>
              {option.label}
            </option>
          ))}
        </select>
        <ChevronDownIcon className="pointer-events-none absolute right-3 top-1/2 size-5 -translate-y-1/2 text-on-surface-variant" />
      </div>
      {error ? (
        <p id={errorId} role="alert" className="flex items-start gap-1.5 text-pop-label font-semibold text-error">
          <WarningIcon className="mt-0.5 size-4" />
          <span>{error}</span>
        </p>
      ) : helperText ? (
        <p id={helperId} className="text-pop-label text-on-surface-variant">
          {helperText}
        </p>
      ) : null}
    </div>
  );
}
