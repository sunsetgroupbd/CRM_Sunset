# Auto-assign

How the CRM chooses the owner (SE) of a new lead without a person choosing one.

| Part | File |
| --- | --- |
| Choosing the owner on convert | `backend/app/api/v1/crm/facebook.py` (`_choose_assignee`, `convert_fb_lead`) |
| Eligible people, performance score | `backend/app/services/crm_assignment.py` |
| Workload pick | `backend/app/services/crm_workload.py` (`pick_least_loaded_user`) |
| Setting validation | `backend/app/api/v1/crm/config.py` (`_validate_setting`) |
| Settings page | `frontend/src/app/(app)/crm/settings/auto-assign/page.tsx` |
| Workload switch | `frontend/src/app/(app)/crm/settings/workload/page.tsx` |
| Tests | `backend/tests/test_crm_facebook.py`, `test_crm_workload.py`, `test_crm_config.py` |

## 1. When it runs

Auto-assign runs in one place only: converting a Facebook inbox row into a CRM lead.

```
POST /api/v1/crm/facebook/inbox/{fb_id}/convert      (permission: crm_facebook Edit)
```

It does **not** run:

- when a Facebook notification arrives (the row only goes into the inbox);
- for leads added by hand, imported from Excel/CSV, or created from Call Dashboard meetings.

It is **off** by default. Facebook is still "Not connected yet", so the inbox is empty and auto-assign does
not run in practice until Facebook is connected.

## 2. Convert request

```json
{
  "mode": "user" | "auto" | "unassigned" | null,
  "assigned_user_id": "user id or null",
  "allow_duplicate": false,
  "mobile": "01XXXXXXXXX or null"
}
```

- `mobile`: only needed when the inbox row has no valid mobile. It must be 11 digits starting with 01.
- `allow_duplicate`: if a CRM lead with the same mobile already exists, convert fails (409
  `duplicate_mobile`) unless this is `true`.

## 3. Choosing the owner

`_choose_assignee` decides the mode first, then the owner.

**Mode when `mode` is not sent:**

1. `assigned_user_id` sent → `user`
2. the inbox row was transferred to someone before (`/facebook/inbox/{id}/transfer`) → `user`, with that person
3. auto-assign is on (`facebook_auto_assign_enabled`) → `auto`
4. otherwise → `unassigned`

**Owner per mode:**

| Mode | Owner | Note saved in history |
| --- | --- | --- |
| `user` | The chosen person. Must be active, have CRM View, and have an employee mobile, otherwise 422 | `Converted from the Facebook inbox and assigned by a reviewer` |
| `unassigned` | Nobody | `Converted from the Facebook inbox and left unassigned` |
| `auto` | Workload pick if `workload_auto_assign_enabled` is on, otherwise performance pick | `Auto-assigned from the Facebook inbox by performance: <reason>` or `... by workload: <reason>` |
| `auto`, nobody eligible | Nobody. Every active CRM Admin gets a notification | `Left unassigned: no eligible user was available for performance auto-assign` |

Sending `mode: "auto"` runs the pickers even when the auto-assign switch is off.

## 4. Eligible people

Both pickers use the same list (`facebook_eligible_user_ids`). A person is eligible only if **all** are true:

1. their id is on the eligible list;
2. their user status is `active`;
3. their role has CRM (`crm`) **Edit**;
4. their linked employee has a phone number.

**An empty list means nobody is eligible** (opt-in). Turning auto-assign on without ticking anyone leaves every
converted lead unassigned and notifies the CRM Admins.

## 5. Performance pick (default)

Used when `workload_auto_assign_enabled` is off. Each eligible person gets three numbers from 0 to 1, over the
last **30 days**.

### Conversion

```
conversion = converted / assigned
```

- `assigned`: distinct leads handed to the person as SE in the last 30 days (assignment history, role `sr`),
  that they still own and that are not deleted.
- `converted`: those of the same leads whose status is `converted` or that have a sold date.
- No assigned leads → 0.

### Follow-up on time

```
follow_up = on_time / (done + overdue_open)
```

- `done`: follow-ups the person completed whose due time fell in the last 30 days (activities with
  `fulfilled_due_at` between now − 30 days and now).
- `on_time`: those of `done` completed no later than 1 day after the due time (completion time converted to
  Dhaka time).
- `overdue_open`: the person's active leads whose next follow-up was due in the last 30 days and is still
  not done.
- Nothing due → 0.

### Workload

```
workload = 1 − open_leads / highest_open_leads
```

- `open_leads`: the person's active, not deleted leads as SE (any age).
- `highest_open_leads`: the highest `open_leads` among the eligible people (at least 1).
- Fewest open leads → highest workload number.

### Score

```
score = (w_conv × conversion + w_fu × follow_up + w_load × workload) / (w_conv + w_fu + w_load)
```

Default weights: conversion **0.5**, follow-up **0.3**, workload **0.2**.

**Winner:** the highest score. Tie → fewer open leads → name (A to Z).

People with no history in the last 30 days score 0 on conversion and follow-up, so they win only through the
workload part (for example when everyone else is much busier).

