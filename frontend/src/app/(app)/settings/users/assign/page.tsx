"use client";

import { GripVertical, Search, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState, type DragEvent } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { useToast } from "@/components/ui/Toast";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";

type Level = "gl" | "co" | "tl" | "employee";

interface BoardPerson {
  id: string;
  name: string;
  job_id: string;
  level: Level;
  gl_employee_id: string | null;
  co_employee_id: string | null;
  tl_employee_id: string | null;
  has_login: boolean;
}

interface Links {
  gl_employee_id: string | null;
  co_employee_id: string | null;
  tl_employee_id: string | null;
}

const RANK: Record<Level, number> = { gl: 1, co: 2, tl: 3, employee: 4 };
const LABEL: Record<Level, string> = { gl: "G.L", co: "C.O", tl: "T.L", employee: "Employee" };
const BADGE: Record<Level, string> = {
  gl: "bg-primary text-white",
  co: "bg-accent text-white",
  tl: "bg-accent-soft text-accent",
  employee: "bg-neutralsoft text-muted",
};
const NO_LINKS: Links = { gl_employee_id: null, co_employee_id: null, tl_employee_id: null };

/** The links a person gets when placed under ``target``: the target plus the target's own leaders. */
function linksUnder(target: BoardPerson): Links {
  if (target.level === "gl") return { ...NO_LINKS, gl_employee_id: target.id };
  if (target.level === "co") return { ...NO_LINKS, co_employee_id: target.id, gl_employee_id: target.gl_employee_id };
  return {
    tl_employee_id: target.id,
    co_employee_id: target.co_employee_id,
    gl_employee_id: target.gl_employee_id,
  };
}

function canGoUnder(person: BoardPerson | undefined, target: BoardPerson): boolean {
  return Boolean(person && person.id !== target.id && target.level !== "employee" && RANK[target.level] < RANK[person.level]);
}

export default function AssignPage() {
  return (
    <PermissionGate group="user_management">
      <AssignBoard />
    </PermissionGate>
  );
}

