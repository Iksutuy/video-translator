import { useId, useRef, type KeyboardEvent } from "react";

import { cn } from "../../lib/cn";

/** One tab item. */
export interface TabItem {
  id: string;
  label: string;
}

/** Props for {@link Tabs}. */
export interface TabsProps {
  items: TabItem[];
  /** Currently selected tab id. */
  value: string;
  onChange: (id: string) => void;
  /** Accessible name of the tablist. */
  ariaLabel: string;
  /** Optional id prefix so a tabpanel can reference its tabs. */
  idBase?: string;
  /** id of the corresponding `role="tabpanel"` element. */
  panelId?: string;
  className?: string;
}

/**
 * Build the DOM id of a tab button.
 *
 * @param idBase Prefix passed to {@link Tabs} (or its generated id).
 * @param id Tab item id.
 * @returns Element id.
 */
export function tabId(idBase: string, id: string): string {
  return `${idBase}-tab-${id}`;
}

/**
 * Segmented pill tabs with roving tabindex. ArrowLeft / ArrowRight / Home / End
 * move selection and focus; the active tab uses the primary-container pair
 * plus an ink border.
 */
export function Tabs({
  items,
  value,
  onChange,
  ariaLabel,
  idBase,
  panelId,
  className,
}: TabsProps): React.JSX.Element {
  const generated = useId();
  const base = idBase ?? generated;
  const refs = useRef<Array<HTMLButtonElement | null>>([]);

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (items.length === 0) {
      return;
    }
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % items.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + items.length) % items.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = items.length - 1;
    }
    if (nextIndex === null) {
      return;
    }
    event.preventDefault();
    const next = items[nextIndex];
    if (!next) {
      return;
    }
    onChange(next.id);
    refs.current[nextIndex]?.focus();
  };

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "flex flex-wrap gap-1.5 rounded-card border-2 border-pop-line bg-surface-container-low p-1.5",
        className,
      )}
    >
      {items.map((item, index) => {
        const selected = item.id === value;
        return (
          <button
            key={item.id}
            ref={(node) => {
              refs.current[index] = node;
            }}
            type="button"
            role="tab"
            id={tabId(base, item.id)}
            aria-selected={selected}
            aria-controls={panelId}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(item.id)}
            onKeyDown={(event) => handleKeyDown(event, index)}
            className={cn(
              "inline-flex min-h-11 items-center justify-center rounded-pill border-2 px-4 text-pop-label font-semibold transition",
              selected
                ? "border-pop-line bg-primary-container text-on-primary-container shadow-pop"
                : "border-transparent text-on-surface-variant hover:bg-surface-container-high",
            )}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
