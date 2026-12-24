"use client";

import { SlidersHorizontal, X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/cn";

export function FilterDrawer({
  open,
  onClose,
  title = "Filters",
  children,
  onApply,
  onReset,
  activeCount = 0,
}: {
  open: boolean;
  onClose: () => void;
  title?: string;
  children: ReactNode;
  onApply?: () => void;
  onReset?: () => void;
  activeCount?: number;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  // A ref, so a parent re-render does not re-run the open effect and steal focus.
  const onCloseRef = useRef(onClose);
  useEffect(() => {
    onCloseRef.current = onClose;
  });

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusTimer = window.setTimeout(() => {
      const panel = panelRef.current;
      (panel?.querySelector<HTMLElement>("select, input, textarea") ?? panel?.querySelector<HTMLElement>("button"))?.focus();
    }, 20);

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50">
      <div className="fade-in absolute inset-0 bg-[#0b1220]/55 backdrop-blur-[2px]" aria-hidden="true" onClick={onClose} />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="filter-drawer-title"
        className={cn(
          "sheet-in absolute inset-x-0 bottom-0 flex max-h-[88vh] flex-col rounded-t-2xl border border-border bg-surface shadow-pop md:inset-y-0 md:left-auto md:right-0 md:max-h-none md:w-[400px] md:rounded-none md:[animation:none]",
        )}
      >
        <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-4">
          <h2 id="filter-drawer-title" className="flex items-center gap-2 text-card font-semibold text-ink">
            <SlidersHorizontal className="h-5 w-5 text-accent" aria-hidden="true" />
            {title}
            {activeCount > 0 && (
              <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent">
                {activeCount}
              </span>
            )}
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:bg-neutralsoft hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            aria-label="Close filters"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">{children}</div>
        <div className="safe-bottom flex gap-2 border-t border-border bg-background px-4 py-3">
          {onReset && (
            <Button variant="secondary" className="flex-1" onClick={onReset}>
              Reset
            </Button>
          )}
          <Button
            className="flex-1"
            onClick={() => {
              onApply?.();
              onClose();
            }}
          >
            Apply filters
          </Button>
        </div>
      </div>
    </div>
  );
}
