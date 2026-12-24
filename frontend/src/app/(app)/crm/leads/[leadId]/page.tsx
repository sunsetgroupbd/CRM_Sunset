"use client";

import {
  ArrowRightLeft,
  CalendarClock,
  CheckCircle2,
  Download,
  MapPin,
  MessageCircle,
  Paperclip,
  Phone,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
  UserRoundCheck,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { LeadBulkModal } from "@/components/crm/LeadBulkModal";
import { PROPERTY_TYPES } from "@/components/crm/FollowUpForm";
import { LeadFormModal } from "@/components/crm/LeadFormModal";
import { CancelVisitModal, CompleteVisitModal, visitIsOpen, visitStatus, visitTone } from "@/components/crm/VisitDialogs";
import { statusToneForLead, toOptions, useAssignableUsers, useCrmLookups, userOptions } from "@/components/crm/useCrmData";
import { Avatar } from "@/components/ui/Avatar";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { DateInput } from "@/components/ui/DateInput";
import { EmptyState } from "@/components/ui/EmptyState";
import { FormModal } from "@/components/ui/FormModal";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { Tabs } from "@/components/ui/Tabs";
import { Textarea } from "@/components/ui/Textarea";
import { useToast } from "@/components/ui/Toast";
import { api, apiDownload, ApiError, saveBlob } from "@/lib/api";
import { currentDateInputValue, formatDate, formatDateTime, formatMoney, formatPhone, formatUtcDateTime, titleCase, whatsappLink } from "@/lib/format";
import type { CrmAttachment, CrmLeadDetail, CrmVisit, Page } from "@/lib/types";

type DialogKind =
  | "note"
  | "requirement"
  | "visit"
  | "negotiation"
  | "stage"
  | "junk"
  | "convert"
  | "sold"
  | null;

const REASON_LABELS: Record<string, string> = {
  manual: "Manual",
  automation: "Automatic",
  import: "Import",
  conversion: "Conversion",
  junk: "Moved to junk",
  restore: "Restored",
};

const REASON_TONES: Record<string, "info" | "accent" | "neutral" | "success" | "danger" | "warning"> = {
  manual: "neutral",
  automation: "accent",
  import: "info",
  conversion: "success",
  junk: "danger",
  restore: "warning",
};

export default function LeadDetailPage() {
  const params = useParams<{ leadId: string }>();
  const leadId = params.leadId;
  const toast = useToast();
  const { can } = useAuth();
  const { lookups } = useCrmLookups();
  const { users } = useAssignableUsers();

  const [lead, setLead] = useState<CrmLeadDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState("follow-up");
  const [smsOpen, setSmsOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [dialog, setDialog] = useState<DialogKind>(null);
  const [visitAction, setVisitAction] = useState<{ kind: "complete" | "cancel"; visit: CrmVisit } | null>(null);
  const [attachments, setAttachments] = useState<CrmAttachment[]>([]);
  const [attachmentsLoading, setAttachmentsLoading] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const canEdit = can("crm", "edit");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setLead(await api.get<CrmLeadDetail>(`/crm/leads/${leadId}`));
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "This lead could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [leadId]);

  useEffect(() => {
    void load();
  }, [load]);

  const loadAttachments = useCallback(async () => {
    setAttachmentsLoading(true);
    try {
      const data = await api.get<Page<CrmAttachment>>("/attachments", {
        entity_type: "crm_lead",
        entity_id: leadId,
        page_size: 100,
      });
      setAttachments(data.items);
    } catch {
      setAttachments([]);
    } finally {
      setAttachmentsLoading(false);
    }
  }, [leadId]);

  useEffect(() => {
    if (tab === "attachments") void loadAttachments();
  }, [tab, loadAttachments]);

  async function uploadAttachment(file: File) {
    const form = new FormData();
    form.append("entity_type", "crm_lead");
    form.append("entity_id", leadId);
    form.append("file", file);
    try {
      await api.upload<CrmAttachment>("/attachments", form);
      toast.success("File uploaded.");
      setTab("attachments");
      await loadAttachments();
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The file could not be uploaded.");
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function downloadAttachment(item: CrmAttachment) {
    try {
      const blob = await apiDownload(`/attachments/${item.id}/download`);
      saveBlob(blob, item.filename);
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The file could not be downloaded.");
    }
  }

  async function quickAction(path: string, body: unknown, message: string) {
    try {
      await api.post(path, body);
      toast.success(message);
      await load();
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The action could not be completed.");
    }
  }

  async function removeLead() {
    setDeleting(true);
    try {
      await api.delete(`/crm/leads/${leadId}`);
      toast.success("Lead deleted.");
      window.location.href = "/crm/leads";
    } catch (caught) {
      toast.error(caught instanceof ApiError ? caught.message : "The lead could not be deleted.");
    } finally {
      setDeleting(false);
      setDeleteOpen(false);
    }
  }

  if (loading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <div className="skeleton h-10 w-2/3 max-w-md" />
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="skeleton h-64 lg:col-span-2" />
          <div className="skeleton h-64" />
        </div>
      </div>
    );
  }

  if (error || !lead) {
    return (
      <EmptyState
        title="Lead not available"
        message={error ?? "Lead not found."}
        action={
          <Link href="/crm/leads">
            <Button variant="secondary">Back to leads</Button>
          </Link>
        }
      />
    );
  }

  const smsMessages = lead.messages.filter((item) => item.channel === "sms");
  const emailMessages = lead.messages.filter((item) => item.channel === "email");

  const tabs = [
    { key: "follow-up", label: "Follow-up", count: lead.activities.length },
    { key: "visits", label: "Visits", count: lead.visits.length },
    { key: "attachments", label: "Attachments", count: attachments.length },
    { key: "requirements", label: "Requirements", count: lead.requirements.length },
    { key: "sms", label: "SMS", count: smsMessages.length },
    { key: "email", label: "Email", count: emailMessages.length },
    { key: "call-log", label: "Call Log", count: lead.call_logs.length },
    { key: "notes", label: "Notes", count: lead.notes.length },
    { key: "negotiation", label: "Negotiation", count: lead.negotiations.length },
    { key: "history", label: "Assignment History", count: lead.assignments.length },
  ];

  return (
    <>
      <PageHeader
        title={lead.name}
        description={`${lead.lead_code} · created ${formatDate(lead.created_at)} by ${lead.created_by_name ?? "—"}`}
        breadcrumb={[{ label: "Leads", href: "/crm/leads" }, { label: lead.lead_code }]}
        badge={
          <div className="flex flex-wrap gap-1.5">
            <StatusBadge tone={statusToneForLead(lead.status)}>{titleCase(lead.status)}</StatusBadge>
            {lead.sold_at && <StatusBadge tone="success">Sold</StatusBadge>}
            {lead.is_deleted && <StatusBadge tone="danger">Deleted</StatusBadge>}
          </div>
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" leftIcon={<RefreshCw className="h-4 w-4" aria-hidden="true" />} onClick={() => void load()}>
              Refresh
            </Button>
            {canEdit && (
              <>
                <Button variant="secondary" onClick={() => setEditOpen(true)}>
                  Edit
                </Button>
                {lead.status === "active" && (
                  <Link href={`/crm/leads/${lead.id}/follow-up`}>
                    <Button leftIcon={<Phone className="h-4 w-4" aria-hidden="true" />}>New follow-up</Button>
                  </Link>
                )}
              </>
            )}
          </div>
        }
      />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.1fr_1fr]">
        <Card>
          <CardHeader
            title="Lead summary"
            action={
              canEdit && lead.status === "active" ? (
                <Button size="sm" variant="secondary" onClick={() => setDialog("stage")}>
                  Change stage
                </Button>
              ) : undefined
            }
          />
          <CardBody className="space-y-4">
            <div className="flex items-start gap-3">
              <Avatar name={lead.name} size="lg" />
              <div className="min-w-0">
                <p className="break-words text-card font-semibold text-ink">{lead.name}</p>
                <div className="mt-1 flex flex-wrap items-center gap-1.5">
                  <StatusBadge tone="accent">{lead.stage_name ?? "No stage"}</StatusBadge>
                  {lead.stage_probability !== null && <span className="text-xs text-muted">{lead.stage_probability}% probability</span>}
                </div>
                <p className="mt-1 text-sm text-muted">
                  SE: {lead.assigned_sr_name ?? "Unassigned"} · CR: {lead.assigned_cr_name ?? "Unassigned"}
                </p>
                <p className="text-sm text-muted">{lead.organization ?? "No organization"}{lead.designation ? ` · ${lead.designation}` : ""}</p>
                <div className="mt-2 flex flex-wrap gap-2 text-sm">
                  <a href={`tel:${lead.mobile}`} className="inline-flex min-h-11 items-center gap-1.5 rounded-full bg-accent-soft px-3 font-semibold text-accent">
                    <Phone className="h-3.5 w-3.5" aria-hidden="true" /> {formatPhone(lead.mobile)}
                  </a>
                  {lead.email && <span className="inline-flex min-h-11 items-center break-all rounded-full bg-neutralsoft px-3 text-muted">{lead.email}</span>}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap gap-2" aria-label="Quick actions">
              {canEdit && lead.status === "active" && (
                <Link
                  href={`/crm/leads/${lead.id}/follow-up`}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-lg bg-primary px-3 text-sm font-semibold text-white hover:bg-primary/90"
                >
                  <Plus className="h-4 w-4" aria-hidden="true" /> New follow-up
                </Link>
              )}
              <a href={`tel:${lead.mobile}`} className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-border px-3 text-sm font-semibold text-primary hover:bg-neutralsoft">
                <Phone className="h-4 w-4" aria-hidden="true" /> Call
              </a>
              {whatsappLink(lead.mobile) && (
                <a
                  href={whatsappLink(lead.mobile) ?? "#"}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-border px-3 text-sm font-semibold text-success hover:bg-neutralsoft"
                >
                  <MessageCircle className="h-4 w-4" aria-hidden="true" /> WhatsApp
                </a>
              )}
              {canEdit && (
                <Button variant="secondary" onClick={() => setSmsOpen(true)}>
                  Send SMS
                </Button>
              )}
              {canEdit && (
                <Button variant="secondary" leftIcon={<Paperclip className="h-4 w-4" aria-hidden="true" />} onClick={() => fileRef.current?.click()}>
                  Attachment
                </Button>
              )}
              {can("crm_sold", "edit") && lead.status !== "junk" && !lead.sold_at && (
                <Button variant="secondary" onClick={() => setDialog("sold")}>
                  Mark as Sold
                </Button>
              )}
              {canEdit && lead.status === "junk" ? (
                <Button variant="secondary" onClick={() => void quickAction(`/crm/leads/${lead.id}/restore`, {}, "Lead restored.")}>
                  Restore from junk
                </Button>
              ) : (
                canEdit &&
                lead.status === "active" && (
                  <Button variant="secondary" onClick={() => setDialog("junk")}>
                    Move to Junk
                  </Button>
                )
              )}
              {canEdit && lead.status === "active" && (
                <Button variant="secondary" leftIcon={<UserRoundCheck className="h-4 w-4" aria-hidden="true" />} onClick={() => setDialog("convert")}>
                  Convert to Customer
                </Button>
              )}
              {lead.customer_id && (
                <Link href={`/crm/customers/${lead.customer_id}`} className="inline-flex min-h-11 items-center rounded-lg bg-success-soft px-3 text-sm font-semibold text-success">
                  View customer record
                </Link>
              )}
              {can("crm", "delete") && (
                <Button variant="danger" leftIcon={<Trash2 className="h-4 w-4" aria-hidden="true" />} onClick={() => setDeleteOpen(true)}>
                  Delete
                </Button>
              )}
            </div>
            {lead.status === "junk" && (
              <p className="rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">
                In the junk list{lead.junk_reason ? `: ${lead.junk_reason}` : ""}. Restore the lead to add follow-ups.
              </p>
            )}

            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
              <Summary label="Team" value={lead.team_name ?? "No team"} />
              <Summary label="Source" value={lead.source_name ?? "—"} />
              <Summary label="Campaign" value={lead.campaign_name ?? "—"} />
              <Summary label="Category" value={lead.category_name ?? "—"} />
              <Summary label="Area" value={lead.area_name ?? "—"} />
              <Summary label="Interested project" value={lead.project_name ?? "—"} />
              <Summary label="Profession" value={lead.profession_name ?? "—"} />
              <Summary label="Lead date" value={formatDate(lead.lead_date)} />
              <Summary label="Birthday" value={lead.birth_date ? formatDate(lead.birth_date) : "—"} />
              <Summary label="Anniversary" value={lead.anniversary_date ? formatDate(lead.anniversary_date) : "—"} />
              <Summary label="Secondary phone" value={lead.secondary_phone ?? "—"} />
              <Summary label="Created by" value={lead.created_by_name ?? "—"} />
            </dl>

            <div className="grid grid-cols-1 gap-2 rounded-lg bg-background p-3 sm:grid-cols-2">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted">Last activity</p>
                <p className="text-sm font-medium text-ink">{lead.last_activity_at ? formatDateTime(lead.last_activity_at) : "Never contacted"}</p>
              </div>
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-muted">Next activity</p>
                <p className="text-sm font-medium text-ink">
                  {lead.next_activity_at ? `${formatDateTime(lead.next_activity_at)} · ${titleCase(lead.next_activity_type)}` : "Not scheduled"}
                </p>
              </div>
            </div>

            {lead.address && (
              <p className="flex items-start gap-2 text-sm text-muted">
                <MapPin className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" /> {lead.address}
              </p>
            )}
            {lead.sold_at && (
              <p className="rounded-lg bg-success-soft px-3 py-2 text-sm text-success">
                Sold on {formatDate(lead.sold_date ?? lead.sold_at)} for {formatMoney(lead.sold_amount)}
              </p>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Stage journey" />
          {lead.stage_journey.length === 0 ? (
            <EmptyState title="No stage history" />
          ) : (
            <ol className="space-y-0 p-4">
              {lead.stage_journey.map((item, index) => (
                <li key={item.id} className="relative flex gap-3 pb-4 last:pb-0">
                  {index < lead.stage_journey.length - 1 && (
                    <span className="absolute left-[11px] top-6 h-full w-px bg-border" aria-hidden="true" />
                  )}
                  <span className="relative mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent">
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
                      <StatusBadge tone={REASON_TONES[item.reason] ?? "neutral"}>{REASON_LABELS[item.reason] ?? titleCase(item.reason)}</StatusBadge>
                    </p>
                    {item.note && <p className="mt-0.5 text-xs text-muted">{item.note}</p>}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </Card>
      </div>

      <div className="mt-5">
        <Tabs items={tabs} value={tab} onChange={setTab} />
      </div>

      <div className="mt-4">
        {tab === "follow-up" && (
          <Card>
            <CardHeader
              title="Follow-up history"
              action={
                canEdit ? (
                  lead.status === "active" ? (
                    <Link href={`/crm/leads/${lead.id}/follow-up`}>
                      <Button size="sm" leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                        New follow-up
                      </Button>
                    </Link>
                  ) : undefined
                ) : undefined
              }
            />
            {lead.activities.length === 0 ? (
              <EmptyState title="No follow-ups yet" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.activities.map((activity) => (
                  <li key={activity.id} className="p-4 md:p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge tone="info">{activity.communication_status_name ?? "Follow-up"}</StatusBadge>
                        <StatusBadge tone="neutral">{titleCase(activity.activity_type)}</StatusBadge>
                        {activity.sales_possibility !== null && (
                          <span className="text-xs font-semibold text-muted">{activity.sales_possibility}% possibility</span>
                        )}
                      </div>
                      <p className="text-xs text-muted">
                        {formatUtcDateTime(activity.created_at)} · {activity.created_by_name ?? "—"}
                      </p>
                    </div>
                    <p className="mt-2 whitespace-pre-wrap text-sm text-ink">{activity.comment}</p>
                    {(activity.property_description || activity.offered_price !== null) && (
                      <p className="mt-2 rounded-lg bg-background px-3 py-2 text-xs text-muted">
                        {activity.property_description ?? "Property"} · Listed {formatMoney(activity.listed_price)} · Offered {formatMoney(activity.offered_price)}
                        {activity.pricing_notes ? ` · ${activity.pricing_notes}` : ""}
                      </p>
                    )}
                    {activity.next_activity_at && (
                      <p className="mt-2 flex items-center gap-1.5 text-xs font-semibold text-accent">
                        <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
                        Next {titleCase(activity.next_activity_type)} on {formatDateTime(activity.next_activity_at)}
                        {activity.next_assignee_name ? ` with ${activity.next_assignee_name}` : ""}
                        {activity.next_note ? ` — ${activity.next_note}` : ""}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "visits" && (
          <Card>
            <CardHeader
              title="Visits"
              action={
                canEdit && lead.status === "active" ? (
                  <Button size="sm" onClick={() => setDialog("visit")} leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                    Schedule visit
                  </Button>
                ) : undefined
              }
            />
            {lead.visits.length === 0 ? (
              <EmptyState title="No visits scheduled" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.visits.map((visit) => (
                  <li key={visit.id} className={`flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:justify-between md:p-5 ${visitStatus(visit) === "Missed" ? "bg-danger-soft/30" : ""}`}>
                    <div>
                      <p className="text-sm font-semibold text-ink">{formatDate(visit.visit_date)}{visit.visit_time ? ` · ${visit.visit_time}` : ""}</p>
                      <p className="text-xs text-muted">
                        {visit.visit_type === "task" ? `Task${visit.task_type_name ? `: ${visit.task_type_name}` : ""}` : visit.visit_place_name ?? "No place"} · {visit.assigned_user_name ?? "Unassigned"}
                      </p>
                      {visit.note && <p className="mt-1 text-sm text-muted">{visit.note}</p>}
                      {visit.outcome && <p className="mt-1 text-sm text-ink">Outcome: {visit.outcome}</p>}
                      {visit.cancel_reason && <p className="mt-1 text-sm text-muted">Cancelled: {visit.cancel_reason}</p>}
                    </div>
                    <div className="flex flex-wrap items-center gap-2 sm:shrink-0">
                      <StatusBadge tone={visitTone(visit)}>{visitStatus(visit)}</StatusBadge>
                      {canEdit && visitIsOpen(visit) && lead.status === "active" && (
                        <>
                          <Button size="sm" variant="secondary" onClick={() => setVisitAction({ kind: "complete", visit })}>
                            Complete
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => setVisitAction({ kind: "cancel", visit })}>
                            Cancel
                          </Button>
                        </>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "attachments" && (
          <Card>
            <CardHeader
              title="Attachments"
              action={
                canEdit ? (
                  <Button size="sm" variant="secondary" leftIcon={<Upload className="h-4 w-4" aria-hidden="true" />} onClick={() => fileRef.current?.click()}>
                    Upload file
                  </Button>
                ) : undefined
              }
            />
            {attachmentsLoading ? (
              <div className="space-y-2 p-4">
                <div className="skeleton h-8 w-full" />
                <div className="skeleton h-8 w-full" />
              </div>
            ) : attachments.length === 0 ? (
              <EmptyState title="No files yet" />
            ) : (
              <ul className="divide-y divide-border">
                {attachments.map((item) => (
                  <li key={item.id} className="flex items-center justify-between gap-3 p-4 md:px-5">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent">
                        <Paperclip className="h-4 w-4" aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-ink">{item.filename}</p>
                        <p className="text-xs text-muted">{(item.size_bytes / 1024).toFixed(0)} KB · {formatDate(item.created_at)}</p>
                      </div>
                    </div>
                    <Button size="sm" variant="secondary" leftIcon={<Download className="h-4 w-4" aria-hidden="true" />} onClick={() => void downloadAttachment(item)}>
                      Download
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "requirements" && (
          <Card>
            <CardHeader
              title="Requirements"
              action={
                canEdit ? (
                  <Button size="sm" onClick={() => setDialog("requirement")} leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                    Add requirement
                  </Button>
                ) : undefined
              }
            />
            {lead.requirements.length === 0 ? (
              <EmptyState title="No requirements recorded" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.requirements.map((item, index) => (
                  <li key={item.id} className="p-4 md:p-5">
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <StatusBadge tone="accent">{item.requirement_type_name ?? "Requirement"}</StatusBadge>
                      <StatusBadge tone="neutral">{item.price_range_name ?? "Any budget"}</StatusBadge>
                      {item.property_type && <StatusBadge tone="info">{item.property_type}</StatusBadge>}
                      {index === 0 && lead.requirements.length > 1 && <StatusBadge tone="success">Latest</StatusBadge>}
                    </div>
                    <p className="mt-2 text-sm text-ink">
                      {[item.size, item.area_name, item.project_name].filter(Boolean).join(" · ") || "No size, area or project set"}
                    </p>
                    {item.pricing_notes && <p className="mt-1 text-sm text-muted">Pricing: {item.pricing_notes}</p>}
                    {item.description && <p className="mt-1 text-sm text-muted">{item.description}</p>}
                    <p className="mt-1 text-xs text-muted">
                      {formatUtcDateTime(item.created_at)} · {item.created_by_name ?? "—"}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "sms" && (
          <Card>
            <CardHeader
              title="SMS"
              action={
                <Link href="/crm/sms">
                  <Button size="sm" variant="secondary">Open SMS queue</Button>
                </Link>
              }
            />
            {smsMessages.length === 0 ? (
              <EmptyState title="No SMS queued" />
            ) : (
              <ul className="divide-y divide-border">
                {smsMessages.map((item) => (
                  <li key={item.id} className="p-4 md:p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-ink">{item.recipient}</p>
                      <StatusBadge tone="warning">{item.status === "disabled" ? "Not connected yet" : titleCase(item.status)}</StatusBadge>
                    </div>
                    <p className="mt-1 whitespace-pre-wrap text-sm text-muted">{item.body}</p>
                    <p className="mt-1 text-xs text-muted">{formatUtcDateTime(item.created_at)}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "email" && (
          <Card>
            <CardHeader title="Email" />
            {emailMessages.length === 0 ? (
              <EmptyState title="Not connected yet" />
            ) : (
              <ul className="divide-y divide-border">
                {emailMessages.map((item) => (
                  <li key={item.id} className="p-4 md:p-5">
                    <p className="text-sm font-semibold text-ink">{item.recipient}</p>
                    <p className="mt-1 whitespace-pre-wrap text-sm text-muted">{item.body}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "call-log" && (
          <Card>
            <CardHeader title="Call log" />
            {lead.call_logs.length === 0 ? (
              <EmptyState title="No calls logged" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.call_logs.map((call) => (
                  <li key={call.id} className="flex flex-col gap-1 p-4 sm:flex-row sm:items-center sm:justify-between md:p-5">
                    <div>
                      <p className="text-sm font-semibold text-ink">
                        {titleCase(call.call_type)} call · {formatCallDuration(call.duration_seconds)}
                      </p>
                      <p className="text-xs text-muted">{formatUtcDateTime(call.call_time)} · {call.user_name ?? "—"} · {call.phone ?? "—"}</p>
                      {call.notes && <p className="mt-1 text-sm text-muted">{call.notes}</p>}
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <StatusBadge tone={call.connected ? "success" : "danger"}>
                        {call.connected ? "Connected" : "Not connected"}
                      </StatusBadge>
                      <StatusBadge tone="accent">{call.source === "app" ? "Phone app" : titleCase(call.source)}</StatusBadge>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "notes" && (
          <Card>
            <CardHeader
              title="Notes"
              action={
                canEdit ? (
                  <Button size="sm" onClick={() => setDialog("note")} leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                    Add note
                  </Button>
                ) : undefined
              }
            />
            {lead.notes.length === 0 ? (
              <EmptyState title="No notes yet" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.notes.map((note) => (
                  <li key={note.id} className="p-4 md:p-5">
                    <p className="whitespace-pre-wrap text-sm text-ink">{note.note}</p>
                    <p className="mt-1 text-xs text-muted">{formatUtcDateTime(note.created_at)} · {note.created_by_name ?? "—"}</p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "negotiation" && (
          <Card>
            <CardHeader
              title="Deal negotiation"
              action={
                canEdit && lead.status === "active" ? (
                  <Button size="sm" onClick={() => setDialog("negotiation")} leftIcon={<Plus className="h-4 w-4" aria-hidden="true" />}>
                    New round
                  </Button>
                ) : undefined
              }
            />
            {lead.negotiations.length === 0 ? (
              <EmptyState title="No negotiation rounds" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.negotiations.map((item) => (
                  <li key={item.id} className="p-4 md:p-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-ink">Round {item.round_number} · {item.project_name ?? "No project"}</p>
                      <StatusBadge tone={item.status === "approved" ? "success" : item.status === "rejected" ? "danger" : "warning"}>
                        {item.status === "pending" ? "Waiting for approval" : titleCase(item.status)}
                      </StatusBadge>
                    </div>
                    <p className="mt-1 text-sm text-muted">
                      Listed {formatMoney(item.listed_price)} · Client {formatMoney(item.client_offer)} · Counter {formatMoney(item.counter_offer)} · Final {formatMoney(item.final_price)}
                    </p>
                    {item.property_description && <p className="mt-1 text-sm text-muted">{item.property_description}</p>}
                    {item.note && <p className="mt-1 text-sm text-muted">{item.note}</p>}
                    <p className="mt-1 text-xs text-muted">
                      {formatUtcDateTime(item.created_at)} · {item.created_by_name ?? "—"}
                      {item.decided_at ? ` · Decided ${formatUtcDateTime(item.decided_at)}` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}

        {tab === "history" && (
          <Card>
            <CardHeader title="Assignment history" />
            {lead.assignments.length === 0 ? (
              <EmptyState title="No assignment changes" />
            ) : (
              <ul className="divide-y divide-border">
                {lead.assignments.map((item) => (
                  <li key={item.id} className="flex flex-col gap-1 p-4 sm:flex-row sm:items-center sm:justify-between md:p-5">
                    <div className="flex items-center gap-2 text-sm text-ink">
                      <ArrowRightLeft className="h-4 w-4 text-muted" aria-hidden="true" />
                      <span>{item.from_user_name ?? "Unassigned"}</span>
                      <span aria-hidden="true">→</span>
                      <span className="font-semibold">{item.to_user_name ?? "Unassigned"}</span>
                    </div>
                    <p className="text-xs text-muted">
                      {titleCase(item.assignment_type)} · {(item.assignment_role ?? "sr") === "sr" ? "SE" : "CR"} · {formatUtcDateTime(item.created_at)} · {item.created_by_name ?? "System"}
                      {item.note ? ` · ${item.note}` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )}
      </div>

      <input
        ref={fileRef}
        type="file"
        className="sr-only"
        tabIndex={-1}
        aria-label="Choose a file to attach"
        onChange={(event) => {
          const file = event.target.files?.[0];
          if (file) void uploadAttachment(file);
        }}
      />

      {smsOpen && (
        <LeadBulkModal
          kind="sms"
          target={{ lead_ids: [lead.id] }}
          count={1}
          users={users}
          onClose={() => setSmsOpen(false)}
          onDone={(message) => {
            setSmsOpen(false);
            toast.info(message);
            setTab("sms");
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}

      <LeadFormModal
        open={editOpen}
        lead={lead}
        lookups={lookups}
        users={users}
        onClose={() => setEditOpen(false)}
        onSaved={() => {
          setEditOpen(false);
          void load();
        }}
      />

      <LeadDialogs
        dialog={dialog}
        lead={lead}
        lookups={lookups}
        users={users}
        onClose={() => setDialog(null)}
        onSaved={(message) => {
          setDialog(null);
          toast.success(message);
          void load();
        }}
        onError={(message) => toast.error(message)}
      />

      {visitAction?.kind === "complete" && (
        <CompleteVisitModal
          visit={visitAction.visit}
          onClose={() => setVisitAction(null)}
          onSaved={(message) => {
            setVisitAction(null);
            toast.success(message);
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}
      {visitAction?.kind === "cancel" && (
        <CancelVisitModal
          visit={visitAction.visit}
          onClose={() => setVisitAction(null)}
          onSaved={(message) => {
            setVisitAction(null);
            toast.success(message);
            void load();
          }}
          onError={(message) => toast.error(message)}
        />
      )}

      <ConfirmDialog
        open={deleteOpen}
        title="Delete this lead?"
        message="This lead will be removed from the list."
        confirmLabel="Delete lead"
        loading={deleting}
        onClose={() => setDeleteOpen(false)}
        onConfirm={() => void removeLead()}
      />
    </>
  );
}

function Summary({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-semibold uppercase tracking-wide text-muted">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium text-ink">{value}</dd>
    </div>
  );
}

function LeadDialogs({
  dialog,
  lead,
  lookups,
  users,
  onClose,
  onSaved,
  onError,
}: {
  dialog: DialogKind;
  lead: CrmLeadDetail;
  lookups: ReturnType<typeof useCrmLookups>["lookups"];
  users: ReturnType<typeof useAssignableUsers>["users"];
  onClose: () => void;
  onSaved: (message: string) => void;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [stageId, setStageId] = useState(lead.stage_id ?? "");
  const [priceRange, setPriceRange] = useState("");
  const [requirementType, setRequirementType] = useState("");
  const [size, setSize] = useState("");
  const [areaId, setAreaId] = useState("");
  const [propertyType, setPropertyType] = useState("");
  const [description, setDescription] = useState("");
  const [pricingNotes, setPricingNotes] = useState("");
  const [placeId, setPlaceId] = useState("");
  const [visitDate, setVisitDate] = useState(new Date().toISOString().slice(0, 10));
  const [visitTime, setVisitTime] = useState("10:00");
  const [visitUser, setVisitUser] = useState(lead.assigned_sr_id ?? "");
  const [projectId, setProjectId] = useState(lead.project_id ?? "");
  const [propertyDescription, setPropertyDescription] = useState("");
  const [clientOffer, setClientOffer] = useState("");
  const [counterOffer, setCounterOffer] = useState("");
  const [listedPrice, setListedPrice] = useState("");
  const [finalPrice, setFinalPrice] = useState("");
  const [soldAmount, setSoldAmount] = useState("");
  const [soldDate, setSoldDate] = useState(currentDateInputValue());
  const [convertName, setConvertName] = useState(lead.name);
  const [convertEmail, setConvertEmail] = useState(lead.email ?? "");
  const [convertAddress, setConvertAddress] = useState(lead.address ?? "");
  const [allowDuplicate, setAllowDuplicate] = useState(false);

  useEffect(() => {
    if (!dialog) return;
    setNote("");
    setReason("");
    setStageId(lead.stage_id ?? "");
    setPriceRange("");
    setRequirementType("");
    setSize("");
    setAreaId("");
    setPropertyType("");
    setDescription("");
    setPricingNotes("");
    setPlaceId("");
    setVisitDate(new Date().toISOString().slice(0, 10));
    setVisitTime("10:00");
    setVisitUser(lead.assigned_sr_id ?? "");
    setProjectId(lead.project_id ?? "");
    setPropertyDescription("");
    setClientOffer("");
    setCounterOffer("");
    setListedPrice("");
    setFinalPrice("");
    setSoldAmount("");
    setSoldDate(currentDateInputValue());
    setConvertName(lead.name);
    setConvertEmail(lead.email ?? "");
    setConvertAddress(lead.address ?? "");
    setAllowDuplicate(false);
    setBusy(false);
  }, [dialog, lead]);

  if (!dialog) return null;

  async function run(action: () => Promise<unknown>, fallback: string) {
    setBusy(true);
    try {
      const result = await action();
      const message =
        result && typeof result === "object" && "message" in result && typeof (result as { message?: unknown }).message === "string"
          ? (result as { message: string }).message
          : fallback;
      onSaved(message);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "duplicate_customer_mobile") {
        setAllowDuplicate(true);
        onError(caught.message);
      } else {
        onError(caught instanceof ApiError ? caught.message : "The action could not be completed.");
      }
    } finally {
      setBusy(false);
    }
  }

  const titles: Record<Exclude<DialogKind, null>, string> = {
    note: "Add note",
    requirement: "Add requirement",
    visit: "Schedule visit",
    negotiation: "New negotiation round",
    stage: "Change stage",
    junk: "Move lead to junk",
    convert: "Convert to customer",
    sold: "Mark as sold",
  };

  return (
    <FormModal
      open
      title={titles[dialog]}
      description={`${lead.lead_code} · ${lead.name}`}
      onClose={onClose}
      busy={busy}
      size={dialog === "negotiation" || dialog === "requirement" ? "lg" : "md"}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          {dialog === "note" && (
            <Button loading={busy} disabled={note.trim().length === 0} onClick={() => void run(async () => api.post(`/crm/leads/${lead.id}/notes`, { note: note.trim() }), "Note added.")}>
              Add note
            </Button>
          )}
          {dialog === "requirement" && (
            <Button
              loading={busy}
              onClick={() =>
                void run(
                  async () =>
                    api.post(`/crm/leads/${lead.id}/requirements`, {
                      price_range_id: priceRange || null,
                      requirement_type_id: requirementType || null,
                      size: size.trim() || null,
                      area_id: areaId || null,
                      property_type: propertyType || null,
                      project_id: projectId || null,
                      pricing_notes: pricingNotes.trim() || null,
                      description: description.trim() || null,
                    }),
                  "Requirement added.",
                )
              }
            >
              Add requirement
            </Button>
          )}
          {dialog === "visit" && (
            <Button
              loading={busy}
              onClick={() =>
                void run(
                  async () =>
                    api.post("/crm/visits", {
                      lead_id: lead.id,
                      visit_place_id: placeId || null,
                      visit_date: visitDate,
                      visit_time: visitTime || null,
                      assigned_user_id: visitUser || null,
                      note: note.trim() || null,
                    }),
                  "Visit scheduled.",
                )
              }
            >
              Schedule
            </Button>
          )}
          {dialog === "negotiation" && (
            <Button
              loading={busy}
              onClick={() =>
                void run(
                  async () =>
                    api.post(`/crm/leads/${lead.id}/negotiations`, {
                      project_id: projectId || null,
                      property_description: propertyDescription.trim() || null,
                      client_offer: clientOffer === "" ? null : Number(clientOffer),
                      counter_offer: counterOffer === "" ? null : Number(counterOffer),
                      listed_price: listedPrice === "" ? null : Number(listedPrice),
                      final_price: finalPrice === "" ? null : Number(finalPrice),
                      note: note.trim() || null,
                    }),
                  "Negotiation submitted.",
                )
              }
            >
              Submit round
            </Button>
          )}
          {dialog === "stage" && (
            <Button loading={busy} disabled={!stageId} onClick={() => void run(async () => api.post(`/crm/leads/${lead.id}/stage`, { stage_id: stageId, reason: "manual", note: note.trim() || null }), "Stage changed.")}>
              Change stage
            </Button>
          )}
          {dialog === "junk" && (
            <Button variant="danger" loading={busy} disabled={reason.trim().length < 2} onClick={() => void run(async () => api.post(`/crm/leads/${lead.id}/junk`, { reason: reason.trim() }), "Lead moved to junk.")}>
              Move to junk
            </Button>
          )}
          {dialog === "convert" && (
            <Button
              loading={busy}
              onClick={() =>
                void run(
                  async () =>
                    api.post(`/crm/leads/${lead.id}/convert`, {
                      allow_duplicate: allowDuplicate,
                      name: convertName.trim() || null,
                      email: convertEmail.trim() || null,
                      address: convertAddress.trim() || null,
                    }),
                  "Lead converted to a customer.",
                )
              }
            >
              {allowDuplicate ? "Convert anyway" : "Convert"}
            </Button>
          )}
          {dialog === "sold" && (
            <Button
              loading={busy}
              disabled={!soldDate || !(Number(soldAmount) > 0)}
              onClick={() =>
                void run(
                  async () =>
                    api.post(`/crm/leads/${lead.id}/sold`, {
                      sold_date: soldDate,
                      sold_amount: Number(soldAmount),
                      note: note.trim() || null,
                    }),
                  "Lead marked as sold.",
                )
              }
            >
              Mark as sold
            </Button>
          )}
        </>
      }
    >
      {dialog === "note" && <Textarea label="Note" rows={5} value={note} onChange={(event) => setNote(event.target.value)} autoFocus />}

      {dialog === "requirement" && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Select label="Price range" value={priceRange} onChange={(event) => setPriceRange(event.target.value)} options={toOptions(lookups["price-ranges"], "Any budget")} />
          <Select label="Requirement type" value={requirementType} onChange={(event) => setRequirementType(event.target.value)} options={toOptions(lookups["requirement-types"], "Choose a type")} />
          <Input label="Size" value={size} onChange={(event) => setSize(event.target.value)} placeholder="1200 sqft, 3 katha…" />
          <Select label="Preferred area" value={areaId} onChange={(event) => setAreaId(event.target.value)} options={toOptions(lookups.areas, "Any area")} />
          <Select label="Property type" value={propertyType} onChange={(event) => setPropertyType(event.target.value)} options={[{ value: "", label: "Not decided" }, ...PROPERTY_TYPES.map((value) => ({ value, label: value }))]} />
          <Select label="Interested project" value={projectId} onChange={(event) => setProjectId(event.target.value)} options={toOptions(lookups.projects, "No specific project")} />
          <Input label="Pricing notes" className="sm:col-span-2" value={pricingNotes} onChange={(event) => setPricingNotes(event.target.value)} placeholder="Budget flexibility, payment plan…" />
          <Textarea label="Description" className="sm:col-span-2" rows={3} value={description} onChange={(event) => setDescription(event.target.value)} />
        </div>
      )}

      {dialog === "visit" && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Select label="Visit place" value={placeId} onChange={(event) => setPlaceId(event.target.value)} options={toOptions(lookups["visit-places"], "Choose a place")} />
          <DateInput label="Visit date" min={currentDateInputValue()} value={visitDate} onChange={(event) => setVisitDate(event.target.value)} />
          <Input label="Visit time" type="time" value={visitTime} onChange={(event) => setVisitTime(event.target.value)} />
          <Select label="Assigned to" value={visitUser} onChange={(event) => setVisitUser(event.target.value)} options={userOptions(users, "Current owner")} />
          <Textarea label="Note" className="sm:col-span-2" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
        </div>
      )}

      {dialog === "negotiation" && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Select label="Project" value={projectId} onChange={(event) => setProjectId(event.target.value)} options={toOptions(lookups.projects, "No project")} />
          <Input label="Property description" value={propertyDescription} onChange={(event) => setPropertyDescription(event.target.value)} placeholder="Flat 5B, 1450 sqft…" />
          <Input label="Listed price" type="number" min={0} value={listedPrice} onChange={(event) => setListedPrice(event.target.value)} />
          <Input label="Client offer" type="number" min={0} value={clientOffer} onChange={(event) => setClientOffer(event.target.value)} />
          <Input label="Counter offer" type="number" min={0} value={counterOffer} onChange={(event) => setCounterOffer(event.target.value)} />
          <Input label="Final price" type="number" min={0} value={finalPrice} onChange={(event) => setFinalPrice(event.target.value)} />
          <Textarea label="Note" className="sm:col-span-2" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
        </div>
      )}

      {dialog === "stage" && (
        <div className="space-y-3">
          <Select label="New stage" value={stageId} onChange={(event) => setStageId(event.target.value)} options={toOptions(lookups["lead-stages"], "Choose a stage")} />
          <Input label="Note" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Optional reason for the change" />
        </div>
      )}

      {dialog === "junk" && (
        <div className="space-y-3">
          <Textarea label="Reason" rows={3} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Why is this lead junk?" autoFocus />
        </div>
      )}

      {dialog === "convert" && (
        <div className="space-y-3">
          <Input label="Customer name" value={convertName} onChange={(event) => setConvertName(event.target.value)} />
          <Input label="Email" type="email" value={convertEmail} onChange={(event) => setConvertEmail(event.target.value)} />
          <Textarea label="Address" rows={2} value={convertAddress} onChange={(event) => setConvertAddress(event.target.value)} />
          {allowDuplicate && (
            <p className="rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-sm text-warning">
              A customer with this mobile number already exists.
            </p>
          )}
          <Checkbox
            label="Convert even if the mobile number is a duplicate"
            checked={allowDuplicate}
            onChange={() => setAllowDuplicate((current) => !current)}
          />
        </div>
      )}

      {dialog === "sold" && (
        <div className="space-y-3">
          <DateInput label="Sold date" required max={currentDateInputValue()} value={soldDate} onChange={(event) => setSoldDate(event.target.value)} />
          <Input label="Final amount (BDT)" required type="number" inputMode="decimal" min={0} value={soldAmount} onChange={(event) => setSoldAmount(event.target.value)} placeholder="BDT" autoFocus />
          <Input label="Note" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Booking details, payment plan…" />
        </div>
      )}
    </FormModal>
  );
}

function formatCallDuration(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`;
}
