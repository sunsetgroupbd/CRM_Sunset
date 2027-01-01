"use client";

import {
  ChevronLeft,
  ChevronRight,
  Download,
  Filter,
  MessageCircle,
  Phone,
  Plus,
  Search,
  Shuffle,
  Trash2,
  UserRoundCheck,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { useAuth } from "@/components/auth/AuthProvider";
import { LeadBulkModal, type BulkKind } from "@/components/crm/LeadBulkModal";
import { LeadFormModal } from "@/components/crm/LeadFormModal";
import {
  statusToneForLead,
  toOptions,
  useAssignableUsers,
  useCrmLookups,
  userOptions,
} from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { Checkbox } from "@/components/ui/Checkbox";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { FilterDrawer } from "@/components/ui/FilterDrawer";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { useToast } from "@/components/ui/Toast";
import { api, apiDownload, ApiError, saveBlob } from "@/lib/api";
import { formatDate, formatDateTime, formatNumber, titleCase, whatsappLink } from "@/lib/format";
import type { CrmAssigneeLeadSummary, CrmLead, CrmLeadsPage, CrmScope } from "@/lib/types";

const FILTER_KEYS = [
  "stage_id",
  "status",
  "lead_type",
  "source_id",
  "category_id",
  "sr_id",
  "cr_id",
  "team_id",
  "area_id",
  "project_id",
  "profession_id",
  "creator_id",
  "campaign_id",
  "occasion",
  "date_from",
  "date_to",
] as const;

type FilterKey = (typeof FILTER_KEYS)[number];
type Filters = Record<FilterKey, string>;

const emptyFilters = Object.fromEntries(FILTER_KEYS.map((key) => [key, ""])) as Filters;

const FILTER_LABELS: Record<FilterKey, string> = {
  stage_id: "Stage",
  status: "Status",
  lead_type: "Lead type",
  source_id: "Source",
  category_id: "Category",
  sr_id: "SE",
  cr_id: "CR",
  team_id: "Team",
  area_id: "Area",
  project_id: "Project",
  profession_id: "Profession",
  creator_id: "Created by",
  campaign_id: "Campaign",
  occasion: "Occasion",
  date_from: "From",
  date_to: "To",
};

const LEAD_TYPE_LABELS: Record<string, string> = {
  non_converted: "Open leads",
  converted: "Converted",
  new: "New (never contacted)",
  sold: "Sold",
  without_stage: "Without a stage",
};

export default function LeadsPage() {
  return (
    <PermissionGate group="crm">
      <Suspense>
        <KeyedWorkspace />
      </Suspense>
    </PermissionGate>
  );
}

// A new ?search= or ?new=1 (from the top bar) starts the workspace fresh.
function KeyedWorkspace() {
  const params = useSearchParams();
  return <LeadsWorkspace key={params.toString()} />;
}

function LeadsWorkspace() {
  const toast = useToast();
  const { can } = useAuth();
  const { lookups } = useCrmLookups();
  const { users } = useAssignableUsers();

  const [search, setSearch] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [draft, setDraft] = useState<Filters>(emptyFilters);
  const [applied, setApplied] = useState<Filters>(emptyFilters);
  const [filterOpen, setFilterOpen] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [sort, setSort] = useState("lead_date");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [rows, setRows] = useState<CrmLead[]>([]);
  const [assigneeLeads, setAssigneeLeads] = useState<Record<string, CrmAssigneeLeadSummary[]>>({});
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [allFiltered, setAllFiltered] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<CrmLead | null>(null);
  const [bulk, setBulk] = useState<BulkKind>(null);
  const [exporting, setExporting] = useState(false);
  const [scope, setScope] = useState<CrmScope | null>(null);
  const canReassign = Boolean(scope?.can_reassign);

  // Debounce the search box so the list is not reloaded on every key press.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearchTerm(search.trim());
      setPage(1);
    }, 350);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    api
      .get<CrmScope>("/crm/me/scope")
      .then(setScope)
      .catch(() => setScope(null));
  }, []);

  const teams = useMemo(() => {
    const map = new Map<string, string>();
    for (const person of users) {
      if (person.team_id && person.team_name) map.set(person.team_id, person.team_name);
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }));
  }, [users]);

  const newAssignmentStageId = useMemo(
    () =>
      (lookups["lead-stages"] ?? []).find((stage) => stage.name.trim().toLowerCase() === "new assignment")?.id ?? null,
    [lookups],
  );
  const isNewAssignment = Boolean(newAssignmentStageId && applied.stage_id === newAssignmentStageId);

  // Only the filters (no paging) are reused for export and "apply to all filtered".
  const filterQuery = useMemo(() => {
    const query: Record<string, string> = {};
    for (const key of FILTER_KEYS) {
      if (applied[key]) query[key] = applied[key];
    }
    if (searchTerm) query.search = searchTerm;
    return query;
  }, [applied, searchTerm]);

  const params = useMemo(
    () => ({ ...filterQuery, page, page_size: pageSize, sort, order }),
    [filterQuery, page, pageSize, sort, order],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.get<CrmLeadsPage>("/crm/leads", params);
      setRows(data.items);
      setAssigneeLeads(data.assignee_leads ?? {});
      setTotal(data.total);
      setSelected(new Set());
      setAllFiltered(false);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The lead list could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [params]);

  useEffect(() => {
    void load();
  }, [load]);

  // Deep links such as /crm/leads?stage_id=... or ?lead_type=new from the dashboard.
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const next = { ...emptyFilters };
    let any = false;
    for (const key of FILTER_KEYS) {
      const value = query.get(key);
      if (value) {
        next[key] = value;
        any = true;
      }
    }
    if (any) {
      setApplied(next);
      setDraft(next);
    }
    const term = query.get("search");
    if (term) {
      setSearch(term);
      setSearchTerm(term);
    }
    if (query.get("new") === "1") setFormOpen(true);
  }, []);

  const activeKeys = FILTER_KEYS.filter((key) => Boolean(applied[key]));
  const activeFilterCount = activeKeys.length;
  const pageAllSelected = rows.length > 0 && selected.size === rows.length;

  function applyFilters() {
    setApplied(draft);
    setPage(1);
  }

  function resetFilters() {
    setDraft(emptyFilters);
    setApplied(emptyFilters);
    setSearch("");
    setSearchTerm("");
    setPage(1);
  }

  function toggleSort(key: string) {
    if (sort === key) {
      setOrder((current) => (current === "asc" ? "desc" : "asc"));
    } else {
      setSort(key);
      setOrder("asc");
    }
    setPage(1);
  }

  function toggleSelected(id: string) {
    setAllFiltered(false);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setAllFiltered(false);
    setSelected(pageAllSelected ? new Set() : new Set(rows.map((row) => row.id)));
  }

  const selectedCount = allFiltered ? total : selected.size;
  const bulkTarget = allFiltered
    ? { filters: filterQuery }
    : { lead_ids: Array.from(selected) };

  async function exportRows(onlySelected: boolean) {
    setExporting(true);
    try {
      const query: Record<string, string> = { ...filterQuery };
      if (onlySelected && !allFiltered) query.ids = Array.from(selected).join(",");
      const blob = await apiDownload("/crm/leads/export", query);
      saveBlob(blob, `crm-leads-${new Date().toISOString().slice(0, 10)}.xlsx`);
      toast.success("Export downloaded.");
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The export could not be created.");
    } finally {
      setExporting(false);
    }
  }

  const standardColumns: DataColumn<CrmLead>[] = [
    {
      key: "select",
      header: "",
      className: "w-10",
      render: (row) => (
        <Checkbox
          checked={selected.has(row.id)}
          onChange={() => toggleSelected(row.id)}
          srOnlyLabel={`Select ${row.lead_code}`}
        />
      ),
    },
    {
      key: "name",
      header: "Lead",
      sortable: true,
      className: "max-w-[280px]",
      render: (row) => (
        <div className="min-w-0">
          <Link href={`/crm/leads/${row.id}`} className="font-semibold text-primary hover:text-accent">
            {row.name}
          </Link>
          <p className="text-xs text-muted">{row.lead_code}</p>
          {row.address && <p className="truncate text-xs text-muted">{row.address}</p>}
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <StatusBadge tone="accent">{row.stage_name ?? "No stage"}</StatusBadge>
            {row.source_name && <span className="text-xs text-muted">{row.source_name}</span>}
            {row.status !== "active" && (
              <StatusBadge tone={statusToneForLead(row.status)}>{titleCase(row.status)}</StatusBadge>
            )}
          </div>
        </div>
      ),
    },
    {
      key: "mobile",
      header: "Mobile",
      sortable: true,
      render: (row) => (
        <a href={`tel:${row.mobile}`} className="text-sm font-medium text-ink hover:text-accent">
          {row.mobile}
        </a>
      ),
    },
    {
      key: "assigned_sr_name",
      header: "SE",
      render: (row) => (
        <div>
          <p className="text-sm text-ink">{row.assigned_sr_name ?? "Unassigned"}</p>
          {row.team_name && <p className="text-xs text-muted">{row.team_name}</p>}
        </div>
      ),
    },
    {
      key: "assigned_cr_name",
      header: "CR",
      render: (row) => <span className="text-sm text-ink">{row.assigned_cr_name ?? "—"}</span>,
    },
    {
      key: "last_activity_at",
      header: "Last activity",
      sortable: true,
      render: (row) =>
        row.last_activity_at ? (
          <span className="text-sm text-ink">{formatDate(row.last_activity_at)}</span>
        ) : (
          <span className="text-sm text-muted">Never</span>
        ),
    },
    {
      key: "next_activity_at",
      header: "Next activity",
      sortable: true,
      render: (row) => <NextActivity row={row} />,
    },
    {
      key: "actions",
      header: "Actions",
      render: (row) => <RowActions row={row} canEdit={can("crm", "edit")} onEdit={() => openEdit(row)} onDelete={() => void deleteOne(row)} canDelete={can("crm", "delete")} />,
    },
  ];

  const newAssignmentColumns: DataColumn<CrmLead>[] = [
    standardColumns[0],
    {
      key: "name",
      header: "Lead Name",
      sortable: true,
      className: "max-w-[220px]",
      render: (row) => (
        <div className="min-w-0">
          <Link href={`/crm/leads/${row.id}`} className="font-semibold text-primary hover:text-accent">
            {row.name}
          </Link>
          <p className="text-xs text-muted">{row.lead_code}</p>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <StatusBadge tone="accent">{row.stage_name ?? "No stage"}</StatusBadge>
            {row.status !== "active" && (
              <StatusBadge tone={statusToneForLead(row.status)}>{titleCase(row.status)}</StatusBadge>
            )}
          </div>
        </div>
      ),
    },
    {
      key: "mobile",
      header: "Number",
      sortable: true,
      render: (row) => (
        <a href={`tel:${row.mobile}`} className="text-sm font-semibold text-ink hover:text-accent">
          {row.mobile}
        </a>
      ),
    },
    {
      key: "assigned_employee",
      header: "Assigned employee",
      render: (row) => <AssignedEmployee row={row} />,
    },
    {
      key: "assignee_leads",
      header: "All leads of this employee",
      render: (row) => {
        const employee = primaryAssignee(row);
        return (
          <AssigneeLeadsList
            assignee={employee}
            leads={employee ? assigneeLeads[employee.id] ?? [] : []}
          />
        );
      },
    },
    standardColumns[standardColumns.length - 1],
  ];

  const columns = isNewAssignment ? newAssignmentColumns : standardColumns;

  function openEdit(row: CrmLead) {
    setEditing(row);
    setFormOpen(true);
  }

  async function deleteOne(row: CrmLead) {
    if (!window.confirm(`Delete ${row.name} (${row.lead_code})?`)) return;
    try {
      await api.delete(`/crm/leads/${row.id}`);
      toast.success("Lead deleted.");
      void load();
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The lead could not be deleted.");
    }
  }

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <>
      <PageHeader
        title="Leads"
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              leftIcon={<Download className="h-4 w-4" aria-hidden="true" />}
              onClick={() => void exportRows(false)}
              loading={exporting}
            >
              Export Excel
            </Button>
            {can("crm", "edit") && (
              <Button
                leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}
                onClick={() => {
                  setEditing(null);
                  setFormOpen(true);
                }}
              >
                New lead
              </Button>
            )}
          </div>
        }
      />

      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative w-full sm:max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden="true" />
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search name, mobile, address or code"
            aria-label="Search leads by name, mobile, address or code"
            className="min-h-11 w-full rounded-lg border border-border bg-surface pl-9 pr-3 text-base text-ink placeholder:text-muted/70 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
          />
        </div>
        <Button
          variant="secondary"
          leftIcon={<Filter className="h-4 w-4" aria-hidden="true" />}
          onClick={() => {
            setDraft(applied);
            setFilterOpen(true);
          }}
        >
          Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
        </Button>
      </div>

      {(activeFilterCount > 0 || searchTerm) && (
        <div className="mb-3 flex flex-wrap items-center gap-2">
          {activeKeys.map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => {
                const next = { ...applied, [key]: "" };
                setApplied(next);
                setDraft(next);
                setPage(1);
              }}
              className="inline-flex min-h-9 items-center gap-1 rounded-full bg-accent-soft px-3 text-xs font-semibold text-accent"
              aria-label={`Remove filter ${FILTER_LABELS[key]}`}
            >
              {FILTER_LABELS[key]}: {filterValueLabel(key, applied[key], lookups, teams, users)} ✕
            </button>
          ))}
          <button
            type="button"
            onClick={resetFilters}
            className="inline-flex min-h-9 items-center px-2 text-sm font-semibold text-muted hover:text-ink"
          >
            Clear all
          </button>
        </div>
      )}

      {selectedCount > 0 && can("crm", "edit") && (
        <Card className="sticky top-2 z-20 mb-3 border-accent/40 shadow-pop">
          <CardBody className="space-y-2 py-3 md:py-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-sm font-semibold text-ink">
                {allFiltered ? `All ${formatNumber(total)} matching leads selected` : `${selected.size} lead(s) selected`}
              </p>
              {!allFiltered && pageAllSelected && total > rows.length && (
                <button
                  type="button"
                  onClick={() => setAllFiltered(true)}
                  className="min-h-9 text-sm font-semibold text-accent hover:underline"
                >
                  Select all {formatNumber(total)} matching leads
                </button>
              )}
              {allFiltered && (
                <button type="button" onClick={() => setAllFiltered(false)} className="min-h-9 text-sm font-semibold text-muted hover:text-ink">
                  Only this page
                </button>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              {canReassign && (
                <>
                  <Button size="sm" variant="secondary" leftIcon={<UserRoundCheck className="h-4 w-4" aria-hidden="true" />} onClick={() => setBulk("assign")}>
                    Assign
                  </Button>
                  <Button size="sm" variant="secondary" leftIcon={<Users className="h-4 w-4" aria-hidden="true" />} onClick={() => setBulk("transfer")}>
                    Transfer
                  </Button>
                  <Button size="sm" variant="secondary" leftIcon={<Shuffle className="h-4 w-4" aria-hidden="true" />} onClick={() => setBulk("shuffle")}>
                    Shuffle
                  </Button>
                </>
              )}
              {!allFiltered && (
                <>
                  <Button size="sm" variant="secondary" leftIcon={<MessageCircle className="h-4 w-4" aria-hidden="true" />} onClick={() => setBulk("sms")}>
                    Send SMS
                  </Button>
                  <Button size="sm" variant="secondary" onClick={() => setBulk("wish")}>
                    Wish SMS
                  </Button>
                </>
              )}
              <Button size="sm" variant="secondary" onClick={() => setBulk("convert")}>
                Convert to Customer
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setBulk("junk")}>
                Move to Junk
              </Button>
              {can("crm", "delete") && (
                <Button size="sm" variant="danger" leftIcon={<Trash2 className="h-4 w-4" aria-hidden="true" />} onClick={() => setBulk("delete")}>
                  Delete
                </Button>
              )}
              <Button
                size="sm"
                variant="secondary"
                leftIcon={<Download className="h-4 w-4" aria-hidden="true" />}
                loading={exporting}
                onClick={() => void exportRows(true)}
              >
                Export Excel
              </Button>
            </div>
          </CardBody>
        </Card>
      )}

      {isNewAssignment && (
        <p className="mb-3 text-sm text-muted">Only leads assigned to an employee are shown.</p>
      )}

      {/* Desktop and tablet: table. */}
      <div className="hidden md:block">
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
          sortBy={sort}
          sortOrder={order}
          onSort={toggleSort}
          toolbarExtra={
            <Checkbox
              checked={pageAllSelected}
              onChange={toggleAll}
              label="Select this page"
              disabled={rows.length === 0}
            />
          }
          emptyTitle="No leads found"
          emptyAction={
            can("crm", "edit") ? (
              <Button onClick={() => setFormOpen(true)} leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                New lead
              </Button>
            ) : undefined
          }
          minWidthClass={isNewAssignment ? "min-w-[1250px]" : "min-w-[1100px]"}
        />
      </div>

      {/* Phone: cards, so nothing needs sideways scrolling. */}
      <div className="md:hidden">
        <MobileLeadList
          rows={rows}
          loading={loading}
          error={error}
          onRetry={() => void load()}
          selected={selected}
          onToggle={toggleSelected}
          onToggleAll={toggleAll}
          pageAllSelected={pageAllSelected}
          canEdit={can("crm", "edit")}
          onEdit={openEdit}
          page={page}
          totalPages={totalPages}
          onPage={setPage}
          pageSize={pageSize}
          onPageSize={(size) => {
            setPageSize(size);
            setPage(1);
          }}
          isNewAssignment={isNewAssignment}
          assigneeLeads={assigneeLeads}
        />
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-sm text-muted">
        <span>{formatNumber(total)} lead(s)</span>
        <span className="text-xs">
          Showing: {scope?.label ?? "your leads"}
        </span>
      </div>

      <LeadFormModal
        open={formOpen}
        lead={editing}
        lookups={lookups}
        users={users}
        onClose={() => {
          setFormOpen(false);
          setEditing(null);
        }}
        onSaved={() => {
          setFormOpen(false);
          setEditing(null);
          void load();
        }}
      />

      <FilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        onApply={applyFilters}
        onReset={resetFilters}
        activeCount={FILTER_KEYS.filter((key) => Boolean(draft[key])).length}
      >
        <div className="space-y-3">
          <Select label="Stage" value={draft.stage_id} onChange={(event) => setDraft({ ...draft, stage_id: event.target.value })} options={[{ value: "", label: "Any stage" }, { value: "none", label: "No stage" }, ...toOptions(lookups["lead-stages"])]} />
          <Select
            label="Lead status"
            value={draft.status}
            onChange={(event) => setDraft({ ...draft, status: event.target.value })}
            options={[
              { value: "", label: "Active and converted (junk hidden)" },
              { value: "active", label: "Active only" },
              { value: "converted", label: "Converted" },
              { value: "junk", label: "Junk" },
              { value: "deleted", label: "Deleted" },
            ]}
          />
          <Select
            label="Lead type"
            value={draft.lead_type}
            onChange={(event) => setDraft({ ...draft, lead_type: event.target.value })}
            options={[
              { value: "", label: "All lead types" },
              ...Object.entries(LEAD_TYPE_LABELS).map(([value, label]) => ({ value, label })),
            ]}
          />
          <Select label="Source" value={draft.source_id} onChange={(event) => setDraft({ ...draft, source_id: event.target.value })} options={toOptions(lookups["lead-sources"], "Any source")} />
          <Select label="Campaign" value={draft.campaign_id} onChange={(event) => setDraft({ ...draft, campaign_id: event.target.value })} options={toOptions(lookups.campaigns, "Any campaign")} />
          <Select label="Category" value={draft.category_id} onChange={(event) => setDraft({ ...draft, category_id: event.target.value })} options={toOptions(lookups["lead-categories"], "Any category")} />
          <Select label="Sales Executive (SE)" value={draft.sr_id} onChange={(event) => setDraft({ ...draft, sr_id: event.target.value })} options={[{ value: "", label: "Anyone" }, { value: "any", label: "All assigned" }, ...userOptions(users).slice(1)]} />
          <Select label="Customer representative (CR)" value={draft.cr_id} onChange={(event) => setDraft({ ...draft, cr_id: event.target.value })} options={userOptions(users, "Anyone")} />
          <Select label="Team" value={draft.team_id} onChange={(event) => setDraft({ ...draft, team_id: event.target.value })} options={[{ value: "", label: "Any team" }, ...teams.map((team) => ({ value: team.id, label: team.name }))]} />
          <Select label="Area" value={draft.area_id} onChange={(event) => setDraft({ ...draft, area_id: event.target.value })} options={toOptions(lookups.areas, "Any area")} />
          <Select label="Interested project" value={draft.project_id} onChange={(event) => setDraft({ ...draft, project_id: event.target.value })} options={toOptions(lookups.projects, "Any project")} />
          <Select label="Profession" value={draft.profession_id} onChange={(event) => setDraft({ ...draft, profession_id: event.target.value })} options={toOptions(lookups.professions, "Any profession")} />
          <Select label="Created by" value={draft.creator_id} onChange={(event) => setDraft({ ...draft, creator_id: event.target.value })} options={userOptions(users, "Anyone")} />
          <Select
            label="Occasion"
            value={draft.occasion}
            onChange={(event) => setDraft({ ...draft, occasion: event.target.value })}
            options={[
              { value: "", label: "No occasion filter" },
              { value: "birthday", label: "Birthday" },
              { value: "anniversary", label: "Anniversary" },
            ]}
          />
          <div className="grid grid-cols-2 gap-2">
            <DateInput label={draft.occasion ? "Occasion from" : "Lead date from"} value={draft.date_from} onChange={(event) => setDraft({ ...draft, date_from: event.target.value })} />
            <DateInput label={draft.occasion ? "Occasion to" : "Lead date to"} value={draft.date_to} onChange={(event) => setDraft({ ...draft, date_to: event.target.value })} />
          </div>
        </div>
      </FilterDrawer>

      <LeadBulkModal
        kind={bulk}
        target={bulkTarget}
        count={selectedCount}
        users={users}
        onClose={() => setBulk(null)}
        onDone={(message) => {
          toast.success(message);
          setBulk(null);
          void load();
        }}
        onError={(message) => toast.error(message)}
      />
    </>
  );
}

