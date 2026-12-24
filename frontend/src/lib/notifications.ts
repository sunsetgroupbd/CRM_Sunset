import type { NotificationItem } from "@/lib/types";

/** Where a notification should open when clicked, or null when it has no target. */
export function notificationHref(item: NotificationItem): string | null {
  if (item.notification_type === "followup" && item.entity_type === "crm_lead" && item.entity_id) {
    return `/crm/leads/${item.entity_id}`;
  }
  if (item.notification_type === "followup_summary" && item.entity_type === "crm_followup_summary") {
    const bucket = item.entity_id === "overdue" ? "overdue" : "due_today";
    return `/crm/follow-ups?bucket=${bucket}`;
  }
  return null;
}

export function notificationTypeLabel(type: string, title = ""): string {
  if (type === "followup") return "Follow-up";
  if (type === "followup_summary") return "Summary";
  if (type === "info" && title) return "Info";
  return type.replace(/[_-]+/g, " ").replace(/\b\w/g, (character) => character.toUpperCase());
}
