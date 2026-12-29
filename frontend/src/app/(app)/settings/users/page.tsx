"use client";

import Link from "next/link";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { ChainField, LEVEL_OPTIONS, asChain, emptyChain } from "@/components/settings/ChainField";
import { ResourcePage, type ResourceField } from "@/components/settings/ResourcePage";
import { SalesTargetsInput, validateSalesTargets } from "@/components/settings/SalesTargetsInput";
import type { DataColumn } from "@/components/ui/DataTable";
import { booleanBadge } from "@/components/ui/StatusBadge";
import { formatDateTime, formatPhone } from "@/lib/format";
import type { Person } from "@/lib/types";

const fields: ResourceField[] = [
  {
    name: "employee_code",
    label: "Job ID",
    type: "text",
    omitIfBlank: true,
    placeholder: "Automatic",
    helper: "Used to sign in. Leave blank for the next number.",
    section: "Person",
  },
  { name: "full_name", label: "Full name", type: "text", required: true, placeholder: "Full name", section: "Person" },
  {
    name: "chain",
    label: "Designation",
    type: "custom",
    colSpan: 2,
    defaultValue: null,
    section: "Designation",
    validate: (value) => (asChain(value).level ? null : "Choose a designation."),
    render: ({ value, onChange, error }) => <ChainField value={value ?? emptyChain} onChange={onChange} error={error} />,
  },
  {
    name: "phone",
    label: "Mobile number",
    type: "text",
    required: true,
    placeholder: "01XXXXXXXXX",
    validate: (value) => {
      const digits = String(value ?? "").replace(/\D/g, "");
      const normalised = digits.length === 13 && digits.startsWith("880") ? `0${digits.slice(3)}` : digits;
      return /^01[3-9]\d{8}$/.test(normalised) ? null : "Mobile number must be 11 digits and start with 01.";
    },
    section: "Contact",
  },
  { name: "email", label: "Email", type: "email", placeholder: "name@company.com", helper: "Needed to sign in.", section: "Contact" },
  { name: "address", label: "Address", type: "textarea", colSpan: 2, placeholder: "Street, area, city", section: "Contact" },
  {
    name: "role_id",
    label: "Role",
    type: "select",
    optionsFrom: { endpoint: "/roles", labelKey: "name", emptyLabel: "No sign-in" },
    helper: "What they can open and change.",
    section: "Sign-in",
  },
  {
    name: "password",
    label: "Password",
    type: "password",
    omitIfBlank: true,
    placeholder: "At least 8 characters",
    helper: "Leave blank to keep the current one.",
    section: "Sign-in",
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
    section: "Sign-in",
  },
  {
    name: "department_id",
    label: "Department",
    type: "select",
    optionsFrom: { endpoint: "/departments", labelKey: "name", emptyLabel: "No department" },
    section: "Job",
  },
  {
    name: "designation_id",
    label: "Job title",
    type: "select",
    optionsFrom: { endpoint: "/designations", labelKey: "name", emptyLabel: "No job title" },
    section: "Job",
  },
  {
    name: "branch_id",
    label: "Branch",
    type: "select",
    optionsFrom: { endpoint: "/branches", labelKey: "name", emptyLabel: "No branch" },
    section: "Job",
  },
  { name: "joining_date", label: "Joining date", type: "date", section: "Job" },
  { name: "basic_salary", label: "Basic salary", type: "number", min: 0, step: 1, defaultValue: 0, section: "Job" },
  {
    name: "total_experience_years",
    label: "Total experience (years)",
    type: "number",
    min: 0,
    max: 70,
    step: 0.5,
    placeholder: "e.g. 8",
    section: "Experience",
  },
  {
    name: "real_estate_experience_years",
    label: "Real estate experience (years)",
    type: "number",
    min: 0,
    max: 70,
    step: 0.5,
    placeholder: "e.g. 4",
    section: "Experience",
  },
  {
    name: "sales_targets",
    label: "Sales targets",
    type: "custom",
    colSpan: 2,
    section: "Sales targets",
    validate: (value) => validateSalesTargets(value),
    render: ({ value, onChange, error }) => <SalesTargetsInput value={value} onChange={onChange} error={error} />,
  },
  { name: "date_of_birth", label: "Date of birth", type: "date", section: "Personal" },
  {
    name: "gender",
    label: "Gender",
    type: "select",
    options: [
      { value: "Male", label: "Male" },
      { value: "Female", label: "Female" },
      { value: "Other", label: "Other" },
    ],
    placeholder: "Not specified",
    section: "Personal",
  },
];

