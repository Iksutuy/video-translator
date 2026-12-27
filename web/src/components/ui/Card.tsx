import type { HTMLAttributes } from "react";

import { cn } from "../../lib/cn";

/** Accent colours for the story strip at the top of a {@link Card}. */
export type CardAccent = "none" | "pink" | "cyan" | "yellow" | "red" | "primary";

/** Padding presets for {@link Card}. */
export type CardPadding = "none" | "sm" | "md" | "lg";

/** Props for {@link Card}. */
export interface CardProps extends HTMLAttributes<HTMLDivElement> {
  /** Story-strip colour; `none` omits the strip. */
  accent?: CardAccent;
  /** Adds hover lift + pointer cursor for cards whose content is a link/button. */
  interactive?: boolean;
  padding?: CardPadding;
}

const ACCENT_CLASSES: Record<Exclude<CardAccent, "none">, string> = {
  pink: "bg-pop-pink",
  cyan: "bg-pop-cyan",
  yellow: "bg-pop-yellow",
  red: "bg-pop-red",
  primary: "bg-primary",
};

const PADDING_CLASSES: Record<CardPadding, string> = {
  none: "",
  sm: "p-3",
  md: "p-4 sm:p-5",
  lg: "p-5 sm:p-6",
};

/**
 * Pop Material card: surface-container-low background, ink border, hard
 * shadow and rounded corners. Optional comic-panel accent strip on top.
 * Interactive cards add hover travel; non-interactive cards do not get a
 * pointer cursor.
 */
export function Card({
  accent = "none",
  interactive = false,
  padding = "md",
  className,
  children,
  ...rest
}: CardProps): React.JSX.Element {
  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-card border-2 border-pop-line bg-surface-container-low text-on-surface shadow-pop-card",
        interactive &&
          "cursor-pointer transition motion-safe:hover:-translate-x-0.5 motion-safe:hover:-translate-y-0.5",
        className,
      )}
      data-interactive={interactive || undefined}
      {...rest}
    >
      {accent !== "none" ? (
        <span aria-hidden="true" className={cn("block h-1.5 w-full border-b-2 border-pop-line", ACCENT_CLASSES[accent])} />
      ) : null}
      <div className={PADDING_CLASSES[padding]}>{children}</div>
    </div>
  );
}
