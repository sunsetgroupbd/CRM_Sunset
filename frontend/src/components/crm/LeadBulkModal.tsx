"use client";

import { AlertTriangle } from "lucide-react";
import { useEffect, useState } from "react";

import { SmsComposer } from "@/components/crm/SmsComposer";
import { userOptions } from "@/components/crm/useCrmData";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { FormModal } from "@/components/ui/FormModal";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { api, ApiError } from "@/lib/api";
import type { CrmAssignableUser } from "@/lib/types";

export type BulkKind =
  | "assign"
  | "transfer"
  | "shuffle"
  | "junk"
  | "delete"
  | "convert"
  | "sms"
  | "wish"
  | null;

interface ShufflePreview {
  seed: number;
  total: number;
  preview: { user_id: string; name: string; count: number }[];
}

const TITLES: Record<Exclude<BulkKind, null>, string> = {
  assign: "Assign leads",
  transfer: "Transfer leads",
  shuffle: "Shuffle leads",
  junk: "Move leads to junk",
  delete: "Delete leads",
  convert: "Convert to customers",
  sms: "Send SMS",
  wish: "Send wish SMS",
};

export interface LeadBulkModalProps {
  kind: BulkKind;
  /** Either {lead_ids: [...]} for ticked rows or {filters: {...}} for "all matching the filters". */
  target: { lead_ids?: string[]; filters?: Record<string, unknown> };
  count: number;
  users: CrmAssignableUser[];
  onClose: () => void;
  onDone: (message: string) => void;
  onError: (message: string) => void;
}

