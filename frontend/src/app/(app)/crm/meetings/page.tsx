"use client";

import { Filter, RefreshCw, Trash2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import {
  CUSTOMER_STAGE_LABELS,
  MEETING_PURPOSE_LABELS,
  MEETING_STATUS_LABELS,
  MEETING_TYPE_LABELS,
  MeetingCustomer,
  MeetingStatusBadge,
  MeetingTypeBadge,
  meetingDuration,
  meetingPeople,
  meetingTime,
} from "@/components/crm/meetings";
import { useAssignableUsers } from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { FilterDrawer } from "@/components/ui/FilterDrawer";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate, formatNumber, formatUtcDateTime } from "@/lib/format";
import type { CrmMeeting, CrmMeetingFetchStatus, CrmMeetingSummary, CrmMeetingsPage } from "@/lib/types";

const TYPE_OPTIONS = [
  { value: "", label: "All types" },
  ...Object.entries(MEETING_TYPE_LABELS).map(([value, label]) => ({ value, label })),
];

const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  ...Object.entries(MEETING_STATUS_LABELS).map(([value, label]) => ({ value, label })),
];

type Filters = { job_id: string; type: string; status: string; date_from: string; date_to: string };
const emptyFilters: Filters = { job_id: "", type: "", status: "", date_from: "", date_to: "" };

export default function MeetingsPage() {
  return (
    <PermissionGate group="crm">
      <Suspense>
        <MeetingsView />
      </Suspense>
    </PermissionGate>
  );
}

function FetchStatusLine({ status }: { status: CrmMeetingFetchStatus }) {
  if (!status.configured) {
    return <p className="mb-3 text-sm text-muted">Call Dashboard not connected yet.</p>;
  }
  const lastSuccess = status.last_success_at ? formatUtcDateTime(status.last_success_at) : null;
  if (status.status === "error") {
    return (
      <div className="mb-3 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger" role="status">
        Could not fetch from the Call Dashboard: {status.error}
        {lastSuccess && <span className="block text-xs text-muted">Last successful fetch {lastSuccess}</span>}
      </div>
    );
  }
  const result = status.result;
  return (
    <p className="mb-3 text-sm text-muted">
      {lastSuccess ? `Fetched from the Call Dashboard ${lastSuccess}` : "Waiting for the first fetch from the Call Dashboard"}
      {result && (result.created || result.updated) ? ` · ${result.created} new, ${result.updated} updated` : ""}
      {result?.leads_created ? ` · ${result.leads_created} new leads` : ""}
      {result?.leads_updated ? ` · ${result.leads_updated} leads updated` : ""}
      {result?.error_count ? ` · ${result.error_count} not saved` : ""}
      {` · every ${status.interval_minutes} min`}
    </p>
  );
}

