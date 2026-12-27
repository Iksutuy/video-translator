import { cn } from "../lib/cn";

/** Props for {@link Starburst}. */
export interface StarburstProps {
  /** Tailwind size / colour classes (uses `currentColor`). */
  className?: string;
  /** Number of points (12 by default, per the Pop Material spec). */
  points?: number;
}

/**
 * Decorative 12-point starburst sticker rendered as inline SVG. Always
 * `aria-hidden`: never put essential information inside it.
 */
export function Starburst({ className, points = 12 }: StarburstProps): React.JSX.Element {
  const total = Math.max(4, Math.round(points));
  const coordinates: string[] = [];
  for (let index = 0; index < total * 2; index += 1) {
    const radius = index % 2 === 0 ? 50 : 34;
    const angle = (Math.PI / total) * index - Math.PI / 2;
    const x = 50 + radius * Math.cos(angle);
    const y = 50 + radius * Math.sin(angle);
    coordinates.push(`${x.toFixed(2)},${y.toFixed(2)}`);
  }
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true" focusable="false" className={cn("inline-block", className)}>
      <polygon points={coordinates.join(" ")} fill="currentColor" />
    </svg>
  );
}

/**
 * Decorative Ben-Day halftone field. Only use it on hero panels, empty states
 * and progress backdrops, never behind body text.
 */
export function Halftone({ className }: { className?: string }): React.JSX.Element {
  return <div aria-hidden="true" className={cn("pop-halftone", className)} />;
}
