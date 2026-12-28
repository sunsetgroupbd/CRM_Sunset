"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { configEntities, configGroups } from "@/components/crm/configEntities";
import { Card } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";

function SettingCard({ href, title, summary }: { href: string; title: string; summary: string }) {
  return (
    <Link
      href={href}
      className="group block h-full rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
    >
      <Card className="flex h-full min-h-24 items-start justify-between gap-3 p-4 transition-colors group-hover:border-accent">
        <div className="min-w-0">
          <h3 className="mb-3 text-base font-semibold text-ink">{title}</h3>
          <p className="mt-1 text-sm text-muted">{summary}</p>
        </div>
        <ArrowRight className="mt-1 h-4 w-4 shrink-0 text-muted group-hover:text-accent" aria-hidden="true" />
      </Card>
    </Link>
  );
}

export default function CrmSettingsPage() {
  return (
    <PermissionGate group="crm_config">
      <PageHeader
        title="CRM Setup"
        breadcrumb={[{ label: "Settings", href: "/settings" }, { label: "CRM Setup" }]}
      />

      <div className="space-y-7">
        {configGroups.map((group) => {
          const entities = configEntities.filter((entity) => entity.group === group.key);
          return (
            <section key={group.key} aria-labelledby={`crm-settings-${group.key}`}>
              <h2 id={`crm-settings-${group.key}`} className="mb-3 text-base font-semibold text-ink">
                {group.title}
              </h2>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {entities.map((entity) => (
                  <SettingCard
                    key={entity.slug}
                    href={`/crm/settings/${entity.slug}`}
                    title={entity.title}
                    summary={entity.summary}
                  />
                ))}
              </div>
            </section>
          );
        })}

        <section aria-labelledby="crm-settings-people">
          <h2 id="crm-settings-people" className="mb-3 text-base font-semibold text-ink">
            People
          </h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <SettingCard
              href="/crm/settings/auto-assign"
              title="Facebook auto-assign"
              summary="Assign Facebook leads automatically."
            />
            <SettingCard
              href="/crm/settings/workload"
              title="Workload rules"
              summary="Limits, rebalancing and load-aware assignment."
            />
          </div>
        </section>
      </div>
    </PermissionGate>
  );
}
