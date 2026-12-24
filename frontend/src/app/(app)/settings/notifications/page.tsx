"use client";

import { ArrowUpRight, Bell, CheckCheck, Inbox, RefreshCw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge, type StatusTone } from "@/components/ui/StatusBadge";
import { Tabs } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDateTime } from "@/lib/format";
import { notificationHref, notificationTypeLabel } from "@/lib/notifications";
import type { NotificationItem, Page } from "@/lib/types";

function toneFor(type: string, title = ""): StatusTone {
  if (type === "followup") {
    return title.toLowerCase().includes("overdue") ? "danger" : "accent";
  }
  if (type === "followup_summary") return "info";
  if (type === "success") return "success";
  if (type === "warning") return "warning";
  if (type === "error" || type === "danger") return "danger";
  return "info";
}

export default function NotificationsPage() {
  const { success } = useToast();
  const router = useRouter();
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [total, setTotal] = useState(0);
  const [unread, setUnread] = useState(0);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"all" | "unread" | "followup">("all");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [markingAll, setMarkingAll] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [page, count] = await Promise.all([
        api.get<Page<NotificationItem>>("/notifications", {
          page_size: 50,
          unread_only: tab === "unread",
          notification_type: tab === "followup" ? "followup" : undefined,
        }),
        api.get<{ unread: number }>("/notifications/unread-count"),
      ]);
      setNotifications(page.items);
      setTotal(page.total);
      setUnread(count.unread);
    } catch {
      setError("We could not load your notifications. Please try again.");
    } finally {
      setLoading(false);
    }
  }, [tab]);

  useEffect(() => {
    void load();
  }, [load]);

  async function markRead(item: NotificationItem) {
    if (item.is_read) return;
    setBusyId(item.id);
    try {
      await api.post(`/notifications/${item.id}/read`);
      setNotifications((current) =>
        tab === "unread"
          ? current.filter((row) => row.id !== item.id)
          : current.map((row) => (row.id === item.id ? { ...row, is_read: true } : row)),
      );
      setUnread((current) => Math.max(0, current - 1));
    } catch {
      setError("Could not mark that notification as read. Please try again.");
    } finally {
      setBusyId(null);
    }
  }

  async function openNotification(item: NotificationItem) {
    const href = notificationHref(item);
    if (!href) return;
    await markRead(item);
    router.push(href);
  }

  async function markAll() {
    setMarkingAll(true);
    try {
      await api.post("/notifications/read-all");
      setUnread(0);
      success("All notifications marked as read");
      setTab("all");
      await load();
    } catch {
      setError("Could not mark all notifications as read. Please try again.");
    } finally {
      setMarkingAll(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Notifications"
        breadcrumb={[{ label: "Settings", href: "/settings" }, { label: "Notifications" }]}
        actions={
          <>
            <Button variant="secondary" leftIcon={<RefreshCw className="h-4 w-4" aria-hidden="true" />} onClick={() => void load()}>
              Refresh
            </Button>
            <Button
              leftIcon={<CheckCheck className="h-4 w-4" aria-hidden="true" />}
              disabled={unread === 0}
              loading={markingAll}
              onClick={() => void markAll()}
            >
              Mark all read
            </Button>
          </>
        }
      />

      <Card>
        <div className="px-2 pt-1 md:px-3">
          <Tabs
            items={[
              { key: "all", label: "All notifications", count: total },
              { key: "unread", label: "Unread", count: unread },
              { key: "followup", label: "Follow-ups" },
            ]}
            value={tab}
            onChange={(value) => setTab(value as "all" | "unread" | "followup")}
            ariaLabel="Notification lists"
          />
        </div>

        {error ? (
          <CardBody className="flex flex-col items-start gap-3">
            <p role="alert" className="w-full rounded-lg border border-danger/25 bg-danger-soft px-3 py-2.5 text-sm font-semibold text-danger">
              {error}
            </p>
            <Button variant="secondary" size="sm" onClick={() => void load()}>
              Try again
            </Button>
          </CardBody>
        ) : loading ? (
          <CardBody className="space-y-4" aria-busy="true" aria-label="Loading notifications">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="flex items-start gap-3">
                <div className="skeleton h-9 w-9 rounded-full" />
                <div className="flex-1 space-y-2">
                  <div className="skeleton h-4 w-1/3" />
                  <div className="skeleton h-3 w-2/3" />
                </div>
              </div>
            ))}
          </CardBody>
        ) : notifications.length === 0 ? (
          <EmptyState
            title={
              tab === "unread"
                ? "No unread notifications"
                : tab === "followup"
                  ? "No follow-up notifications"
                  : "No notifications"
            }
            icon={tab === "unread" ? <CheckCheck className="h-7 w-7" aria-hidden="true" /> : <Inbox className="h-7 w-7" aria-hidden="true" />}
          />
        ) : (
          <ul className="divide-y divide-border">
            {notifications.map((item) => (
              <li
                key={item.id}
                className={cn(
                  "relative flex flex-col gap-3 px-4 py-4 transition-colors sm:flex-row sm:items-start sm:justify-between md:px-5",
                  item.is_read ? "hover:bg-background" : "bg-accent-soft/40 hover:bg-accent-soft/60",
                )}
              >
                {!item.is_read && (
                  <span className="absolute inset-y-3 left-0 w-[3px] rounded-r-full bg-accent" aria-hidden="true" />
                )}
                <div className="flex min-w-0 items-start gap-3">
                  <span
                    className={cn(
                      "mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-full",
                      item.is_read ? "bg-neutralsoft text-muted" : "bg-accent-soft text-accent",
                    )}
                    aria-hidden="true"
                  >
                    <Bell className="h-4 w-4" />
                  </span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className={cn("text-sm", item.is_read ? "font-medium text-ink" : "font-semibold text-ink")}>
                        {item.title}
                      </p>
                      <StatusBadge tone={toneFor(item.notification_type, item.title)} dot={false}>
                        {notificationTypeLabel(item.notification_type, item.title)}
                      </StatusBadge>
                      {!item.is_read && (
                        <span className="rounded-full bg-accent px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-white">
                          New
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-sm leading-relaxed text-muted">{item.message}</p>
                    <p className="mt-1 text-xs text-muted">{formatDateTime(item.created_at)}</p>
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2 self-start pl-12 sm:ml-4 sm:pl-0">
                  {notificationHref(item) && (
                    <Button
                      variant="secondary"
                      size="sm"
                      rightIcon={<ArrowUpRight className="h-4 w-4" aria-hidden="true" />}
                      loading={busyId === item.id && !item.is_read}
                      onClick={() => void openNotification(item)}
                    >
                      Open
                    </Button>
                  )}
                  {!item.is_read && (
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={busyId === item.id}
                      onClick={() => void markRead(item)}
                    >
                      Mark read
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}

        {!loading && !error && total > notifications.length && (
          <div className="border-t border-border px-4 py-3 text-sm text-muted md:px-5">
            Showing {notifications.length} of {total} notifications.
          </div>
        )}
      </Card>
    </>
  );
}
