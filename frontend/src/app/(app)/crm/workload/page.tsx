"use client";

import { ArrowLeftRight, RefreshCw, Users } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Checkbox } from "@/components/ui/Checkbox";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge, type StatusTone } from "@/components/ui/StatusBadge";
import { Tabs } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatNumber } from "@/lib/format";
import type {
  CrmLeadPatterns,
  CrmPatternGroup,
  CrmRebalancePayload,
  CrmRebalancePreview,
  CrmRebalanceResult,
  CrmWorkload,
  CrmWorkloadBand,
  CrmWorkloadUser,
} from "@/lib/types";

type PageTab = "workload" | "patterns";

const BAND_META: Record<CrmWorkloadBand, { label: string; tone: StatusTone }> = {
  red: { label: "Overloaded", tone: "danger" },
  amber: { label: "Near limit", tone: "warning" },
  green: { label: "OK", tone: "success" },
};

const DAY_OPTIONS = [7, 14, 30];

function isoDate(value: Date) {
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${value.getFullYear()}-${month}-${day}`;
}

function percent(value: number | null) {
  if (value === null || value === undefined) return "-";
  return `${(value * 100).toFixed(1)}%`;
}

function errorMessage(caught: unknown, fallback: string) {
  return caught instanceof ApiError ? caught.message : fallback;
}

export default function WorkloadPage() {
  return (
    <PermissionGate group="crm">
      <WorkloadScreen />
    </PermissionGate>
  );
}

function WorkloadScreen() {
  const toast = useToast();
  const [tab, setTab] = useState<PageTab>("workload");
  const [days, setDays] = useState("");
  const [data, setData] = useState<CrmWorkload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [patterns, setPatterns] = useState<CrmLeadPatterns | null>(null);
  const [patternDays, setPatternDays] = useState("90");
  const [patternsLoading, setPatternsLoading] = useState(false);
  const [patternsError, setPatternsError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.get<CrmWorkload>("/crm/workload", {
        days: days ? Number(days) : undefined,
      });
      setData(result);
    } catch (caught) {
      setError(errorMessage(caught, "The workload could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, [days]);

  const loadPatterns = useCallback(async () => {
    setPatternsLoading(true);
    setPatternsError(null);
    const to = new Date();
    const from = new Date();
    from.setDate(to.getDate() - (Number(patternDays) - 1));
    try {
      setPatterns(
        await api.get<CrmLeadPatterns>("/crm/workload/patterns", {
          date_from: isoDate(from),
          date_to: isoDate(to),
        }),
      );
    } catch (caught) {
      setPatternsError(errorMessage(caught, "Lead patterns could not be loaded."));
    } finally {
      setPatternsLoading(false);
    }
  }, [patternDays]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (tab === "patterns") void loadPatterns();
  }, [tab, loadPatterns]);

  const currentDays = days || String(data?.upcoming_days ?? 7);
  const dayOptions = DAY_OPTIONS.includes(Number(currentDays))
    ? DAY_OPTIONS
    : [...DAY_OPTIONS, Number(currentDays)].sort((a, b) => a - b);

  const busy = tab === "workload" ? loading : patternsLoading;

  function refresh() {
    if (tab === "workload") {
      setPreview(null);
      void load();
    } else {
      void loadPatterns();
    }
  }

  // Rebalance state lives here so the preview can be cleared when filters change.
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [role, setRole] = useState<"sr" | "cr">("sr");
  const [includeUpcoming, setIncludeUpcoming] = useState(false);
  const [preview, setPreview] = useState<CrmRebalancePreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [applying, setApplying] = useState(false);

  function rebalancePayload(): CrmRebalancePayload {
    return {
      user_ids: selectedSources,
      role,
      include_upcoming: includeUpcoming,
    };
  }

  async function runPreview() {
    setPreviewing(true);
    try {
      const result = await api.post<CrmRebalancePreview>(
        "/crm/workload/rebalance/preview",
        rebalancePayload(),
      );
      setPreview(result);
      if (result.moved === 0) toast.info("Nothing to move", result.message);
    } catch (caught) {
      toast.error("Preview failed", errorMessage(caught, "The rebalance plan could not be prepared."));
    } finally {
      setPreviewing(false);
    }
  }

  async function runApply() {
    if (!preview || preview.moved === 0) return;
    setApplying(true);
    try {
      const result = await api.post<CrmRebalanceResult>(
        "/crm/workload/rebalance",
        rebalancePayload(),
      );
      if (result.applied > 0) {
        toast.success("Rebalance complete", result.message);
      } else {
        toast.info("Nothing changed", result.message);
      }
      setPreview(null);
      setSelectedSources([]);
      await load();
    } catch (caught) {
      toast.error("Rebalance failed", errorMessage(caught, "The leads could not be moved."));
    } finally {
      setApplying(false);
    }
  }

  function toggleSource(userId: string) {
    setPreview(null);
    setSelectedSources((current) =>
      current.includes(userId) ? current.filter((id) => id !== userId) : [...current, userId],
    );
  }

  return (
    <>
      <PageHeader
        title="Team workload"
        description={
          data
            ? `${data.scope.label}. Upcoming follow-ups in the next ${data.upcoming_days} days plus overdue work.`
            : "Follow-up load and performance for each person."
        }
        actions={
          <>
            {tab === "workload" ? (
              <div>
                <label htmlFor="workload-days" className="sr-only">
                  Upcoming days
                </label>
                <select
                  id="workload-days"
                  value={currentDays}
                  onChange={(event) => {
                    setPreview(null);
                    setDays(event.target.value);
                  }}
                  className="min-h-11 rounded-lg border border-border bg-surface px-3 text-sm font-medium text-ink focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
                >
                  {dayOptions.map((value) => (
                    <option key={value} value={value}>
                      Next {value} days
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <div>
                <label htmlFor="pattern-days" className="sr-only">
                  Pattern range
                </label>
                <select
                  id="pattern-days"
                  value={patternDays}
                  onChange={(event) => setPatternDays(event.target.value)}
                  className="min-h-11 rounded-lg border border-border bg-surface px-3 text-sm font-medium text-ink focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
                >
                  <option value="30">Last 30 days</option>
                  <option value="90">Last 90 days</option>
                  <option value="365">Last 12 months</option>
                </select>
              </div>
            )}
            <Button
              variant="secondary"
              aria-label="Refresh"
              title="Refresh"
              className="w-11 px-0"
              loading={busy}
              onClick={refresh}
            >
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
            </Button>
          </>
        }
      />

      <Tabs
        ariaLabel="Workload views"
        className="mb-5"
        value={tab}
        onChange={(key) => setTab(key as PageTab)}
        items={[
          { key: "workload", label: "Workload", count: data?.summary.red },
          { key: "patterns", label: "Lead patterns" },
        ]}
      />

      {tab === "workload" ? (
        <>
          {error && (
            <div role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
              {error}
            </div>
          )}

          {loading && !data ? (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
              {Array.from({ length: 5 }).map((_, index) => (
                <div key={index} className="h-24 rounded-xl border border-border bg-surface p-4">
                  <div className="skeleton mb-3 h-3 w-20" />
                  <div className="skeleton h-6 w-12" />
                </div>
              ))}
            </div>
          ) : data ? (
            <>
              <WorkloadSummary data={data} />

              {data.can_rebalance && (
                <RebalancePanel
                  data={data}
                  selectedSources={selectedSources}
                  role={role}
                  includeUpcoming={includeUpcoming}
                  preview={preview}
                  previewing={previewing}
                  applying={applying}
                  onToggleSource={toggleSource}
                  onRoleChange={(value) => {
                    setPreview(null);
                    setRole(value);
                  }}
                  onIncludeUpcomingChange={(value) => {
                    setPreview(null);
                    setIncludeUpcoming(value);
                  }}
                  onPreview={() => void runPreview()}
                  onApply={() => void runApply()}
                  onClear={() => {
                    setPreview(null);
                    setSelectedSources([]);
                  }}
                />
              )}

              {data.users.length === 0 ? (
                <Card>
                  <EmptyState
                    icon={<Users className="h-7 w-7" />}
                    title="No CRM users in this scope"
                    message="Add active CRM users to see their workload."
                  />
                </Card>
              ) : (
                <section aria-label="Workload by employee" className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                  {data.users.map((person) => (
                    <PersonWorkloadCard key={person.user_id} person={person} thresholds={data.thresholds} />
                  ))}
                </section>
              )}
            </>
          ) : null}
        </>
      ) : (
        <PatternsView
          patterns={patterns}
          loading={patternsLoading}
          error={patternsError}
          onRetry={() => void loadPatterns()}
        />
      )}
    </>
  );
}

function WorkloadSummary({ data }: { data: CrmWorkload }) {
  const tiles = [
    { label: "Overloaded", value: data.summary.red, helper: `At ${data.thresholds.red}+ due`, tone: data.summary.red > 0 ? "text-danger" : "text-ink", bg: data.summary.red > 0 ? "bg-danger-soft" : "bg-background" },
    { label: "Near limit", value: data.summary.amber, helper: `At ${data.thresholds.amber}+ due`, tone: data.summary.amber > 0 ? "text-warning" : "text-ink", bg: data.summary.amber > 0 ? "bg-warning-soft" : "bg-background" },
    { label: "Upcoming", value: data.summary.upcoming, helper: `Next ${data.upcoming_days} days`, tone: "text-ink", bg: "bg-background" },
    { label: "Overdue", value: data.summary.overdue, helper: "Past follow-up time", tone: data.summary.overdue > 0 ? "text-danger" : "text-ink", bg: data.summary.overdue > 0 ? "bg-danger-soft" : "bg-background" },
    { label: "Untouched", value: data.summary.untouched, helper: "Open, never contacted", tone: data.summary.untouched > 0 ? "text-warning" : "text-ink", bg: "bg-background" },
  ];
  return (
    <section aria-label="Workload summary" className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-5">
      {tiles.map((tile) => (
        <div key={tile.label} className={cn("rounded-xl border border-border p-4 shadow-card", tile.bg)}>
          <p className="text-sm font-medium text-muted">{tile.label}</p>
          <p className={cn("mt-1 text-2xl font-bold tracking-tight", tile.tone)}>{formatNumber(tile.value)}</p>
          <p className="text-xs text-muted">{tile.helper}</p>
        </div>
      ))}
    </section>
  );
}

function PersonWorkloadCard({
  person,
  thresholds,
}: {
  person: CrmWorkloadUser;
  thresholds: CrmWorkload["thresholds"];
}) {
  const band = BAND_META[person.band];
  const metrics = [
    { label: "Upcoming", value: person.upcoming, tone: "text-ink" },
    { label: "Overdue", value: person.overdue, tone: person.overdue > 0 ? "text-danger" : "text-ink" },
    { label: "Due today", value: person.due_today, tone: "text-ink" },
    { label: "Untouched", value: person.untouched, tone: person.untouched > 0 ? "text-warning" : "text-ink" },
    { label: "Visits next", value: person.visits_upcoming, tone: "text-ink" },
    { label: "Open leads", value: person.open_leads, tone: "text-ink" },
  ];

  const conversionText =
    person.conversion_rate !== null
      ? `${percent(person.conversion_rate)} (${formatNumber(person.won_90d)}/${formatNumber(person.leads_90d)})`
      : person.leads_90d > 0
        ? `${formatNumber(person.leads_90d)} leads, sample too small`
        : "No leads in 90 days";

  const expectedText =
    person.expected_rate !== null
      ? `${percent(person.expected_rate)}${
          person.vs_expected !== null
            ? ` (${person.vs_expected > 0 ? "+" : ""}${person.vs_expected} pts)`
            : ""
        }`
      : "-";

  const onTimeText =
    person.on_time_rate !== null
      ? `${percent(person.on_time_rate)} (${formatNumber(person.follow_up_on_time)}/${formatNumber(person.follow_ups_due_30d)})`
      : `No due follow-ups (${formatNumber(person.follow_ups_due_30d)})`;

  return (
    <Card className={cn(person.band === "red" && "border-danger/40")}>
      <CardBody>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate text-base font-semibold text-ink">{person.name}</h3>
              <StatusBadge tone={band.tone}>{band.label}</StatusBadge>
            </div>
            <p className="mt-0.5 text-sm text-muted">
              {person.team_name ?? "No team"}
            </p>
          </div>
          <div className="shrink-0 text-right">
            <p className="text-2xl font-bold tracking-tight text-ink">{formatNumber(person.load)}</p>
            <p className="text-xs text-muted">due workload</p>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-3 gap-2 sm:grid-cols-6">
          {metrics.map((metric) => (
            <div key={metric.label} className="rounded-lg bg-background px-2.5 py-2">
              <p className="text-[11px] font-medium text-muted">{metric.label}</p>
              <p className={cn("mt-0.5 text-base font-semibold", metric.tone)}>{formatNumber(metric.value)}</p>
            </div>
          ))}
        </div>

        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 border-t border-border pt-3 text-xs text-muted">
          <span>
            Conversion 90d: <strong className="font-semibold text-ink">{conversionText}</strong>
          </span>
          <span>
            Expected: <strong className="font-semibold text-ink">{expectedText}</strong>
          </span>
          <span>
            Follow-ups on time 30d: <strong className="font-semibold text-ink">{onTimeText}</strong>
          </span>
          <span>
            Limits: {thresholds.amber} amber / {thresholds.red} red
          </span>
        </div>
      </CardBody>
    </Card>
  );
}

function RebalancePanel({
  data,
  selectedSources,
  role,
  includeUpcoming,
  preview,
  previewing,
  applying,
  onToggleSource,
  onRoleChange,
  onIncludeUpcomingChange,
  onPreview,
  onApply,
  onClear,
}: {
  data: CrmWorkload;
  selectedSources: string[];
  role: "sr" | "cr";
  includeUpcoming: boolean;
  preview: CrmRebalancePreview | null;
  previewing: boolean;
  applying: boolean;
  onToggleSource: (userId: string) => void;
  onRoleChange: (value: "sr" | "cr") => void;
  onIncludeUpcomingChange: (value: boolean) => void;
  onPreview: () => void;
  onApply: () => void;
  onClear: () => void;
}) {
  const shownMoves = preview?.moves.slice(0, 60) ?? [];
  return (
    <Card className="mb-5">
      <CardHeader
        title="Rebalance overloaded leads"
        description="Move stale leads from busy people to people with room. Preview first; nothing changes until you apply."
      />
      <CardBody className="grid gap-5 lg:grid-cols-2">
        <div className="space-y-4">
          <div>
            <p className="mb-1.5 text-sm font-medium text-ink">Take leads from</p>
            <div className="max-h-64 overflow-y-auto rounded-lg border border-border p-2">
              {data.users.map((person) => (
                <Checkbox
                  key={person.user_id}
                  label={`${person.name} - ${formatNumber(person.load)} due${
                    person.band === "red" ? " (Overloaded)" : ""
                  }`}
                  checked={selectedSources.includes(person.user_id)}
                  onChange={() => onToggleSource(person.user_id)}
                />
              ))}
            </div>
            <p className="mt-1.5 text-xs text-muted">
              Leave all unticked to use everyone marked Overloaded. Only leads older than 7 days, with no
              pending negotiation, no recent move and no visit planned are considered.
            </p>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Select
              label="Lead role to move"
              value={role}
              onChange={(event) => onRoleChange(event.target.value as "sr" | "cr")}
              options={[
                { value: "sr", label: "Sales Executive (SE)" },
                { value: "cr", label: "Customer Representative (CR)" },
              ]}
            />
            <div className="flex items-end">
              <Checkbox
                label="Include leads with a follow-up in the next 48 hours"
                helper="Off by default. Preview the list before applying."
                checked={includeUpcoming}
                onChange={(event) => onIncludeUpcomingChange(event.target.checked)}
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              loading={previewing}
              disabled={applying}
              leftIcon={<ArrowLeftRight className="h-4 w-4" aria-hidden="true" />}
              onClick={onPreview}
            >
              Preview rebalance
            </Button>
            {(preview || selectedSources.length > 0) && (
              <Button variant="secondary" disabled={applying} onClick={onClear}>
                Clear
              </Button>
            )}
          </div>
        </div>

        <div className="min-w-0">
          {!preview ? (
            <div className="rounded-lg border border-dashed border-border bg-background p-4 text-sm text-muted">
              Choose who to relieve, then preview. People with fewer upcoming follow-ups receive the leads until
              they reach the red limit.
            </div>
          ) : (
            <div className="space-y-3">
              <div className="rounded-lg border border-border bg-background p-3">
                <p className="text-sm font-semibold text-ink">{preview.message}</p>
                {preview.moved > 0 && (
                  <p className="mt-1 text-xs text-muted">
                    From: {preview.by_source.map((item) => `${item.name} (${item.count})`).join(", ")}
                    {" -> "}
                    To: {preview.by_target.map((item) => `${item.name} (${item.count})`).join(", ")}
                  </p>
                )}
              </div>

              {preview.moved > 0 && (
                <>
                  <ul className="max-h-72 divide-y divide-border overflow-y-auto rounded-lg border border-border">
                    {shownMoves.map((move) => (
                      <li key={move.lead_id} className="flex flex-col gap-1 p-3 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
                        <div className="min-w-0">
                          <Link
                            href={`/crm/leads/${move.lead_id}`}
                            className="text-sm font-semibold text-primary hover:text-accent"
                          >
                            {move.name}
                          </Link>
                          <p className="text-xs text-muted">
                            {move.lead_code} | {move.from_name} to {move.to_name}
                          </p>
                        </div>
                        <p className="shrink-0 text-xs text-muted">{move.reason}</p>
                      </li>
                    ))}
                  </ul>
                  {(preview.moved > shownMoves.length || preview.truncated) && (
                    <p className="text-xs text-muted">
                      Showing {formatNumber(shownMoves.length)} of {formatNumber(preview.moved)} planned moves.
                    </p>
                  )}
                  <div className="flex flex-wrap items-center gap-3">
                    <Button
                      variant="danger"
                      loading={applying}
                      disabled={previewing}
                      onClick={onApply}
                    >
                      Apply {formatNumber(preview.moved)} {preview.moved === 1 ? "move" : "moves"}
                    </Button>
                    <p className="text-xs text-muted">
                      Each moved lead gets assignment history and a notification.
                    </p>
                  </div>
                </>
              )}
            </div>
          )}
        </div>
      </CardBody>
    </Card>
  );
}

function PatternsView({
  patterns,
  loading,
  error,
  onRetry,
}: {
  patterns: CrmLeadPatterns | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}) {
  if (error) {
    return (
      <div role="alert" className="rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
        <p>{error}</p>
        <Button variant="secondary" className="mt-3" onClick={onRetry}>
          Try again
        </Button>
      </div>
    );
  }

  if (loading && !patterns) {
    return (
      <div className="grid grid-cols-3 gap-3">
        {Array.from({ length: 3 }).map((_, index) => (
          <div key={index} className="h-24 rounded-xl border border-border bg-surface p-4">
            <div className="skeleton mb-3 h-3 w-20" />
            <div className="skeleton h-6 w-12" />
          </div>
        ))}
      </div>
    );
  }

  if (!patterns) return null;

  const agingMax = Math.max(...patterns.aging.map((item) => item.count), 1);

  return (
    <div className={cn(loading && "opacity-60")}>
      <section aria-label="Lead pattern totals" className="mb-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <SummaryTile label="Leads created" value={formatNumber(patterns.totals.leads)} helper={`${patterns.range.from} to ${patterns.range.to}`} />
        <SummaryTile label="Converted" value={formatNumber(patterns.totals.won)} helper="Not counting junk" />
        <SummaryTile label="Conversion rate" value={percent(patterns.totals.conversion_rate)} helper="Of leads in range" />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Open lead age" description="Active leads by days since the lead date." />
          <CardBody className="space-y-3">
            {patterns.aging.map((item) => (
              <div key={item.label}>
                <div className="mb-1 flex items-center justify-between text-sm">
                  <span className="font-medium text-ink">{item.label}</span>
                  <span className="text-muted">{formatNumber(item.count)}</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-background">
                  <div
                    className="h-full rounded-full bg-primary"
                    style={{ width: `${Math.round((item.count / agingMax) * 100)}%` }}
                  />
                </div>
              </div>
            ))}
            <p className="border-t border-border pt-3 text-xs text-muted">
              Untouched active leads right now: <strong className="font-semibold text-ink">{formatNumber(patterns.untouched)}</strong>
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Touchpoints" description="Average saved activities per lead in this range." />
          <CardBody>
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg bg-background p-4">
                <p className="text-sm text-muted">Converted leads</p>
                <p className="mt-1 text-2xl font-bold text-ink">
                  {patterns.touches.won !== null ? patterns.touches.won.toFixed(1) : "-"}
                </p>
                <p className="text-xs text-muted">average touches</p>
              </div>
              <div className="rounded-lg bg-background p-4">
                <p className="text-sm text-muted">Open leads</p>
                <p className="mt-1 text-2xl font-bold text-ink">
                  {patterns.touches.open !== null ? patterns.touches.open.toFixed(1) : "-"}
                </p>
                <p className="text-xs text-muted">average touches</p>
              </div>
            </div>
            <p className="mt-3 text-xs text-muted">
              Use this with conversion to see whether more follow-ups are producing results.
            </p>
          </CardBody>
        </Card>
      </div>

      <div className="mt-5 space-y-4">
        <PatternTable title="By source" description="Where leads come from and how often they convert." rows={patterns.by_source} />
        <PatternTable title="By category" description="Lead category conversion and time to convert." rows={patterns.by_category} />
        <PatternTable title="By area" description="Area-level conversion and time to convert." rows={patterns.by_area} />
      </div>
    </div>
  );
}

function SummaryTile({ label, value, helper }: { label: string; value: string; helper: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface p-4 shadow-card">
      <p className="text-sm font-medium text-muted">{label}</p>
      <p className="mt-1 text-2xl font-bold tracking-tight text-ink">{value}</p>
      <p className="text-xs text-muted">{helper}</p>
    </div>
  );
}

function PatternTable({
  title,
  description,
  rows,
}: {
  title: string;
  description: string;
  rows: CrmPatternGroup[];
}) {
  return (
    <Card>
      <CardHeader title={title} description={description} />
      {rows.length === 0 ? (
        <EmptyState title="No leads in this range" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[520px] text-left text-sm">
            <thead className="bg-background text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-4 py-2.5">Name</th>
                <th className="px-4 py-2.5 text-right">Leads</th>
                <th className="px-4 py-2.5 text-right">Won</th>
                <th className="px-4 py-2.5 text-right">Conversion</th>
                <th className="px-4 py-2.5 text-right">Avg days to convert</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name} className="border-t border-border">
                  <td className="px-4 py-3 font-semibold text-ink">{row.name}</td>
                  <td className="px-4 py-3 text-right text-ink">{formatNumber(row.total)}</td>
                  <td className="px-4 py-3 text-right text-ink">{formatNumber(row.won)}</td>
                  <td className="px-4 py-3 text-right text-ink">
                    {row.conversion_rate !== null
                      ? `${percent(row.conversion_rate)} (${formatNumber(row.won)}/${formatNumber(row.total)})`
                      : "-"}
                  </td>
                  <td className="px-4 py-3 text-right text-ink">
                    {row.avg_days_to_convert !== null ? `${row.avg_days_to_convert.toFixed(1)} days` : "-"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
