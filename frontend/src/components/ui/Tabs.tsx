"use client";

import { cn } from "@/lib/cn";

export interface TabItem {
  key: string;
  label: string;
  count?: number;
}

export function Tabs({
  items,
  value,
  onChange,
  className,
  ariaLabel = "Sections",
}: {
  items: TabItem[];
  value: string;
  onChange: (key: string) => void;
  className?: string;
  ariaLabel?: string;
}) {
  return (
    <div className={cn("flex gap-1 overflow-x-auto overscroll-x-contain border-b border-border", className)} role="tablist" aria-label={ariaLabel}>
      {items.map((item) => {
        const active = item.key === value;
        return (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.key)}
            className={cn(
              "group relative inline-flex min-h-11 shrink-0 items-center gap-2 px-3 text-sm font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-accent",
              active ? "text-accent" : "text-muted hover:text-ink",
            )}
          >
            {item.label}
            {typeof item.count === "number" && (
              <span
                className={cn(
                  "min-w-6 rounded-full px-2 py-0.5 text-center text-xs tabular-nums transition-colors",
                  active ? "bg-accent-soft text-accent" : "bg-neutralsoft text-muted group-hover:text-ink",
                )}
              >
                {item.count}
              </span>
            )}
            <span
              className={cn(
                "absolute inset-x-2 bottom-0 h-0.5 rounded-full transition-colors duration-150",
                active ? "bg-accent" : "bg-transparent group-hover:bg-border",
              )}
              aria-hidden="true"
            />
          </button>
        );
      })}
    </div>
  );
}