export function LeadBulkModal({ kind, target, count, users, onClose, onDone, onError }: LeadBulkModalProps) {
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<"sr" | "cr">("sr");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [shuffleIds, setShuffleIds] = useState<string[]>([]);
  const [preview, setPreview] = useState<ShufflePreview | null>(null);
  const [allowDuplicate, setAllowDuplicate] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!kind) return;
    setUserId("");
    setRole("sr");
    setNote("");
    setReason("");
    setShuffleIds([]);
    setPreview(null);
    setAllowDuplicate(false);
  }, [kind]);

  // Any change to who shares the leads invalidates the preview the user was shown.
  useEffect(() => {
    setPreview(null);
  }, [shuffleIds, role]);

  if (!kind) return null;
  const usingFilters = Boolean(target.filters);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    try {
      onDone(await action());
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "duplicate_customer_mobile") {
        setAllowDuplicate(true);
      }
      onError(caught instanceof ApiError ? caught.message : "The bulk action could not be completed.");
    } finally {
      setBusy(false);
    }
  }

  async function runPreview() {
    setBusy(true);
    try {
      const result = await api.post<ShufflePreview>("/crm/leads/bulk/shuffle", {
        ...target,
        user_ids: shuffleIds,
        role,
        dry_run: true,
      });
      setPreview(result);
    } catch (caught) {
      onError(caught instanceof ApiError ? caught.message : "The preview could not be created.");
    } finally {
      setBusy(false);
    }
  }

  const post = async (path: string, extra: Record<string, unknown>) =>
    (await api.post<{ message: string }>(path, { ...target, ...extra })).message;

  const footer = (
    <>
      <Button variant="secondary" onClick={onClose} disabled={busy}>
        Cancel
      </Button>
      {kind === "shuffle" && (
        <>
          <Button variant="secondary" loading={busy} onClick={() => void runPreview()} disabled={shuffleIds.length === 0}>
            Preview
          </Button>
          <Button
            loading={busy}
            disabled={!preview}
            onClick={() =>
              void run(() =>
                post("/crm/leads/bulk/shuffle", {
                  user_ids: shuffleIds,
                  role,
                  seed: preview?.seed,
                  dry_run: false,
                  note: note.trim() || null,
                }),
              )
            }
          >
            Apply shuffle
          </Button>
        </>
      )}
      {kind === "delete" && (
        <Button variant="danger" loading={busy} onClick={() => void run(() => post("/crm/leads/bulk/delete", {}))}>
          Delete {count}
        </Button>
      )}
      {kind === "junk" && (
        <Button
          variant="danger"
          loading={busy}
          onClick={() => void run(() => post("/crm/leads/bulk/junk", { reason: reason.trim() || "Moved to junk in bulk" }))}
        >
          Move to junk
        </Button>
      )}
      {kind === "convert" && (
        <Button loading={busy} onClick={() => void run(() => post("/crm/leads/bulk/convert", { allow_duplicate: allowDuplicate }))}>
          {allowDuplicate ? "Convert anyway" : "Convert"}
        </Button>
      )}
      {(kind === "assign" || kind === "transfer") && (
        <Button
          loading={busy}
          disabled={!userId}
          onClick={() =>
            void run(() =>
              kind === "assign"
                ? post("/crm/leads/bulk/assign", { user_id: userId, role, note: note.trim() || null })
                : post("/crm/leads/bulk/transfer", { to_user_id: userId, role, note: note.trim() || null }),
            )
          }
        >
          {kind === "assign" ? "Assign" : "Transfer"}
        </Button>
      )}
    </>
  );

  return (
    <FormModal
      open
      title={TITLES[kind]}
      description={usingFilters ? `All ${count} lead(s) matching your filters.` : `${count} selected lead(s).`}
      onClose={onClose}
      size={kind === "shuffle" || kind === "sms" || kind === "wish" ? "lg" : "md"}
      busy={busy}
      footer={footer}
    >
      {kind === "delete" && (
        <p className="text-sm text-muted">Delete the selected leads?</p>
      )}

      {kind === "junk" && (
        <div className="space-y-3">
          <Input label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} placeholder="Why are these leads junk?" />
        </div>
      )}

      {kind === "convert" && (
        <div className="space-y-3">
          {allowDuplicate && (
            <p className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-sm text-warning">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              Some leads share a mobile number with an existing customer.
            </p>
          )}
          <Checkbox
            label="Convert even if a customer with the same mobile exists"
            checked={allowDuplicate}
            onChange={() => setAllowDuplicate((current) => !current)}
          />
        </div>
      )}

      {(kind === "assign" || kind === "transfer") && (
        <div className="space-y-3">
          <Select
            label={kind === "assign" ? "Assign as" : "Transfer which owner"}
            value={role}
            onChange={(event) => setRole(event.target.value as "sr" | "cr")}
            options={[
              { value: "sr", label: "Sales Executive (SE)" },
              { value: "cr", label: "Customer representative (CR)" },
            ]}
          />
          <Select
            label={kind === "assign" ? "Assign to" : "Transfer to"}
            value={userId}
            onChange={(event) => setUserId(event.target.value)}
            options={userOptions(users, "Choose a user")}
          />
          <Input label="Note" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Optional note for the history" />
        </div>
      )}

      {kind === "shuffle" && (
        <div className="space-y-3">
          <Select
            label="Shuffle"
            value={role}
            onChange={(event) => setRole(event.target.value as "sr" | "cr")}
            options={[
              { value: "sr", label: "Sales Executives (SE)" },
              { value: "cr", label: "Customer representatives (CR)" },
            ]}
          />
          <div className="max-h-52 overflow-y-auto rounded-lg border border-border p-2">
            {users.map((person) => (
              <div key={person.id} className="flex min-h-10 items-center gap-2 rounded px-2 text-sm hover:bg-background">
                <Checkbox
                  label={person.name}
                  checked={shuffleIds.includes(person.id)}
                  onChange={() =>
                    setShuffleIds((current) =>
                      current.includes(person.id) ? current.filter((id) => id !== person.id) : [...current, person.id],
                    )
                  }
                />
                {person.team_name && <span className="text-xs text-muted">{person.team_name}</span>}
              </div>
            ))}
          </div>
          <Input label="Note" value={note} onChange={(event) => setNote(event.target.value)} placeholder="Optional note for the history" />
          {preview && (
            <div className="rounded-lg border border-info/30 bg-info-soft p-3" role="status">
              <p className="text-sm font-semibold text-info">
                Preview: {preview.total} lead(s)
              </p>
              <ul className="mt-1 space-y-1 text-sm text-ink">
                {preview.preview.map((item) => (
                  <li key={item.user_id}>
                    {item.name}: <strong>{item.count}</strong> lead(s)
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {(kind === "sms" || kind === "wish") && (
        <SmsComposer
          target={target}
          initialWish={kind === "wish" ? "birthday" : "none"}
          wishChoices={kind === "wish"}
          onQueued={(message) => onDone(message)}
          onError={onError}
        />
      )}
    </FormModal>
  );
}
