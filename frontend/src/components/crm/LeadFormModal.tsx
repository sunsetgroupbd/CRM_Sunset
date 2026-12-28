"use client";

import { AlertTriangle } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { FormModal } from "@/components/ui/FormModal";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { Textarea } from "@/components/ui/Textarea";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import type { CrmDuplicateInfo, CrmLead, CrmScope } from "@/lib/types";
import { currentDateInputValue } from "@/lib/format";

import { toOptions, userOptions } from "@/components/crm/useCrmData";
import type { CrmAssignableUser, CrmLookups } from "@/lib/types";

/** Keeps the current assignee visible even when they are not in the assignable list. */
function assigneeOptions(users: CrmAssignableUser[], currentId?: string | null, currentName?: string | null) {
  const options = userOptions(users, "Unassigned");
  if (currentId && !options.some((option) => option.value === currentId)) {
    options.push({ value: currentId, label: currentName ?? "Current assignee" });
  }
  return options;
}

const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function initialForm(lead?: CrmLead | null) {
  return {
    name: lead?.name ?? "",
    mobile: lead?.mobile ?? "",
    secondary_phone: lead?.secondary_phone ?? "",
    email: lead?.email ?? "",
    address: lead?.address ?? "",
    organization: lead?.organization ?? "",
    designation: lead?.designation ?? "",
    profession_id: lead?.profession_id ?? "",
    birth_date: lead?.birth_date ?? "",
    anniversary_date: lead?.anniversary_date ?? "",
    lead_source_id: lead?.lead_source_id ?? "",
    campaign_id: lead?.campaign_id ?? "",
    lead_category_id: lead?.lead_category_id ?? "",
    area_id: lead?.area_id ?? "",
    project_id: lead?.project_id ?? "",
    assigned_sr_id: lead?.assigned_sr_id ?? "",
    assigned_cr_id: lead?.assigned_cr_id ?? "",
    stage_id: lead?.stage_id ?? "",
    lead_date: lead?.lead_date ?? currentDateInputValue(),
    note: "",
  };
}

export interface LeadFormModalProps {
  open: boolean;
  lead?: CrmLead | null;
  lookups: CrmLookups;
  users: CrmAssignableUser[];
  defaultStageId?: string;
  onClose: () => void;
  onSaved: (lead: CrmLead) => void;
}

