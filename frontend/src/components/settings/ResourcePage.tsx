"use client";

import { Filter, Pencil, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { Button, IconButton } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DataTable, type DataColumn } from "@/components/ui/DataTable";
import { DateInput } from "@/components/ui/DateInput";
import { FilterDrawer } from "@/components/ui/FilterDrawer";
import { FormModal } from "@/components/ui/FormModal";
import { Input, PasswordInput } from "@/components/ui/Input";
import { PageHeader, type Breadcrumb } from "@/components/ui/PageHeader";
import { Select, type Option } from "@/components/ui/Select";
import { Textarea } from "@/components/ui/Textarea";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { useDebouncedValue } from "@/lib/use-debounced-value";
import type { Page } from "@/lib/types";

export type ResourceFieldType =
  | "text"
  | "email"
  | "password"
  | "number"
  | "date"
  | "select"
  | "textarea"
  | "checkbox"
  /** Rendered by the field's own `render` function (e.g. a small table of rows). */
  | "custom";

export interface ResourceField {
  name: string;
  label: string;
  type: ResourceFieldType;
  required?: boolean;
  helper?: string;
  placeholder?: string;
  options?: Option[];
  optionsFrom?: {
    endpoint: string;
    labelKey?: string;
    valueKey?: string;
    emptyLabel?: string;
  };
  colSpan?: 1 | 2;
  omitIfBlank?: boolean;
  defaultValue?: string | number | boolean | null;
  min?: number;
  max?: number;
  step?: number;
  section?: string;
  /** Shown and sent only when adding a record, not when editing one. */
  createOnly?: boolean;
  render?: (props: { value: unknown; onChange: (value: unknown) => void; error?: string }) => ReactNode;
  validate?: (value: unknown, form: Record<string, unknown>) => string | null;
}

export interface ResourceFilter {
  name: string;
  label: string;
  options: Option[];
  placeholder?: string;
}

interface ResourcePageProps<T extends { id: string }> {
  title: string;
  description?: string;
  breadcrumb?: Breadcrumb[];
  endpoint: string;
  permissionGroup: string;
  itemLabel: string;
  columns: DataColumn<T>[];
  fields: ResourceField[];
  searchPlaceholder?: string;
  emptyTitle?: string;
  emptyMessage?: string;
  addLabel?: string;
  filters?: ResourceFilter[];
  defaultSort?: string;
  defaultOrder?: "asc" | "desc";
  rowKey?: (row: T) => string;
  rowLabel?: (row: T) => string;
  mapRowToForm?: (row: T) => Record<string, unknown>;
  /** Reshape the form values before they are sent (e.g. spread one custom field into several). */
  mapFormToPayload?: (payload: Record<string, unknown>) => Record<string, unknown>;
  extraQuery?: Record<string, string | undefined>;
  readOnly?: boolean;
  headerActions?: ReactNode;
  onDataLoaded?: (rows: T[]) => void;
  minWidthClass?: string;
  deleteMode?: "delete" | "deactivate";
}

function buildDefaults(fields: ResourceField[]): Record<string, unknown> {
  const values: Record<string, unknown> = {};
  for (const field of fields) {
    if (field.defaultValue !== undefined) values[field.name] = field.defaultValue;
    else if (field.type === "checkbox") values[field.name] = false;
    else values[field.name] = "";
  }
  return values;
}

function formFromRow<T extends { id: string }>(
  row: T,
  fields: ResourceField[],
  mapper?: (row: T) => Record<string, unknown>,
): Record<string, unknown> {
  const source = mapper ? mapper(row) : (row as unknown as Record<string, unknown>);
  const values: Record<string, unknown> = {};
  for (const field of fields) {
    const value = source[field.name];
    if (field.type === "checkbox") values[field.name] = Boolean(value);
    else values[field.name] = value ?? "";
  }
  return values;
}

