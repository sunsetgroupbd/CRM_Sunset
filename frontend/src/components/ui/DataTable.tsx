"use client";

import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  ChevronLeft,
  ChevronRight,
  Search,
} from "lucide-react";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { cn } from "@/lib/cn";

export interface DataColumn<T> {
  key: string;
  header: string;
  sortable?: boolean;
  className?: string;
  headerClassName?: string;
  render?: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  data: T[];
  columns: DataColumn<T>[];
  rowKey: (row: T) => string;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  total?: number;
  page?: number;
  pageSize?: number;
  onPageChange?: (page: number) => void;
  onPageSizeChange?: (pageSize: number) => void;
  search?: string;
  onSearch?: (value: string) => void;
  searchPlaceholder?: string;
  sortBy?: string;
  sortOrder?: "asc" | "desc";
  onSort?: (key: string) => void;
  emptyTitle?: string;
  emptyMessage?: string;
  emptyAction?: ReactNode;
  toolbarExtra?: ReactNode;
  minWidthClass?: string;
  /** Optional bold summary row shown under the data (for example report totals). Keyed by column key. */
  totalsRow?: Record<string, ReactNode>;
}

const pageSizes = [10, 25, 50, 100];

export function DataTable<T>({
  data,
  columns,
  rowKey,
  loading = false,
  error,
  onRetry,
  total = 0,
  page = 1,
  pageSize = 10,
  onPageChange,
  onPageSizeChange,
  search,
  onSearch,
  searchPlaceholder = "Search…",
  sortBy,
  sortOrder = "asc",
  onSort,
  emptyTitle = "No records found",
  emptyMessage = "",
  emptyAction,
  toolbarExtra,
  minWidthClass = "min-w-[680px]",
  totalsRow,
}: DataTableProps<T>) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, total);

  const pageNumbers: number[] = [];
  const firstPage = Math.max(1, Math.min(page - 2, totalPages - 4));
  for (let index = firstPage; index <= Math.min(totalPages, firstPage + 4); index += 1) {
    pageNumbers.push(index);
  }

  return (
    <div className="overflow-hidden rounded-xl border border-border bg-surface shadow-card">
      {(onSearch || onPageSizeChange || toolbarExtra) && (
        <div className="flex flex-col gap-3 border-b border-border p-3 md:flex-row md:items-center md:justify-between md:p-4">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            {onSearch && (
              <div className="relative w-full sm:max-w-xs">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden="true" />
                <input
                  type="search"
                  value={search ?? ""}
                  onChange={(event) => onSearch(event.target.value)}
                  placeholder={searchPlaceholder}
                  aria-label={searchPlaceholder}
                  className="min-h-11 w-full rounded-lg border border-border bg-background pl-9 pr-3 text-sm text-ink transition-colors placeholder:text-muted/70 hover:border-muted/40 focus:border-accent focus:bg-surface focus:outline-none focus:ring-2 focus:ring-accent/20"
                />
              </div>
            )}
            {toolbarExtra}
          </div>
          {onPageSizeChange && (
            <label className="flex items-center gap-2 text-sm text-muted">
              <span className="whitespace-nowrap">Rows per page</span>
              <select
                value={pageSize}
                onChange={(event) => onPageSizeChange(Number(event.target.value))}
                className="min-h-11 rounded-lg border border-border bg-surface px-2 text-sm text-ink transition-colors hover:border-muted/40 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
                aria-label="Rows per page"
              >
                {pageSizes.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}

      {error ? (
        <div className="m-3 flex flex-col items-start gap-2 rounded-lg border border-danger/25 bg-danger-soft p-4 md:m-4" role="alert">
          <p className="text-sm font-semibold text-danger">We could not load this list.</p>
          <p className="text-sm text-ink/80">{error}</p>
          {onRetry && (
            <Button variant="secondary" size="sm" onClick={onRetry}>
              Try again
            </Button>
          )}
        </div>
      ) : loading ? (
        <div className="divide-y divide-border" aria-busy="true" aria-label="Loading records">
          <div className="flex items-center gap-4 bg-background px-3 py-3.5 md:px-4">
            <div className="skeleton h-3 w-20" />
            <div className="skeleton h-3 w-28" />
            <div className="skeleton h-3 w-16" />
          </div>
          {Array.from({ length: 5 }).map((_, index) => (
            <div key={index} className="flex items-center gap-4 px-3 py-4 md:px-4">
              <div className="skeleton h-4 w-1/4" />
              <div className="skeleton h-4 w-1/3" />
              <div className="skeleton h-4 w-1/5" />
              <div className="skeleton ml-auto h-4 w-16" />
            </div>
          ))}
        </div>
      ) : data.length === 0 ? (
        <EmptyState title={emptyTitle} message={emptyMessage} action={emptyAction} />
      ) : (
        <div className="table-scroll overflow-x-auto">
          <table className={cn("w-full", minWidthClass)}>
            <caption className="sr-only">Records list</caption>
            <thead>
              <tr className="border-b border-border bg-background">
                {columns.map((column) => {
                  const sorted = sortBy === column.key;
                  return (
                    <th
                      key={column.key}
                      scope="col"
                      aria-sort={sorted ? (sortOrder === "asc" ? "ascending" : "descending") : "none"}
                      className={cn(
                        "whitespace-nowrap px-3 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-muted md:px-4",
                        column.headerClassName,
                      )}
                    >
                      {column.sortable && onSort ? (
                        <button
                          type="button"
                          onClick={() => onSort(column.key)}
                          className={cn(
                            "inline-flex min-h-8 items-center gap-1 rounded text-left font-semibold uppercase tracking-wide transition-colors hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
                            sorted ? "text-ink" : "text-muted",
                          )}
                        >
                          {column.header}
                          {sorted ? (
                            sortOrder === "asc" ? (
                              <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                            ) : (
                              <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                            )
                          ) : (
                            <ArrowUpDown className="h-3.5 w-3.5 opacity-50" aria-hidden="true" />
                          )}
                        </button>
                      ) : (
                        column.header
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {data.map((row) => (
                <tr key={rowKey(row)} className="border-b border-border transition-colors last:border-0 hover:bg-background">
                  {columns.map((column) => (
                    <td
                      key={column.key}
                      className={cn("px-3 py-3 text-table text-ink md:px-4", column.className)}
                    >
                      {column.render
                        ? column.render(row)
                        : String((row as Record<string, unknown>)[column.key] ?? "—")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
            {totalsRow && (
              <tfoot>
                <tr className="border-t-2 border-border bg-background">
                  {columns.map((column) => (
                    <td key={column.key} className="px-3 py-3 text-table font-semibold text-ink md:px-4">
                      {totalsRow[column.key] ?? ""}
                    </td>
                  ))}
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}

      {!error && !loading && data.length > 0 && (
        <div className="flex flex-col gap-3 border-t border-border px-3 py-3 sm:flex-row sm:items-center sm:justify-between md:px-4">
          <p className="text-sm text-muted">
            Showing <span className="font-semibold tabular-nums text-ink">{start}–{end}</span> of{" "}
            <span className="font-semibold tabular-nums text-ink">{total}</span> {total === 1 ? "entry" : "entries"}
          </p>
          <div className="flex items-center gap-1">
            <button
              type="button"
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:bg-background hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:pointer-events-none disabled:opacity-40"
              onClick={() => onPageChange?.(page - 1)}
              disabled={page <= 1}
              aria-label="Previous page"
            >
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            </button>
            <div className="hidden items-center gap-1 sm:flex">
              {pageNumbers.map((number) => (
                <button
                  key={number}
                  type="button"
                  onClick={() => onPageChange?.(number)}
                  aria-current={number === page ? "page" : undefined}
                  className={cn(
                    "inline-flex h-11 min-w-11 items-center justify-center rounded-lg border text-sm font-semibold tabular-nums transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
                    number === page
                      ? "border-primary bg-primary text-white shadow-sm"
                      : "border-border text-ink hover:bg-background",
                  )}
                >
                  {number}
                </button>
              ))}
            </div>
            <span className="px-2 text-sm text-muted sm:hidden">
              Page {page} of {totalPages}
            </span>
            <button
              type="button"
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-border text-muted transition-colors hover:bg-background hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:pointer-events-none disabled:opacity-40"
              onClick={() => onPageChange?.(page + 1)}
              disabled={page >= totalPages}
              aria-label="Next page"
            >
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
