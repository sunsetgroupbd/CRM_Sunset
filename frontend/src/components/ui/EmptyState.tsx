import { Inbox } from "lucide-react";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

export function EmptyState({
  title,
  message,
  action,
  icon,
  className,
}: {
  title: string;
  message?: string;
  action?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("fade-in flex flex-col items-center justify-center px-4 py-12 text-center md:py-14", className)}>
      <span className="relative flex h-16 w-16 items-center justify-center" aria-hidden="true">
        <span className="absolute inset-0 rounded-full bg-accent-soft" />
        <span className="absolute inset-2 rounded-full bg-accent/10 ring-1 ring-accent/15" />
        <span className="relative text-accent">{icon ?? <Inbox className="h-7 w-7" />}</span>
      </span>
      <h3 className="mt-4 text-card font-semibold text-ink">{title}</h3>
      {message && <p className="mt-1 max-w-md text-sm text-muted">{message}</p>}
      {action && <div className="mt-5 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  );
}
