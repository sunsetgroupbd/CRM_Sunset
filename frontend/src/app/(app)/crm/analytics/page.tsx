"use client";

import { ArrowDownRight, ArrowUpRight, Lightbulb, RefreshCw } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { useAssignableUsers } from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { BarChart, DonutChart, Heatmap, HorizontalBarChart, TrendChart } from "@/components/ui/Charts";
import { DateInput } from "@/components/ui/DateInput";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate, formatMoney, formatNumber } from "@/lib/format";
import type { CrmAnalytics, CrmAnalyticsCount, CrmAnalyticsKpis } from "@/lib/types";

const COLOURS = [
  "var(--color-primary)",
  "var(--color-accent)",
  "var(--color-info)",
  "var(--color-success)",
  "var(--color-warning)",
  "var(--color-danger)",
  "var(--color-muted)",
];
const SELECT =
  "min-h-11 cursor-pointer rounded-lg border border-border bg-surface px-3 text-sm font-medium text-ink shadow-sm transition-colors hover:border-muted/40 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20";

function isoDate(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function rangeFor(preset: string) {
  const to = new Date();
  const from = new Date();
  if (preset === "year") from.setMonth(0, 1);
  else from.setDate(from.getDate() - (Number(preset) - 1));
  return { from: isoDate(from), to: isoDate(to) };
}

function shortMoney(value: number) {
  if (value >= 10_000_000) return `৳ ${(value / 10_000_000).toFixed(2)} cr`;
  if (value >= 100_000) return `৳ ${(value / 100_000).toFixed(1)} lakh`;
  return formatMoney(value);
}

function hoursText(value: number | null) {
  if (value === null || value === undefined) return "—";
  if (value < 1) return `${Math.round(value * 60)} min`;
  if (value < 48) return `${value.toFixed(1)} h`;
  return `${(value / 24).toFixed(1)} days`;
}

function pctText(value: number | null) {
  return value === null || value === undefined ? "—" : `${value}%`;
}

function donut(items: CrmAnalyticsCount[]) {
  return items.map((item, index) => ({ ...item, color: COLOURS[index % COLOURS.length] }));
}

export default function AnalyticsPage() {
  return (
    <PermissionGate group="crm_reports">
      <Analytics />
    </PermissionGate>
  );
}

function Analytics() {
  const { users } = useAssignableUsers();
  const [preset, setPreset] = useState("90");
  const [range, setRange] = useState(() => rangeFor("90"));
  const [teamId, setTeamId] = useState("");
  const [userId, setUserId] = useState("");
  const [data, setData] = useState<CrmAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const query: Record<string, string> = { date_from: range.from, date_to: range.to };
      if (teamId) query.team_id = teamId;
      if (userId) query.user_id = userId;
      setData(await api.get<CrmAnalytics>("/crm/analytics", query));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Analytics could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [range.from, range.to, teamId, userId]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <>
      <PageHeader
        title="Analytics"
        description={data ? `${data.scope.label} · ${formatDate(data.range.from)} – ${formatDate(data.range.to)}` : undefined}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Period"
              className={SELECT}
              value={preset}
              onChange={(event) => {
                setPreset(event.target.value);
                if (event.target.value !== "custom") setRange(rangeFor(event.target.value));
              }}
            >
              <option value="30">Last 30 days</option>
              <option value="90">Last 90 days</option>
              <option value="180">Last 6 months</option>
              <option value="365">Last 12 months</option>
              <option value="year">This year</option>
              <option value="custom">Custom</option>
            </select>
            {data && data.teams.length > 0 && (
              <select aria-label="Team" className={SELECT} value={teamId} onChange={(event) => setTeamId(event.target.value)}>
                <option value="">All teams</option>
                {data.teams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.name}
                  </option>
                ))}
              </select>
            )}
            {users.length > 1 && (
              <select aria-label="Person" className={SELECT} value={userId} onChange={(event) => setUserId(event.target.value)}>
                <option value="">Everyone</option>
                {users.map((person) => (
                  <option key={person.id} value={person.id}>
                    {person.name}
                  </option>
                ))}
              </select>
            )}
            <Button
              variant="secondary"
              leftIcon={<RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} aria-hidden="true" />}
              onClick={() => void load()}
              disabled={loading}
            >
              Refresh
            </Button>
          </div>
        }
      />

      {preset === "custom" && (
        <div className="mb-4 grid max-w-md grid-cols-2 gap-2">
          <DateInput label="From" value={range.from} onChange={(event) => event.target.value && setRange({ ...range, from: event.target.value })} />
          <DateInput label="To" value={range.to} onChange={(event) => event.target.value && setRange({ ...range, to: event.target.value })} />
        </div>
      )}

      {error && (
        <div className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger" role="alert">
          {error}
        </div>
      )}

      {!data ? (
        loading ? <LoadingGrid /> : <EmptyState title="No analytics" message="Try another period." />
      ) : (
        <div className={cn("space-y-4 transition-opacity", loading && "opacity-60")}>
          <Insights items={data.insights} />
          <KpiGrid now={data.kpis} before={data.previous_kpis} days={data.range.days} />
          <Trends data={data} />
          <Sources data={data} />
          <Pipeline data={data} />
          <Speed data={data} />
          <People data={data} />
          <Targets data={data} />
          <Activity data={data} />
          <Demand data={data} />
        </div>
      )}
    </>
  );
}

