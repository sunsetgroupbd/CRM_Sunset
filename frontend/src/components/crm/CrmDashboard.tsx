"use client";

import {
  ArrowRight,
  BadgeCheck,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  Trash2,
  Trophy,
  UserCheck,
  Users,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { DonutChart, HorizontalBarChart } from "@/components/ui/Charts";
import { DateInput } from "@/components/ui/DateInput";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { Tabs } from "@/components/ui/Tabs";
import { WorkloadStrip } from "@/components/crm/WorkloadStrip";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate, formatNumber } from "@/lib/format";
import type { CrmCalendarDay, CrmDashboard, CrmTodoCounts } from "@/lib/types";

const chartColours = [
  "var(--color-primary)",
  "var(--color-accent)",
  "var(--color-info)",
  "var(--color-success)",
  "var(--color-warning)",
  "var(--color-muted)",
];

function greeting(name?: string) {
  const hour = new Date().getHours();
  const part = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  const first = name?.trim().split(/\s+/)[0];
  return first ? `${part}, ${first}` : part;
}

function isoDate(date: Date) {
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
}

function rangeForDays(days: number) {
  const to = new Date();
  const from = new Date();
  from.setDate(from.getDate() - (days - 1));
  return { from: isoDate(from), to: isoDate(to) };
}

type TodoTab = "follow_up" | "call" | "visit";

const TODO_TABS: { key: TodoTab; label: string; page: string; buckets: [string, string, string]; noun: string }[] = [
  { key: "follow_up", label: "Follow-up", page: "/crm/follow-ups", buckets: ["due_today", "overdue", "upcoming"], noun: "follow-ups and tasks" },
  { key: "call", label: "Call", page: "/crm/follow-ups", buckets: ["due_today", "overdue", "upcoming"], noun: "planned calls" },
  { key: "visit", label: "Visit", page: "/crm/visits", buckets: ["today", "missed", "upcoming"], noun: "scheduled visits" },
];

export function CrmDashboard() {
  return (
    <PermissionGate group="crm">
      <Dashboard />
    </PermissionGate>
  );
}

