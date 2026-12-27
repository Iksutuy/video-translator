import type { HTMLAttributes } from "react";

import { cn } from "../../lib/cn";

/**
 * Loading placeholder with a halftone dot texture and a soft pulse. Decorative
 * (`aria-hidden`); callers render an `sr-only` loading status alongside it. The
 * pulse is removed by the global reduced-motion rule.
 *
 * Pass explicit size classes (e.g. `h-8 w-2/3`) for each skeleton block.
 */
export function Skeleton({ className, ...rest }: HTMLAttributes<HTMLDivElement>): React.JSX.Element {
  return (
    <div
      aria-hidden="true"
      className={cn("pop-halftone pop-skeleton rounded-field bg-surface-container-high", className)}
      {...rest}
    />
  );
}
