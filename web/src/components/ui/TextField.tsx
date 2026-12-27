import {
  useEffect,
  useId,
  useState,
  type ChangeEvent,
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
} from "react";

import { cn } from "../../lib/cn";
import { WarningIcon } from "../icons";

/** Props for {@link TextField}. Set `multiline` to render a textarea. */
export interface TextFieldProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "defaultValue" | "onChange" | "size"> {
  /** Visible field label (also used as the accessible name). */
  label: string;
  /** Helper text shown below the control unless an error replaces it. */
  helperText?: ReactNode;
  /** Error message. Sets `aria-invalid` and links the message via `aria-describedby`. */
  error?: string | null;
  /** Render a textarea instead of an input. */
  multiline?: boolean;
  /** Rows for the multiline variant. */
  rows?: number;
  /** Show a `current/maxLength` counter (requires `maxLength`). */
  showCount?: boolean;
  /** Control height; `lg` is intended for the home page URL field. */
  size?: "md" | "lg";
  /** Current value for controlled usage. */
  value?: string;
  /** Initial value for uncontrolled usage. */
  defaultValue?: string;
  /** Called with the new string value on every edit. */
  onChange?: (value: string) => void;
  /** Classes applied to the outer wrapper. */
  className?: string;
  /** Classes applied directly to the input/textarea element. */
  inputClassName?: string;
}

/**
 * Pop Material text field / textarea: surface-container-lowest fill, outline
 * border, rounded corners, label + helper + error + optional character
 * counter. Errors use `aria-invalid` + `aria-describedby` and a warning icon, so
 * they are never colour-only.
 */
export function TextField({
  label,
  helperText,
  error,
  multiline = false,
  rows = 4,
  showCount = false,
  size = "md",
  value,
  defaultValue,
  onChange,
  id,
  className,
  inputClassName,
  required,
  maxLength,
  type = "text",
  disabled,
  ...rest
}: TextFieldProps): React.JSX.Element {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const errorId = `${inputId}-error`;
  const helperId = `${inputId}-helper`;
  const countId = `${inputId}-count`;
  const controlled = value !== undefined;
  const [length, setLength] = useState((value ?? defaultValue ?? "").length);

  useEffect(() => {
    if (controlled) {
      setLength(value.length);
    }
  }, [controlled, value]);

  const describedBy =
    [error ? errorId : null, !error && helperText ? helperId : null, showCount && maxLength ? countId : null]
      .filter(Boolean)
      .join(" ") || undefined;

  const handleChange = (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    const next = event.target.value;
    setLength(next.length);
    onChange?.(next);
  };

  const controlClasses = cn(
    "w-full rounded-field border-2 bg-surface-container-lowest px-4 text-pop-body text-on-surface transition placeholder:text-on-surface-variant disabled:cursor-not-allowed disabled:opacity-60",
    size === "lg" ? "min-h-14 py-3" : "min-h-11 py-2",
    multiline && "min-h-28 resize-y py-3",
    error ? "border-error" : "border-outline focus-visible:border-secondary",
    inputClassName,
  );

  const commonProps = {
    id: inputId,
    className: controlClasses,
    value: controlled ? value : undefined,
    defaultValue: controlled ? undefined : defaultValue,
    onChange: handleChange,
    "aria-invalid": error ? true : undefined,
    "aria-describedby": describedBy,
    "aria-required": required || undefined,
    required,
    maxLength,
    disabled,
    ...rest,
  };

  return (
    <div className={cn("flex w-full flex-col gap-1.5", className)}>
      <label htmlFor={inputId} className="text-pop-label font-semibold text-on-surface">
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
      {multiline ? (
        <textarea {...(commonProps as TextareaHTMLAttributes<HTMLTextAreaElement>)} rows={rows} />
      ) : (
        <input {...commonProps} type={type} />
      )}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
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
        {showCount && maxLength ? (
          <span id={countId} className="shrink-0 text-pop-label text-on-surface-variant">
            {length}/{maxLength}
          </span>
        ) : null}
      </div>
    </div>
  );
}
