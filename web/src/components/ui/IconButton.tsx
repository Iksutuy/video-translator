import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

import { cn } from "../../lib/cn";

/** Visual variants of {@link IconButton}. */
export type IconButtonVariant = "outlined" | "solid" | "ghost";

/** Props for {@link IconButton}. `label` is required and becomes the accessible name + tooltip. */
export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label" | "title"> {
  /** Accessible name and native tooltip text. */
  label: string;
  variant?: IconButtonVariant;
  children: ReactNode;
}

const VARIANT_CLASSES: Record<IconButtonVariant, string> = {
  outlined: "border-pop-line bg-surface-container-lowest text-on-surface shadow-pop",
  solid: "border-pop-line bg-primary text-on-primary shadow-pop",
  ghost: "border-transparent bg-transparent shadow-none",
};

/**
 * 44×44 icon-only button with a required accessible label. Shows the label as a
 * native tooltip and applies the same pop hover/press motion as Button.
 */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, variant = "outlined", className, children, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex size-11 shrink-0 items-center justify-center rounded-full border-2 transition select-none disabled:cursor-not-allowed disabled:opacity-60 disabled:saturate-50",
        VARIANT_CLASSES[variant],
        "motion-safe:enabled:hover:-translate-y-0.5 enabled:active:shadow-pop-press",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
});
