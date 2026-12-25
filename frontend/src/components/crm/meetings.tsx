import Link from "next/link";

import { EmptyState } from "@/components/ui/EmptyState";
import { StatusBadge, type StatusTone } from "@/components/ui/StatusBadge";
import { formatDate } from "@/lib/format";
import type { CrmMeeting } from "@/lib/types";

export const MEETING_TYPE_LABELS: Record<string, string> = {
  indoor: "Indoor",
  outdoor: "Outdoor",
  team: "Team",
  mg: "MG",
  fair: "Fair",
};

export const MEETING_TYPE_TONES: Record<string, StatusTone> = {
  indoor: "info",
  outdoor: "accent",
  team: "neutral",
  mg: "warning",
  fair: "success",
};

export const MEETING_STATUS_LABELS: Record<string, string> = {
  in_progress: "In progress",
  done: "Done",
  cancelled: "Cancelled",
};

export const MEETING_STATUS_TONES: Record<string, StatusTone> = {
  in_progress: "warning",
  done: "success",
  cancelled: "danger",
};

export const MEETING_PURPOSE_LABELS: Record<string, string> = {
  emi: "EMI",
  tb: "TB",
  new_share: "New share",
  visit: "Visit",
  payment_collection: "Payment collection",
};

export const CUSTOMER_STAGE_LABELS: Record<string, string> = {
  hp: "HP",
  p: "P",
  fup: "FUP",
  ni: "NI",
  nr: "NR",
};

export function meetingTime(row: CrmMeeting): string {
  if (row.start_time && row.end_time) return `${row.start_time}–${row.end_time}`;
  return row.start_time ?? row.end_time ?? "—";
}

export function meetingDuration(minutes: number): string {
  if (!minutes) return "—";
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (!hours) return `${rest} min`;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

export function meetingPeople(row: CrmMeeting): string {
  const clients = row.clients + row.extra_clients;
  const guests = row.guests + row.extra_guests;
  if (!clients && !guests) return "—";
  return `${clients} / ${guests}`;
}

export function MeetingTypeBadge({ type }: { type: string }) {
  return (
    <StatusBadge tone={MEETING_TYPE_TONES[type] ?? "neutral"} dot={false}>
      {MEETING_TYPE_LABELS[type] ?? type}
    </StatusBadge>
  );
}

export function MeetingStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge tone={MEETING_STATUS_TONES[status] ?? "neutral"}>
      {MEETING_STATUS_LABELS[status] ?? status}
    </StatusBadge>
  );
}

export function MeetingCustomer({ row }: { row: CrmMeeting }) {
  const name = row.customer_name ?? row.title ?? (row.campaign_name ? row.campaign_name : null);
  if (row.lead_id) {
    return (
      <Link href={`/crm/leads/${row.lead_id}`} className="font-semibold text-primary hover:text-accent">
        {name ?? row.lead_name ?? "Lead"}
        {row.lead_code && <span className="block text-xs font-normal text-muted">{row.lead_code}</span>}
      </Link>
    );
  }
  return (
    <span className="text-sm text-ink">
      {name ?? "—"}
      {row.customer_mobile && <span className="block text-xs text-muted">{row.customer_mobile}</span>}
    </span>
  );
}

/** Compact list used on the lead page. */
export function MeetingList({ meetings, loading }: { meetings: CrmMeeting[]; loading?: boolean }) {
  if (loading) {
    return (
      <div className="space-y-2 p-4">
        <div className="skeleton h-12 w-full" />
        <div className="skeleton h-12 w-full" />
      </div>
    );
  }
  if (meetings.length === 0) return <EmptyState title="No meetings yet" />;
  return (
    <ul className="divide-y divide-border">
      {meetings.map((row) => (
        <li key={row.id} className="flex flex-col gap-2 p-4 sm:flex-row sm:items-start sm:justify-between md:p-5">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-ink">
              {formatDate(row.meeting_date)} · {meetingTime(row)}
              {row.duration_min ? ` · ${meetingDuration(row.duration_min)}` : ""}
            </p>
            <p className="text-xs text-muted">
              {[
                row.employee_name ?? row.job_id,
                row.purpose && MEETING_PURPOSE_LABELS[row.purpose],
                row.customer_stage && `Stage ${CUSTOMER_STAGE_LABELS[row.customer_stage] ?? row.customer_stage}`,
                meetingPeople(row) !== "—" && `Clients / guests ${meetingPeople(row)}`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
            {row.note && <p className="mt-1 text-sm text-muted">{row.note}</p>}
            {row.status === "cancelled" && row.cancel_reason && (
              <p className="mt-1 text-sm text-danger">Cancelled: {row.cancel_reason}</p>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap gap-2">
            <MeetingTypeBadge type={row.type} />
            <MeetingStatusBadge status={row.status} />
          </div>
        </li>
      ))}
    </ul>
  );
}
