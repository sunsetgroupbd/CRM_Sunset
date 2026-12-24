"use client";

import { CalendarDays, CheckCircle2, ChevronLeft, ChevronRight, List, MapPin, Plus, Search, XCircle } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { useAuth } from "@/components/auth/AuthProvider";
import { toOptions, useAssignableUsers, useCrmLookups, userOptions } from "@/components/crm/useCrmData";
import {
  CancelVisitModal,
  CompleteVisitModal,
  visitIsOpen,
  visitStatus,
  visitTone,
} from "@/components/crm/VisitDialogs";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { EmptyState } from "@/components/ui/EmptyState";
import { FormModal } from "@/components/ui/FormModal";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Tabs } from "@/components/ui/Tabs";
import { Textarea } from "@/components/ui/Textarea";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { currentDateInputValue, formatDate, formatNumber } from "@/lib/format";
import { useDebouncedValue } from "@/lib/use-debounced-value";
import type { CrmLead, CrmVisit, CrmVisitCalendarDay, Page } from "@/lib/types";

type VisitSummary = {
  user_id: string | null;
  user_name: string;
  scheduled: number;
  visited: number;
  cancelled: number;
  missed: number;
  total: number;
};

type Filters = { date_from: string; date_to: string; bucket: string; user_id: string; search: string };

const emptyFilters: Filters = { date_from: "", date_to: "", bucket: "", user_id: "", search: "" };

const BUCKETS = [
  { key: "", label: "All" },
  { key: "today", label: "Today" },
  { key: "upcoming", label: "Upcoming" },
  { key: "missed", label: "Missed" },
  { key: "completed", label: "Visited" },
  { key: "cancelled", label: "Cancelled" },
];