function Dashboard() {
  const [range, setRange] = useState(() => rangeForDays(30));
  const [data, setData] = useState<CrmDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [todoTab, setTodoTab] = useState<TodoTab>("follow_up");
  const [preset, setPreset] = useState("30");
  const { user } = useAuth();

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await api.get<CrmDashboard>("/crm/dashboard", { date_from: range.from, date_to: range.to }));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not load the CRM dashboard.");
    } finally {
      setLoading(false);
    }
  }, [range.from, range.to]);

  useEffect(() => {
    void load();
  }, [load]);

  const rangeText = data ? `${formatDate(data.range.from)} – ${formatDate(data.range.to)}` : "";
  const activeTab = TODO_TABS.find((item) => item.key === todoTab) ?? TODO_TABS[0];

  return (
    <>
      <PageHeader
        title={greeting(user?.name)}
        description={data ? `${data.scope.label} · ${rangeText}` : undefined}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Date range"
              value={preset}
              onChange={(event) => {
                const value = event.target.value;
                setPreset(value);
                if (value !== "custom") setRange(rangeForDays(Number(value)));
              }}
              className="min-h-11 cursor-pointer rounded-lg border border-border bg-surface px-3 text-sm font-medium text-ink shadow-sm transition-colors hover:border-muted/40 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
            >
              <option value="1">Today</option>
              <option value="7">Last 7 days</option>
              <option value="30">Last 30 days</option>
              <option value="90">Last 90 days</option>
              <option value="365">Last 12 months</option>
              <option value="custom">Custom dates</option>
            </select>
            <Button
              variant="secondary"
              aria-label="Refresh"
              title="Refresh"
              className="w-11 px-0"
              onClick={() => void load()}
            >
              <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} aria-hidden="true" />
            </Button>
          </div>
        }
      />

      {preset === "custom" && (
        <div className="mb-4 grid max-w-md grid-cols-2 gap-3">
          <DateInput label="From" value={range.from} onChange={(event) => setRange((current) => ({ ...current, from: event.target.value }))} />
          <DateInput label="To" value={range.to} onChange={(event) => setRange((current) => ({ ...current, to: event.target.value }))} />
        </div>
      )}

      {error && (
        <div role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
          {error}
        </div>
      )}

      {loading && !data ? (
        <div aria-busy="true" aria-label="Loading dashboard">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 md:gap-4">
            {Array.from({ length: 4 }).map((_, index) => (
              <div key={index} className="rounded-xl border border-border bg-surface p-4 shadow-card md:p-5">
                <div className="flex items-start justify-between">
                  <div className="skeleton h-3.5 w-20" />
                  <div className="skeleton h-9 w-9 rounded-lg" />
                </div>
                <div className="skeleton mt-2 h-7 w-16" />
                <div className="skeleton mt-2 h-3 w-24" />
              </div>
            ))}
          </div>
          <div className="mt-5 rounded-xl border border-border bg-surface p-4 shadow-card md:p-5">
            <div className="skeleton h-4 w-24" />
            <div className="mt-4 grid grid-cols-3 gap-3">
              {Array.from({ length: 3 }).map((_, index) => (
                <div key={index} className="skeleton h-20 rounded-xl" />
              ))}
            </div>
          </div>
        </div>
      ) : data ? (
        <>
          <section aria-label="Lead totals" className="grid grid-cols-2 gap-3 md:grid-cols-4 md:gap-4">
            {[
              { label: "Total leads", value: data.totals.total, helper: "Not counting junk", href: "/crm/leads", icon: Users, chip: "bg-primary/10 text-primary" },
              { label: "Converted", value: data.totals.converted, helper: "Became customers", href: "/crm/leads?status=converted", icon: UserCheck, chip: "bg-info-soft text-info" },
              { label: "Sold", value: data.totals.sold, helper: "Marked as sold", href: "/crm/leads?lead_type=sold", icon: BadgeCheck, chip: "bg-success-soft text-success" },
              { label: "Junk", value: data.totals.junk, helper: "Moved to junk", href: "/crm/junk", icon: Trash2, chip: "bg-neutralsoft text-muted" },
            ].map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.label}
                  href={item.href}
                  className="card-interactive group relative overflow-hidden rounded-xl border border-border bg-surface p-4 shadow-card focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:p-5"
                >
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-sm font-medium text-muted">{item.label}</p>
                    <span className={cn("flex h-9 w-9 shrink-0 items-center justify-center rounded-lg", item.chip)} aria-hidden="true">
                      <Icon className="h-[18px] w-[18px]" />
                    </span>
                  </div>
                  <p className="mt-1 text-2xl font-bold tabular-nums tracking-tight text-ink md:text-[28px] md:leading-9">
                    {formatNumber(item.value)}
                  </p>
                  <p className="mt-0.5 flex items-center gap-1 text-xs text-muted">
                    <span className="truncate">{item.helper}</span>
                    <ArrowRight
                      className="h-3.5 w-3.5 shrink-0 -translate-x-1 opacity-0 transition-[opacity,transform] duration-150 group-hover:translate-x-0 group-hover:opacity-100"
                      aria-hidden="true"
                    />
                  </p>
                </Link>
              );
            })}
          </section>

          <WorkloadStrip />

          <Card className="mt-5">
            <CardHeader title="To-do" />
            <Tabs
              ariaLabel="To-do type"
              className="px-2"
              value={todoTab}
              onChange={(key) => setTodoTab(key as TodoTab)}
              items={TODO_TABS.map((item) => ({ key: item.key, label: item.label, count: data.todos[item.key].missed }))}
            />
            <CardBody>
              <TodoTiles counts={data.todos[todoTab]} tab={activeTab} />
              {data.todos.untouched > 0 && (
                <p className="mt-3 text-xs text-muted">
                  <Link href="/crm/follow-ups?bucket=untouched" className="font-semibold text-primary hover:text-accent">
                    {formatNumber(data.todos.untouched)} untouched leads
                  </Link>
                </p>
              )}
            </CardBody>
          </Card>

          <Card className="mt-5">
            <CardHeader title="Lead stage pipeline" />
            <div className="grid grid-cols-2 gap-px overflow-hidden rounded-b-xl bg-border sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">
              {data.stage_cards.map((stage) => (
                <Link
                  key={stage.stage_id}
                  href={`/crm/leads?stage_id=${stage.stage_id}`}
                  className="group min-h-20 bg-surface p-3 transition-colors hover:bg-background focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-accent md:p-4"
                >
                  <p className="truncate text-xs font-medium text-muted group-hover:text-ink">{stage.name}</p>
                  <p className="mt-1 text-xl font-bold tabular-nums text-ink">{formatNumber(stage.count)}</p>
                  <div className="mt-1.5 flex items-center gap-2">
                    <span className="h-1 flex-1 overflow-hidden rounded-full bg-neutralsoft" aria-hidden="true">
                      <span
                        className="block h-full rounded-full bg-accent/70"
                        style={{ width: `${Math.min(100, Math.max(0, stage.probability))}%` }}
                      />
                    </span>
                    <span className="shrink-0 text-[11px] tabular-nums text-muted">{stage.probability}% probability</span>
                  </div>
                </Link>
              ))}
            </div>
          </Card>

          <div className="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-2">
            <Card>
              <CardBody>
                <HorizontalBarChart
                  title="Leads by source"
                  subtitle={`Leads created ${rangeText}.`}
                  data={data.sources.map((item) => ({ label: item.name, value: item.count }))}
                />
              </CardBody>
            </Card>
            <Card>
              <CardBody>
                <DonutChart
                  title="Lead categories"
                  subtitle={`Leads created ${rangeText}.`}
                  data={data.categories.map((item, index) => ({
                    label: item.name,
                    value: item.count,
                    color: chartColours[index % chartColours.length],
                  }))}
                  centerLabel="Leads"
                />
              </CardBody>
            </Card>
          </div>

          <div className="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-2">
            <Card>
              <CardBody>
                <HorizontalBarChart
                  title="Sales funnel"
                  emptyText="No funnel data."
                  data={data.funnel.stages.map((item, index) => ({
                    label: item.stage,
                    value: item.reached,
                    note: index > 0 && item.step_pct !== null ? `${item.step_pct}%` : undefined,
                  }))}
                />
                {(data.funnel.outside.length > 0 || data.funnel.never_in_funnel > 0) && (
                  <p className="mt-3 rounded-lg bg-neutralsoft px-3 py-2 text-xs text-muted">
                    Outside the funnel:{" "}
                    {[
                      ...data.funnel.outside.map((item) => `${item.current} now in ${item.stage}`),
                      data.funnel.never_in_funnel > 0 ? `${data.funnel.never_in_funnel} never entered a funnel stage` : "",
                    ]
                      .filter(Boolean)
                      .join(", ")}
                    .{" "}
                    <Link href="/crm/reports/funnel" className="font-semibold text-primary hover:text-accent">
                      Full funnel report
                    </Link>
                  </p>
                )}
              </CardBody>
            </Card>

            <Card>
              <CardHeader title="Top performers" />
              {data.top_performers.length === 0 ? (
                <EmptyState title="No results yet" />
              ) : (
                <ol className="divide-y divide-border">
                  {data.top_performers.map((person, index) => (
                    <li key={person.user_id} className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-background md:px-5">
                      <span
                        className={cn(
                          "flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-bold",
                          index === 0 ? "bg-accent text-white" : "bg-accent-soft text-accent",
                        )}
                      >
                        {index === 0 ? <Trophy className="h-4 w-4" aria-hidden="true" /> : index + 1}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-semibold text-ink">{person.name}</p>
                        <p className="text-xs text-muted">
                          {person.sold} sold · {person.converted} converted · {formatNumber(person.activities)} activities
                        </p>
                      </div>
                      <p className="shrink-0 rounded-full bg-neutralsoft px-2 py-0.5 text-xs tabular-nums text-muted">{formatNumber(person.leads)} new leads</p>
                    </li>
                  ))}
                </ol>
              )}
            </Card>
          </div>

          <CrmCalendar initial={data.calendar} today={data.today} />

          <div className="mt-5 flex flex-wrap gap-2">
            <Link href="/crm/follow-ups">
              <Button variant="secondary">Work the follow-up queue</Button>
            </Link>
            <Link href="/crm/leads">
              <Button>All leads</Button>
            </Link>
            <Link href="/crm/reports">
              <Button variant="secondary">Reports</Button>
            </Link>
          </div>
        </>
      ) : null}
    </>
  );
}

