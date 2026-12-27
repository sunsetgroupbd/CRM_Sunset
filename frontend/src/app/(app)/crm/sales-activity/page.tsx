"use client";

import { Filter, RefreshCw } from "lucide-react";
import Link from "next/link";
import { Suspense, useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { useAssignableUsers } from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { FilterDrawer } from "@/components/ui/FilterDrawer";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Tabs } from "@/components/ui/Tabs";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate, formatNumber, formatUtcDateTime, titleCase } from "@/lib/format";
import type { CrmSalesActivity, CrmSalesActivityFetchStatus, CrmSalesActivityPage } from "@/lib/types";

type Kind = "dial" | "exchange" | "junk";
const TABS: { key: Kind; label: string }[] = [
  { key: "dial", label: "Lead Dials" },
  { key: "exchange", label: "Lead Exchanges" },
  { key: "junk", label: "Junk Leads" },
];
const KIND_WORDS: Record<Kind, string> = { dial: "dials", exchange: "exchanges", junk: "junk leads" };
const JUNK_TONES: Record<string, "warning" | "success" | "neutral"> = { waiting: "warning", given: "success" };

type Filters = { job_id: string; date_from: string; date_to: string; connected: string };
const emptyFilters: Filters = { job_id: "", date_from: "", date_to: "", connected: "" };

export default function SalesActivityPage() {
  return (
    <PermissionGate group="crm">
      <Suspense>
        <SalesActivityView />
      </Suspense>
    </PermissionGate>
  );
}

function duration(seconds: number | null) {
  if (seconds === null || seconds === undefined) return "—";
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return minutes ? `${minutes}m ${rest}s` : `${rest}s`;
}

function Person({ name, jobId }: { name: string | null; jobId: string | null }) {
  return (
    <span className="text-sm text-ink">
      {name ?? (jobId ? `Job ID ${jobId}` : "—")}
      {name && jobId && <span className="block text-xs text-muted">{jobId}</span>}
    </span>
  );
}

function Customer({ row }: { row: CrmSalesActivity }) {
  const name = row.customer_name ?? row.customer_mobile ?? "—";
  if (row.lead_id) {
    return (
      <Link href={`/crm/leads/${row.lead_id}`} className="font-semibold text-primary hover:text-accent">
        {name}
        <span className="block text-xs font-normal text-muted">{[row.lead_code, row.customer_mobile].filter(Boolean).join(" · ")}</span>
      </Link>
    );
  }
  return (
    <span className="text-sm text-ink">
      {name}
      {row.customer_name && row.customer_mobile && <span className="block text-xs text-muted">{row.customer_mobile}</span>}
    </span>
  );
}

function FetchStatusLine({ status }: { status: CrmSalesActivityFetchStatus }) {
  if (!status.configured) return <p className="mb-3 text-sm text-muted">Call Dashboard not connected yet.</p>;
  const lastSuccess = status.last_success_at ? formatUtcDateTime(status.last_success_at) : null;
  if (status.status === "error") {
    return (
      <div className="mb-3 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger" role="status">
        Could not fetch from the Call Dashboard: {status.error}
        {lastSuccess && <span className="block text-xs text-muted">Last successful fetch {lastSuccess}</span>}
      </div>
    );
  }
  const parts = (["dial", "exchange", "junk"] as const)
    .map((kind) => {
      const counts = status.result?.[kind];
      const added = counts ? counts.created + counts.updated : 0;
      return added ? `${added} ${KIND_WORDS[kind]}` : "";
    })
    .filter(Boolean);
  return (
    <p className="mb-3 text-sm text-muted">
      {lastSuccess ? `Fetched from the Call Dashboard ${lastSuccess}` : "Waiting for the first fetch from the Call Dashboard"}
      {parts.length ? ` · ${parts.join(", ")} new or updated` : ""}
      {` · every ${status.interval_minutes} min`}
    </p>
  );
}

