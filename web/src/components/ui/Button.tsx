import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

import { cn } from "../../lib/cn";
import { SpinnerIcon } from "../icons";

/** Visual variants of {@link Button}. */
export type ButtonVariant = "filled" | "tonal" | "outlined" | "text" | "danger";

/** Size of {@link Button}; both sizes keep a ≥44×44 touch target. */
export type ButtonSize = "md" | "lg";

/** Props for {@link Button}. `type` defaults to `button` to avoid accidental submits. */
export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Shows a spinner overlay while keeping the label width stable. */
  loading?: boolean;
  /** Stretch to the container width. */
  block?: boolean;
  children?: ReactNode;
}

const BASE_CLASSES =
  "relative inline-flex items-center justify-center gap-2 rounded-pill border-2 text-center font-semibold leading-pop-tight transition select-none disabled:cursor-not-allowed disabled:opacity-60 disabled:saturate-50 aria-busy:cursor-progress";

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  filled: "border-pop-line bg-primary text-on-primary shadow-pop",
  tonal: "border-pop-line bg-primary-container text-on-primary-container shadow-pop",
  outlined: "border-pop-line bg-surface-container-lowest text-on-surface shadow-pop",
  text: "border-transparent bg-transparent text-primary shadow-none",
  danger: "border-pop-line bg-error text-on-error shadow-pop",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  md: "min-h-11 px-5 text-pop-label",
  lg: "min-h-12 px-6 text-pop-body",
};

/** Pop hover lift, card shadow lift and single-step pressed travel. */
const MOTION_CLASSES =
  "motion-safe:enabled:hover:-translate-x-0.5 motion-safe:enabled:hover:-translate-y-0.5 enabled:hover:shadow-pop-card motion-safe:enabled:active:translate-x-px motion-safe:enabled:active:translate-y-px enabled:active:shadow-pop-press";

const TEXT_MOTION_CLASSES = "enabled:hover:underline motion-safe:enabled:hover:-translate-y-0.5";

/**
 * Build the class list for a button-styled element. Use this for router
 * `<Link>` elements that should look like buttons.
 *
 * @param options Variant, size, block flag and extra classes.
 * @returns Composed class string.
 */
export function buttonClassName(options: {
  variant?: ButtonVariant;
  size?: ButtonSize;
  block?: boolean;
  className?: string;
}): string {
  const variant = options.variant ?? "filled";
  const size = options.size ?? "md";
  return cn(
    BASE_CLASSES,
    VARIANT_CLASSES[variant],
    SIZE_CLASSES[size],
    variant === "text" ? TEXT_MOTION_CLASSES : MOTION_CLASSES,
    options.block && "w-full",
    options.className,
  );
}

/**
 * Pop Material button: ink border, hard shadow, 44×44+ target, hover lift and
 * press travel. While `loading` the label is faded to opacity 0 (not
 * `visibility: hidden`) so it keeps its width and stays in the accessibility
 * tree as the button's name; the button is disabled and marked `aria-busy`.
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "filled", size = "md", loading = false, block = false, disabled, className, children, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={buttonClassName({ variant, size, block, className })}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      data-variant={variant}
      {...rest}
    >
      {loading ? (
        <span className="absolute inset-0 flex items-center justify-center">
          <SpinnerIcon className="size-5 motion-safe:animate-spin" />
        </span>
      ) : null}
      <span className={cn("inline-flex items-center justify-center gap-2", loading && "opacity-0")}>{children}</span>
    </button>
  );
});
