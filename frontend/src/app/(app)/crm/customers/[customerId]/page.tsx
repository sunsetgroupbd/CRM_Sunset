"use client";

import { CheckCircle2, Mail, MapPin, Phone, UserRound } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { formatDate, formatMoney, formatPhone, formatUtcDateTime, titleCase } from "@/lib/format";
import type { CrmCustomerDetail } from "@/lib/types";

const REASON_LABELS: Record<string, string> = {
  manual: "Manual",
  automation: "Automatic",
  import: "Import",
  conversion: "Conversion",
  junk: "Moved to junk",
  restore: "Restored",
  call_dashboard: "Call Dashboard",
};

export default function CustomerDetailPage() {
  return (
    <PermissionGate group="crm">
      <CustomerDetail />
    </PermissionGate>
  );
}

function CustomerDetail() {
  const params = useParams<{ customerId: string }>();
  const customerId = params.customerId;
  const [customer, setCustomer] = useState<CrmCustomerDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setCustomer(await api.get<CrmCustomerDetail>(`/crm/customers/${customerId}`));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "This customer could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [customerId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <div className="skeleton h-10 w-2/3 max-w-md" />
        <div className="skeleton h-56 w-full" />
      </div>
    );
  }
  if (error || !customer) {
    return (
      <EmptyState
        title="Customer not available"
        message={error ?? "Customer not found."}
        action={
          <Button variant="secondary" onClick={() => void load()}>
            Try again
          </Button>
        }
      />
    );
  }

  const lead = customer.source_lead;

  return (
    <>
      <PageHeader
        title={customer.name}
        description={`${customer.customer_code ?? "Customer"} · converted ${formatUtcDateTime(customer.converted_at)} by ${customer.converted_by_name ?? "—"}`}
        breadcrumb={[{ label: "Customers", href: "/crm/customers" }, { label: customer.name }]}
        badge={<StatusBadge tone="success">Customer</StatusBadge>}
        actions={
          lead && !lead.is_deleted ? (
            <Link href={`/crm/leads/${lead.id}`} className="inline-flex min-h-11 items-center rounded-lg bg-accent-soft px-3 text-sm font-semibold text-accent">
              Open the source lead
            </Link>
          ) : undefined
        }
      />

      {customer.same_mobile_count > 0 && (
        <p className="mb-4 rounded-lg border border-warning/40 bg-warning-soft px-3 py-2 text-sm text-ink" role="status">
          {customer.same_mobile_count} other customer(s) share this mobile number.
        </p>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="Contact details" />
          <CardBody className="space-y-3 text-sm">
            <p className="flex items-center gap-2 text-ink">
              <UserRound className="h-4 w-4 text-muted" aria-hidden="true" /> {customer.name}
            </p>
            <a href={`tel:${customer.mobile}`} className="flex min-h-11 items-center gap-2 text-primary">
              <Phone className="h-4 w-4" aria-hidden="true" /> {formatPhone(customer.mobile)}
            </a>
            <p className="flex items-center gap-2 text-muted">
              <Mail className="h-4 w-4" aria-hidden="true" /> {customer.email ?? "No email on file"}
            </p>
            <p className="flex items-start gap-2 text-muted">
              <MapPin className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" /> {customer.address ?? "No address on file"}
            </p>
            <p className="text-muted">Profession: {customer.profession_name ?? "Not set"}</p>
          </CardBody>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader title="Linked lead" />
          {lead ? (
            <CardBody>
              <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <Info label="Lead code" value={lead.lead_code} />
                <Info label="Last stage" value={lead.stage_name ?? "No stage"} />
                <Info label="Source" value={lead.source_name ?? "—"} />
                <Info label="Project" value={lead.project_name ?? "—"} />
                <Info label="Sales executive" value={lead.assigned_sr_name ?? "—"} />
                <Info label="Customer rep" value={lead.assigned_cr_name ?? "—"} />
                <Info label="Follow-ups logged" value={String(customer.activity_count)} />
                <Info label="Visits" value={String(customer.visit_count)} />
              </dl>
              {lead.sold_at && (
                <p className="mt-4 rounded-lg bg-success-soft px-3 py-2 text-sm text-success">
                  Sold on {formatDate(lead.sold_date ?? lead.sold_at)} for {formatMoney(lead.sold_amount)}
                </p>
              )}
            </CardBody>
          ) : (
            <EmptyState title="Source lead not available" />
          )}
        </Card>
      </div>

      <div className="mt-4">
        <Card>
          <CardHeader title="Lead history" />
          {customer.stage_journey.length === 0 ? (
            <EmptyState title="No history yet" />
          ) : (
            <ol className="p-4">
              {customer.stage_journey.map((item) => (
                <li key={item.id} className="flex gap-3 pb-4 last:pb-0">
                  <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent">
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </span>
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-ink">
                      {item.from_stage_name && item.from_stage_name !== item.to_stage_name ? `${item.from_stage_name} → ` : ""}
                      {item.to_stage_name ?? "No stage"}
                    </p>
                    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                      <span>{formatUtcDateTime(item.created_at)}</span>
                      <span>by {item.changed_by_name ?? "System"}</span>
                      <StatusBadge tone={item.reason === "conversion" ? "success" : "neutral"}>{REASON_LABELS[item.reason] ?? titleCase(item.reason)}</StatusBadge>
                    </p>
                    {item.note && <p className="mt-0.5 text-xs text-muted">{item.note}</p>}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>
    </>
  );
}

function Info({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-semibold uppercase tracking-wide text-muted">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium text-ink">{value}</dd>
    </div>
  );
}
