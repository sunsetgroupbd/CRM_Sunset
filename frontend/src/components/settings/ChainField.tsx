"use client";

import { useEffect, useMemo, useState } from "react";

import { Select } from "@/components/ui/Select";
import { api } from "@/lib/api";
import type { ChainLevel, ChainPerson } from "@/lib/types";

export interface ChainValue {
  level: ChainLevel;
  gl: string;
  co: string;
  tl: string;
  /** The person being edited, so they are never offered as their own G.L / C.O / T.L. */
  self?: string;
}

type Slot = "gl" | "co" | "tl";

export const LEVEL_OPTIONS: { value: ChainLevel; label: string }[] = [
  { value: "employee", label: "Employee" },
  { value: "tl", label: "T.L (Team leader)" },
  { value: "co", label: "C.O (Coordinator)" },
  { value: "gl", label: "G.L (Group leader)" },
  { value: "admin", label: "Admin" },
];

const SLOT_LABELS: Record<Slot, string> = { gl: "G.L", co: "C.O", tl: "T.L" };

/** Which links each level may fill (always optional). */
const SLOTS_FOR: Record<ChainLevel, Slot[]> = {
  admin: [],
  gl: [],
  co: ["gl"],
  tl: ["gl", "co"],
  employee: ["gl", "co", "tl"],
};

export const emptyChain: ChainValue = { level: "employee", gl: "", co: "", tl: "" };

export function asChain(value: unknown): ChainValue {
  const raw = (value && typeof value === "object" ? value : {}) as Partial<ChainValue>;
  return {
    level: raw.level ?? "employee",
    gl: raw.gl ?? "",
    co: raw.co ?? "",
    tl: raw.tl ?? "",
    self: raw.self,
  };
}

/** Designation plus the optional G.L / C.O / T.L above the person. */
export function ChainField({ value, onChange, error }: { value: unknown; onChange: (value: unknown) => void; error?: string }) {
  const chain = asChain(value);
  const [people, setPeople] = useState<ChainPerson[]>([]);

  useEffect(() => {
    let cancelled = false;
    api
      .get<ChainPerson[]>("/people/chain")
      .then((rows) => {
        if (!cancelled) setPeople(rows);
      })
      .catch(() => {
        if (!cancelled) setPeople([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const byId = useMemo(() => new Map(people.map((person) => [person.id, person])), [people]);
  const slots = SLOTS_FOR[chain.level];

  function setLevel(level: ChainLevel) {
    const allowed = SLOTS_FOR[level];
    onChange({
      ...chain,
      level,
      gl: allowed.includes("gl") ? chain.gl : "",
      co: allowed.includes("co") ? chain.co : "",
      tl: allowed.includes("tl") ? chain.tl : "",
    });
  }

  function pick(slot: Slot, id: string) {
    const next: ChainValue = { ...chain, [slot]: id };
    const chosen = id ? byId.get(id) : undefined;
    // Fill the people above from the one just picked; every field stays editable.
    if (chosen && slot === "tl") {
      if (chosen.co_employee_id) next.co = chosen.co_employee_id;
      const co = next.co ? byId.get(next.co) : undefined;
      if (chosen.gl_employee_id) next.gl = chosen.gl_employee_id;
      else if (co?.gl_employee_id) next.gl = co.gl_employee_id;
    }
    if (chosen && slot === "co" && chosen.gl_employee_id && slots.includes("gl")) {
      next.gl = chosen.gl_employee_id;
    }
    onChange(next);
  }

  function options(slot: Slot) {
    return people
      .filter((person) => person.level === slot && person.id !== chain.self)
      .map((person) => ({ value: person.id, label: `${person.name} (${person.job_id})` }));
  }

  // Lowest first: T.L, then C.O, then G.L, so picking a T.L can fill the rest.
  const ordered = (["tl", "co", "gl"] as Slot[]).filter((slot) => slots.includes(slot));

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <Select
        label="Designation"
        required
        value={chain.level}
        onChange={(event) => setLevel(event.target.value as ChainLevel)}
        options={LEVEL_OPTIONS}
        error={error}
      />
      {ordered.map((slot) => (
        <Select
          key={slot}
          label={SLOT_LABELS[slot]}
          value={chain[slot]}
          onChange={(event) => pick(slot, event.target.value)}
          options={options(slot)}
          placeholder={`No ${SLOT_LABELS[slot]}`}
        />
      ))}
    </div>
  );
}