### Example (default weights)

Highest open leads among eligible people = 60.

| Person | Conversion | Follow-up | Open leads | Workload | Score |
| --- | --- | --- | --- | --- | --- |
| A | 0.10 | 0.80 | 40 | 1 − 40/60 = 0.33 | 0.05 + 0.24 + 0.067 = **0.357** |
| B | 0.05 | 0.90 | 60 | 0 | 0.025 + 0.27 + 0 = 0.295 |
| C | 0 | 0 | 10 | 0.83 | 0 + 0 + 0.167 = 0.167 |

A gets the lead. Reason saved:
`score 0.36 = conversion 10% (weight 0.5), follow-up completion 80% (weight 0.3), open leads 40 so load score 33% (weight 0.2)`.

## 6. Workload pick

Used when `workload_auto_assign_enabled` is on (and auto-assign runs, see section 3).

```
load = active, not deleted leads where the person is SE and the next follow-up is before now + N days
```

- `N` = `workload_upcoming_days` (default 7).
- Overdue follow-ups count too (there is no lower limit).
- Lowest load wins. Tie → name (A to Z).
- Reason saved: `fewest upcoming follow-ups in 7 days (<load>)`.

Weights are not used in this mode.

## 7. What happens after the owner is chosen

- A lead is created: next lead code, today's date (Dhaka), source **Facebook**, stage **New Lead**, campaign and
  project from the inbox row, team = the owner's team (none if unassigned).
- Stage history: reason `facebook`, "Created from the Facebook inbox".
- Assignment history: one row, type `facebook`, role `sr`, with the note from section 3.
- A lead note with the form remarks, an unmatched project name and the form id, when present.
- The inbox row is marked converted and keeps the owner and the note.
- The owner gets a notification "New Facebook lead assigned" (not when the owner converted it themselves).
- One audit row `facebook_convert` with the lead id, owner and note.
- Response:

```json
{
  "message": "Facebook lead converted to a CRM lead.",
  "lead_id": "...",
  "lead_code": "L000123",
  "assigned_user_id": "... or null",
  "assignment_note": "..."
}
```

When no owner is set, the message adds "It is not assigned to anyone yet."

## 8. Settings

Stored in `crm_settings`, changed with `PUT /api/v1/crm/settings/{key}` and body `{"value": ...}`
(permission: `crm_config` Edit). Every change writes an audit row with the old and new value.

| Key | Default | Allowed values |
| --- | --- | --- |
| `facebook_auto_assign_enabled` | `false` | `true` / `false` only |
| `facebook_auto_assign_weights` | `{"conversion": 0.5, "follow_up": 0.3, "load": 0.2}` | Exactly these three keys; each a number ≥ 0; at least one > 0 |
| `facebook_eligible_user_ids` | `[]` | List of ids of existing active users (duplicates removed) |
| `workload_auto_assign_enabled` | `false` | `true` / `false` only |
| `workload_upcoming_days` | `7` | Whole number 1 to 90 |

Wrong values return 422 `invalid_setting`.

## 9. Screens and read API

- **Settings → CRM Setup → Facebook auto-assign** (`crm_config`): On/Off switch, the three weights, the eligible
  people checklist, and a "Current scores" table (person, score, conversion, follow-ups on time, open leads).
  Save writes weights, then eligible people, then the switch.
- **Settings → CRM Setup → Workload**: the "Workload auto-assign" switch.
- `GET /api/v1/crm/facebook/performance` (`crm_config` View):

```json
{
  "enabled": false,
  "weights": {"conversion": 0.5, "follow_up": 0.3, "load": 0.2},
  "eligible_user_ids": [],
  "window_days": 30,
  "scores": [
    {
      "user_id": "...", "name": "...", "score": 0.357,
      "conversion_rate": 0.1, "follow_up_completion": 0.8, "load_score": 0.3333,
      "open_leads": 40, "leads_assigned_30d": 20, "follow_ups_due_30d": 15,
      "reason": "score 0.36 = ..."
    }
  ],
  "eligible_count": 0,
  "workload_mode": false
}
```

`scores` is sorted the same way as the pick, so the first row is who would get the next lead in performance
mode.

## 10. Edge cases

| Case | Result |
| --- | --- |
| Auto-assign on, eligible list empty | Unassigned, CRM Admins notified |
| Everyone on the list is inactive, has no CRM Edit or no employee phone | Same as empty |
| Eligible person later loses CRM Edit or is deactivated | Skipped from then on; the list itself is not changed |
| All weights 0 | Not allowed by the setting validation |
| Inbox row already converted | 409 `already_converted` |
| Same mobile already a CRM lead | 409 `duplicate_mobile` unless `allow_duplicate: true` |
| No usable mobile | 422 `mobile_required` |

## 11. Known gaps

- Auto-assigned leads are saved with assignment type `facebook`. The Transfer History filter lists
  `auto_performance`, but nothing writes that type, so that filter returns nothing.
- The "nobody eligible" note says "performance auto-assign" even in workload mode.
