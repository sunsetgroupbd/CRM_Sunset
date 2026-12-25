"use client";

import Link from "next/link";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { ResourcePage, type ResourceField } from "@/components/settings/ResourcePage";
import type { DataColumn } from "@/components/ui/DataTable";
import { booleanBadge } from "@/components/ui/StatusBadge";
import { formatDate, formatDateTime } from "@/lib/format";
import type { User } from "@/lib/types";
import { useLookup } from "@/lib/use-lookup";

const fields: ResourceField[] = [
  { name: "name", label: "Full name", type: "text", required: true, placeholder: "User full name", section: "Account" },
  { name: "email", label: "Email address", type: "email", required: true, placeholder: "user@company.com", section: "Account" },
  {
    name: "password",
    label: "Password",
    type: "password",
    omitIfBlank: true,
    placeholder: "At least 8 characters",
    helper: "Minimum 8 characters.",
    section: "Account",
  },
  {
    name: "status",
    label: "Status",
    type: "select",
    defaultValue: "active",
    required: true,
    options: [
      { value: "active", label: "Active" },
      { value: "inactive", label: "Inactive" },
    ],
    section: "Account",
  },
  {
    name: "role_id",
    label: "Role",
    type: "select",
    required: true,
    optionsFrom: { endpoint: "/roles", labelKey: "name", emptyLabel: "Choose a role" },
    section: "Access",
  },
  {
    name: "branch_id",
    label: "Branch",
    type: "select",
    optionsFrom: { endpoint: "/branches", labelKey: "name", emptyLabel: "No branch" },
    section: "Access",
  },
  {
    name: "employee_id",
    label: "Linked employee",
    type: "select",
    optionsFrom: { endpoint: "/employees", labelKey: "full_name", emptyLabel: "No linked employee" },
    helper: "The user signs in with this employee's Job ID. When adding a user, leave it empty to create one.",
    section: "Employee",
  },
  {
    name: "employee_code",
    label: "Job ID",
    type: "text",
    omitIfBlank: true,
    createOnly: true,
    placeholder: "Automatic",
    helper: "Used to sign in. Leave blank for the next number, e.g. 20260001.",
    section: "Employee",
  },
];

export default function UsersPage() {
  const roles = useLookup("/roles");
  const branches = useLookup("/branches");
  const employees = useLookup("/employees", "full_name");

  const columns: DataColumn<User>[] = [
    {
      key: "name",
      header: "User",
      sortable: true,
      render: (row) => (
        <div>
          <p className="font-semibold text-ink">{row.name}</p>
          <p className="text-xs text-muted">{row.email}</p>
        </div>
      ),
    },
    {
      key: "role_id",
      header: "Role",
      render: (row) => roles[row.role_id] ?? "—",
    },
    {
      key: "branch_id",
      header: "Branch",
      render: (row) => (row.branch_id ? branches[row.branch_id] ?? "—" : "—"),
    },
    {
      key: "employee_id",
      header: "Job ID",
      render: (row) =>
        row.job_id ? (
          <div>
            <p className="font-semibold text-ink">{row.job_id}</p>
            <p className="text-xs text-muted">{row.employee_id ? employees[row.employee_id] ?? "" : ""}</p>
          </div>
        ) : (
          "—"
        ),
    },
    { key: "status", header: "Status", render: (row) => booleanBadge(row.status === "active", "Active", "Inactive") },
    {
      key: "meetings",
      header: "Meetings",
      render: (row) =>
        row.job_id ? (
          <Link
            href={`/crm/meetings?job_id=${encodeURIComponent(row.job_id)}`}
            onClick={(event) => event.stopPropagation()}
            className="inline-flex min-h-11 items-center text-sm font-semibold text-accent hover:underline"
          >
            View
          </Link>
        ) : (
          "—"
        ),
    },
    { key: "last_login_at", header: "Last sign-in", sortable: true, render: (row) => (row.last_login_at ? formatDateTime(row.last_login_at) : "Never") },
    { key: "created_at", header: "Added", sortable: true, render: (row) => formatDate(row.created_at) },
  ];

  return (
    <PermissionGate group="user_management">
      <ResourcePage<User>
        title="Users"
        breadcrumb={[{ label: "Settings", href: "/settings" }, { label: "Users" }]}
        endpoint="users"
        permissionGroup="user_management"
        itemLabel="User"
        columns={columns}
        fields={fields}
        searchPlaceholder="Search users by name or email…"
        emptyTitle="No users found"
        rowLabel={(row) => row.name}
        defaultSort="created_at"
        defaultOrder="desc"
        minWidthClass="min-w-[980px]"
        deleteMode="deactivate"
      />
    </PermissionGate>
  );
}
