"use client";

import { Pencil, RefreshCw, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { Avatar } from "@/components/ui/Avatar";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { FormModal } from "@/components/ui/FormModal";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge, statusTone } from "@/components/ui/StatusBadge";
import { useToast } from "@/components/ui/Toast";
import { ApiError, api } from "@/lib/api";
import { formatDate, formatMoney, formatUtcDateTime } from "@/lib/format";
import type { AccountInfo } from "@/lib/types";

const MAX_PICTURE_BYTES = 5 * 1024 * 1024;
const ALLOWED_PICTURE_TYPES = ["image/jpeg", "image/png", "image/webp", "image/gif"];

function display(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "Not provided";
  return String(value);
}

function InfoRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-semibold uppercase tracking-wide text-muted">{label}</dt>
      <dd className="mt-1 break-words text-sm font-medium text-ink">{children}</dd>
    </div>
  );
}

export default function AccountPage() {
  const { user, avatarUrl, uploadAvatar, removeAvatar } = useAuth();
  const { success, error: toastError } = useToast();
  const [info, setInfo] = useState<AccountInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [pictureError, setPictureError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setInfo(await api.get<AccountInfo>("/auth/me/account"));
    } catch {
      setLoadError("We could not load your account. Please try again.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function handlePicture(file: File | undefined) {
    if (!file) return;
    setPictureError(null);
    if (!ALLOWED_PICTURE_TYPES.includes(file.type)) {
      setPictureError("Please choose a JPG, PNG, WebP or GIF image.");
      return;
    }
    if (file.size > MAX_PICTURE_BYTES) {
      setPictureError("Picture is too large. The maximum size is 5 MB.");
      return;
    }
    setUploading(true);
    try {
      await uploadAvatar(file);
      setInfo((current) => (current ? { ...current, has_avatar: true } : current));
      success("Profile picture updated");
    } catch (error) {
      setPictureError(error instanceof ApiError ? error.message : "Could not upload the picture. Please try again.");
    } finally {
      setUploading(false);
    }
  }

  async function handleRemovePicture() {
    setPictureError(null);
    setRemoving(true);
    try {
      await removeAvatar();
      setInfo((current) => (current ? { ...current, has_avatar: false } : current));
      success("Profile picture removed");
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Could not remove the picture. Please try again.";
      setPictureError(message);
      toastError(message);
    } finally {
      setRemoving(false);
    }
  }

  const employee = info?.employee ?? null;
  const name = info?.name ?? user?.name ?? "";
  const hasPicture = Boolean(avatarUrl || info?.has_avatar);
  const busy = uploading || removing;

  return (
    <>
      <PageHeader
        title="My account"
        breadcrumb={[{ label: "Dashboard", href: "/dashboard" }, { label: "My account" }]}
        actions={
          <Button
            leftIcon={<Pencil className="h-4 w-4" aria-hidden="true" />}
            onClick={() => {
              setPictureError(null);
              setEditOpen(true);
            }}
          >
            Edit account
          </Button>
        }
      />

      {loadError && (
        <Card className="mb-4">
          <CardBody className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm font-medium text-danger">{loadError}</p>
            <Button
              variant="secondary"
              leftIcon={<RefreshCw className="h-4 w-4" aria-hidden="true" />}
              onClick={() => void load()}
            >
              Try again
            </Button>
          </CardBody>
        </Card>
      )}

      <div className="space-y-4 md:space-y-5">
        <Card>
          <CardBody className="flex flex-col gap-4 sm:flex-row sm:items-center">
            <Avatar name={name} src={avatarUrl} size="xl" />
            <div className="min-w-0 flex-1">
              <h2 className="truncate text-card font-semibold text-ink">{name || "My account"}</h2>
              <p className="mt-0.5 truncate text-sm text-muted">{info?.role_name ?? user?.role_name ?? ""}</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {info?.job_id && (
                  <span className="rounded bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent">
                    Job ID {info.job_id}
                  </span>
                )}
                {info && (
                  <StatusBadge tone={statusTone(info.status)}>
                    {info.status === "active" ? "Active" : "Inactive"}
                  </StatusBadge>
                )}
              </div>
            </div>
            <Button
              variant="secondary"
              leftIcon={<Upload className="h-4 w-4" aria-hidden="true" />}
              onClick={() => {
                setPictureError(null);
                setEditOpen(true);
              }}
            >
              {hasPicture ? "Change picture" : "Upload picture"}
            </Button>
          </CardBody>
        </Card>

        {loading && !info ? (
          <Card>
            <CardBody>
              <p className="text-sm text-muted">Loading your details…</p>
            </CardBody>
          </Card>
        ) : (
          <>
            <Card>
              <CardHeader title="Account details" description="Read only." />
              <CardBody>
                <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  <InfoRow label="Name">{display(info?.name ?? user?.name)}</InfoRow>
                  <InfoRow label="Job ID">{display(info?.job_id)}</InfoRow>
                  <InfoRow label="Email">{display(info?.email ?? user?.email)}</InfoRow>
                  <InfoRow label="Role">{display(info?.role_name ?? user?.role_name)}</InfoRow>
                  <InfoRow label="Branch">{display(info?.branch ?? employee?.branch)}</InfoRow>
                  <InfoRow label="Status">
                    {info?.status ? (
                      <StatusBadge tone={statusTone(info.status)}>
                        {info.status === "active" ? "Active" : "Inactive"}
                      </StatusBadge>
                    ) : (
                      "Not provided"
                    )}
                  </InfoRow>
                  <InfoRow label="Last sign in">
                    {info?.last_login_at ? formatUtcDateTime(info.last_login_at) : "Not provided"}
                  </InfoRow>
                  <InfoRow label="Account created">
                    {info?.created_at ? formatDate(info.created_at) : "Not provided"}
                  </InfoRow>
                </dl>
              </CardBody>
            </Card>

            <Card>
              <CardHeader title="Employee details" description="Read only." />
              <CardBody>
                {employee ? (
                  <dl className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                    <InfoRow label="Full name">{display(employee.full_name)}</InfoRow>
                    <InfoRow label="Job ID">{display(employee.employee_code)}</InfoRow>
                    <InfoRow label="Department">{display(employee.department)}</InfoRow>
                    <InfoRow label="Designation">{display(employee.designation)}</InfoRow>
                    <InfoRow label="Branch">{display(employee.branch)}</InfoRow>
                    <InfoRow label="Mobile">{display(employee.phone)}</InfoRow>
                    <InfoRow label="Email">{display(employee.email)}</InfoRow>
                    <InfoRow label="Joining date">
                      {employee.joining_date ? formatDate(employee.joining_date) : "Not provided"}
                    </InfoRow>
                    <InfoRow label="Date of birth">
                      {employee.date_of_birth ? formatDate(employee.date_of_birth) : "Not provided"}
                    </InfoRow>
                    <InfoRow label="Gender">{display(employee.gender)}</InfoRow>
                    <InfoRow label="Address">{display(employee.address)}</InfoRow>
                    <InfoRow label="Total experience">
                      {employee.total_experience_years !== null
                        ? `${employee.total_experience_years} year(s)`
                        : "Not provided"}
                    </InfoRow>
                    <InfoRow label="Real estate experience">
                      {employee.real_estate_experience_years !== null
                        ? `${employee.real_estate_experience_years} year(s)`
                        : "Not provided"}
                    </InfoRow>
                    <InfoRow label="Basic salary">{formatMoney(employee.basic_salary)}</InfoRow>
                    <InfoRow label="Employee status">
                      <StatusBadge tone={statusTone(employee.status)}>
                        {employee.status === "active" ? "Active" : "Inactive"}
                      </StatusBadge>
                    </InfoRow>
                  </dl>
                ) : (
                  <p className="text-sm text-muted">No employee record is linked to this account.</p>
                )}
              </CardBody>
            </Card>
          </>
        )}
      </div>

      <FormModal
        open={editOpen}
        title="Edit account"
        description="You can only change your profile picture."
        onClose={() => {
          if (!busy) setEditOpen(false);
        }}
        busy={busy}
        size="md"
        footer={
          <Button variant="secondary" onClick={() => setEditOpen(false)} disabled={busy}>
            Close
          </Button>
        }
      >
        <div className="space-y-5">
          <div className="flex flex-col items-center gap-4 sm:flex-row">
            <Avatar name={name} src={avatarUrl} size="xl" />
            <div className="flex flex-wrap justify-center gap-2 sm:justify-start">
              <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp,image/gif"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  void handlePicture(file);
                }}
                aria-label="Choose profile picture"
              />
              <Button
                variant="secondary"
                loading={uploading}
                disabled={removing}
                leftIcon={<Upload className="h-4 w-4" aria-hidden="true" />}
                onClick={() => fileInputRef.current?.click()}
              >
                {hasPicture ? "Change picture" : "Upload picture"}
              </Button>
              {hasPicture && (
                <Button
                  variant="ghost"
                  loading={removing}
                  disabled={uploading}
                  leftIcon={<Trash2 className="h-4 w-4" aria-hidden="true" />}
                  onClick={() => void handleRemovePicture()}
                >
                  Remove
                </Button>
              )}
            </div>
          </div>
          <p className="text-sm text-muted">JPG, PNG, WebP or GIF, up to 5 MB.</p>
          {pictureError && (
            <p className="text-sm font-medium text-danger" role="alert">
              {pictureError}
            </p>
          )}

          <div className="grid grid-cols-1 gap-4 border-t border-border pt-4 sm:grid-cols-2">
            <Input label="Name" value={name} disabled readOnly />
            <Input label="Job ID" value={info?.job_id ?? ""} disabled readOnly />
            <Input label="Email" value={info?.email ?? user?.email ?? ""} disabled readOnly />
            <Input label="Role" value={info?.role_name ?? user?.role_name ?? ""} disabled readOnly />
          </div>
          <p className="text-sm text-muted">Contact an administrator to change other details.</p>
        </div>
      </FormModal>
    </>
  );
}