type AssignedEmployeeInfo = {
  id: string;
  name: string;
  jobId: string | null;
  phone: string | null;
};

function primaryAssignee(row: CrmLead): AssignedEmployeeInfo | null {
  if (row.assigned_sr_id) {
    return {
      id: row.assigned_sr_id,
      name: row.assigned_sr_name ?? "Assigned employee",
      jobId: row.assigned_sr_job_id ?? null,
      phone: row.assigned_sr_phone ?? null,
    };
  }
  if (row.assigned_cr_id) {
    return {
      id: row.assigned_cr_id,
      name: row.assigned_cr_name ?? "Assigned employee",
      jobId: row.assigned_cr_job_id ?? null,
      phone: row.assigned_cr_phone ?? null,
    };
  }
  return null;
}

function AssignedEmployee({ row }: { row: CrmLead }) {
  const employee = primaryAssignee(row);
  if (!employee) {
    return <span className="text-sm text-muted">Unassigned</span>;
  }
  return (
    <div className="space-y-0.5">
      <p className="text-sm font-semibold text-ink">{employee.name}</p>
      <p className="text-xs text-muted">Job ID: {employee.jobId ?? "Not set"}</p>
      {employee.phone ? (
        <a href={`tel:${employee.phone}`} className="text-sm font-semibold text-primary hover:text-accent">
          {employee.phone}
        </a>
      ) : (
        <p className="text-xs font-semibold text-danger">Mobile number missing</p>
      )}
    </div>
  );
}

