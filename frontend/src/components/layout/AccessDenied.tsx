import { ShieldAlert } from "lucide-react";
import Link from "next/link";

import { Card } from "@/components/ui/Card";

export function AccessDenied({
  title = "Access denied",
  message = "You don't have access to this page.",
}: {
  title?: string;
  message?: string;
}) {
  return (
    <Card>
      <div className="flex flex-col items-center px-5 py-12 text-center">
        <span className="flex h-16 w-16 items-center justify-center rounded-full bg-danger-soft text-danger ring-8 ring-danger-soft/50">
          <ShieldAlert className="h-7 w-7" aria-hidden="true" />
        </span>
        <h1 className="mt-4 text-[22px] font-bold tracking-tight text-ink">{title}</h1>
        <p className="mt-2 max-w-lg text-sm leading-relaxed text-muted">{message}</p>
        <Link
          href="/dashboard"
          className="mt-5 inline-flex min-h-11 items-center rounded-lg bg-primary px-4 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-primary-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          Back to dashboard
        </Link>
      </div>
    </Card>
  );
}
