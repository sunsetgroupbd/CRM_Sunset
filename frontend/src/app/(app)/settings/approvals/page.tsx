"use client";

import {
  ArrowDown,
  GitBranch,
  Pencil,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  UsersRound,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button, IconButton } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { FormModal } from "@/components/ui/FormModal";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Textarea } from "@/components/ui/Textarea";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import type {
  ApprovalWorkflow,
  Page,
  Role,
  UserOption,
} from "@/lib/types";

interface StepForm {
  layer: number;
  name: string;
  approverType: "role" | "user";
  approverId: string;
}

function emptyStep(layer: number): StepForm {
  return { layer, name: "", approverType: "role", approverId: "" };
}

function ApprovalsContent() {
  const { can } = useAuth();
  const { success, error: toastError } = useToast();
  const [workflows, setWorkflows] = useState<ApprovalWorkflow[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [users, setUsers] = useState<UserOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ApprovalWorkflow | null>(null);
  const [name, setName] = useState("");
  const [documentType, setDocumentType] = useState("");
  const [description, setDescription] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [steps, setSteps] = useState<StepForm[]>([emptyStep(1)]);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<ApprovalWorkflow | null>(null);
  const [deleting, setDeleting] = useState(false);

  const canEdit = can("approvals", "edit");
  const canDelete = can("approvals", "delete");

  const roleNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const role of roles) map[role.id] = role.name;
    return map;
  }, [roles]);

  const userNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const user of users) map[user.id] = user.name;
    return map;
  }, [users]);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [workflowPage, roleList, userList] = await Promise.all([
        api.get<Page<ApprovalWorkflow>>("/approvals/workflows", { page_size: 200 }),
        api.get<Role[]>("/roles").catch(() => [] as Role[]),
        api.get<UserOption[]>("/users/options").catch(() => [] as UserOption[]),
      ]);
      setWorkflows(workflowPage.items);
      setRoles(roleList);
      setUsers(userList);
    } catch (caught) {
      setLoadError(caught instanceof ApiError ? caught.message : "Could not load approval workflows. Please try again.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, reloadKey]);

  function openCreate() {
    setEditing(null);
    setName("");
    setDocumentType("");
    setDescription("");
    setIsActive(true);
    setSteps([emptyStep(1)]);
    setFieldErrors({});
    setFormError(null);
    setModalOpen(true);
  }

  function openEdit(workflow: ApprovalWorkflow) {
    setEditing(workflow);
    setName(workflow.name);
    setDocumentType(workflow.document_type);
    setDescription(workflow.description ?? "");
    setIsActive(workflow.is_active);
    setSteps(
      workflow.steps.length > 0
        ? [...workflow.steps]
            .sort((a, b) => a.layer - b.layer)
            .map((step, index) => ({
              layer: index + 1,
              name: step.name ?? "",
              approverType: step.approver_user_id ? "user" : "role",
              approverId: step.approver_user_id ?? step.approver_role_id ?? "",
            }))
        : [],
    );
    setFieldErrors({});
    setFormError(null);
    setModalOpen(true);
  }

  function updateStep(index: number, patch: Partial<StepForm>) {
    setSteps((current) =>
      current.map((step, position) => (position === index ? { ...step, ...patch } : step)),
    );
  }

  function addStep() {
    setSteps((current) => [...current, emptyStep(current.length + 1)]);
  }

  function removeStep(index: number) {
    setSteps((current) =>
      current
        .filter((_, position) => position !== index)
        .map((step, position) => ({ ...step, layer: position + 1 })),
    );
  }

  function validate() {
    const errors: Record<string, string> = {};
    if (name.trim().length < 2) errors.name = "Workflow name must be at least 2 characters.";
    if (!/^[a-z0-9_]+$/.test(documentType.trim())) {
      errors.document_type = "Use lowercase letters, numbers and underscores only.";
    }
    steps.forEach((step, index) => {
      if (!step.approverId) {
        errors[`step_${index}`] = "Choose who approves this layer.";
      }
    });
    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  }

  async function save() {
    setFormError(null);
    if (!validate()) return;
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        document_type: documentType.trim(),
        description: description.trim() || null,
        is_active: isActive,
        steps: steps.map((step, index) => ({
          layer: index + 1,
          name: step.name.trim() || null,
          approver_user_id: step.approverType === "user" ? step.approverId : null,
          approver_role_id: step.approverType === "role" ? step.approverId : null,
        })),
      };
      if (editing) {
        await api.put<ApprovalWorkflow>(`/approvals/workflows/${editing.id}`, payload);
        success("Workflow updated");
      } else {
        await api.post<ApprovalWorkflow>("/approvals/workflows", payload);
        success("Workflow added");
      }
      setModalOpen(false);
      setReloadKey((current) => current + 1);
    } catch (caught) {
      if (caught instanceof ApiError) {
        setFormError(caught.message);
        setFieldErrors(caught.fieldErrors);
      } else {
        setFormError("Could not save the workflow. Please try again.");
      }
    } finally {
      setSaving(false);
    }
  }

  async function confirmDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    try {
      await api.delete(`/approvals/workflows/${deleteTarget.id}`);
      success("Workflow deleted");
      setDeleteTarget(null);
      setReloadKey((current) => current + 1);
    } catch (caught) {
      toastError("Could not delete workflow", caught instanceof ApiError ? caught.message : "Please try again.");
    } finally {
      setDeleting(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Approval Layers"
        breadcrumb={[{ label: "Settings", href: "/settings" }, { label: "Approval Layers" }]}
        actions={
          <>
            <Button variant="secondary" leftIcon={<RefreshCw className="h-4 w-4" aria-hidden="true" />} onClick={() => setReloadKey((current) => current + 1)}>
              Refresh
            </Button>
            {canEdit && (
              <Button leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />} onClick={openCreate}>
                Add workflow
              </Button>
            )}
          </>
        }
      />

      {loadError ? (
        <Card>
          <CardBody className="flex flex-col items-start gap-3">
            <p className="text-sm font-semibold text-danger">Could not load workflows.</p>
            <p className="text-sm text-muted">{loadError}</p>
            <Button variant="secondary" size="sm" onClick={() => setReloadKey((current) => current + 1)}>
              Try again
            </Button>
          </CardBody>
        </Card>
      ) : loading ? (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2" aria-busy="true" aria-label="Loading workflows">
          {Array.from({ length: 4 }).map((_, index) => (
            <Card key={index}>
              <CardBody className="space-y-3">
                <div className="skeleton h-5 w-2/3" />
                <div className="skeleton h-4 w-1/3" />
                <div className="skeleton h-10 w-full" />
              </CardBody>
            </Card>
          ))}
        </div>
      ) : workflows.length === 0 ? (
        <Card>
          <EmptyState
            title="No approval workflows found"
            icon={<GitBranch className="h-7 w-7" aria-hidden="true" />}
            action={canEdit ? <Button onClick={openCreate}>Add workflow</Button> : undefined}
          />
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          {workflows.map((workflow) => (
            <Card key={workflow.id} className="flex flex-col">
              <CardBody className="flex flex-1 flex-col">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-card font-semibold text-ink">{workflow.name}</h2>
                      <StatusBadge tone={workflow.is_active ? "success" : "neutral"}>
                        {workflow.is_active ? "Active" : "Inactive"}
                      </StatusBadge>
                      {workflow.steps.length === 0 && (
                        <StatusBadge tone="info">Auto-approve</StatusBadge>
                      )}
                    </div>
                    <p className="mt-0.5 text-xs text-muted">
                      Document type: <code className="rounded bg-neutralsoft px-1 py-0.5">{workflow.document_type}</code>
                    </p>
                    {workflow.description && (
                      <p className="mt-1 text-sm text-muted">{workflow.description}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {canEdit && (
                      <IconButton label={`Edit ${workflow.name}`} onClick={() => openEdit(workflow)}>
                        <Pencil className="h-4 w-4" aria-hidden="true" />
                      </IconButton>
                    )}
                    {canDelete && (
                      <IconButton label={`Delete ${workflow.name}`} variant="danger" onClick={() => setDeleteTarget(workflow)}>
                        <Trash2 className="h-4 w-4" aria-hidden="true" />
                      </IconButton>
                    )}
                  </div>
                </div>

                <div className="mt-3 flex-1">
                  {workflow.steps.length === 0 ? (
                    <p className="rounded-lg bg-info-soft px-3 py-2.5 text-sm text-info">No approval layers.</p>
                  ) : (
                    <ol className="space-y-2">
                      {[...workflow.steps]
                        .sort((a, b) => a.layer - b.layer)
                        .map((step, index) => (
                          <li key={step.id} className="flex items-start gap-2.5">
                            <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-soft text-xs font-bold text-accent">
                              {step.layer}
                            </span>
                            <div className="min-w-0 flex-1 rounded-lg border border-border bg-background/50 px-3 py-2">
                              <p className="text-sm font-medium text-ink">
                                {step.name || `Layer ${step.layer}`}
                              </p>
                              <p className="mt-0.5 flex items-center gap-1.5 text-xs text-muted">
                                {step.approver_user_id ? (
                                  <>
                                    <UsersRound className="h-3.5 w-3.5" aria-hidden="true" />
                                    {userNames[step.approver_user_id] ?? "Selected user"}
                                  </>
                                ) : (
                                  <>
                                    <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                                    {step.approver_role_id
                                      ? roleNames[step.approver_role_id] ?? "Selected role"
                                      : "No approver"}
                                  </>
                                )}
                              </p>
                            </div>
                            {index < workflow.steps.length - 1 && (
                              <ArrowDown className="mt-1 h-3.5 w-3.5 shrink-0 text-border" aria-hidden="true" />
                            )}
                          </li>
                        ))}
                    </ol>
                  )}
                </div>
              </CardBody>
            </Card>
          ))}
        </div>
      )}

      <FormModal
        open={modalOpen}
        title={editing ? "Edit approval workflow" : "Add approval workflow"}
        size="lg"
        onClose={() => setModalOpen(false)}
        busy={saving}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalOpen(false)} disabled={saving}>
              Cancel
            </Button>
            <Button onClick={() => void save()} loading={saving}>
              Save workflow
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
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Input
              label="Workflow name"
              required
              value={name}
              error={fieldErrors.name}
              placeholder="Material Requisition"
              onChange={(event) => setName(event.target.value)}
            />
            <Input
              label="Document type"
              required
              value={documentType}
              error={fieldErrors.document_type}
              placeholder="material_requisition"
              onChange={(event) => setDocumentType(event.target.value.toLowerCase())}
            />
          </div>
          <Textarea
            label="Description"
            value={description}
placeholder="Description"
            onChange={(event) => setDescription(event.target.value)}
          />
          <Checkbox
            label="Active workflow"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />

          <div>
            <div className="mb-2 flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-ink">Approval layers</h3>
              </div>
              <Button variant="secondary" size="sm" leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />} onClick={addStep}>
                Add layer
              </Button>
            </div>

            {steps.length === 0 ? (
              <p className="rounded-lg border border-info/30 bg-info-soft px-3 py-2.5 text-sm text-info">
                No layers added.
              </p>
            ) : (
              <ol className="space-y-3">
                {steps.map((step, index) => (
                  <li key={index} className="rounded-xl border border-border bg-background/40 p-3">
                    <div className="mb-2 flex items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-ink">Layer {index + 1}</p>
                      <IconButton label={`Remove layer ${index + 1}`} variant="danger" onClick={() => removeStep(index)}>
                        <Trash2 className="h-4 w-4" aria-hidden="true" />
                      </IconButton>
                    </div>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                      <Input
                        label="Layer name"
                        value={step.name}
                        placeholder="Department head"
                        onChange={(event) => updateStep(index, { name: event.target.value })}
                      />
                      <Select
                        label="Approver type"
                        options={[
                          { value: "role", label: "A role" },
                          { value: "user", label: "A specific person" },
                        ]}
                        value={step.approverType}
                        onChange={(event) => {
                          const approverType = event.target.value as "role" | "user";
                          updateStep(index, { approverType, approverId: "" });
                        }}
                      />
                      <Select
                        label={step.approverType === "role" ? "Approver role" : "Approver person"}
                        options={
                          step.approverType === "role"
                            ? roles.map((role) => ({ value: role.id, label: role.name }))
                            : users.map((user) => ({ value: user.id, label: `${user.name} (${user.email})` }))
                        }
                        placeholder={step.approverType === "role" ? "Choose a role" : "Choose a person"}
                        value={step.approverId}
                        error={fieldErrors[`step_${index}`]}
                        onChange={(event) => updateStep(index, { approverId: event.target.value })}
                      />
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>

        </div>
      </FormModal>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        title="Delete approval workflow?"
        message={
          deleteTarget
            ? `Delete “${deleteTarget.name}”? Documents of this type will auto-approve.`
            : ""
        }
        loading={deleting}
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => void confirmDelete()}
      />
    </>
  );
}

export default function ApprovalsPage() {
  return (
    <PermissionGate group="approvals">
      <ApprovalsContent />
    </PermissionGate>
  );
}