export function LeadFormModal({
  open,
  lead,
  lookups,
  users,
  defaultStageId,
  onClose,
  onSaved,
}: LeadFormModalProps) {
  const toast = useToast();
  const [form, setForm] = useState(() => initialForm(lead));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [duplicate, setDuplicate] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  // Only G.L / C.O / T.L and View All users may change who a lead is assigned to (checked by the API too).
  const [canReassign, setCanReassign] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api
      .get<CrmScope>("/crm/me/scope")
      .then((scope) => {
        if (!cancelled) setCanReassign(Boolean(scope.can_reassign));
      })
      .catch(() => {
        if (!cancelled) setCanReassign(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const next = initialForm(lead);
    if (!lead && defaultStageId) next.stage_id = defaultStageId;
    setForm(next);
    setErrors({});
    setDuplicate(null);
  }, [open, lead, defaultStageId]);

  // Live duplicate-mobile warning while the user types a complete number.
  useEffect(() => {
    if (!open) return;
    const mobile = form.mobile.trim();
    if (!/^01[3-9]\d{8}$/.test(mobile)) {
      setDuplicate(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setChecking(true);
      try {
        const result = await api.get<CrmDuplicateInfo>("/crm/leads/check-mobile", {
          mobile,
          ...(lead ? { exclude_id: lead.id } : {}),
        });
        if (cancelled) return;
        if (!result.duplicate) {
          setDuplicate(null);
        } else {
          const names = result.visible_matches
            .slice(0, 3)
            .map((item) => `${item.lead_code} (${item.name})`)
            .join(", ");
          const hidden = result.hidden_count > 0 ? `${result.hidden_count} more belong to other teams.` : "";
          setDuplicate(
            `${result.count} other lead(s) already use this number${names ? `: ${names}` : ""}. ${hidden}`.trim(),
          );
        }
      } catch {
        if (!cancelled) setDuplicate(null);
      } finally {
        if (!cancelled) setChecking(false);
      }
    }, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [form.mobile, open, lead]);

  const lookupsReady = useMemo(
    () => ({
      professions: toOptions(lookups.professions, "Choose a profession"),
      sources: toOptions(lookups["lead-sources"], "Choose a source"),
      campaigns: toOptions(lookups.campaigns, "No campaign"),
      categories: toOptions(lookups["lead-categories"], "Choose a category"),
      areas: toOptions(lookups.areas, "Choose an area"),
      projects: toOptions(lookups.projects, "No specific project"),
      stages: toOptions(lookups["lead-stages"], "Use the default stage"),
    }),
    [lookups],
  );

  function update(field: keyof typeof form, value: string) {
    setForm((current) => ({ ...current, [field]: value }));
    if (errors[field]) {
      setErrors((current) => {
        const next = { ...current };
        delete next[field];
        return next;
      });
    }
  }

  function validate(): boolean {
    const next: Record<string, string> = {};
    if (form.name.trim().length < 2) next.name = "Enter the lead's full name.";
    if (!/^01[3-9]\d{8}$/.test(form.mobile.trim())) {
      next.mobile = "Use an 11-digit Bangladesh mobile starting with 01.";
    }
    if (form.email && !emailPattern.test(form.email.trim())) next.email = "Enter a valid email address.";
    if (form.secondary_phone && !/^01[3-9]\d{8}$/.test(form.secondary_phone.trim())) {
      next.secondary_phone = "Use an 11-digit Bangladesh mobile starting with 01.";
    }
    setErrors(next);
    return Object.keys(next).length === 0;
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!validate()) return;
    setBusy(true);
    const payload = {
      name: form.name.trim(),
      mobile: form.mobile.trim(),
      secondary_phone: form.secondary_phone.trim() || null,
      email: form.email.trim() || null,
      address: form.address.trim() || null,
      organization: form.organization.trim() || null,
      designation: form.designation.trim() || null,
      profession_id: form.profession_id || null,
      birth_date: form.birth_date || null,
      anniversary_date: form.anniversary_date || null,
      lead_source_id: form.lead_source_id || null,
      campaign_id: form.campaign_id || null,
      lead_category_id: form.lead_category_id || null,
      area_id: form.area_id || null,
      project_id: form.project_id || null,
      ...(canReassign
        ? { assigned_sr_id: form.assigned_sr_id || null, assigned_cr_id: form.assigned_cr_id || null }
        : {}),
      stage_id: form.stage_id || null,
      lead_date: form.lead_date || null,
      ...(lead ? {} : { note: form.note.trim() || null }),
    };
    try {
      const saved = lead
        ? await api.put<CrmLead>(`/crm/leads/${lead.id}`, payload)
        : await api.post<CrmLead>("/crm/leads", payload);
      toast.success(lead ? "Lead updated." : `Lead ${saved.lead_code} created.`);
      if (saved.duplicate_warning) toast.info(saved.duplicate_warning);
      onSaved(saved);
    } catch (caught) {
      if (caught instanceof ApiError) {
        if (Object.keys(caught.fieldErrors).length > 0) setErrors(caught.fieldErrors);
        toast.error(caught.message);
      } else {
        toast.error("The lead could not be saved. Please try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <FormModal
      open={open}
      title={lead ? `Edit ${lead.lead_code}` : "New lead"}
      onClose={onClose}
      size="lg"
      busy={busy}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" form="lead-form" loading={busy}>
            {lead ? "Save changes" : "Create lead"}
          </Button>
        </>
      }
    >
      <form id="lead-form" onSubmit={submit} className="space-y-5">
        <section>
          <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted">Contact</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input
              label="Full name"
              required
              value={form.name}
              onChange={(event) => update("name", event.target.value)}
              error={errors.name}
              placeholder="Lead's full name"
              autoFocus
            />
            <div>
              <Input
                label="Mobile number"
                required
                inputMode="numeric"
                value={form.mobile}
                onChange={(event) => update("mobile", event.target.value.replace(/[^\d]/g, "").slice(0, 11))}
                error={errors.mobile}
                placeholder="01712345678"
                helper="11 digits, starting with 01."
              />
              {duplicate && (
                <p className="mt-1.5 flex items-start gap-1.5 text-sm font-medium text-warning" role="status">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{duplicate}</span>
                </p>
              )}
              {!duplicate && checking && <p className="mt-1.5 text-sm text-muted">Checking for duplicates…</p>}
            </div>
            <Input
              label="Secondary phone"
              value={form.secondary_phone}
              onChange={(event) => update("secondary_phone", event.target.value.replace(/[^\d]/g, "").slice(0, 11))}
              error={errors.secondary_phone}
              placeholder="Optional"
            />
            <Input
              label="Email"
              type="email"
              value={form.email}
              onChange={(event) => update("email", event.target.value)}
              error={errors.email}
              placeholder="Optional"
            />
          </div>
        </section>

        <section>
          <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted">Profile</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input
              label="Organization"
              value={form.organization}
              onChange={(event) => update("organization", event.target.value)}
              placeholder="Optional"
            />
            <Input
              label="Designation"
              value={form.designation}
              onChange={(event) => update("designation", event.target.value)}
              placeholder="Optional"
            />
            <Select
              label="Profession"
              value={form.profession_id}
              onChange={(event) => update("profession_id", event.target.value)}
              options={lookupsReady.professions}
            />
            <Input
              label="Lead date"
              type="date"
              value={form.lead_date}
              onChange={(event) => update("lead_date", event.target.value)}
            />
            <Input
              label="Birthday"
              type="date"
              value={form.birth_date}
              onChange={(event) => update("birth_date", event.target.value)}
            />
            <Input
              label="Anniversary"
              type="date"
              value={form.anniversary_date}
              onChange={(event) => update("anniversary_date", event.target.value)}
            />
          </div>
          <Textarea
            label="Address"
            className="mt-3"
            rows={2}
            value={form.address}
            onChange={(event) => update("address", event.target.value)}
            placeholder="House, road, area, city"
          />
        </section>

        <section>
          <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted">Pipeline</h3>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Select
              label="Lead source"
              value={form.lead_source_id}
              onChange={(event) => update("lead_source_id", event.target.value)}
              options={lookupsReady.sources}
            />
            <Select
              label="Fair campaign name"
              value={form.campaign_id}
              onChange={(event) => update("campaign_id", event.target.value)}
              options={lookupsReady.campaigns}
            />
            <Select
              label="Category"
              value={form.lead_category_id}
              onChange={(event) => update("lead_category_id", event.target.value)}
              options={lookupsReady.categories}
            />
            <Select
              label="Area"
              value={form.area_id}
              onChange={(event) => update("area_id", event.target.value)}
              options={lookupsReady.areas}
            />
            <Select
              label="Interested project"
              value={form.project_id}
              onChange={(event) => update("project_id", event.target.value)}
              options={lookupsReady.projects}
            />
            <Select
              label="Stage"
              value={form.stage_id}
              onChange={(event) => update("stage_id", event.target.value)}
              options={lookupsReady.stages}
            />
            <Select
              label="Assigned sales executive"
              value={form.assigned_sr_id}
              onChange={(event) => update("assigned_sr_id", event.target.value)}
              options={assigneeOptions(users, lead?.assigned_sr_id, lead?.assigned_sr_name)}
              disabled={!canReassign}
              helper={canReassign ? undefined : "Your G.L, C.O or T.L assigns leads."}
            />
            <Select
              label="Assigned customer representative"
              value={form.assigned_cr_id}
              onChange={(event) => update("assigned_cr_id", event.target.value)}
              options={assigneeOptions(users, lead?.assigned_cr_id, lead?.assigned_cr_name)}
              disabled={!canReassign}
              helper={canReassign ? undefined : "Your G.L, C.O or T.L assigns leads."}
            />
          </div>
        </section>

        {!lead && (
          <Textarea
            label="Opening note"
            rows={2}
            value={form.note}
            onChange={(event) => update("note", event.target.value)}
            placeholder="Note"
          />
        )}
      </form>
    </FormModal>
  );
}
