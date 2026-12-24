"use client";

import {
  ArrowRight,
  Bell,
  Blocks,
  Building2,
  GitBranch,
  MessageSquare,
  PlugZap,
  ScrollText,
  ShieldCheck,
  SlidersHorizontal,
  Upload,
  UsersRound,
  WalletCards,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";

import { canViewSettings, useAuth } from "@/components/auth/AuthProvider";
import { AccessDenied } from "@/components/layout/AccessDenied";
import { settingsGroups } from "@/components/layout/navigation";
import { PageHeader } from "@/components/ui/PageHeader";

const icons: Record<string, LucideIcon> = {
  "/crm/settings": SlidersHorizontal,
  "/settings/branches": Building2,
  "/settings/departments": GitBranch,
  "/settings/designations": UsersRound,
  "/settings/employees": UsersRound,
  "/settings/users": UsersRound,
  "/settings/roles": ShieldCheck,
  "/settings/approvals": ShieldCheck,
  "/settings/modules": Blocks,
  "/settings/sms-templates": MessageSquare,
  "/settings/integrations": PlugZap,
  "/settings/audit-logs": ScrollText,
  "/settings/notifications": Bell,
  "/settings/import-jobs": Upload,
};

const shortDescriptions: Record<string, string> = {
  "/crm/settings": "Stages, statuses, teams.",
  "/settings/branches": "Offices and locations.",
  "/settings/departments": "Company departments.",
  "/settings/designations": "Job titles.",
  "/settings/employees": "Employee records.",
  "/settings/users": "Login accounts.",
  "/settings/roles": "Access by module.",
  "/settings/approvals": "Approval workflows.",
  "/settings/modules": "Enable or disable modules.",
  "/settings/sms-templates": "Message templates.",
  "/settings/integrations": "SMS, Facebook and email.",
  "/settings/audit-logs": "Change history.",
  "/settings/notifications": "Your alerts.",
  "/settings/import-jobs": "Import history.",
};

export default function SettingsHomePage() {
  const { user, can } = useAuth();

  if (!canViewSettings(user) && !can("crm_config", "edit")) {
    return <AccessDenied />;
  }

  const groups = settingsGroups
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => !item.group || can(item.group, "view")),
    }))
    .filter((group) => group.items.length > 0);

  return (
    <>
      <PageHeader
        title="Settings"
        breadcrumb={[{ label: "Dashboard", href: "/dashboard" }, { label: "Settings" }]}
      />

      <div className="space-y-6">
        {groups.map((group) => (
          <section key={group.title} aria-labelledby={`settings-${group.title}`}>
            <div className="mb-2.5 flex items-center justify-between gap-3">
              <h2
                id={`settings-${group.title}`}
                className="text-xs font-semibold uppercase tracking-wide text-muted"
              >
                {group.title}
              </h2>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {group.items.map((item) => {
                const Icon = icons[item.href] ?? WalletCards;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className="card-interactive group rounded-xl border border-border bg-surface p-4 shadow-card focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                  >
                    <div className="flex items-start gap-3">
                      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-accent-soft text-accent transition-colors group-hover:bg-accent group-hover:text-white">
                        <Icon className="h-5 w-5" aria-hidden="true" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <p className="text-sm font-semibold text-ink">{item.label}</p>
                          <ArrowRight
                            className="mt-0.5 h-4 w-4 shrink-0 text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-accent"
                            aria-hidden="true"
                          />
                        </div>
                        <p className="mt-0.5 text-sm leading-relaxed text-muted">
                          {shortDescriptions[item.href] ?? item.description}
                        </p>
                      </div>
                    </div>
                  </Link>
                );
              })}
            </div>
          </section>
        ))}
      </div>
    </>
  );
}