function toForm(row: Person): Record<string, unknown> {
  return {
    ...row,
    chain: {
      level: row.level,
      gl: row.gl_employee_id ?? "",
      co: row.co_employee_id ?? "",
      tl: row.tl_employee_id ?? "",
      self: row.id,
    },
  };
}

function toPayload(values: Record<string, unknown>): Record<string, unknown> {
  const { chain, ...rest } = values;
  const value = asChain(chain);
  return {
    ...rest,
    level: value.level,
    gl_employee_id: value.gl || null,
    co_employee_id: value.co || null,
    tl_employee_id: value.tl || null,
  };
}

function chainText(row: Person): string {
  return [
    row.tl_name && `T.L ${row.tl_name}`,
    row.co_name && `C.O ${row.co_name}`,
    row.gl_name && `G.L ${row.gl_name}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

export default function PeoplePage() {
  const columns: DataColumn<Person>[] = [
    {
      key: "full_name",
      header: "Person",
      sortable: true,
      render: (row) => (
        <div>
          <p className="font-semibold text-ink">{row.full_name}</p>
          <p className="text-xs text-muted">{row.job_id}</p>
        </div>
      ),
    },
    {
      key: "level",
      header: "Designation",
      render: (row) => (
        <div>
          <p className="text-ink">{row.level_label}</p>
          {chainText(row) && <p className="text-xs text-muted">{chainText(row)}</p>}
        </div>
      ),
    },
    {
      key: "role_id",
      header: "Role",
      render: (row) => row.role_name ?? <span className="text-muted">No sign-in</span>,
    },
    { key: "phone", header: "Mobile", render: (row) => formatPhone(row.phone) },
    { key: "status", header: "Status", render: (row) => booleanBadge(row.status === "active", "Active", "Inactive") },
    {
      key: "meetings",
      header: "Meetings",
      render: (row) =>
        row.user_id ? (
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
    {
      key: "last_login_at",
      header: "Last sign-in",
      render: (row) => (row.user_id ? (row.last_login_at ? formatDateTime(row.last_login_at) : "Never") : "—"),
    },
  ];

  return (
    <PermissionGate group="user_management">
      <ResourcePage<Person>
        title="People"
        breadcrumb={[{ label: "Settings", href: "/settings" }, { label: "People" }]}
        endpoint="people"
        permissionGroup="user_management"
        itemLabel="Person"
        columns={columns}
        fields={fields}
        filters={[
          { name: "level", label: "Designation", options: LEVEL_OPTIONS, placeholder: "All designations" },
          {
            name: "status",
            label: "Status",
            options: [
              { value: "active", label: "Active" },
              { value: "inactive", label: "Inactive" },
            ],
            placeholder: "Any status",
          },
        ]}
        searchPlaceholder="Search by name, Job ID, mobile or email…"
        emptyTitle="No people found"
        rowLabel={(row) => row.full_name}
        defaultSort="full_name"
        defaultOrder="asc"
        headerActions={
          <Link
            href="/settings/users/assign"
            className="inline-flex min-h-11 items-center rounded-lg border border-border bg-surface px-4 text-sm font-semibold text-ink shadow-sm hover:bg-background"
          >
            Dynamic Assign
          </Link>
        }
        mapRowToForm={toForm}
        mapFormToPayload={toPayload}
        minWidthClass="min-w-[1000px]"
        deleteMode="deactivate"
      />
    </PermissionGate>
  );
}
