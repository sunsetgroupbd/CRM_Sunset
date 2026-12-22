"use client";

import { ArrowLeft } from "lucide-react";
import { useParams, useRouter } from "next/navigation";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { findConfigEntity, type ConfigColumn } from "@/components/crm/configEntities";
import { ResourcePage } from "@/components/settings/ResourcePage";
import { Button } from "@/components/ui/Button";
import type { DataColumn } from "@/components/ui/DataTable";
import { EmptyState } from "@/components/ui/EmptyState";
import { booleanBadge } from "@/components/ui/StatusBadge";
import { formatDate, formatMoney } from "@/lib/format";
import type { CrmConfigRow } from "@/lib/types";

function cellFor(column: ConfigColumn, row: CrmConfigRow) {
  const raw = (row as unknown as Record<string, unknown>)[column.key];
  switch (column.kind) {
    case "percent":
      return raw === null || raw === undefined ? "—" : `${raw}%`;
    case "money":
      return !raw ? "—" : formatMoney(Number(raw));
    case "stage":
      return raw ? String(raw) : <span className="text-muted">No automatic change</span>;
    case "source":
      return raw ? String(raw) : "—";
    case "formId":
      return raw ? <span className="font-mono text-xs">{String(raw)}</span> : "—";
    case "date":
      return raw ? formatDate(String(raw)) : "—";
    case "number":
      return raw === null || raw === undefined || raw === "" ? "—" : String(raw);
    default:
      return raw ? String(raw) : "—";
  }
}

export default function CrmConfigEntityPage() {
  const params = useParams<{ entity: string }>();
  const router = useRouter();
  const entity = findConfigEntity(params.entity);

  if (!entity) {
    return (
      <EmptyState
        title="List not found"
        action={
          <Button
            variant="secondary"
            leftIcon={<ArrowLeft className="h-4 w-4" aria-hidden="true" />}
            onClick={() => router.push("/crm/settings")}
          >
            Back to CRM Settings
          </Button>
        }
      />
    );
  }

  const columns: DataColumn<CrmConfigRow>[] = [
    ...entity.columns.map((column) => ({
      key: column.key,
      header: column.header,
      sortable: column.sortable,
      render: (row: CrmConfigRow) => cellFor(column, row),
    })),
    { key: "is_active", header: "Status", render: (row: CrmConfigRow) => booleanBadge(row.is_active) },
  ];

  return (
    <PermissionGate group="crm_config">
      <ResourcePage<CrmConfigRow>
        key={entity.slug}
        title={entity.title}
        breadcrumb={[
          { label: "CRM Setup", href: "/crm/settings" },
          { label: entity.title },
        ]}
        endpoint={`crm/config/${entity.slug}`}
        permissionGroup="crm_config"
        itemLabel={entity.itemLabel}
        columns={columns}
        fields={entity.fields}
        searchPlaceholder={entity.searchPlaceholder}
        emptyTitle={entity.emptyTitle}
        defaultSort="sort_order"
        defaultOrder="asc"
        minWidthClass="min-w-[34rem]"
        headerActions={
          <Button
            variant="secondary"
            leftIcon={<ArrowLeft className="h-4 w-4" aria-hidden="true" />}
            onClick={() => router.push("/crm/settings")}
          >
            All settings
          </Button>
        }
      />
    </PermissionGate>
  );
}