function MeetingsView() {
  const params = useSearchParams();
  const { users } = useAssignableUsers();
  const [rows, setRows] = useState<CrmMeeting[]>([]);
  const [summary, setSummary] = useState<CrmMeetingSummary | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  // ?job_id= opens one employee's meetings (linked from Settings -> Users).
  const [applied, setApplied] = useState<Filters>(() => ({ ...emptyFilters, job_id: params.get("job_id") ?? "" }));
  const [draft, setDraft] = useState<Filters>(applied);
  const [filterOpen, setFilterOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [fetchStatus, setFetchStatus] = useState<CrmMeetingFetchStatus | null>(null);
  const [fetching, setFetching] = useState(false);
  const [canDelete, setCanDelete] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CrmMeeting | null>(null);
  const [deleting, setDeleting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query: Record<string, string | number> = { page, page_size: pageSize };
      for (const [key, value] of Object.entries(applied)) if (value) query[key] = value;
      if (search.trim()) query.search = search.trim();
      const data = await api.get<CrmMeetingsPage>("/crm/meetings", query);
      setRows(data.items);
      setTotal(data.total);
      setSummary(data.summary);
      setCanDelete(data.can_delete);
      setUpdatedAt(new Date());
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The meetings could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [applied, page, pageSize, search]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 200);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    api
      .get<CrmMeetingFetchStatus>("/crm/meetings/fetch-status")
      .then(setFetchStatus)
      .catch(() => setFetchStatus(null));
  }, []);

  // Refresh: pull new meetings from the Call Dashboard first, then reload the list.
  async function refresh() {
    setFetching(true);
    try {
      setFetchStatus(await api.post<CrmMeetingFetchStatus>("/crm/meetings/fetch", {}));
    } catch {
      // The list below still reloads; the status line keeps the last known state.
    } finally {
      setFetching(false);
    }
    await load();
  }

  async function remove() {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await api.delete(`/crm/meetings/${deleteTarget.id}`);
      setDeleteTarget(null);
      // Step back when the last row of a later page was removed.
      if (rows.length === 1 && page > 1) setPage(page - 1);
      else await load();
    } catch (caught) {
      setDeleteTarget(null);
      setError(caught instanceof ApiError ? caught.message : "The meeting could not be deleted.");
    } finally {
      setDeleting(false);
    }
  }

  const activeCount = Object.values(applied).filter(Boolean).length;
  const sameJob = (a?: string | null, b?: string | null) => Boolean(a && b && a.toUpperCase() === b.toUpperCase());
  const personName = (jobId: string) => {
    const person = users.find((item) => sameJob(item.job_id, jobId));
    const row = rows.find((item) => sameJob(item.job_id, jobId));
    const name = person?.name ?? row?.employee_name;
    const code = person?.job_id ?? row?.job_id ?? jobId;
    return name ? `${name} (${code})` : `Job ID ${code}`;
  };
  const employeeOptions = [
    { value: "", label: "Everyone" },
    ...users
      .filter((person) => person.job_id)
      .map((person) => ({ value: person.job_id as string, label: `${person.name} · ${person.job_id}` })),
    // Keep a Job ID from the link selectable even when it is not in the list.
    ...(draft.job_id && !users.some((person) => sameJob(person.job_id, draft.job_id))
      ? [{ value: draft.job_id, label: `Job ID ${draft.job_id}` }]
      : []),
  ];

  function setStatus(status: string) {
    setApplied((current) => ({ ...current, status: current.status === status ? "" : status }));
    setPage(1);
  }

  const columns: DataColumn<CrmMeeting>[] = [
    {
      key: "date",
      header: "Date",
      render: (row) => <span className="whitespace-nowrap text-sm font-semibold text-ink">{formatDate(row.meeting_date)}</span>,
    },
    { key: "time", header: "Time", render: (row) => <span className="whitespace-nowrap text-sm">{meetingTime(row)}</span> },
    {
      key: "employee",
      header: "Employee",
      render: (row) => (
        <span className="text-sm text-ink">
          {row.employee_name ?? "—"}
          <span className="block text-xs text-muted">{row.job_id}</span>
        </span>
      ),
    },
    { key: "type", header: "Type", render: (row) => <MeetingTypeBadge type={row.type} /> },
    { key: "customer", header: "Customer", render: (row) => <MeetingCustomer row={row} /> },
    {
      key: "stage",
      header: "Stage",
      render: (row) => (
        <span className="text-sm">{row.customer_stage ? CUSTOMER_STAGE_LABELS[row.customer_stage] ?? row.customer_stage : "—"}</span>
      ),
    },
    {
      key: "purpose",
      header: "Purpose",
      render: (row) => <span className="text-sm">{row.purpose ? MEETING_PURPOSE_LABELS[row.purpose] ?? row.purpose : "—"}</span>,
    },
    {
      key: "duration",
      header: "Duration",
      render: (row) => <span className="whitespace-nowrap text-sm">{meetingDuration(row.duration_min)}</span>,
    },
    { key: "people", header: "Clients / guests", render: (row) => <span className="text-sm">{meetingPeople(row)}</span> },
    {
      key: "status",
      header: "Status",
      render: (row) => (
        <div>
          <MeetingStatusBadge status={row.status} />
          {row.status === "cancelled" && row.cancel_reason && (
            <p className="mt-1 max-w-[14rem] text-xs text-muted">{row.cancel_reason}</p>
          )}
        </div>
      ),
    },
  ];
  if (canDelete) {
    columns.push({
      key: "actions",
      header: "",
      render: (row) => (
        <button
          type="button"
          aria-label="Delete meeting"
          title="Delete"
          onClick={() => setDeleteTarget(row)}
          className="flex h-11 w-11 items-center justify-center rounded-lg text-danger hover:bg-danger-soft focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        >
          <Trash2 className="h-4 w-4" aria-hidden="true" />
        </button>
      ),
    });
  }

  const chips: { key: string; label: string; value: string; status?: string }[] = summary
    ? [
        { key: "total", label: "Meetings", value: formatNumber(summary.total) },
        { key: "done", label: "Done", value: formatNumber(summary.done), status: "done" },
        { key: "in_progress", label: "In progress", value: formatNumber(summary.in_progress), status: "in_progress" },
        { key: "cancelled", label: "Cancelled", value: formatNumber(summary.cancelled), status: "cancelled" },
        { key: "people", label: "Clients / guests", value: `${formatNumber(summary.clients)} / ${formatNumber(summary.guests)}` },
        { key: "time", label: "Meeting time", value: meetingDuration(summary.duration_min) },
      ]
    : [];

  return (
    <>
      <PageHeader
        title="Meetings"
        description={
          updatedAt
            ? `Updated ${updatedAt.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
            : undefined
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              leftIcon={<RefreshCw className={cn("h-4 w-4", (loading || fetching) && "animate-spin")} aria-hidden="true" />}
              onClick={() => void refresh()}
              disabled={loading || fetching}
            >
              Refresh
            </Button>
            <Button
              variant="secondary"
              leftIcon={<Filter className="h-4 w-4" aria-hidden="true" />}
              onClick={() => {
                setDraft(applied);
                setFilterOpen(true);
              }}
            >
              Filters{activeCount > 0 ? ` (${activeCount})` : ""}
            </Button>
          </div>
        }
      />

      {fetchStatus && <FetchStatusLine status={fetchStatus} />}

      {chips.length > 0 && (
        <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {chips.map((chip) => {
            const selected = Boolean(chip.status && applied.status === chip.status);
            const content = (
              <>
                <span className="block text-xs font-semibold uppercase tracking-wide text-muted">{chip.label}</span>
                <span className="mt-1 block text-lg font-bold tabular-nums text-ink">{chip.value}</span>
              </>
            );
            const base = "min-h-11 rounded-xl border bg-surface px-3 py-2 text-left shadow-sm";
            return chip.status ? (
              <button
                key={chip.key}
                type="button"
                aria-pressed={selected}
                onClick={() => setStatus(chip.status!)}
                className={cn(
                  base,
                  "transition-colors hover:border-accent/60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
                  selected ? "border-accent ring-1 ring-accent" : "border-border",
                )}
              >
                {content}
              </button>
            ) : (
              <div key={chip.key} className={cn(base, "border-border")}>
                {content}
              </div>
            );
          })}
        </div>
      )}

      {activeCount > 0 && (
        <p className="mb-3 text-sm text-muted">
          Showing{" "}
          {[
            applied.job_id && personName(applied.job_id),
            applied.type && MEETING_TYPE_LABELS[applied.type],
            applied.status && MEETING_STATUS_LABELS[applied.status],
            applied.date_from && `from ${formatDate(applied.date_from)}`,
            applied.date_to && `to ${formatDate(applied.date_to)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
          .{" "}
          <button
            type="button"
            className="min-h-9 font-semibold text-accent hover:underline"
            onClick={() => {
              setApplied(emptyFilters);
              setPage(1);
            }}
          >
            Clear filters
          </button>
        </p>
      )}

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
        onPageSizeChange={(size) => {
          setPageSize(size);
          setPage(1);
        }}
        search={search}
        onSearch={(value) => {
          setSearch(value);
          setPage(1);
        }}
        searchPlaceholder="Search customer, mobile, lead code or employee"
        emptyTitle="No meetings found"
        minWidthClass="min-w-[1100px]"
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete this meeting?"
        message="This cannot be undone. It will not be fetched again."
        loading={deleting}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void remove()}
      />

      <FilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        onApply={() => {
          setApplied(draft);
          setPage(1);
        }}
        onReset={() => {
          setDraft(emptyFilters);
          setApplied(emptyFilters);
          setPage(1);
          setFilterOpen(false);
        }}
        activeCount={Object.values(draft).filter(Boolean).length}
      >
        <div className="space-y-3">
          <Select
            label="Employee"
            value={draft.job_id}
            onChange={(event) => setDraft({ ...draft, job_id: event.target.value })}
            options={employeeOptions}
          />
          <Select label="Type" value={draft.type} onChange={(event) => setDraft({ ...draft, type: event.target.value })} options={TYPE_OPTIONS} />
          <Select
            label="Status"
            value={draft.status}
            onChange={(event) => setDraft({ ...draft, status: event.target.value })}
            options={STATUS_OPTIONS}
          />
          <div className="grid grid-cols-2 gap-2">
            <DateInput label="From date" value={draft.date_from} onChange={(event) => setDraft({ ...draft, date_from: event.target.value })} />
            <DateInput label="To date" value={draft.date_to} onChange={(event) => setDraft({ ...draft, date_to: event.target.value })} />
          </div>
        </div>
      </FilterDrawer>
    </>
  );
}