function LoadingGrid() {
  return (
    <div className="space-y-4">
      <div className="skeleton h-28 w-full rounded-xl" />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: 8 }).map((_, index) => (
          <div key={index} className="skeleton h-24 rounded-xl" />
        ))}
      </div>
      <div className="skeleton h-72 w-full rounded-xl" />
    </div>
  );
}

function Insights({ items }: { items: CrmAnalytics["insights"] }) {
  const tone = { good: "bg-success", bad: "bg-danger", info: "bg-info" };
  return (
    <Card>
      <CardHeader title="Insights" action={<Lightbulb className="h-5 w-5 text-accent" aria-hidden="true" />} />
      <CardBody>
        <ul className="grid gap-x-6 gap-y-2.5 md:grid-cols-2">
          {items.map((item, index) => (
            <li key={index} className="flex gap-2.5 text-sm text-ink">
              <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", tone[item.tone])} aria-hidden="true" />
              <span>{item.text}</span>
            </li>
          ))}
        </ul>
      </CardBody>
    </Card>
  );
}

function KpiGrid({ now, before, days }: { now: CrmAnalyticsKpis; before: CrmAnalyticsKpis; days: number }) {
  type Tile = { label: string; value: string; current: number | null; previous: number | null; lowerIsBetter?: boolean; helper?: string };
  const tiles: Tile[] = [
    { label: "New leads", value: formatNumber(now.new_leads), current: now.new_leads, previous: before.new_leads, helper: `${formatNumber(now.junk)} junk` },
    { label: "Sales", value: formatNumber(now.sold), current: now.sold, previous: before.sold },
    { label: "Sales value", value: shortMoney(now.sales_value), current: now.sales_value, previous: before.sales_value },
    { label: "Conversion", value: pctText(now.conversion_pct), current: now.conversion_pct, previous: before.conversion_pct, helper: "Of leads added, sold so far" },
    { label: "Days to sale", value: now.avg_days_to_sale === null ? "—" : `${now.avg_days_to_sale}`, current: now.avg_days_to_sale, previous: before.avg_days_to_sale, lowerIsBetter: true },
    { label: "First response", value: hoursText(now.median_response_hours), current: now.median_response_hours, previous: before.median_response_hours, lowerIsBetter: true, helper: "Median" },
    { label: "Calls connected", value: pctText(now.connect_pct), current: now.connect_pct, previous: before.connect_pct, helper: `${formatNumber(now.calls)} calls` },
    { label: "Visits done", value: formatNumber(now.visits_done), current: now.visits_done, previous: before.visits_done },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {tiles.map((tile) => {
        const change =
          tile.current !== null && tile.previous !== null && tile.previous !== 0
            ? Math.round(((tile.current - tile.previous) * 100) / Math.abs(tile.previous))
            : null;
        const better = change !== null && change !== 0 ? (change > 0) !== Boolean(tile.lowerIsBetter) : null;
        return (
          <div key={tile.label} className="rounded-xl border border-border bg-surface px-4 py-3 shadow-sm">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted">{tile.label}</p>
            <p className="mt-1 text-2xl font-bold tabular-nums tracking-tight text-ink">{tile.value}</p>
            <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-muted">
              {change !== null && change !== 0 && (
                <span className={cn("inline-flex items-center font-semibold", better ? "text-success" : "text-danger")}>
                  {change > 0 ? <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" /> : <ArrowDownRight className="h-3.5 w-3.5" aria-hidden="true" />}
                  {Math.abs(change)}%
                </span>
              )}
              <span>{change !== null && change !== 0 ? `vs previous ${days} days` : tile.helper ?? ""}</span>
            </p>
          </div>
        );
      })}
    </div>
  );
}

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader title={title} description={description} />
      <CardBody>{children}</CardBody>
    </Card>
  );
}

