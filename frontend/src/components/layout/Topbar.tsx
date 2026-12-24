"use client";

import {
  Bell,
  CheckCheck,
  ChevronDown,
  LogOut,
  Menu,
  Moon,
  Plus,
  Search,
  Settings,
  Sun,
  UserCircle2,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { canViewSettings, useAuth } from "@/components/auth/AuthProvider";
import { LogoMark } from "@/components/brand/LogoMark";
import { useTheme } from "@/components/theme/ThemeProvider";
import { Avatar } from "@/components/ui/Avatar";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { useToast } from "@/components/ui/Toast";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDateTime } from "@/lib/format";
import { notificationHref } from "@/lib/notifications";
import type { CrmLead, NotificationItem, Page } from "@/lib/types";

function useClickOutside<T extends HTMLElement>(onOutside: () => void) {
  const ref = useRef<T>(null);
  useEffect(() => {
    function handler(event: MouseEvent) {
      if (ref.current && !ref.current.contains(event.target as Node)) onOutside();
    }
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [onOutside]);
  return ref;
}

function NotificationBell() {
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(false);
  const { info } = useToast();
  const router = useRouter();
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false));

  const loadUnread = useCallback(() => {
    api
      .get<{ unread: number }>("/notifications/unread-count")
      .then((data) => setUnread(data.unread))
      .catch(() => undefined);
  }, []);

  const loadItems = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.get<Page<NotificationItem>>("/notifications", { page_size: 6 });
      setItems(data.items);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadUnread();
    const interval = window.setInterval(loadUnread, 60000);
    return () => window.clearInterval(interval);
  }, [loadUnread]);

  async function markAll() {
    try {
      await api.post("/notifications/read-all");
      setUnread(0);
      setItems((current) => current.map((item) => ({ ...item, is_read: true })));
      info("Notifications cleared", "All notifications are marked as read.");
    } catch {
      // Silent: the list will refresh next time.
    }
  }

  async function openItem(item: NotificationItem) {
    if (!item.is_read) {
      try {
        await api.post(`/notifications/${item.id}/read`);
        setItems((current) => current.map((row) => (row.id === item.id ? { ...row, is_read: true } : row)));
        setUnread((current) => Math.max(0, current - 1));
      } catch {
        // Keep the item visible even if marking failed.
      }
    }
    const href = notificationHref(item);
    if (href) {
      setOpen(false);
      router.push(href);
    }
  }

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => {
          setOpen((current) => !current);
          if (!open) void loadItems();
        }}
        className="relative inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:bg-neutralsoft hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        aria-label={unread > 0 ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        aria-haspopup="true"
      >
        <Bell className="h-5 w-5" aria-hidden="true" />
        {unread > 0 && (
          <span className="absolute right-1.5 top-1.5 inline-flex min-h-4 min-w-4 items-center justify-center rounded-full bg-accent px-1 text-[10px] font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 top-full z-40 mt-2 w-80 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-surface shadow-pop">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <p className="text-sm font-semibold text-ink">Notifications</p>
            <button
              type="button"
              onClick={() => void markAll()}
              className="inline-flex min-h-8 items-center gap-1 rounded text-xs font-semibold text-primary hover:text-accent"
            >
              <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Mark all read
            </button>
          </div>
          <div className="max-h-80 overflow-y-auto">
            {loading ? (
              <div className="space-y-3 p-4">
                <div className="skeleton h-4 w-3/4" />
                <div className="skeleton h-3 w-1/2" />
                <div className="skeleton h-4 w-2/3" />
              </div>
            ) : items.length === 0 ? (
              <p className="px-4 py-8 text-center text-sm text-muted">No notifications yet.</p>
            ) : (
              <ul className="divide-y divide-border">
                {items.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => void openItem(item)}
                      className="flex w-full items-start gap-2.5 px-4 py-3 text-left hover:bg-background"
                    >
                      <span
                        className={cn(
                          "mt-1.5 h-2 w-2 shrink-0 rounded-full",
                          item.is_read ? "bg-border" : "bg-accent",
                        )}
                        aria-hidden="true"
                      />
                      <span className="min-w-0">
                        <span className="block text-sm font-semibold text-ink">{item.title}</span>
                        <span className="mt-0.5 block text-sm text-muted">{item.message}</span>
                        <span className="mt-1 block text-xs text-muted">{formatDateTime(item.created_at)}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <Link
            href="/settings/notifications"
            onClick={() => setOpen(false)}
            className="block border-t border-border px-4 py-3 text-center text-sm font-semibold text-primary hover:bg-background"
          >
            View all notifications
          </Link>
        </div>
      )}
    </div>
  );
}