export function ResourcePage<T extends { id: string }>({
  title,
  description,
  breadcrumb,
  endpoint,
  permissionGroup,
  itemLabel,
  columns,
  fields,
  searchPlaceholder = "Search…",
  emptyTitle,
  emptyMessage,
  addLabel,
  filters = [],
  defaultSort = "created_at",
  defaultOrder = "desc",
  rowKey,
  rowLabel,
  mapRowToForm,
  mapFormToPayload,
  extraQuery,
  readOnly = false,
  headerActions,
  onDataLoaded,
  minWidthClass,
  deleteMode = "delete",
}: ResourcePageProps<T>) {
  const { can } = useAuth();
  const { success, error: toastError } = useToast();

  const [items, setItems] = useState<T[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [searchInput, setSearchInput] = useState("");
  const search = useDebouncedValue(searchInput, 350);
  const [sortBy, setSortBy] = useState(defaultSort);
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">(defaultOrder);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const [filterValues, setFilterValues] = useState<Record<string, string>>({});
  const [appliedFilters, setAppliedFilters] = useState<Record<string, string>>({});
  const [filterOpen, setFilterOpen] = useState(false);

  const [optionsMap, setOptionsMap] = useState<Record<string, Option[]>>({});
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<T | null>(null);
  const formFields = editing ? fields.filter((field) => !field.createOnly) : fields;
  const [values, setValues] = useState<Record<string, unknown>>(() => buildDefaults(fields));
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<T | null>(null);
  const [deleting, setDeleting] = useState(false);

  const canCreate = !readOnly && can(permissionGroup, "edit");
  const canEdit = !readOnly && can(permissionGroup, "edit");
  const canDelete = !readOnly && can(permissionGroup, "delete");
  const removeVerb = deleteMode === "deactivate" ? "Deactivate" : "Delete";

  const optionSources = useMemo(() => {
    const unique = new Map<string, NonNullable<ResourceField["optionsFrom"]>>();
    for (const field of fields) {
      if (field.optionsFrom) unique.set(field.optionsFrom.endpoint, field.optionsFrom);
    }
    return Array.from(unique.values());
  }, [fields]);

  const optionSourceKey = optionSources.map((source) => source.endpoint).join("|");

  useEffect(() => {
    let cancelled = false;
    async function loadOptions() {
      for (const source of optionSources) {
        try {
          const data = await api.get<
            Page<Record<string, unknown>> | Record<string, unknown>[]
          >(source.endpoint, { page_size: 200 });
          const rows = Array.isArray(data) ? data : data.items;
          const options = rows.map((row) => ({
            value: String(row[source.valueKey ?? "id"] ?? ""),
            label: String(row[source.labelKey ?? "name"] ?? ""),
          }));
          if (!cancelled) {
            setOptionsMap((current) => ({ ...current, [source.endpoint]: options }));
          }
        } catch {
          if (!cancelled) {
            setOptionsMap((current) => ({ ...current, [source.endpoint]: [] }));
          }
        }
      }
    }
    void loadOptions();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [optionSourceKey]);

  const appliedFilterKey = JSON.stringify(appliedFilters);

  const load = useCallback(async () => {
    setLoading(true);
    setListError(null);
    try {
      const query: Record<string, string | number | undefined> = {
        page,
        page_size: pageSize,
        search: search || undefined,
        sort: sortBy || undefined,
        order: sortOrder,
        ...appliedFilters,
        ...extraQuery,
      };
      const data = await api.get<Page<T>>(`/${endpoint}`, query);
      setItems(data.items);
      setTotal(data.total);
      onDataLoaded?.(data.items);
    } catch (caught) {
      setListError(caught instanceof ApiError ? caught.message : "Please check your connection and try again.");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpoint, page, pageSize, search, sortBy, sortOrder, appliedFilterKey, reloadKey]);

  useEffect(() => {
    void load();
  }, [load]);

  function openCreate() {
    setEditing(null);
    setValues(buildDefaults(fields));
    setFieldErrors({});
    setFormError(null);
    setModalOpen(true);
  }

  function openEdit(row: T) {
    setEditing(row);
    setValues(formFromRow(row, fields, mapRowToForm));
    setFieldErrors({});
    setFormError(null);
    setModalOpen(true);
  }

  function setValue(name: string, value: unknown) {
    setValues((current) => ({ ...current, [name]: value }));
    setFieldErrors((current) => {
      if (!current[name]) return current;
      const next = { ...current };
      delete next[name];
      return next;
    });
  }

  function validate(): boolean {
    const errors: Record<string, string> = {};
    for (const field of formFields) {
      const value = values[field.name];
      const empty = value === "" || value === null || value === undefined;
      if (field.required && empty) {
        errors[field.name] = `${field.label} is required.`;
        continue;
      }
      if (!empty && field.type === "email" && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(value))) {
        errors[field.name] = "Please enter a valid email address.";
        continue;
      }
      if (!empty && field.type === "number" && Number.isNaN(Number(value))) {
        errors[field.name] = "Please enter a valid number.";
        continue;
      }
      const custom = field.validate?.(value, values);
      if (custom) errors[field.name] = custom;
    }
    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  }

  async function save() {
    setFormError(null);
    if (!validate()) return;
    const payload: Record<string, unknown> = {};
    for (const field of formFields) {
      const value = values[field.name];
      if (field.type === "checkbox") {
        payload[field.name] = Boolean(value);
        continue;
      }
      if (emptyValue(value)) {
        if (field.omitIfBlank) continue;
        payload[field.name] = null;
        continue;
      }
      if (field.type === "number") {
        payload[field.name] = Number(value);
      } else {
        payload[field.name] = value;
      }
    }

    const body = mapFormToPayload ? mapFormToPayload(payload) : payload;
    setSaving(true);
    try {
      if (editing) {
        await api.put<T>(`/${endpoint}/${editing.id}`, body);
        success(`${itemLabel} updated`);
      } else {
        await api.post<T>(`/${endpoint}`, body);
        success(`${itemLabel} added`);
      }
      setModalOpen(false);
      setReloadKey((current) => current + 1);
    } catch (caught) {
      if (caught instanceof ApiError) {
        setFormError(caught.message);
        setFieldErrors(caught.fieldErrors);
      } else {
        setFormError("Could not save. Please try again.");
      }
    } finally {
      setSaving(false);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await api.delete(`/${endpoint}/${deleteTarget.id}`);
      success(`${itemLabel} ${deleteMode === "deactivate" ? "deactivated" : "deleted"}`);
      setDeleteTarget(null);
      if (items.length === 1 && page > 1) setPage(page - 1);
      else setReloadKey((current) => current + 1);
    } catch (caught) {
      toastError(`Could not ${deleteMode === "deactivate" ? "deactivate" : "delete"}`, caught instanceof ApiError ? caught.message : "Please try again.");
    } finally {
      setDeleting(false);
    }
  }

  function handleSort(key: string) {
    if (sortBy === key) setSortOrder((current) => (current === "asc" ? "desc" : "asc"));
    else {
      setSortBy(key);
      setSortOrder("asc");
    }
    setPage(1);
  }

  const allColumns: DataColumn<T>[] = [
    ...columns,
    ...(canEdit || canDelete
      ? [
          {
            key: "__actions",
            header: "Actions",
            className: "w-24",
            render: (row: T) => (
              <div className="flex items-center justify-end gap-1">
                {canEdit && (
                  <IconButton label={`Edit ${itemLabel.toLowerCase()}`} onClick={() => openEdit(row)}>
                    <Pencil className="h-4 w-4" aria-hidden="true" />
                  </IconButton>
                )}
                {canDelete && (
                  <IconButton
                    label={`${removeVerb} ${itemLabel.toLowerCase()}`}
                    variant="danger"
                    onClick={() => setDeleteTarget(row)}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </IconButton>
                )}
              </div>
            ),
          },
        ]
      : []),
  ];

  const activeFilterCount = Object.values(appliedFilters).filter(Boolean).length;
  const groupedFields: { section?: string; fields: ResourceField[] }[] = [];
  for (const field of formFields) {
    const last = groupedFields[groupedFields.length - 1];
    if (last && last.section === field.section) last.fields.push(field);
    else groupedFields.push({ section: field.section, fields: [field] });
  }

  return (
    <>
      <PageHeader
        title={title}
        description={description}
        breadcrumb={breadcrumb}
        actions={
          <>
            {headerActions}
            {canCreate && (
              <Button leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />} onClick={openCreate}>
                {addLabel ?? `Add ${itemLabel}`}
              </Button>
            )}
          </>
        }
      />

      <DataTable
        data={items}
        columns={allColumns}
        rowKey={rowKey ?? ((row) => row.id)}
        loading={loading}
        error={listError}
        onRetry={() => setReloadKey((current) => current + 1)}
        total={total}
        page={page}
        pageSize={pageSize}
        onPageChange={setPage}
        onPageSizeChange={(size) => {
          setPageSize(size);
          setPage(1);
        }}
        search={searchInput}
        onSearch={(value) => {
          setSearchInput(value);
          setPage(1);
        }}
        searchPlaceholder={searchPlaceholder}
        sortBy={sortBy}
        sortOrder={sortOrder}
        onSort={handleSort}
        emptyTitle={emptyTitle ?? `No ${itemLabel.toLowerCase()}s found`}
        emptyMessage={emptyMessage}
        emptyAction={
          canCreate ? (
            <Button leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />} onClick={openCreate}>
              {addLabel ?? `Add ${itemLabel}`}
            </Button>
          ) : undefined
        }
        minWidthClass={minWidthClass}
        toolbarExtra={
          filters.length > 0 ? (
            <Button
              variant="secondary"
              size="sm"
              leftIcon={<Filter className="h-4 w-4" aria-hidden="true" />}
              onClick={() => {
                setFilterValues(appliedFilters);
                setFilterOpen(true);
              }}
            >
              Filters
              {activeFilterCount > 0 && (
                <span className="ml-1 rounded-full bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent">
                  {activeFilterCount}
                </span>
              )}
            </Button>
          ) : undefined
        }
      />

      <FilterDrawer
        open={filterOpen}
        onClose={() => setFilterOpen(false)}
        activeCount={activeFilterCount}
        onReset={() => {
          setFilterValues({});
          setAppliedFilters({});
          setPage(1);
          setFilterOpen(false);
        }}
        onApply={() => {
          setAppliedFilters(filterValues);
          setPage(1);
        }}
      >
        {filters.map((filter) => (
          <Select
            key={filter.name}
            label={filter.label}
            options={filter.options}
            placeholder={filter.placeholder ?? `All ${filter.label.toLowerCase()}`}
            value={filterValues[filter.name] ?? ""}
            onChange={(event) =>
              setFilterValues((current) => ({ ...current, [filter.name]: event.target.value }))
            }
          />
        ))}
      </FilterDrawer>

      <FormModal
        open={modalOpen}
        title={editing ? `Edit ${itemLabel}` : `Add ${itemLabel}`}
        onClose={() => setModalOpen(false)}
        busy={saving}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)} disabled={saving}>
              Cancel
            </Button>
            <Button onClick={() => void save()} loading={saving}>
              Save
            </Button>
          </>
        }
      >
        {formError && (
          <div role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2.5 text-sm text-danger">
            {formError}
          </div>
        )}
        <div className="space-y-5">
          {groupedFields.map((group, groupIndex) => (
            <div key={`${group.section ?? "default"}-${groupIndex}`}>
              {group.section && (
                <h3 className="mb-3 border-b border-border pb-1.5 text-sm font-semibold uppercase tracking-wide text-muted">
                  {group.section}
                </h3>
              )}
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {group.fields.map((field) => {
                  const options = field.optionsFrom
                    ? (optionsMap[field.optionsFrom.endpoint] ?? [])
                    : (field.options ?? []);
                  const value = values[field.name];
                  const shared = {
                    label: field.label,
                    helper: field.helper,
                    error: fieldErrors[field.name],
                    required: field.required,
                  };
                  return (
                    <div key={field.name} className={cn(field.colSpan === 2 && "md:col-span-2")}>
                      {field.type === "custom" ? (
                        field.render?.({
                          value,
                          onChange: (next) => setValue(field.name, next),
                          error: fieldErrors[field.name],
                        })
                      ) : field.type === "textarea" ? (
                        <Textarea
                          {...shared}
                          placeholder={field.placeholder}
                          value={String(value ?? "")}
                          onChange={(event) => setValue(field.name, event.target.value)}
                        />
                      ) : field.type === "select" ? (
                        <Select
                          {...shared}
                          options={options}
                          placeholder={field.optionsFrom?.emptyLabel ?? field.placeholder ?? "Select…"}
                          value={String(value ?? "")}
                          onChange={(event) => setValue(field.name, event.target.value)}
                        />
                      ) : field.type === "date" ? (
                        <DateInput
                          {...shared}
                          value={String(value ?? "")}
                          onChange={(event) => setValue(field.name, event.target.value)}
                        />
                      ) : field.type === "checkbox" ? (
                        <div className="pt-1">
                          <Checkbox
                            label={field.label}
                            helper={field.helper}
                            checked={Boolean(value)}
                            onChange={(event) => setValue(field.name, event.target.checked)}
                          />
                        </div>
                      ) : field.type === "password" ? (
                        <PasswordInput
                          {...shared}
                          placeholder={field.placeholder}
                          value={String(value ?? "")}
                          onChange={(event) => setValue(field.name, event.target.value)}
                          autoComplete="new-password"
                        />
                      ) : (
                        <Input
                          {...shared}
                          type={field.type}
                          placeholder={field.placeholder}
                          min={field.min}
                          max={field.max}
                          step={field.step}
                          value={String(value ?? "")}
                          onChange={(event) => setValue(field.name, event.target.value)}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </FormModal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title={`${removeVerb} ${itemLabel.toLowerCase()}?`}
        message={
          deleteTarget
            ? deleteMode === "deactivate"
              ? `Deactivate "${rowLabel ? rowLabel(deleteTarget) : String((deleteTarget as Record<string, unknown>).name ?? itemLabel)}"? They will no longer be able to sign in.`
              : `Delete "${rowLabel ? rowLabel(deleteTarget) : String((deleteTarget as Record<string, unknown>).name ?? itemLabel)}"? This cannot be undone.`
            : ""
        }
        confirmLabel={removeVerb}
        loading={deleting}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void confirmDelete()}
      />
    </>
  );
}

function emptyValue(value: unknown): boolean {
  return value === "" || value === null || value === undefined;
}
