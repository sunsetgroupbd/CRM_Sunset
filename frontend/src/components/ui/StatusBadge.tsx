import { cn } from "@/lib/cn";

export type StatusTone = "success" | "warning" | "danger" | "info" | "neutral" | "accent";

const tones: Record<StatusTone, string> = {
  success: "bg-success-soft text-success ring-success/20",
  warning: "bg-warning-soft text-warning ring-warning/25",
  danger: "bg-danger-soft text-danger ring-danger/20",
  info: "bg-info-soft text-info ring-info/20",
  neutral: "bg-neutralsoft text-muted ring-muted/20",
  accent: "bg-accent-soft text-accent ring-accent/25",
};

const dotTones: Record<StatusTone, string> = {
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
  info: "bg-info",
  neutral: "bg-muted",
  accent: "bg-accent",
};

export function StatusBadge({
  children,
  tone = "neutral",
  dot = true,
  className,
}: {
  children: string;
  tone?: StatusTone;
  dot?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold leading-5 ring-1 ring-inset",
        tones[tone],
        className,
      )}
    >
      {dot && <span className={cn("h-1.5 w-1.5 rounded-full", dotTones[tone])} aria-hidden="true" />}
      {children}
    </span>
  );
}

export function statusTone(status?: string | null): StatusTone {
  switch ((status ?? "").toLowerCase()) {
    case "active":
    case "approved":
    case "completed":
    case "success":
    case "sold":
    case "current":
      return "success";
    case "pending":
    case "warning":
    case "processing":
    case "token":
      return "warning";
    case "inactive":
    case "rejected":
    case "failed":
    case "cancelled":
    case "danger":
      return "danger";
    case "closed":
    case "info":
      return "info";
    default:
      return "neutral";
  }
}

export function booleanBadge(value: boolean, trueLabel = "Active", falseLabel = "Inactive") {
  return <StatusBadge tone={value ? "success" : "danger"}>{value ? trueLabel : falseLabel}</StatusBadge>;
}