function AssigneeLeadsList({
  assignee,
  leads,
}: {
  assignee: AssignedEmployeeInfo | null;
  leads: CrmAssigneeLeadSummary[];
}) {
  if (!assignee) {
    return <span className="text-sm text-muted">Unassigned</span>;
  }
  if (leads.length === 0) {
    return <span className="text-sm text-muted">No leads.</span>;
  }
  return (
    <div className="min-w-0">
      <p className="text-xs font-semibold text-ink">{formatNumber(leads.length)} lead(s)</p>
      <ul className="mt-1 max-h-36 space-y-1 overflow-y-auto pr-1 text-xs">
        {leads.map((lead) => (
          <li key={lead.id} className="flex min-w-0 items-start gap-1.5">
            <Link href={`/crm/leads/${lead.id}`} className="min-w-0 flex-1 truncate font-semibold text-primary hover:text-accent">
              {lead.name}
            </Link>
            <a href={`tel:${lead.mobile}`} className="shrink-0 text-ink hover:text-accent">
              {lead.mobile}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}

function NextActivity({ row }: { row: CrmLead }) {
  if (!row.next_activity_at) return <span className="text-sm text-muted">Not scheduled</span>;
  const overdue = row.status === "active" && new Date(row.next_activity_at).getTime() < Date.now();
  return (
    <div>
      <p className={`text-sm ${overdue ? "font-semibold text-danger" : "text-ink"}`}>{formatDateTime(row.next_activity_at)}</p>
      <p className="text-xs text-muted">
        {titleCase(row.next_activity_type ?? "follow_up")}
        {overdue ? " · overdue" : ""}
      </p>
    </div>
  );
}

function RowActions({
  row,
  canEdit,
  canDelete,
  onEdit,
  onDelete,
}: {
  row: CrmLead;
  canEdit: boolean;
  canDelete: boolean;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const link = "inline-flex min-h-11 items-center rounded-lg px-2.5 text-sm font-semibold hover:bg-neutralsoft";
  return (
    <div className="flex flex-wrap items-center gap-0.5">
      <a href={`tel:${row.mobile}`} className={`${link} text-primary`} aria-label={`Call ${row.name}`}>
        <Phone className="h-4 w-4" aria-hidden="true" />
      </a>
      {canEdit && row.status === "active" && (
        <Link href={`/crm/leads/${row.id}/follow-up`} className={`${link} text-accent`}>
          Follow up
        </Link>
      )}
      {canEdit && (
        <button type="button" onClick={onEdit} className={`${link} text-muted hover:text-ink`}>
          Edit
        </button>
      )}
      {canDelete && (
        <button type="button" onClick={onDelete} className={`${link} text-danger`} aria-label={`Delete ${row.name}`}>
          <Trash2 className="h-4 w-4" aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

function MobileLeadList({
  rows,
  loading,
  error,
  onRetry,
  selected,
  onToggle,
  onToggleAll,
  pageAllSelected,
  canEdit,
  onEdit,
  page,
  totalPages,
  onPage,
  pageSize,
  onPageSize,
  isNewAssignment,
  assigneeLeads,
}: {
  rows: CrmLead[];
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  selected: Set<string>;
  onToggle: (id: string) => void;
  onToggleAll: () => void;
  pageAllSelected: boolean;
  canEdit: boolean;
  onEdit: (row: CrmLead) => void;
  page: number;
  totalPages: number;
  onPage: (page: number) => void;
  pageSize: number;
  onPageSize: (size: number) => void;
  isNewAssignment: boolean;
  assigneeLeads: Record<string, CrmAssigneeLeadSummary[]>;
}) {
  if (error) {
    return (
      <div className="rounded-xl border border-border bg-surface p-4" role="alert">
        <p className="text-sm font-semibold text-danger">We could not load this list.</p>
        <p className="mt-1 text-sm text-muted">{error}</p>
        <Button className="mt-3" variant="secondary" size="sm" onClick={onRetry}>
          Try again
        </Button>
      </div>
    );
  }
  if (loading) {
    return (
      <div className="space-y-3" aria-busy="true" aria-label="Loading leads">
        {Array.from({ length: 4 }).map((_, index) => (
          <div key={index} className="skeleton h-32 w-full" />
        ))}
      </div>
    );
  }
  if (rows.length === 0) {
    return (
      <div className="rounded-xl border border-border bg-surface p-6 text-center">
        <p className="text-card font-semibold text-ink">No leads found</p>
      </div>
    );
  }
  return (
    <div className="space-y-3">
      <Checkbox checked={pageAllSelected} onChange={onToggleAll} label="Select this page" />
      <ul className="space-y-3">
        {rows.map((row) => {
          const whatsapp = whatsappLink(row.mobile);
          const employee = primaryAssignee(row);
          const employeeLeads = employee ? assigneeLeads[employee.id] ?? [] : [];
          return (
            <li key={row.id} className="rounded-xl border border-border bg-surface p-3 shadow-card">
              <div className="flex items-start gap-2">
                <Checkbox
                  checked={selected.has(row.id)}
                  onChange={() => onToggle(row.id)}
                  srOnlyLabel={`Select ${row.lead_code}`}
                  className="shrink-0"
                />
                <div className="min-w-0 flex-1">
                  <Link href={`/crm/leads/${row.id}`} className="block break-words text-base font-semibold text-primary">
                    {row.name}
                  </Link>
                  <p className="text-xs text-muted">
                    {row.lead_code}
                    {row.source_name ? ` · ${row.source_name}` : ""}
                  </p>
                  {row.address && <p className="mt-0.5 line-clamp-2 text-xs text-muted">{row.address}</p>}
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    <StatusBadge tone="accent">{row.stage_name ?? "No stage"}</StatusBadge>
                    {row.status !== "active" && (
                      <StatusBadge tone={statusToneForLead(row.status)}>{titleCase(row.status)}</StatusBadge>
                    )}
                  </div>
                </div>
              </div>
              {isNewAssignment ? (
                <div className="mt-2 space-y-2 text-xs">
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-muted">Number</p>
                    <a href={`tel:${row.mobile}`} className="text-sm font-semibold text-ink hover:text-accent">
                      {row.mobile}
                    </a>
                  </div>
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-muted">Assigned employee</p>
                    <AssignedEmployee row={row} />
                  </div>
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-muted">All leads of this employee</p>
                    <AssigneeLeadsList assignee={employee} leads={employeeLeads} />
                  </div>
                </div>
              ) : (
              <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
                <div>
                  <dt className="font-semibold uppercase tracking-wide text-muted">SE</dt>
                  <dd className="text-ink">{row.assigned_sr_name ?? "Unassigned"}</dd>
                </div>
                <div>
                  <dt className="font-semibold uppercase tracking-wide text-muted">CR</dt>
                  <dd className="text-ink">{row.assigned_cr_name ?? "—"}</dd>
                </div>
                <div>
                  <dt className="font-semibold uppercase tracking-wide text-muted">Last activity</dt>
                  <dd className="text-ink">{row.last_activity_at ? formatDate(row.last_activity_at) : "Never"}</dd>
                </div>
                <div>
                  <dt className="font-semibold uppercase tracking-wide text-muted">Next activity</dt>
                  <dd>
                    <NextActivity row={row} />
                  </dd>
                </div>
              </dl>
              )}
              <div className="mt-2 flex flex-wrap gap-2 border-t border-border pt-2">
                <a href={`tel:${row.mobile}`} className="inline-flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-lg bg-accent-soft px-3 text-sm font-semibold text-accent">
                  <Phone className="h-4 w-4" aria-hidden="true" /> {row.mobile}
                </a>
                {whatsapp && (
                  <a href={whatsapp} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-11 items-center justify-center rounded-lg bg-success-soft px-3 text-sm font-semibold text-success" aria-label={`WhatsApp ${row.name}`}>
                    <MessageCircle className="h-4 w-4" aria-hidden="true" />
                  </a>
                )}
                {canEdit && row.status === "active" && (
                  <Link href={`/crm/leads/${row.id}/follow-up`} className="inline-flex min-h-11 items-center rounded-lg border border-border px-3 text-sm font-semibold text-primary">
                    Follow up
                  </Link>
                )}
                {canEdit && (
                  <button type="button" onClick={() => onEdit(row)} className="inline-flex min-h-11 items-center rounded-lg border border-border px-3 text-sm font-semibold text-muted">
                    Edit
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted disabled:opacity-40"
          onClick={() => onPage(page - 1)}
          disabled={page <= 1}
          aria-label="Previous page"
        >
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
        </button>
        <span className="text-sm text-muted">
          Page {page} of {totalPages}
        </span>
        <button
          type="button"
          className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted disabled:opacity-40"
          onClick={() => onPage(page + 1)}
          disabled={page >= totalPages}
          aria-label="Next page"
        >
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <label className="flex items-center justify-end gap-2 text-sm text-muted">
        Rows per page
        <select
          value={pageSize}
          onChange={(event) => onPageSize(Number(event.target.value))}
          className="min-h-11 rounded-lg border border-border bg-surface px-2 text-sm text-ink"
          aria-label="Rows per page"
        >
          {[10, 25, 50, 100].map((size) => (
            <option key={size} value={size}>
              {size}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

function filterValueLabel(
  key: FilterKey,
  value: string,
  lookups: ReturnType<typeof useCrmLookups>["lookups"],
  teams: { id: string; name: string }[],
  users: ReturnType<typeof useAssignableUsers>["users"],
): string {
  if (key === "date_from" || key === "date_to") return formatDate(value);
  if (key === "lead_type") return LEAD_TYPE_LABELS[value] ?? titleCase(value);
  if (key === "status" || key === "occasion") return titleCase(value);
  if (key === "sr_id" && value === "any") return "All assigned";
  if (key === "sr_id" || key === "cr_id" || key === "creator_id") return users.find((person) => person.id === value)?.name ?? "Selected user";
  if (key === "team_id") return teams.find((team) => team.id === value)?.name ?? "Selected team";
  if (key === "stage_id" && value === "none") return "No stage";
  const map: Partial<Record<FilterKey, string>> = {
    stage_id: "lead-stages",
    source_id: "lead-sources",
    category_id: "lead-categories",
    area_id: "areas",
    project_id: "projects",
    profession_id: "professions",
    campaign_id: "campaigns",
  };
  const list = lookups[map[key] ?? ""] ?? [];
  return list.find((item) => item.id === value)?.name ?? value;
}
