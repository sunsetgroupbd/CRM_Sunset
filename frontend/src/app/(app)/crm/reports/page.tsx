"use client";

import {
  BarChart3,
  CalendarClock,
  ClipboardList,
  FileText,
  Filter,
  Home,
  LineChart,
  ListChecks,
  MapPin,
  Phone,
  PhoneCall,
  Target,
  UserCheck,
  Users,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { api, ApiError } from "@/lib/api";
import type { CrmReportIndexItem } from "@/lib/types";

const ICONS: Record<string, LucideIcon> = {
  call: Phone,
  "call-details": PhoneCall,
  "user-wise": UserCheck,
  "user-activity": ListChecks,
  "source-wise": BarChart3,
  funnel: Filter,
  team: Users,
  "interested-property": Home,
  requirements: ClipboardList,
  "sales-probability": Target,
  "property-sale": LineChart,
  missed: CalendarClock,
  "call-log": FileText,
  "call-log-details": MapPin,
};

export default function ReportsIndexPage() {
  return (
    <PermissionGate group="crm_reports">
      <ReportsIndex />
    </PermissionGate>
  );
}

function ReportsIndex() {
  const [items, setItems] = useState<CrmReportIndexItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get<CrmReportIndexItem[]>("/crm/reports")
      .then((rows) => {
        if (!cancelled) setItems(rows);
      })
      .catch((caught) => {
        if (!cancelled) setError(caught instanceof ApiError ? caught.message : "The report list could not be loaded.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <>
      <PageHeader
        title="CRM reports"
      />
      {error && (
        <div role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
          {error}
        </div>
      )}
      {loading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="flex h-28 gap-3 rounded-xl border border-border bg-surface p-4 shadow-card">
              <div className="skeleton h-10 w-10 shrink-0 rounded-lg" />
              <div className="flex-1">
                <div className="skeleton mb-3 h-4 w-32" />
                <div className="skeleton h-3 w-full" />
              </div>
            </div>
          ))}
        </div>
      ) : items.length === 0 && !error ? (
        <Card>
          <EmptyState title="No reports available" />
        </Card>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((item, index) => {
            const Icon = ICONS[item.slug] ?? FileText;
            return (
              <li key={item.slug}>
                <Link
                  href={`/crm/reports/${item.slug}`}
                  className="card-interactive group flex h-full min-h-28 gap-3 rounded-xl border border-border bg-surface p-4 shadow-card focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                >
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent transition-colors group-hover:bg-accent group-hover:text-white">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </span>
                  <span className="min-w-0">
                    <span className="block text-sm font-semibold text-ink">
                      <span className="text-muted">{index + 1}. </span>
                      {item.title}
                    </span>
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