function SalesActivityView() {
  const { users } = useAssignableUsers();
  const [kind, setKind] = useState<Kind>("dial");
  const [rows, setRows] = useState<CrmSalesActivity[]>([]);
  const [summary, setSummary] = useState<CrmSalesActivityPage["summary"] | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [applied, setApplied] = useState<Filters>(emptyFilters);
  const [draft, setDraft] = useState<Filters>(emptyFilters);
  const [filterOpen, setFilterOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fetchStatus, setFetchStatus] = useState<CrmSalesActivityFetchStatus | null>(null);
  const [fetching, setFetching] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query: Record<string, string | number> = { kind, page, page_size: pageSize };
      for (const [key, value] of Object.entries(applied)) {
        if (value && !(key === "connected" && kind !== "dial")) query[key] = value;
      }
      if (search.trim()) query.search = search.trim();
      const data = await api.get<CrmSalesActivityPage>("/crm/sales-activity", query);
      setRows(data.items);
      setTotal(data.total);
      setSummary(data.summary);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The sales activity could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [applied, kind, page, pageSize, search]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 200);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    api
      .get<CrmSalesActivityFetchStatus>("/crm/sales-activity/fetch-status")
      .then(setFetchStatus)
      .catch(() => setFetchStatus(null));
  }, []);

  async function refresh() {
    setFetching(true);
    try {
      setFetchStatus(await api.post<CrmSalesActivityFetchStatus>("/crm/sales-activity/fetch", {}));
    } catch {
      // The list still reloads; the status line keeps the last known state.
    } finally {
      setFetching(false);
    }
    await load();
  }

  const filterKeys = (Object.keys(applied) as (keyof Filters)[]).filter((key) => key !== "connected" || kind === "dial");
  const activeCount = filterKeys.filter((key) => applied[key]).length;
  const employeeOptions = [
    { value: "", label: "Everyone" },
    ...users
      .filter((person) => person.job_id)
      .map((person) => ({ value: person.job_id as string, label: `${person.name} · ${person.job_id}` })),
  ];
  const personLabel = (jobId: string) => {
    const person = users.find((item) => item.job_id?.toUpperCase() === jobId.toUpperCase());
    return person ? `${person.name} (${person.job_id})` : `Job ID ${jobId}`;
  };

  const when: DataColumn<CrmSalesActivity> = {
    key: "when",
    header: "Date & time",
    render: (row) => (
      <span className="whitespace-nowrap text-sm font-semibold text-ink">{row.happened_at ? formatUtcDateTime(row.happened_at) : "—"}</span>
    ),
  };
  const customer: DataColumn<CrmSalesActivity> = { key: "customer", header: "Lead", render: (row) => <Customer row={row} /> };
  const note: DataColumn<CrmSalesActivity> = {
    key: "note",
    header: kind === "dial" ? "Note" : "Reason",
    render: (row) => <span className="block max-w-[18rem] text-sm text-muted">{row.note ?? "—"}</span>,
  };
  const byAdmin: DataColumn<CrmSalesActivity> = {
    key: "by",
    header: "By admin",
    render: (row) => <Person name={row.by_name} jobId={row.by_job_id} />,
  };
  const junkColumns: DataColumn<CrmSalesActivity>[] = [
    when,
    customer,
    {
      key: "status",
      header: "Status",
      render: (row) =>
        row.result ? <StatusBadge tone={JUNK_TONES[row.result.toLowerCase()] ?? "neutral"}>{titleCase(row.result)}</StatusBadge> : <span className="text-sm">—</span>,
    },
    { key: "from", header: "Marked by", render: (row) => <Person name={row.from_name} jobId={row.from_job_id} /> },
    { key: "holder", header: "Given to", render: (row) => <Person name={row.employee_name} jobId={row.job_id} /> },
    byAdmin,
    note,
  ];
  const columns: DataColumn<CrmSalesActivity>[] =
    kind === "junk"
      ? junkColumns
      : kind === "dial"
      ? [
          when,
          { key: "caller", header: "Caller", render: (row) => <Person name={row.employee_name} jobId={row.job_id} /> },
          customer,
          {
            key: "result",
            header: "Result",
            render: (row) => (
              <div>
                {row.connected === null ? (
                  <span className="text-sm">{row.result ? titleCase(row.result) : "—"}</span>
                ) : (
                  <StatusBadge tone={row.connected ? "success" : "warning"}>{row.connected ? "Connected" : "Not connected"}</StatusBadge>
                )}
                {row.connected !== null &&
                  row.result &&
                  !["connected", "not_connected", "not connected"].includes(row.result.toLowerCase()) && (
                    <p className="mt-1 text-xs text-muted">{titleCase(row.result)}</p>
                  )}
              </div>
            ),
          },
          { key: "duration", header: "Duration", render: (row) => <span className="whitespace-nowrap text-sm">{duration(row.duration_sec)}</span> },
          note,
        ]
      : [
          when,
          customer,
          { key: "from", header: "From", render: (row) => <Person name={row.from_name} jobId={row.from_job_id} /> },
          { key: "to", header: "To", render: (row) => <Person name={row.employee_name} jobId={row.job_id} /> },
          {
            key: "type",
            header: "Type",
            render: (row) => (
              <span className="text-sm">
                {row.result ? titleCase(row.result) : "—"}
                {/* Dashboard: "team" = not dialed in time (14 h for the first holder, 24 h after a move). */}
                {row.result?.toLowerCase() === "team" && <span className="block text-xs text-muted">Not dialed in time</span>}
              </span>
            ),
          },
          byAdmin,
          note,
        ];

  const chips =
    summary && kind === "dial"
      ? [
          { key: "", label: "Dials", value: summary.total },
          { key: "true", label: "Connected", value: summary.connected },
          { key: "false", label: "Not connected", value: summary.not_connected },
        ]
      : summary
        ? [{ key: "", label: kind === "junk" ? "Junk leads" : "Exchanges", value: summary.total }]
        : [];

  return (
    <>
      <PageHeader
        title="Sales Activity"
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

      <Tabs
        ariaLabel="Sales activity"
        className="mb-3"
        items={TABS}
        value={kind}
        onChange={(key) => {
          setKind(key as Kind);
          setPage(1);
        }}
      />

      {chips.length > 0 && (
        <div className="mb-4 grid grid-cols-3 gap-2 sm:max-w-xl">
          {chips.map((chip) => {
            const selected = kind === "dial" && applied.connected === chip.key && chip.key !== "";
            return (
              <button
                key={chip.label}
                type="button"
                aria-pressed={selected}
                disabled={kind !== "dial"}
                onClick={() => {
                  setApplied((current) => ({ ...current, connected: current.connected === chip.key ? "" : chip.key }));
                  setPage(1);
                }}
                className={cn(
                  "min-h-11 rounded-xl border bg-surface px-3 py-2 text-left shadow-sm transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent enabled:hover:border-accent/60",
                  selected ? "border-accent ring-1 ring-accent" : "border-border",
                )}
              >
                <span className="block text-xs font-semibold uppercase tracking-wide text-muted">{chip.label}</span>
                <span className="mt-1 block text-lg font-bold tabular-nums text-ink">{formatNumber(chip.value)}</span>
              </button>
            );
          })}
        </div>
      )}

      {activeCount > 0 && (
        <p className="mb-3 text-sm text-muted">
          Showing{" "}
          {[
            applied.job_id && personLabel(applied.job_id),
            kind === "dial" && applied.connected && (applied.connected === "true" ? "Connected" : "Not connected"),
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
        searchPlaceholder="Search lead, mobile, code or employee"
        emptyTitle={kind === "dial" ? "No dials found" : kind === "junk" ? "No junk leads found" : "No lead exchanges found"}
        minWidthClass="min-w-[900px]"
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
          <Select label="Employee" value={draft.job_id} onChange={(event) => setDraft({ ...draft, job_id: event.target.value })} options={employeeOptions} />
          {kind === "dial" && (
            <Select
              label="Result"
              value={draft.connected}
              onChange={(event) => setDraft({ ...draft, connected: event.target.value })}
              options={[
                { value: "", label: "All" },
                { value: "true", label: "Connected" },
                { value: "false", label: "Not connected" },
              ]}
            />
          )}
          <div className="grid grid-cols-2 gap-2">
            <DateInput label="From date" value={draft.date_from} onChange={(event) => setDraft({ ...draft, date_from: event.target.value })} />
            <DateInput label="To date" value={draft.date_to} onChange={(event) => setDraft({ ...draft, date_to: event.target.value })} />
          </div>
        </div>
      </FilterDrawer>
    </>
  );
}
