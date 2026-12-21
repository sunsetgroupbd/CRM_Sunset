"use client";

import { Filter } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { useAssignableUsers, userOptions } from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { FilterDrawer } from "@/components/ui/FilterDrawer";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge, type StatusTone } from "@/components/ui/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { formatDate, formatUtcDateTime, titleCase } from "@/lib/format";
import type { CrmTransferRow, Page } from "@/lib/types";

const TYPE_OPTIONS = [
  { value: "", label: "All types" },
  { value: "assign", label: "Assign" },
  { value: "transfer", label: "Transfer" },
  { value: "shuffle", label: "Shuffle" },
  { value: "import", label: "Import" },
  { value: "facebook", label: "Facebook" },
  { value: "auto_performance", label: "Automatic (performance)" },
];

const TYPE_TONES: Record<string, StatusTone> = {
  assign: "info",
  transfer: "accent",
  shuffle: "warning",
  import: "neutral",
  facebook: "info",
  auto_performance: "success",
};

type Filters = { type: string; role: string; user_id: string; date_from: string; date_to: string };
const emptyFilters: Filters = { type: "", role: "", user_id: "", date_from: "", date_to: "" };

export default function TransfersPage() {
  return (
    <PermissionGate group="crm">
      <TransferHistory />
    </PermissionGate>
  );
}

function TransferHistory() {
  const { users } = useAssignableUsers();
  const [rows, setRows] = useState<CrmTransferRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [search, setSearch] = useState("");
  const [applied, setApplied] = useState<Filters>(emptyFilters);
  const [draft, setDraft] = useState<Filters>(emptyFilters);
  const [filterOpen, setFilterOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query: Record<string, string | number> = { page, page_size: pageSize };
      for (const [key, value] of Object.entries(applied)) if (value) query[key] = value;
      if (search.trim()) query.search = search.trim();
      const data = await api.get<Page<CrmTransferRow>>("/crm/transfers", query);
      setRows(data.items);
      setTotal(data.total);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The transfer history could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [applied, page, pageSize, search]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 200);
    return () => window.clearTimeout(timer);
  }, [load]);

  const activeCount = Object.values(applied).filter(Boolean).length;

  const columns: DataColumn<CrmTransferRow>[] = [
    {
      key: "created_at",
      header: "Date",
      render: (row) => <span className="whitespace-nowrap text-sm">{formatUtcDateTime(row.created_at)}</span>,
    },
    {
      key: "lead",
      header: "Lead",
      render: (row) => (
        <Link href={`/crm/leads/${row.lead_id}`} className="font-semibold text-primary hover:text-accent">
          {row.lead_name ?? "Lead"}
          <span className="block text-xs font-normal text-muted">{row.lead_code}</span>
        </Link>
      ),
    },
    { key: "from", header: "From", render: (row) => <span className="text-sm">{row.from_user_name ?? "Unassigned"}</span> },
    { key: "to", header: "To", render: (row) => <span className="text-sm font-semibold">{row.to_user_name ?? "Unassigned"}</span> },
    {
      key: "role",
      header: "Role",
      render: (row) => <span className="text-sm uppercase">{(row.assignment_role ?? "sr") === "sr" ? "SE" : "CR"}</span>,
    },
    {
      key: "type",
      header: "Type",
      render: (row) => (
        <StatusBadge tone={TYPE_TONES[row.assignment_type] ?? "neutral"}>{titleCase(row.assignment_type)}</StatusBadge>
      ),
    },
    { key: "by", header: "Done by", render: (row) => <span className="text-sm">{row.created_by_name ?? "System"}</span> },
    { key: "note", header: "Note", render: (row) => <span className="text-sm text-muted">{row.note ?? "—"}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Transfer history"
        actions={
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
        }
      />

      {activeCount > 0 && (
        <p className="mb-3 text-sm text-muted">
          Showing{" "}
          {[
            applied.type && titleCase(applied.type),
            applied.role && applied.role.toUpperCase(),
            applied.user_id && (users.find((person) => person.id === applied.user_id)?.name ?? "one user"),
            applied.date_from && `from ${formatDate(applied.date_from)}`,
            applied.date_to && `to ${formatDate(applied.date_to)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
          .{" "}
          <button
            type="button"
            className="font-semibold text-accent hover:underline"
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
        searchPlaceholder="Search lead name, code or mobile"
        emptyTitle="No transfers found"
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
          <Select label="Type" value={draft.type} onChange={(event) => setDraft({ ...draft, type: event.target.value })} options={TYPE_OPTIONS} />
          <Select
            label="Role"
            value={draft.role}
            onChange={(event) => setDraft({ ...draft, role: event.target.value })}
            options={[
              { value: "", label: "SE and CR" },
              { value: "sr", label: "Sales Executive (SE)" },
              { value: "cr", label: "Customer representative (CR)" },
            ]}
          />
          <Select
            label="Person"
            value={draft.user_id}
            onChange={(event) => setDraft({ ...draft, user_id: event.target.value })}
            options={userOptions(users, "Anyone")}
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