function Trends({ data }: { data: CrmAnalytics }) {
  const { trend } = data;
  const unit = trend.unit === "day" ? "per day" : trend.unit === "week" ? "per week" : "per month";
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Section title="Leads and sales" description={`New leads, sales and calls ${unit}`}>
        <TrendChart
          hideTitle
          title="Leads and sales"
          labels={trend.labels}
          series={[
            { label: "New leads", values: trend.leads, color: "var(--color-primary)" },
            { label: "Sales", values: trend.sold, color: "var(--color-accent)" },
            { label: "Calls", values: trend.calls, color: "var(--color-info)", bars: true },
          ]}
        />
      </Section>
      <Section title="Sales value" description={`Sold amount ${unit}`}>
        <TrendChart
          hideTitle
          title="Sales value"
          labels={trend.labels}
          series={[{ label: "Sales value (৳)", values: trend.sales_value, color: "var(--color-success)", bars: true }]}
        />
      </Section>
    </div>
  );
}

function Sources({ data }: { data: CrmAnalytics }) {
  const best = Math.max(1, ...data.sources.map((row) => row.conversion_pct ?? 0));
  return (
    <Section title="Lead sources" description="Leads added in the period and how far they got">
      {data.sources.length === 0 ? (
        <p className="text-sm text-muted">No leads in this period.</p>
      ) : (
        <div className="overflow-x-auto overscroll-x-contain">
          <table className="w-full min-w-[640px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted">
                <th className="py-2 pr-3 font-semibold">Source</th>
                <th className="px-3 py-2 text-right font-semibold">Leads</th>
                <th className="px-3 py-2 text-right font-semibold">Share</th>
                <th className="px-3 py-2 text-right font-semibold">Junk</th>
                <th className="px-3 py-2 text-right font-semibold">Sold</th>
                <th className="px-3 py-2 font-semibold">Conversion</th>
                <th className="py-2 pl-3 text-right font-semibold">Value</th>
              </tr>
            </thead>
            <tbody>
              {data.sources.map((row) => (
                <tr key={row.source} className="whitespace-nowrap border-b border-border last:border-0">
                  <td className="py-2.5 pr-3 font-semibold text-ink">{row.source}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.leads)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-muted">{pctText(row.share_pct)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums text-muted">{pctText(row.junk_pct)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.sold)}</td>
                  <td className="px-3 py-2.5">
                    <span className="flex items-center gap-2">
                      <span className="h-2 w-24 overflow-hidden rounded-full bg-neutralsoft">
                        <span className="block h-full rounded-full bg-accent" style={{ width: `${((row.conversion_pct ?? 0) / best) * 100}%` }} />
                      </span>
                      <span className="tabular-nums">{pctText(row.conversion_pct)}</span>
                    </span>
                  </td>
                  <td className="py-2.5 pl-3 text-right tabular-nums">{row.value ? shortMoney(row.value) : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "danger" | "warning" }) {
  return (
    <div className="rounded-lg border border-border bg-background px-3 py-2">
      <p className="text-xs text-muted">{label}</p>
      <p className={cn("text-lg font-bold tabular-nums text-ink", tone === "danger" && "text-danger", tone === "warning" && "text-warning")}>{value}</p>
    </div>
  );
}

function Pipeline({ data }: { data: CrmAnalytics }) {
  const p = data.pipeline;
  return (
    <Section title="Pipeline health" description="Open leads right now">
      <div className="mb-5 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat label="Open leads" value={formatNumber(p.open)} />
        <Stat label="Expected sales (by stage chance)" value={formatNumber(Math.round(p.weighted))} />
        <Stat label="Past next follow-up" value={formatNumber(p.overdue)} tone={p.overdue ? "danger" : undefined} />
        <Stat label="Idle 14+ days" value={formatNumber(p.stale)} tone={p.stale ? "warning" : undefined} />
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <HorizontalBarChart title="By stage" data={p.stage_mix.map((item) => ({ label: item.label, value: item.value, note: `${item.probability}%` }))} />
        <HorizontalBarChart title="Time since last activity" data={p.idle} />
        <HorizontalBarChart title="Lead age" data={p.age} />
        <HorizontalBarChart title="Stage moves in the period" subtitle="Which stages leads moved into" data={p.stage_moves} emptyText="No stage changes in this period." />
      </div>
    </Section>
  );
}

function Speed({ data }: { data: CrmAnalytics }) {
  const effect = data.visit_effect;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Section title="Speed to first touch" description={`Median ${hoursText(data.speed.median_hours)} from lead added to first call or follow-up`}>
        <HorizontalBarChart title="Leads by wait time" data={data.speed.buckets} />
      </Section>
      <Section title="Site visits and sales" description="Conversion of leads added in the period">
        <div className="grid grid-cols-2 gap-3">
          <div className="rounded-xl border border-border bg-background p-4 text-center">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted">With a visit</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-success">{pctText(effect.with_visit_pct)}</p>
            <p className="text-xs text-muted">{formatNumber(effect.with_visit)} leads</p>
          </div>
          <div className="rounded-xl border border-border bg-background p-4 text-center">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted">Without</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-ink">{pctText(effect.without_visit_pct)}</p>
            <p className="text-xs text-muted">{formatNumber(effect.without_visit)} leads</p>
          </div>
        </div>
        <DonutChart className="mt-5" title="Visit results" centerLabel="Visits" data={donut(data.activity.visit_status)} />
      </Section>
    </div>
  );
}

function People({ data }: { data: CrmAnalytics }) {
  return (
    <Section title="People" description="Leads they were given in the period, and their sales, calls, visits and meetings">
      {data.people.length === 0 ? (
        <p className="text-sm text-muted">No activity in this period.</p>
      ) : (
        <div className="overflow-x-auto overscroll-x-contain">
          <table className="w-full min-w-[820px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted">
                {["Person", "Leads", "Sales", "Value", "Conversion", "Calls", "Connected", "Visits", "Meetings", "First response"].map((label, index) => (
                  <th key={label} className={cn("py-2 font-semibold", index === 0 ? "pr-3" : "px-3 text-right")}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.people.map((row) => (
                <tr key={row.user_id} className="whitespace-nowrap border-b border-border last:border-0">
                  <td className="py-2.5 pr-3 font-semibold text-ink">{row.name}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.leads)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.sold)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{row.sales_value ? shortMoney(row.sales_value) : "—"}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{pctText(row.conversion_pct)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.calls)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{pctText(row.connect_pct)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.visits)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{formatNumber(row.meetings)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{hoursText(row.median_response_hours)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

function Targets({ data }: { data: CrmAnalytics }) {
  const { rows, year, year_elapsed_pct: pace } = data.targets;
  return (
    <Section title={`${year} sales targets`} description={`Sold value against yearly target. The line marks ${pace ?? 0}% of the year gone.`}>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">No yearly targets set for {year}. Add them in Settings → Employees.</p>
      ) : (
        <ul className="space-y-3.5">
          {rows.map((row) => {
            const pct = row.achieved_pct ?? 0;
            return (
              <li key={row.user_id} className="grid grid-cols-[minmax(0,9rem)_1fr_auto] items-center gap-3 text-sm sm:grid-cols-[minmax(0,12rem)_1fr_auto]">
                <span className="truncate font-semibold text-ink" title={row.name}>
                  {row.name}
                </span>
                <span className="relative h-3 overflow-hidden rounded-full bg-neutralsoft">
                  <span
                    className={cn("block h-full rounded-full", pct >= (pace ?? 0) ? "bg-success" : "bg-accent")}
                    style={{ width: `${Math.min(pct, 100)}%` }}
                  />
                  <span className="absolute inset-y-0 w-0.5 bg-ink/60" style={{ left: `${pace ?? 0}%` }} aria-hidden="true" />
                </span>
                <span className="whitespace-nowrap text-right tabular-nums">
                  <span className="font-semibold text-ink">{pct}%</span>
                  <span className="ml-2 text-xs text-muted">
                    {shortMoney(row.achieved)} / {shortMoney(row.target)}
                  </span>
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Section>
  );
}

function Activity({ data }: { data: CrmAnalytics }) {
  const a = data.activity;
  const busyHours = a.hours.filter((hour) => hour.calls > 0);
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <Section title="When calls happen" description="Calls by day and hour (darker = more)">
        <Heatmap
          title="Calls"
          rows={a.heatmap.days}
          values={a.heatmap.counts}
          describe={(row, hour, value) => {
            const connected = a.heatmap.connected[row]?.[hour] ?? 0;
            return `${a.heatmap.days[row]} ${String(hour).padStart(2, "0")}:00 · ${value} calls, ${connected} connected`;
          }}
        />
        {busyHours.length > 0 && (
          <BarChart
            className="mt-5"
            title="Connect rate by hour"
            subtitle="% of calls connected"
            data={busyHours.map((hour) => ({ label: String(hour.hour).padStart(2, "0"), value: hour.connect_pct ?? 0 }))}
          />
        )}
      </Section>
      <Section title="Meetings and new-lead days" description="From the Call Dashboard and lead dates">
        <div className="grid gap-6 sm:grid-cols-2">
          <DonutChart title="Meeting types" centerLabel="Meetings" data={donut(a.meeting_types.map((item) => ({ ...item, label: titleWord(item.label) })))} />
          <DonutChart title="Meeting results" centerLabel="Meetings" data={donut(a.meeting_status.map((item) => ({ ...item, label: titleWord(item.label) })))} />
        </div>
        <BarChart className="mt-5" title="New leads by weekday" data={a.leads_by_weekday} />
      </Section>
    </div>
  );
}

function titleWord(value: string) {
  const known: Record<string, string> = { mg: "MG", in_progress: "In progress" };
  return known[value] ?? value.charAt(0).toUpperCase() + value.slice(1).replace(/_/g, " ");
}

/** Bars for the known values; leads without a value are a note, not a bar. */
function DemandChart({ title, items, missing }: { title: string; items: CrmAnalyticsCount[]; missing: string }) {
  const known = items.filter((item) => item.label !== missing);
  const unset = items.find((item) => item.label === missing)?.value ?? 0;
  return (
    <HorizontalBarChart
      title={title}
      subtitle={unset ? `${formatNumber(unset)} ${unset === 1 ? "lead" : "leads"} not set` : undefined}
      data={known}
      emptyText={`Not set on these leads yet.`}
    />
  );
}

function Demand({ data }: { data: CrmAnalytics }) {
  const d = data.demand;
  return (
    <Section title="Demand" description="What new leads ask for (junk leads left out)">
      <div className="grid gap-6 lg:grid-cols-2">
        <DemandChart title="Areas" items={d.areas} missing="No area" />
        <DemandChart title="Projects" items={d.projects} missing="No project" />
        <DemandChart title="Categories" items={d.categories} missing="No category" />
        <DemandChart title="Professions" items={d.professions} missing="No profession" />
        <HorizontalBarChart title="Why leads went to junk" data={d.junk_reasons} emptyText="No junk leads in this period." />
      </div>
    </Section>
  );
}