function ProfileMenu() {
  const { user, logout, avatarUrl } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [open, setOpen] = useState(false);
  const ref = useClickOutside<HTMLDivElement>(() => setOpen(false));

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((current) => !current)}
        className="flex min-h-11 items-center gap-2 rounded-lg px-1.5 hover:bg-neutralsoft focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        aria-label="Open profile menu"
        aria-expanded={open}
        aria-haspopup="true"
      >
        <Avatar name={user?.name} src={avatarUrl} size="sm" />
        <span className="hidden max-w-36 text-left md:block">
          <span className="block truncate text-sm font-semibold text-ink">{user?.name}</span>
          <span className="block truncate text-xs text-muted">{user?.role_name}</span>
        </span>
        <ChevronDown className="hidden h-4 w-4 text-muted md:block" aria-hidden="true" />
      </button>
      {open && (
        <div className="absolute right-0 top-full z-40 mt-2 w-64 overflow-hidden rounded-xl border border-border bg-surface shadow-pop">
          <div className="border-b border-border px-4 py-3">
            <p className="truncate text-sm font-semibold text-ink">{user?.name}</p>
            <p className="truncate text-xs text-muted">{user?.email}</p>
            <p className="mt-1 inline-block rounded bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent">
              {user?.role_name}
            </p>
          </div>
          <div className="p-1.5">
            <Link
              href="/account"
              onClick={() => setOpen(false)}
              className="flex min-h-11 items-center gap-2 rounded-lg px-3 text-sm text-ink hover:bg-background"
            >
              <UserCircle2 className="h-4 w-4 text-muted" aria-hidden="true" />
              My account
            </Link>
            {user && canViewSettings(user) && (
              <Link
                href="/settings"
                onClick={() => setOpen(false)}
                className="flex min-h-11 items-center gap-2 rounded-lg px-3 text-sm text-ink hover:bg-background"
              >
                <Settings className="h-4 w-4 text-muted" aria-hidden="true" />
                Settings
              </Link>
            )}
            <button
              type="button"
              onClick={() => {
                toggleTheme();
                setOpen(false);
              }}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-sm text-ink hover:bg-background"
            >
              {theme === "dark" ? (
                <Sun className="h-4 w-4 text-muted" aria-hidden="true" />
              ) : (
                <Moon className="h-4 w-4 text-muted" aria-hidden="true" />
              )}
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </button>
            <button
              type="button"
              onClick={() => void logout()}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-sm text-danger hover:bg-danger-soft"
            >
              <LogOut className="h-4 w-4" aria-hidden="true" />
              Sign out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function Topbar({ onOpenMenu }: { onOpenMenu: () => void }) {
  const { user, can } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [mobileSearch, setMobileSearch] = useState(false);
  const [results, setResults] = useState<CrmLead[]>([]);
  const [searching, setSearching] = useState(false);
  const searchRef = useClickOutside<HTMLDivElement>(() => setSearchOpen(false));
  const canSearchLeads = Boolean(user) && can("crm", "view");
  const term = query.trim();

  useEffect(() => {
    setSearchOpen(false);
    setMobileSearch(false);
    setQuery("");
  }, [pathname]);

  // Live lead search: name, mobile or lead code.
  useEffect(() => {
    if (!canSearchLeads || term.length < 2) {
      setResults([]);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(() => {
      api
        .get<Page<CrmLead>>("/crm/leads", { search: term, page_size: 6 })
        .then((data) => {
          if (!cancelled) setResults(data.items);
        })
        .catch(() => {
          if (!cancelled) setResults([]);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [term, canSearchLeads]);

  function goTo(href: string) {
    setSearchOpen(false);
    setMobileSearch(false);
    setQuery("");
    router.push(href);
  }

  const allResultsHref = `/crm/leads?search=${encodeURIComponent(term)}`;

  const searchBox = canSearchLeads ? (
    <div className="relative w-full" ref={searchRef}>
      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden="true" />
      <input
        type="search"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setSearchOpen(true);
        }}
        onFocus={() => setSearchOpen(true)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && term) goTo(allResultsHref);
          if (event.key === "Escape") setSearchOpen(false);
        }}
        placeholder="Search leads by name, mobile or code"
        aria-label="Search leads"
        className="min-h-11 w-full rounded-lg border border-border bg-background pl-9 pr-3 text-sm text-ink placeholder:text-muted/70 focus:border-accent focus:bg-surface focus:outline-none focus:ring-2 focus:ring-accent/20"
      />
      {searchOpen && term.length >= 2 && (
        <div className="absolute left-0 top-full z-40 mt-2 w-full overflow-hidden rounded-xl border border-border bg-surface shadow-pop">
          {results.length === 0 ? (
            <p className="px-4 py-4 text-sm text-muted">{searching ? "Searching…" : "No leads found."}</p>
          ) : (
            <ul>
              {results.map((lead) => (
                <li key={lead.id}>
                  <button
                    type="button"
                    onClick={() => goTo(`/crm/leads/${lead.id}`)}
                    className="flex min-h-12 w-full items-center gap-3 px-4 py-2 text-left hover:bg-background"
                  >
                    <Avatar name={lead.name} size="sm" />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-semibold text-ink">{lead.name}</span>
                      <span className="block truncate text-xs text-muted">
                        {lead.lead_code} · {lead.mobile}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          <button
            type="button"
            onClick={() => goTo(allResultsHref)}
            className="flex min-h-11 w-full items-center justify-center border-t border-border text-sm font-semibold text-primary hover:bg-background"
          >
            See all results
          </button>
        </div>
      )}
    </div>
  ) : null;

  return (
    <header className="sticky top-0 z-30 border-b border-border bg-surface">
      <div className="flex h-16 items-center gap-2 px-3 md:px-5">
        <button
          type="button"
          onClick={onOpenMenu}
          className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:bg-neutralsoft hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent lg:hidden"
          aria-label="Open main menu"
        >
          <Menu className="h-5 w-5" aria-hidden="true" />
        </button>

        <Link href="/dashboard" className="flex items-center gap-2 lg:hidden" aria-label="Sunset CRM dashboard">
          <LogoMark className="h-8 w-8" />
          <span className="hidden text-sm font-bold text-ink sm:block">Sunset CRM</span>
        </Link>

        <div className="hidden w-full max-w-sm md:block lg:max-w-md">{searchBox}</div>

        <div className="ml-auto flex items-center gap-0.5">
          {can("crm", "edit") && (
            <Link
              href="/crm/leads?new=1"
              className="mr-1.5 inline-flex min-h-10 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-accent px-3 text-sm font-semibold text-white shadow-sm hover:bg-accent/90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
              <Plus className="h-4 w-4" aria-hidden="true" />
              <span className="hidden sm:inline">New lead</span>
              <span className="sr-only sm:hidden">New lead</span>
            </Link>
          )}
          {canSearchLeads && (
          <button
            type="button"
            onClick={() => setMobileSearch((current) => !current)}
            className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:bg-neutralsoft hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent md:hidden"
            aria-label={mobileSearch ? "Close search" : "Search leads"}
            aria-expanded={mobileSearch}
          >
            {mobileSearch ? <X className="h-5 w-5" aria-hidden="true" /> : <Search className="h-5 w-5" aria-hidden="true" />}
          </button>
          )}
          <ThemeToggle />
          <NotificationBell />
          <ProfileMenu />
        </div>
      </div>
      {mobileSearch && (
        <div className="border-t border-border px-3 py-2 md:hidden">{searchBox}</div>
      )}
      {pathname === "/settings" && (
        <div className="sr-only" aria-live="polite">
          Settings home
        </div>
      )}
    </header>
  );
}