function TodoTiles({ counts, tab }: { counts: CrmTodoCounts; tab: (typeof TODO_TABS)[number] }) {
  const tiles = [
    { label: "Today", value: counts.today, helper: `${tab.noun} due today`, tone: "text-ink", bucket: tab.buckets[0] },
    { label: "Missed", value: counts.missed, helper: "Time has passed", tone: counts.missed > 0 ? "text-danger" : "text-ink", bucket: tab.buckets[1] },
    { label: "Next", value: counts.next, helper: "Due after today", tone: "text-ink", bucket: tab.buckets[2] },
  ];
  return (
    <div className="grid grid-cols-3 gap-3">
      {tiles.map((tile) => (
        <Link
          key={tile.label}
          href={`${tab.page}?bucket=${tile.bucket}`}
          className={cn(
            "card-interactive rounded-xl border p-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:p-4",
            tile.tone === "text-danger" ? "border-danger/30 bg-danger-soft" : "border-border bg-background",
          )}
        >
          <p className="text-sm font-medium text-muted">{tile.label}</p>
          <p className={cn("mt-1 text-2xl font-bold tabular-nums tracking-tight", tile.tone)}>{formatNumber(tile.value)}</p>
          <p className="hidden text-xs text-muted sm:block">{tile.helper}</p>
        </Link>
      ))}
    </div>
  );
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function shiftMonth(month: string, delta: number) {
  const [year, number] = month.split("-").map(Number);
  const date = new Date(year, number - 1 + delta, 1);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
}

function CrmCalendar({ initial, today }: { initial: { month: string; days: CrmCalendarDay[] }; today: string }) {
  const [month, setMonth] = useState(initial.month);
  const [days, setDays] = useState<CrmCalendarDay[]>(initial.days);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (month === initial.month) {
      setDays(initial.days);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .get<{ month: string; days: CrmCalendarDay[] }>("/crm/dashboard/calendar", { month })
      .then((result) => {
        if (!cancelled) setDays(result.days);
      })
      .catch(() => {
        if (!cancelled) setError("The calendar could not be loaded.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [month, initial]);

  const [year, number] = month.split("-").map(Number);
  const firstWeekday = new Date(year, number - 1, 1).getDay();
  const dayCount = new Date(year, number, 0).getDate();
  const byDay = new Map(days.map((item) => [item.date, item]));
  const cells: (number | null)[] = [
    ...Array.from({ length: firstWeekday }, () => null),
    ...Array.from({ length: dayCount }, (_, index) => index + 1),
  ];
  const label = new Date(year, number - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });

  return (
    <Card className="mt-5">
      <CardHeader
        title="Activity calendar"
        description="F follow-up · C call · V visit"
        action={
          <div className="flex items-center gap-1">
            <button
              type="button"
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:bg-background hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
              onClick={() => setMonth(shiftMonth(month, -1))}
              aria-label="Previous month"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <span className="min-w-32 text-center text-sm font-semibold text-ink">{label}</span>
            <button
              type="button"
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:bg-background hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
              onClick={() => setMonth(shiftMonth(month, 1))}
              aria-label="Next month"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        }
      />
      <CardBody className={cn("p-2 md:p-4", loading && "opacity-60")}>
        {error && <p className="mb-2 text-sm text-danger">{error}</p>}
        {days.length === 0 && !loading && (
          <p className="mb-3 rounded-lg bg-neutralsoft px-3 py-2 text-sm text-muted">Nothing scheduled this month.</p>
        )}
        <div className="grid grid-cols-7 gap-1 text-center text-xs font-semibold text-muted">
          {WEEKDAYS.map((day) => (
            <span key={day} className="py-1">
              {day}
            </span>
          ))}
        </div>
        <div className="mt-1 grid grid-cols-7 gap-1">
          {cells.map((day, index) => {
            if (day === null) return <span key={`blank-${index}`} aria-hidden="true" />;
            const key = `${month}-${String(day).padStart(2, "0")}`;
            const entry = byDay.get(key);
            const isToday = key === today;
            return (
              <div
                key={key}
                className={cn(
                  "min-h-14 rounded-lg border p-1 text-left transition-colors sm:min-h-16 sm:p-1.5",
                  isToday
                    ? "border-accent bg-accent-soft ring-1 ring-accent/30"
                    : entry
                      ? "border-border bg-surface hover:border-muted/40"
                      : "border-border/70 bg-background",
                )}
                aria-label={
                  entry
                    ? `${formatDate(key)}: ${entry.follow_up} follow-ups, ${entry.call} calls, ${entry.visit} visits`
                    : `${formatDate(key)}: nothing planned`
                }
              >
                <span className={cn("text-xs font-semibold", isToday ? "text-accent" : "text-ink")}>{day}</span>
                {entry && (
                  <div className="mt-0.5 space-y-0.5 text-[10px] font-semibold leading-tight sm:text-[11px]">
                    {entry.follow_up > 0 && <p className="text-primary">F {entry.follow_up}</p>}
                    {entry.call > 0 && <p className="text-info">C {entry.call}</p>}
                    {entry.visit > 0 && <p className="text-success">V {entry.visit}</p>}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </CardBody>
    </Card>
  );
}
