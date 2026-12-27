import { useEffect, useId, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

import { CloseIcon } from "../icons";
import { IconButton } from "./IconButton";

/** Props for {@link Dialog}. */
export interface DialogProps {
  /** Whether the dialog is visible. */
  open: boolean;
  /** Called on Escape, overlay click, close button or focus-restoring cleanup. */
  onClose: () => void;
  /** Dialog title, wired via `aria-labelledby`. */
  title: string;
  /** Optional description wired via `aria-describedby`. */
  description?: string;
  /** Element to focus when the dialog opens (defaults to the dialog panel). */
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** Body content. */
  children?: ReactNode;
  /** Footer actions (typically Cancel + Confirm buttons). */
  footer?: ReactNode;
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Centered modal dialog: scrim backdrop, pop strip on top, Escape to close,
 * Tab focus trap and focus restoration to the trigger after closing.
 * Rendered in a portal on `document.body`.
 */
export function Dialog({ open, onClose, title, description, initialFocusRef, children, footer }: DialogProps): React.JSX.Element | null {
  const titleId = useId();
  const descriptionId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const panel = panelRef.current;
    const focusTarget = initialFocusRef?.current ?? panel;
    focusTarget?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !panel) {
        return;
      }
      const focusable = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
      if (focusable.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (event.shiftKey) {
        if (!panel.contains(active) || active === first || active === panel) {
          event.preventDefault();
          last?.focus();
        }
      } else if (!panel.contains(active) || active === last || active === panel) {
        event.preventDefault();
        first?.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown, true);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      document.removeEventListener("keydown", handleKeyDown, true);
      document.body.style.overflow = previousOverflow;
      if (previouslyFocused && document.contains(previouslyFocused)) {
        previouslyFocused.focus();
      }
    };
  }, [open, initialFocusRef]);

  if (!open) {
    return null;
  }

  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        aria-hidden="true"
        data-testid="dialog-backdrop"
        className="pop-scrim absolute inset-0"
        onMouseDown={() => onCloseRef.current()}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className="relative z-10 max-h-full w-full max-w-lg overflow-y-auto rounded-card border-2 border-pop-line bg-surface-container-lowest text-on-surface shadow-pop-card"
      >
        <span aria-hidden="true" className="block h-1.5 border-b-2 border-pop-line bg-primary" />
        <div className="flex items-start justify-between gap-3 p-5">
          <div className="min-w-0">
            <h2 id={titleId} className="font-pop-display text-pop-title text-on-surface">
              {title}
            </h2>
            {description ? (
              <p id={descriptionId} className="mt-1 text-pop-label text-on-surface-variant">
                {description}
              </p>
            ) : null}
          </div>
          <IconButton label="关闭对话框" variant="ghost" onClick={() => onCloseRef.current()}>
            <CloseIcon className="size-5" />
          </IconButton>
        </div>
        {children ? <div className="px-5 pb-5">{children}</div> : null}
        {footer ? (
          <div className="flex flex-wrap justify-end gap-2 border-t-2 border-pop-line px-5 py-4">{footer}</div>
        ) : null}
      </div>
    </div>,
    document.body,
  );
}