function monthKey(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

function monthBounds(key: string) {
  const [year, month] = key.split("-").map(Number);
  const last = new Date(year, month, 0).getDate();
  return { from: `${key}-01`, to: `${key}-${String(last).padStart(2, "0")}`, firstWeekday: new Date(year, month - 1, 1).getDay(), days: last };
}

export default function VisitsPage() {
  return (
    <PermissionGate group="crm">
      <VisitsWorkspace />
    </PermissionGate>
  );
}

function VisitsWorkspace() {
  const toast = useToast();
  const { can } = useAuth();
  const { lookups } = useCrmLookups();
  const { users } = useAssignableUsers();

  const [rows, setRows] = useState<CrmVisit[]>([]);
  const [summary, setSummary] = useState<VisitSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [view, setView] = useState<"list" | "calendar">("list");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [completing, setCompleting] = useState<CrmVisit | null>(null);
  const [cancelling, setCancelling] = useState<CrmVisit | null>(null);
  const [month, setMonth] = useState(() => monthKey(new Date()));
  const [calendar, setCalendar] = useState<CrmVisitCalendarDay[]>([]);
  const [selectedDay, setSelectedDay] = useState<string | null>(null);

  // Links from the dashboard open a specific tab, for example /crm/visits?bucket=missed.
  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("bucket");
    if (wanted && ["today", "upcoming", "missed", "completed", "cancelled"].includes(wanted)) {
      setFilters((current) => ({ ...current, bucket: wanted }));
    }
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const common = {
        bucket: filters.bucket || undefined,
        user_id: filters.user_id || undefined,
        search: filters.search || undefined,
      };
      const bounds = monthBounds(month);
      const listParams =
        view === "calendar"
          ? { ...common, date_from: bounds.from, date_to: bounds.to, page: 1, page_size: 200 }
          : { ...common, date_from: filters.date_from || undefined, date_to: filters.date_to || undefined, page, page_size: pageSize };
      const [data, summaryData, calendarData] = await Promise.all([
        api.get<Page<CrmVisit>>("/crm/visits", listParams),
        api.get<VisitSummary[]>("/crm/visits/summary", {
          date_from: filters.date_from || undefined,
          date_to: filters.date_to || undefined,
        }),
        view === "calendar"
          ? api.get<CrmVisitCalendarDay[]>("/crm/visits/calendar", { month, user_id: filters.user_id || undefined })
          : Promise.resolve([] as CrmVisitCalendarDay[]),
      ]);
      setRows(data.items);
      setTotal(data.total);
      setSummary(summaryData);
      setCalendar(calendarData);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Visits could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, filters, view, month]);

  useEffect(() => {
    void load();
  }, [load]);

  const grouped = useMemo(() => {
    const map = new Map<string, CrmVisit[]>();
    for (const visit of rows) {
      if (selectedDay && visit.visit_date !== selectedDay) continue;
      const list = map.get(visit.visit_date) ?? [];
      list.push(visit);
      map.set(visit.visit_date, list);
    }
    return Array.from(map.entries());
  }, [rows, selectedDay]);

  function isMissed(visit: CrmVisit) {
    return visitStatus(visit) === "Missed";
  }

  function actions(visit: CrmVisit) {
    if (!can("crm", "edit") || !visitIsOpen(visit)) {
      return <span className="text-xs text-muted">{visit.completed_at ? `Visited ${formatDate(visit.completed_at)}` : ""}</span>;
    }
    const canComplete = visit.lead_status !== "converted" && visit.lead_status !== "junk";
    return (
      <div className="flex items-center gap-2">
        {canComplete && (
          <Button size="sm" variant="secondary" onClick={() => setCompleting(visit)}>
            Complete
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => setCancelling(visit)}>
          Cancel
        </Button>
      </div>
    );
  }

  const columns: DataColumn<CrmVisit>[] = [
    {
      key: "visit_date",
      header: "Visit",
      render: (row) => (
        <div>
          <p className="text-sm font-semibold text-ink">
            {formatDate(row.visit_date)}
            {row.visit_time ? ` · ${row.visit_time}` : ""}
          </p>
          <p className="text-xs text-muted">
            {row.visit_type === "task" ? `Task${row.task_type_name ? `: ${row.task_type_name}` : ""}` : row.visit_place_name ?? "No place"}
          </p>
        </div>
      ),
    },
    {
      key: "lead_name",
      header: "Lead",
      render: (row) => (
        <Link href={`/crm/leads/${row.lead_id}`} className="text-sm font-semibold text-primary hover:text-accent">
          {row.lead_name ?? "Lead"}
          <span className="block text-xs font-normal text-muted">{row.lead_mobile ?? row.lead_code}</span>
        </Link>
      ),
    },
    {
      key: "assigned_user_name",
      header: "Assigned to",
      render: (row) => <span className="text-sm text-ink">{row.assigned_user_name ?? "Unassigned"}</span>,
    },
    {
      key: "visit_status_name",
      header: "Status",
      render: (row) => (
        <StatusBadge tone={visitTone(row)}>{visitStatus(row)}</StatusBadge>
      ),
    },
    {
      key: "note",
      header: "Note",
      render: (row) => (
        <span className="text-sm text-muted">
          {row.cancel_reason ? `Cancelled: ${row.cancel_reason}` : row.outcome ?? row.note ?? "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "",
      render: (row) => actions(row),
    },
  ];

  return (
    <>
      <PageHeader
        title="Visits"
        actions={
          can("crm", "edit") ? (
            <Button leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />} onClick={() => setScheduleOpen(true)}>
              Schedule visit
            </Button>
          ) : undefined
        }
      />

      <section aria-label="Visit summary" className="mb-5 grid grid-cols-1 gap-4 lg:grid-cols-[1.2fr_1fr]">
        <Card>
          <CardHeader title="Employee summary" />
          {summary.length === 0 ? (
            <EmptyState title="No visits in this range" />
          ) : (
            <div className="table-scroll overflow-x-auto">
              <table className="w-full min-w-[480px]">
                <thead>
                  <tr className="border-b border-border bg-background/60 text-left text-xs font-semibold uppercase tracking-wide text-muted">
                    <th className="px-4 py-2.5">Employee</th>
                    <th className="px-3 py-2.5 text-right">Scheduled</th>
                    <th className="px-3 py-2.5 text-right">Visited</th>
                    <th className="px-3 py-2.5 text-right">Cancelled</th>
                    <th className="px-3 py-2.5 text-right">Missed</th>
                    <th className="px-4 py-2.5 text-right">Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {summary.map((item) => (
                    <tr key={item.user_id ?? "unassigned"}>
                      <td className="px-4 py-2.5 text-sm font-medium text-ink">{item.user_name}</td>
                      <td className="px-3 py-2.5 text-right text-sm text-ink">{item.scheduled}</td>
                      <td className="px-3 py-2.5 text-right text-sm text-success">{item.visited}</td>
                      <td className="px-3 py-2.5 text-right text-sm text-muted">{item.cancelled}</td>
                      <td className="px-3 py-2.5 text-right text-sm text-danger">{item.missed}</td>
                      <td className="px-4 py-2.5 text-right text-sm font-semibold text-ink">{item.total}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card>
          <CardBody className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <DateInput label="From" value={filters.date_from} onChange={(event) => { setFilters({ ...filters, date_from: event.target.value }); setPage(1); }} />
            <DateInput label="To" value={filters.date_to} onChange={(event) => { setFilters({ ...filters, date_to: event.target.value }); setPage(1); }} />
            <Select label="Employee" value={filters.user_id} onChange={(event) => { setFilters({ ...filters, user_id: event.target.value }); setPage(1); }} options={userOptions(users, "Anyone")} />
            <Input label="Search lead" className="sm:col-span-2" value={filters.search} onChange={(event) => { setFilters({ ...filters, search: event.target.value }); setPage(1); }} leftIcon={<Search className="h-4 w-4" aria-hidden="true" />} placeholder="Name or mobile" />
          </CardBody>
        </Card>
      </section>

      <Tabs
        ariaLabel="Visit groups"
        className="mb-3"
        items={BUCKETS.map((item) => ({ key: item.key, label: item.label }))}
        value={filters.bucket}
        onChange={(key) => {
          setFilters({ ...filters, bucket: key });
          setPage(1);
        }}
      />
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-lg border border-border bg-surface p-1">
          <button type="button" onClick={() => setView("list")} className={`inline-flex min-h-10 items-center gap-1.5 rounded-md px-3 text-sm font-semibold ${view === "list" ? "bg-accent-soft text-accent" : "text-muted"}`}>
            <List className="h-4 w-4" aria-hidden="true" /> List
          </button>
          <button type="button" onClick={() => setView("calendar")} className={`inline-flex min-h-10 items-center gap-1.5 rounded-md px-3 text-sm font-semibold ${view === "calendar" ? "bg-accent-soft text-accent" : "text-muted"}`}>
            <CalendarDays className="h-4 w-4" aria-hidden="true" /> By day
          </button>
        </div>
        <p className="text-sm text-muted">{formatNumber(total)} visit(s)</p>
      </div>

      {view === "calendar" && (
        <MonthGrid
          month={month}
          days={calendar}
          selected={selectedDay}
          onSelect={setSelectedDay}
          onMonthChange={(next) => {
            setMonth(next);
            setSelectedDay(null);
          }}
        />
      )}

      {view === "list" ? (
        <DataTable
          data={rows}
          columns={columns}
          rowKey={(row) => row.id}
          loading={loading}
          error={error}
          onRetry={() => void load()}
          total={total}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(size) => { setPageSize(size); setPage(1); }}
          emptyTitle="No visits found"
          minWidthClass="min-w-[840px]"
        />
      ) : loading ? (
        <div className="space-y-3">
          <div className="skeleton h-28 w-full" />
          <div className="skeleton h-28 w-full" />
        </div>
      ) : error ? (
        <EmptyState title="Visits could not be loaded" message={error} action={<Button variant="secondary" onClick={() => void load()}>Try again</Button>} />
      ) : grouped.length === 0 ? (
        <EmptyState title="No visits in this range" />
      ) : (
        <div className="space-y-4">
          {grouped.map(([day, visits]) => (
            <Card key={day}>
              <CardHeader
                title={formatDate(day)}
                description={`${visits.length} visit(s)`}
                action={visits.some(isMissed) ? <StatusBadge tone="danger">{`${visits.filter(isMissed).length} missed`}</StatusBadge> : undefined}
              />
              <ul className="divide-y divide-border">
                {visits.map((visit) => (
                  <li key={visit.id} className={`flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:justify-between ${isMissed(visit) ? "bg-danger-soft/30" : ""}`}>
                    <div className="flex items-start gap-3">
                      <span className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${visitStatus(visit) === "Visited" ? "bg-success-soft text-success" : isMissed(visit) ? "bg-danger-soft text-danger" : "bg-accent-soft text-accent"}`}>
                        {visitStatus(visit) === "Visited" ? <CheckCircle2 className="h-4 w-4" aria-hidden="true" /> : visitStatus(visit) === "Cancelled" ? <XCircle className="h-4 w-4" aria-hidden="true" /> : <MapPin className="h-4 w-4" aria-hidden="true" />}
                      </span>
                      <div>
                        <Link href={`/crm/leads/${visit.lead_id}`} className="text-sm font-semibold text-primary hover:text-accent">
                          {visit.lead_name ?? "Lead"}
                        </Link>
                        <p className="text-xs text-muted">
                          {visit.visit_time ?? "Time not set"} · {visit.visit_place_name ?? "No place"} · {visit.assigned_user_name ?? "Unassigned"}
                        </p>
                        {visit.note && <p className="mt-1 text-xs text-muted">{visit.note}</p>}
                      </div>
                    </div>
                    <div className="flex items-center gap-2 sm:shrink-0">
                      <StatusBadge tone={visitTone(visit)}>{visitStatus(visit)}</StatusBadge>
                      {actions(visit)}
                    </div>
                  </li>
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}

      {scheduleOpen && (
        <ScheduleVisitModal
          lookups={lookups}
          users={users}
          onClose={() => setScheduleOpen(false)}
          onSaved={() => {
            setScheduleOpen(false);
            toast.success("Visit scheduled.");
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}

      {completing && (
        <CompleteVisitModal
          visit={completing}
          onClose={() => setCompleting(null)}
          onSaved={(message) => {
            setCompleting(null);
            toast.success(message);
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}

      {cancelling && (
        <CancelVisitModal
          visit={cancelling}
          onClose={() => setCancelling(null)}
          onSaved={(message) => {
            setCancelling(null);
            toast.success(message);
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}
    </>
  );
}

function ScheduleVisitModal({
  lookups,
  users,
  onClose,
  onSaved,
  onError,
}: {
  lookups: ReturnType<typeof useCrmLookups>["lookups"];
  users: ReturnType<typeof useAssignableUsers>["users"];
  onClose: () => void;
  onSaved: () => void;
  onError: (message: string) => void;
}) {
  const [search, setSearch] = useState("");
  const debounced = useDebouncedValue(search, 300);
  const [results, setResults] = useState<CrmLead[]>([]);
  const [selected, setSelected] = useState<CrmLead | null>(null);
  const [placeId, setPlaceId] = useState("");
  const [date, setDate] = useState(currentDateInputValue());
  const [visitType, setVisitType] = useState<"visit" | "task">("visit");
  const [taskTypeId, setTaskTypeId] = useState("");
  const [time, setTime] = useState("10:00");
  const [userId, setUserId] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (debounced.trim().length < 2) {
      setResults([]);
      return;
    }
    let cancelled = false;
    api
      .get<Page<CrmLead>>("/crm/leads", { search: debounced.trim(), page_size: 8 })
      .then((data) => {
        if (!cancelled) setResults(data.items);
      })
      .catch(() => {
        if (!cancelled) setResults([]);
      });
    return () => {
      cancelled = true;
    };
  }, [debounced]);

  async function submit() {
    if (!selected) {
      onError("Choose a lead for this visit.");
      return;
    }
    setBusy(true);
    try {
      await api.post("/crm/visits", {
        lead_id: selected.id,
        visit_place_id: placeId || null,
        visit_date: date,
        visit_time: time || null,
        assigned_user_id: userId || null,
        note: note.trim() || null,
        visit_type: visitType,
        task_type_id: visitType === "task" ? taskTypeId || null : null,
      });
      onSaved();
    } catch (caught) {
      onError(caught instanceof ApiError ? caught.message : "The visit could not be scheduled.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormModal
      open
      title="Schedule visit"
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button loading={busy} onClick={() => void submit()} disabled={!selected}>
            Schedule visit
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Input label="Find lead" value={search} onChange={(event) => setSearch(event.target.value)} leftIcon={<Search className="h-4 w-4" aria-hidden="true" />} placeholder="Search name or mobile" />
        {selected ? (
          <div className="flex items-center justify-between rounded-lg border border-accent/40 bg-accent-soft px-3 py-2">
            <div>
              <p className="text-sm font-semibold text-ink">{selected.name}</p>
              <p className="text-xs text-muted">{selected.lead_code} · {selected.mobile}</p>
            </div>
            <button type="button" onClick={() => setSelected(null)} className="text-sm font-semibold text-accent">
              Change
            </button>
          </div>
        ) : results.length > 0 ? (
          <ul className="max-h-44 overflow-y-auto rounded-lg border border-border">
            {results.map((lead) => (
              <li key={lead.id}>
                <button type="button" onClick={() => { setSelected(lead); setResults([]); setSearch(lead.name); }} className="flex min-h-11 w-full items-center justify-between gap-2 px-3 text-left text-sm hover:bg-background">
                  <span className="font-medium text-ink">{lead.name}</span>
                  <span className="text-xs text-muted">{lead.mobile}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : debounced.trim().length >= 2 ? (
          <p className="text-sm text-muted">No leads found.</p>
        ) : null}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Select
            label="What is this?"
            value={visitType}
            onChange={(event) => setVisitType(event.target.value as "visit" | "task")}
            options={[
              { value: "visit", label: "Site or office visit" },
              { value: "task", label: "Task" },
            ]}
          />
          {visitType === "task" && (
            <Select label="Task type" value={taskTypeId} onChange={(event) => setTaskTypeId(event.target.value)} options={toOptions(lookups["task-types"], "Choose a task type")} />
          )}
          <Select label="Visit place" value={placeId} onChange={(event) => setPlaceId(event.target.value)} options={toOptions(lookups["visit-places"], "Choose a place")} />
          <Select label="Assigned to" value={userId} onChange={(event) => setUserId(event.target.value)} options={userOptions(users, "Lead's sales executive")} />
          <DateInput label="Visit date" min={currentDateInputValue()} value={date} onChange={(event) => setDate(event.target.value)} />
          <Input label="Visit time" type="time" value={time} onChange={(event) => setTime(event.target.value)} />
          <Textarea label="Note" className="sm:col-span-2" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
        </div>
      </div>
    </FormModal>
  );
}

function MonthGrid({
  month,
  days,
  selected,
  onSelect,
  onMonthChange,
}: {
  month: string;
  days: CrmVisitCalendarDay[];
  selected: string | null;
  onSelect: (day: string | null) => void;
  onMonthChange: (month: string) => void;
}) {
  const bounds = monthBounds(month);
  const byDay = new Map(days.map((item) => [item.date, item]));
  const [year, mon] = month.split("-").map(Number);
  const label = new Date(year, mon - 1, 1).toLocaleDateString("en-GB", { month: "long", year: "numeric" });
  const shift = (delta: number) => onMonthChange(monthKey(new Date(year, mon - 1 + delta, 1)));
  const cells: (number | null)[] = [
    ...Array.from({ length: bounds.firstWeekday }, () => null),
    ...Array.from({ length: bounds.days }, (_, index) => index + 1),
  ];

  return (
    <Card className="mb-4">
      <CardHeader
        title={label}
        action={
          <div className="flex items-center gap-1">
            <Button size="sm" variant="secondary" aria-label="Previous month" onClick={() => shift(-1)}>
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
            <Button size="sm" variant="secondary" aria-label="Next month" onClick={() => shift(1)}>
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        }
      />
      <CardBody>
        <div className="grid grid-cols-7 gap-1 text-center text-xs font-semibold text-muted">
          {["S", "M", "T", "W", "T", "F", "S"].map((name, index) => (
            <span key={`${name}-${index}`}>{name}</span>
          ))}
        </div>
        <div className="mt-1 grid grid-cols-7 gap-1">
          {cells.map((day, index) => {
            if (day === null) return <span key={`blank-${index}`} />;
            const key = `${month}-${String(day).padStart(2, "0")}`;
            const info = byDay.get(key);
            const active = selected === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => onSelect(active ? null : key)}
                aria-pressed={active}
                aria-label={`${formatDate(key)}: ${info ? `${info.total} visit(s)` : "no visits"}`}
                className={`flex min-h-12 flex-col items-center justify-center rounded-lg border text-sm ${active ? "border-accent bg-accent-soft text-accent" : "border-border bg-surface text-ink"}`}
              >
                <span className="font-semibold">{day}</span>
                {info ? (
                  <span className="flex items-center gap-1 text-[11px] leading-none">
                    <span className="text-primary">{info.scheduled + info.visited}</span>
                    {info.missed > 0 && <span className="font-semibold text-danger">{info.missed}</span>}
                  </span>
                ) : (
                  <span className="text-[11px] leading-none text-muted">&nbsp;</span>
                )}
              </button>
            );
          })}
        </div>
      </CardBody>
    </Card>
  );
}