function AssignBoard() {
  const toast = useToast();
  const { can } = useAuth();
  const canEdit = can("user_management", "edit");
  const [people, setPeople] = useState<BoardPerson[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [level, setLevel] = useState("");
  const [onlyFree, setOnlyFree] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setPeople(await api.get<BoardPerson[]>("/people/board"));
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "People could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const byId = useMemo(() => new Map(people.map((person) => [person.id, person])), [people]);

  /** The nearest leader shown on the board: T.L, then C.O, then G.L. */
  const parentOf = useCallback(
    (person: BoardPerson): string | null => {
      for (const id of [person.tl_employee_id, person.co_employee_id, person.gl_employee_id]) {
        if (id && byId.has(id)) return id;
      }
      return null;
    },
    [byId],
  );

  const children = useMemo(() => {
    const map = new Map<string, BoardPerson[]>();
    for (const person of people) {
      const parent = parentOf(person);
      if (!parent) continue;
      map.set(parent, [...(map.get(parent) ?? []), person]);
    }
    for (const list of map.values()) {
      list.sort((a, b) => RANK[a.level] - RANK[b.level] || a.name.localeCompare(b.name));
    }
    return map;
  }, [people, parentOf]);

  const countBelow = useCallback(
    (id: string): number => (children.get(id) ?? []).reduce((total, child) => total + 1 + countBelow(child.id), 0),
    [children],
  );

  const roots = useMemo(
    () =>
      people
        .filter((person) => person.level !== "employee" && !parentOf(person))
        .sort((a, b) => RANK[a.level] - RANK[b.level] || a.name.localeCompare(b.name)),
    [people, parentOf],
  );

  const listed = useMemo(() => {
    const term = search.trim().toLowerCase();
    return people.filter(
      (person) =>
        (!term || person.name.toLowerCase().includes(term) || person.job_id.toLowerCase().includes(term)) &&
        (!level || person.level === level) &&
        (!onlyFree || !parentOf(person)),
    );
  }, [people, search, level, onlyFree, parentOf]);

  const moving = selectedId ? byId.get(selectedId) : undefined;
  const dragging = dragId ? byId.get(dragId) : undefined;

  async function place(personId: string, target: BoardPerson | null) {
    const person = byId.get(personId);
    setSelectedId(null);
    setDragId(null);
    setOverId(null);
    if (!person || !canEdit) return;
    if (target && !canGoUnder(person, target)) {
      toast.error(`A ${LABEL[person.level]} can only go under someone above them.`);
      return;
    }
    if (target ? parentOf(person) === target.id : !parentOf(person)) return;
    const links = target ? linksUnder(target) : NO_LINKS;
    const before = people;
    setPeople((current) => current.map((row) => (row.id === person.id ? { ...row, ...links } : row)));
    setBusy(true);
    try {
      const result = await api.put<{ message: string }>(`/people/${person.id}/chain`, links);
      toast.success(target ? `${person.name} is under ${target.name} now.` : `${person.name} was taken off the tree.`, result.message);
      await load();
    } catch (caught) {
      setPeople(before);
      toast.error(caught instanceof ApiError ? caught.message : "Could not save. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  function dragProps(person: BoardPerson) {
    if (!canEdit) return {};
    return {
      draggable: true,
      onDragStart: (event: DragEvent) => {
        event.stopPropagation();
        event.dataTransfer.setData("text/plain", person.id);
        event.dataTransfer.effectAllowed = "move";
        setDragId(person.id);
      },
      onDragEnd: () => {
        setDragId(null);
        setOverId(null);
      },
    };
  }

  function dropProps(target: BoardPerson) {
    return {
      onDragOver: (event: DragEvent) => {
        if (!canGoUnder(dragging, target)) return; // let a box further up take it
        event.preventDefault();
        event.stopPropagation();
        if (overId !== target.id) setOverId(target.id);
      },
      onDrop: (event: DragEvent) => {
        const id = event.dataTransfer.getData("text/plain") || dragId;
        if (!id || !canGoUnder(byId.get(id), target)) return;
        event.preventDefault();
        event.stopPropagation();
        void place(id, target);
      },
    };
  }

  /** ``inTree``: shown on the hierarchy (with a remove button) rather than in the People list. */
  function chip(person: BoardPerson, inTree: boolean) {
    const parent = parentOf(person);
    const removable = inTree && Boolean(parent);
    return (
      <div
        key={person.id}
        {...dragProps(person)}
        className={cn(
          "flex min-h-11 items-center gap-2 rounded-lg border bg-surface px-2 py-1.5 text-sm shadow-sm",
          selectedId === person.id ? "border-accent ring-2 ring-accent/30" : "border-border",
          canEdit && "cursor-grab active:cursor-grabbing",
          dragId === person.id && "opacity-50",
        )}
      >
        {canEdit && <GripVertical className="hidden h-4 w-4 shrink-0 text-muted sm:block" aria-hidden="true" />}
        <button
          type="button"
          disabled={!canEdit}
          onClick={() => setSelectedId(selectedId === person.id ? null : person.id)}
          className="min-h-9 min-w-0 flex-1 text-left disabled:cursor-default"
          aria-pressed={selectedId === person.id}
        >
          <span className="flex items-center gap-2">
            <span className={cn("rounded px-1.5 py-0.5 text-[11px] font-semibold", BADGE[person.level])}>{LABEL[person.level]}</span>
            <span className="truncate font-medium text-ink">{person.name}</span>
          </span>
          <span className="block truncate text-xs text-muted">
            {person.job_id}
            {!inTree && parent ? ` · under ${byId.get(parent)?.name}` : ""}
            {!inTree && !parent ? " · not assigned" : ""}
            {!person.has_login ? " · no sign-in" : ""}
          </span>
        </button>
        {canEdit && removable && (
          <button
            type="button"
            onClick={() => void place(person.id, null)}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-muted hover:bg-danger-soft hover:text-danger"
            aria-label={`Take ${person.name} off the tree`}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>
    );
  }

  function box(leader: BoardPerson) {
    const below = children.get(leader.id) ?? [];
    const target = moving && canGoUnder(moving, leader) && parentOf(moving) !== leader.id;
    return (
      <div
        key={leader.id}
        {...dropProps(leader)}
        className={cn(
          "rounded-xl border p-2 transition-colors",
          overId === leader.id ? "border-accent bg-accent-soft" : "border-border bg-background",
          dragging && canGoUnder(dragging, leader) && overId !== leader.id && "border-dashed border-accent/60",
        )}
      >
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1">{chip(leader, true)}</div>
          {target && (
            <Button size="sm" onClick={() => void place(moving.id, leader)} disabled={busy}>
              Assign here
            </Button>
          )}
        </div>
        <p className="px-1 pt-1 text-xs text-muted">{countBelow(leader.id) ? `${countBelow(leader.id)} below` : "Nobody below yet"}</p>
        {below.length > 0 && (
          <div className="mt-1 space-y-2 border-l-2 border-border pl-2 sm:pl-3">
            {below.map((child) => (child.level === "employee" ? chip(child, true) : box(child)))}
          </div>
        )}
      </div>
    );
  }

  const groups = roots.filter((person) => person.level === "gl");
  const loose = roots.filter((person) => person.level !== "gl");

  return (
    <>
      <PageHeader
        title="Dynamic Assign"
        breadcrumb={[
          { label: "Settings", href: "/settings" },
          { label: "People", href: "/settings/users" },
          { label: "Dynamic Assign" },
        ]}
        actions={
          <Link
            href="/settings/users"
            className="inline-flex min-h-11 items-center rounded-lg border border-border bg-surface px-4 text-sm font-semibold text-ink shadow-sm hover:bg-background"
          >
            People list
          </Link>
        }
      />
      {canEdit && (
        <p className="mb-4 text-sm text-muted">
          Drag a person onto a G.L, C.O or T.L, or tap the person and then Assign here. Their team moves with them.
        </p>
      )}
      {error && (
        <p className="mb-4 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger" role="alert">
          {error}
        </p>
      )}

      <div className={cn("grid gap-5 lg:grid-cols-[minmax(280px,340px)_1fr]", moving && "pb-24")}>
        <section
          aria-label="People"
          onDragOver={(event) => {
            if (dragging && parentOf(dragging)) {
              event.preventDefault();
              setOverId("people");
            }
          }}
          onDragLeave={() => overId === "people" && setOverId(null)}
          onDrop={(event) => {
            const id = event.dataTransfer.getData("text/plain") || dragId;
            if (!id) return;
            event.preventDefault();
            void place(id, null);
          }}
          className={cn(
            "h-fit rounded-xl border bg-surface p-3 shadow-card lg:sticky lg:top-4",
            overId === "people" ? "border-accent bg-accent-soft" : "border-border",
          )}
        >
          <h2 className="mb-2 text-base font-semibold text-ink">People</h2>
          <div className="space-y-2">
            <Input
              aria-label="Search people"
              placeholder="Name or Job ID"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              leftIcon={<Search className="h-4 w-4" aria-hidden="true" />}
            />
            <div className="grid grid-cols-2 gap-2">
              <Select
                aria-label="Designation"
                value={level}
                onChange={(event) => setLevel(event.target.value)}
                placeholder="All"
                options={(["gl", "co", "tl", "employee"] as Level[]).map((value) => ({ value, label: LABEL[value] }))}
              />
              <label className="flex min-h-11 items-center gap-2 text-sm text-ink">
                <input type="checkbox" className="h-5 w-5 accent-[var(--color-accent)]" checked={onlyFree} onChange={(event) => setOnlyFree(event.target.checked)} />
                Not assigned
              </label>
            </div>
          </div>
          {dragging && parentOf(dragging) && <p className="mt-2 text-xs font-medium text-accent">Drop here to take them off the tree.</p>}
          <div className="mt-3 max-h-[60vh] space-y-2 overflow-y-auto pr-1">
            {loading ? (
              <p className="text-sm text-muted">Loading…</p>
            ) : listed.length ? (
              listed.map((person) => chip(person, false))
            ) : (
              <p className="text-sm text-muted">Nobody matches.</p>
            )}
          </div>
          <p className="mt-2 text-xs text-muted">{listed.length} of {people.length}</p>
        </section>

        <section aria-label="Hierarchy" className="space-y-5">
          {groups.length > 0 && (
            <div className="space-y-3">
              <h2 className="text-base font-semibold text-ink">Groups</h2>
              <div className="grid gap-3 xl:grid-cols-2">{groups.map((leader) => box(leader))}</div>
            </div>
          )}
          {loose.length > 0 && (
            <div className="space-y-3">
              <h2 className="text-base font-semibold text-ink">No G.L</h2>
              <div className="grid gap-3 xl:grid-cols-2">{loose.map((leader) => box(leader))}</div>
            </div>
          )}
          {!loading && !roots.length && (
            <p className="text-sm text-muted">No G.L, C.O or T.L yet. Set a designation on the People list first.</p>
          )}
        </section>
      </div>

      {moving && (
        <div className="fixed inset-x-0 bottom-0 z-30 border-t border-border bg-surface px-4 py-3 shadow-lg">
          <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-2">
            <p className="min-w-0 flex-1 text-sm text-ink">
              Moving <strong>{moving.name}</strong>. Tap Assign here on a leader.
            </p>
            {parentOf(moving) && (
              <Button variant="secondary" onClick={() => void place(moving.id, null)} disabled={busy}>
                Take off the tree
              </Button>
            )}
            <Button variant="ghost" onClick={() => setSelectedId(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </>
  );
}
