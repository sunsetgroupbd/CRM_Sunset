"use client";

import { cn } from "@/lib/cn";

export interface BarDatum {
  label: string;
  value: number;
}

export function BarChart({
  data,
  title,
  subtitle,
  height = 220,
  className,
}: {
  data: BarDatum[];
  title: string;
  subtitle?: string;
  height?: number;
  className?: string;
}) {
  const width = 560;
  const padding = { top: 20, right: 12, bottom: 34, left: 34 };
  const chartWidth = width - padding.left - padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const max = Math.max(...data.map((item) => item.value), 1);
  const step = chartWidth / Math.max(data.length, 1);
  const barWidth = Math.min(38, step * 0.5);
  const ticks = 4;

  return (
    <figure className={cn("w-full", className)}>
      <figcaption className="mb-3">
        <p className="text-card font-semibold text-ink">{title}</p>
        {subtitle && <p className="text-sm text-muted">{subtitle}</p>}
      </figcaption>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        role="img"
        aria-label={`${title}: ${data.map((item) => `${item.label} ${item.value}`).join(", ")}`}
      >
        {Array.from({ length: ticks + 1 }).map((_, index) => {
          const y = padding.top + (chartHeight / ticks) * index;
          const value = Math.round(max - (max / ticks) * index);
          return (
            <g key={index}>
              <line x1={padding.left} x2={width - padding.right} y1={y} y2={y} stroke="var(--color-border)" strokeWidth="1" />
              <text x={padding.left - 8} y={y + 4} textAnchor="end" fontSize="11" fill="var(--color-muted)">
                {value}
              </text>
            </g>
          );
        })}
        {data.map((item, index) => {
          const barHeight = (item.value / max) * chartHeight;
          const x = padding.left + step * index + (step - barWidth) / 2;
          const y = padding.top + chartHeight - barHeight;
          const isMax = item.value === max;
          return (
            <g key={item.label}>
              <rect
                x={x}
                y={y}
                width={barWidth}
                height={barHeight}
                rx={5}
                fill={isMax ? "var(--color-accent)" : "var(--color-primary)"}
              >
                <title>{`${item.label}: ${item.value}`}</title>
              </rect>
              <text
                x={x + barWidth / 2}
                y={padding.top + chartHeight + 20}
                textAnchor="middle"
                fontSize="12"
                fill="var(--color-muted)"
              >
                {item.label}
              </text>
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

export interface DonutDatum {
  label: string;
  value: number;
  color: string;
}

export function DonutChart({
  data,
  title,
  subtitle,
  centerLabel = "Total",
  className,
}: {
  data: DonutDatum[];
  title: string;
  subtitle?: string;
  centerLabel?: string;
  className?: string;
}) {
  const total = data.reduce((sum, item) => sum + item.value, 0);
  const radius = 62;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;

  return (
    <figure className={cn("w-full", className)}>
      <figcaption className="mb-2">
        <p className="text-card font-semibold text-ink">{title}</p>
        {subtitle && <p className="text-sm text-muted">{subtitle}</p>}
      </figcaption>
      <div className="flex flex-col items-center gap-5 sm:flex-row sm:justify-between">
        <div className="relative h-44 w-44 shrink-0">
          <svg viewBox="0 0 168 168" role="img" aria-label={`${title}: ${data.map((item) => `${item.label} ${item.value}`).join(", ")}`} className="h-full w-full -rotate-90">
            <circle cx="84" cy="84" r={radius} fill="none" stroke="var(--color-neutral-soft)" strokeWidth="20" />
            {data.map((item) => {
              const length = total > 0 ? (item.value / total) * circumference : 0;
              const dash = `${length} ${circumference - length}`;
              const circle = (
                <circle
                  key={item.label}
                  cx="84"
                  cy="84"
                  r={radius}
                  fill="none"
                  stroke={item.color}
                  strokeWidth="20"
                  strokeDasharray={dash}
                  strokeDashoffset={-offset}
                >
                  <title>{`${item.label}: ${item.value}`}</title>
                </circle>
              );
              offset += length;
              return circle;
            })}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-xs font-medium uppercase tracking-wide text-muted">{centerLabel}</span>
            <span className="text-2xl font-bold tabular-nums tracking-tight text-ink">{total.toLocaleString("en-IN")}</span>
          </div>
        </div>
        <ul className="w-full space-y-2.5">
          {data.map((item) => (
            <li key={item.label} className="flex items-center justify-between gap-3 border-b border-dashed border-border pb-2 text-sm last:border-0 last:pb-0">
              <span className="flex min-w-0 items-center gap-2 text-ink">
                <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: item.color }} aria-hidden="true" />
                <span className="truncate">{item.label}</span>
              </span>
              <span className="font-semibold tabular-nums text-ink">{item.value.toLocaleString("en-IN")}</span>
            </li>
          ))}
        </ul>
      </div>
    </figure>
  );
}

export function HorizontalBarChart({
  data,
  title,
  subtitle,
  formatValue = (value: number) => value.toLocaleString("en-IN"),
  emptyText = "No data.",
  className,
}: {
  data: { label: string; value: number; note?: string }[];
  title: string;
  subtitle?: string;
  formatValue?: (value: number) => string;
  emptyText?: string;
  className?: string;
}) {
  const max = Math.max(...data.map((item) => item.value), 1);
  return (
    <figure className={cn("w-full", className)}>
      <figcaption className="mb-3">
        <p className="text-card font-semibold text-ink">{title}</p>
        {subtitle && <p className="text-sm text-muted">{subtitle}</p>}
      </figcaption>
      {data.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border bg-background px-3 py-6 text-center text-sm text-muted">{emptyText}</p>
      ) : (
        <ul className="space-y-3" aria-label={title}>
          {data.map((item, index) => (
            <li key={item.label} className="grid grid-cols-[minmax(0,7.5rem)_1fr_auto] items-center gap-2.5 text-sm sm:grid-cols-[minmax(0,10rem)_1fr_auto]">
              <span className="truncate text-ink" title={item.label}>
                {item.label}
              </span>
              <span className="h-2.5 overflow-hidden rounded-full bg-neutralsoft">
                <span
                  className={cn(
                    "block h-full rounded-full transition-[width] duration-500 ease-out",
                    index === 0 ? "bg-primary" : "bg-accent",
                  )}
                  style={{ width: `${Math.max((item.value / max) * 100, item.value > 0 ? 2 : 0)}%` }}
                />
              </span>
              <span className="min-w-12 text-right font-semibold tabular-nums text-ink">
                {formatValue(item.value)}
                {item.note && <span className="ml-1.5 text-xs font-normal text-muted">{item.note}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </figure>
  );
}
