"use client";

import { PanelLeftClose, PanelLeftOpen, Settings as SettingsIcon, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { LogoMark } from "@/components/brand/LogoMark";
import { useAuth, canViewSettings } from "@/components/auth/AuthProvider";
import { mainNav, type NavItem } from "@/components/layout/navigation";
import { cn } from "@/lib/cn";
import { titleCase } from "@/lib/format";

export function isNavActive(item: NavItem, pathname: string) {
  const under = (prefix: string) => pathname === prefix || pathname.startsWith(`${prefix}/`);
  return under(item.href) || Boolean(item.match?.some(under));
}

export function visibleNav(user: ReturnType<typeof useAuth>["user"]): NavItem[] {
  if (!user) return [];
  return mainNav.filter((item) => {
    if (item.settings) {
      return canViewSettings(user) || Boolean(user.permissions.crm_config?.edit);
    }
    if (!item.group) return true;
    const flags = user.permissions[item.group];
    return Boolean(flags?.view || flags?.view_all);
  });
}

function NavLink({
  item,
  active,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const Icon = item.icon;
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      title={collapsed ? item.label : undefined}
      aria-current={active ? "page" : undefined}
      className={cn(
        "group relative flex min-h-11 items-center gap-3 rounded-lg px-3 text-sm font-medium lg:min-h-10 transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
        active ? "bg-white/[0.12] text-white" : "text-white/75 hover:bg-white/[0.06] hover:text-white",
        collapsed && "justify-center px-0",
      )}
    >
      {active && (
        <span className="absolute inset-y-2 left-0 w-[3px] rounded-r-full bg-accent" aria-hidden="true" />
      )}
      <Icon className={cn("h-[18px] w-[18px] shrink-0", active && "text-accent")} aria-hidden="true" />
      {!collapsed && <span className="truncate">{item.label}</span>}
    </Link>
  );
}

export function SidebarContent({
  collapsed,
  onNavigate,
  onToggleCollapse,
  onCloseMobile,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
  onToggleCollapse?: () => void;
  onCloseMobile?: () => void;
}) {
  const pathname = usePathname();
  const { user } = useAuth();
  const navItems = visibleNav(user);

  return (
    <div className="flex h-full flex-col bg-sidebar text-white">
      <div className={cn("flex min-h-16 items-center gap-2.5 border-b border-white/10 px-4", collapsed && "justify-center px-2")}>
        <LogoMark className="h-9 w-9" variant="light" />
        {!collapsed && (
          <div className="min-w-0">
            <p className="truncate text-base font-bold leading-tight">Sunset CRM</p>
            <p className="truncate text-[11px] text-white/60">Sunset Group</p>
          </div>
        )}
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            className="ml-auto inline-flex h-11 w-11 items-center justify-center rounded-lg text-white/70 hover:bg-white/10 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            aria-label="Close menu"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        )}
      </div>

      <nav className="scrollbar-dark min-h-0 flex-1 overflow-y-auto px-2 py-3" aria-label="Main menu">
        {navItems.map((item, index) => {
          const showHeading = item.section && item.section !== navItems[index - 1]?.section;
          return (
            <div key={item.href}>
              {showHeading &&
                (collapsed ? (
                  <div className="mx-3 my-2 border-t border-white/10" aria-hidden="true" />
                ) : (
                  <p className="px-3 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wider text-white/40">
                    {item.section}
                  </p>
                ))}
              <NavLink item={item} active={isNavActive(item, pathname)} collapsed={collapsed} onNavigate={onNavigate} />
            </div>
          );
        })}
      </nav>

      <div className="border-t border-white/10 p-2">
        {onToggleCollapse && (
          <button
            type="button"
            onClick={onToggleCollapse}
            className={cn(
              "flex min-h-11 w-full items-center gap-3 rounded-lg px-3 text-sm font-medium text-white/70 hover:bg-white/10 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
              collapsed && "justify-center px-0",
            )}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? <PanelLeftOpen className="h-5 w-5" /> : <PanelLeftClose className="h-5 w-5" />}
            {!collapsed && <span>Collapse menu</span>}
          </button>
        )}
      </div>
    </div>
  );
}

export function MobileDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 lg:hidden">
      <div className="absolute inset-0 bg-black/50" aria-hidden="true" onClick={onClose} />
      <div className="safe-bottom absolute inset-y-0 left-0 w-[290px] max-w-[85%] shadow-pop">
        <SidebarContent collapsed={false} onNavigate={onClose} onCloseMobile={onClose} />
      </div>
    </div>
  );
}

export function SettingsLink({ children }: { children?: ReactNode }) {
  return (
    <Link
      href="/settings"
      className="inline-flex min-h-11 items-center gap-2 rounded-lg px-3 text-sm font-medium text-muted hover:bg-neutralsoft hover:text-ink"
    >
      <SettingsIcon className="h-4 w-4" aria-hidden="true" />
      {children ?? titleCase("settings")}
    </Link>
  );
}
