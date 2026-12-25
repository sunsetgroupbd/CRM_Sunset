# Sunset CRM — Feature Summary (what is implemented)

**Date:** 19 December 2026
**Repo state:** `main` at `a804ae3`
**Scope:** single-company real-estate CRM (not an ERP). Based on the code and the owner's CRM module brief
(`docs/step-2-crm-brief.md`). Detailed build notes are in `docs/step-2-crm-report.md`.

Legend: **Done** = working end to end (screen + backend). **Partial** = works with a stated limit.
**Not connected** = built, but waits for owner credentials or a later phase.

---

## 1. At a glance

| Area | Screen | Status |
| --- | --- | --- |
| Sign-in (Job ID, optional Supabase check) | `/login` | Done |
| Dashboard | `/dashboard`, `/crm` | Done |
| Leads, lead detail, follow-up, bulk actions | `/crm/leads`, `/crm/leads/[leadId]` | Done |
| Follow-up queue and workspace | `/crm/follow-ups`, `/crm/leads/[leadId]/follow-up` | Done |
| Visits (list, calendar, summary) | `/crm/visits` | Done |
| Customers | `/crm/customers`, `/crm/customers/[customerId]` | Done |
| Junk leads, restore, deleted leads | `/crm/junk` | Done |
| Transfers history | `/crm/transfers` | Done |
| Excel and fair CSV import (+ file-name owner/category) | `/crm/imports` | Done |
| SMS queue and templates | `/crm/sms` | Not connected |
| Facebook Leads inbox | `/crm/facebook` | Not connected |
| Reports (14 reports, Excel + PDF export) | `/crm/reports` | Done |
| Phone app call-log sync | API only | Done (API) |
| CRM Setup (masters, teams, auto-assign) | `/crm/settings` | Done |
| Users, employees, roles, approvals, audit, settings | `/settings/*` | Done |
| Property inventory / flat-land stock | — | Later phase |

---

## 2. CRM parts (owner's document)

### Part A — Configuration, masters and roles
- **CRM Setup** (`/crm/settings`): CRUD for Communication Status (with optional mapped stage),
  Lead Category, Profession, Lead Source, Area, Lead Stage (sort, probability, funnel order),
  Visit Place, Task Type, Campaign (source, name, Facebook Form ID), Interested Project, Price Range,
  Requirement Type, Visit Status, Offers. Records have active/inactive, sort order and audit history.
- **Teams:** name, leader, members (one team at a time).
- **Auto-assign:** default OFF; scoring over 30 days of conversion, follow-up completion and open-lead
  load; weights and eligible users editable; reason saved in assignment history; no eligible user ->
  unassigned and CRM Admins notified.
- **Roles:** the 7 roles from the owner's document (Super Admin, Admin, CRM Admin, CRM User,
  Sales Executive, Team Leader, Customer Representative). Permission matrix View All / View / Edit /
  Delete per group: `crm`, `crm_config`, `crm_reports`, `crm_sold`, `crm_import`, `crm_facebook`.
- **Visibility enforced in the backend:** own leads (assigned SE/CR, or created and unassigned),
  active team leader also sees the team's leads, `view_all` sees everything.

### Part B — Leads and follow-ups
- **Lead list** (`/crm/leads`): search, 16 filters, sort, page sizes, bulk bar, Excel export, URL deep
  links. Lead code `L` + 6 digits (`L000001`).
- **Lead detail** (`/crm/leads/[leadId]`): header with quick actions, stage journey, tabs for
  follow-ups, visits, attachments, requirements, SMS, email, call log, notes and
  assignment history.
- **Follow-ups:** workspace, queue (due today, overdue, upcoming, completed, untouched), saving a
  follow-up adds history, updates last/next activity and moves the stage when the communication
  status is mapped.
- **Follow-up reminders (in-app only):** a personal reminder 15 minutes before the next activity,
  or overdue wording when first seen after it was due (one per schedule to the responsible user,
  within lead scope). Unread reminders are cleared when the schedule, owner, lead status or
  assignment changes. CRM `view_all` users and active team leaders also get one daily scoped
  summary after 09:00 Asia/Dhaka (due today, overdue, unassigned, top overdue employees), opening
  the Follow-up queue. Reminders start from rollout time, so pre-existing overdue leads are not
  sent in a burst.
- **Bulk actions:** assign, transfer, shuffle (dry-run preview), junk, delete, convert.
- **Other:** duplicate-mobile warning, attachments, notes, requirements, stage change history,
  transfer history, trash/restore.
- **Call log:** manual calls now; phone-app calls can be synced (see section 3).

### Part C — Visits, junk, customers
- **Visits:** list, calendar by day, employee summary, missed highlighted; schedule, complete, cancel,
  mark missed; missed visits computed from date/status.
- **Junk / restore / delete / undelete**, **Convert to Customer** (`CUS-` numbering), **Mark as Sold**
  (permission `crm_sold`).
- **Customers:** list and detail, created from converted leads and imports.

### Part D — Import, export, SMS, Facebook
- **Excel import** (`/crm/imports`): template, column mapping, defaults, preview, error download,
  import history. A row value beats the screen default.
- **Fair CSV import:** `JobID_Category.csv` (e.g. `20260001_Hot.csv`). The Job ID is matched
  case-insensitively and assigns every lead to that user. A word after the Job ID matching an active
  lead category (ignoring case, spaces and hyphens) sets the category. Precedence: Category column per
  row, then file name, then page default. Preview shows where the category came from. Unknown Job ID
  stops the import with a message naming it.
- **Export:** lead list and every report as Excel; reports also as PDF.
- **SMS queue** (`/crm/sms`): templates, placeholders, preview, recipients, send, logs. Sending is
  saved with status `disabled` — "SMS gateway is not connected yet". No fake sends.
- **Facebook Leads** (`/crm/facebook`): webhook (GET verify, POST with signature check), inbox
  list/update/convert/transfer/delete/test, lead performance. Webhook returns "not connected" until
  credentials are saved; native Meta payloads create no inbox rows until the Graph API fetch is added.

### Part E — Dashboard and 14 reports
- **Dashboard** (`/crm`, `/dashboard`): date filter, stage cards, Total/Junk/Sold/Converted,
  to-do tabs with Missed/Next, calendar counts, Lead Source, Lead Category, Funnel, Top Performers,
  scope and date range stated; cards link to filtered lead lists.
- **14 reports** (`/crm/reports`, `/crm/reports/[slug]`): date filter, user/team/source/stage filters,
  search, sort, server pagination, DB-side aggregation, Excel + PDF export:
  1. Call Report
  2. Call Details Report
  3. User Wise Report
  4. User Activity Report
  5. Source Wise Report
  6. Funnel Report
  7. Team Report
  8. Interested Flat / Land Report (limits note until property inventory)
  9. Requirements Report
  10. Sales Probability Report
  11. Flat / Land Sale Report (limits note until property inventory)
  12. Missed Follow-up / Visit Report
  13. Call Log Report
  14. Call Log Details Report

### Part F — Hardening
- Every CRM create/update/delete writes an audit row with an entity id.
- Scope-matrix tests cover Sales Executive A/B, Team Leader, Customer Representative and CRM Admin
  across leads, detail, export, visits, summary, calendar, customers, transfers, call
  logs, SMS logs, follow-up queue, attachments, dashboard and user-wise report.
- No demo/sample data in seed; seed is safe to repeat.
- Business times are naive Asia/Dhaka; `created_at` / `call_time` are UTC.

---

## 3. Changes after the Step 2 report (14–17 December 2026)

- **Sign in with Job ID:** users sign in with the Job ID of their linked employee
  (case-insensitive) and password; email is no longer accepted. Every user keeps a linked employee;
  adding a user creates and links the employee record automatically. The seed creates a missing
  employee: admin gets `ADMIN_JOB_ID` (default `ADMIN`), others the next `YYYYNNNN`. "Employee code"
  is called Job ID everywhere. Login page redesigned with the Sunset Group logo.
- **Supabase sign-in (optional):** when `SUPABASE_DB_URL` is set, Job ID + password are checked
  read-only against the Monthly Tracker's Supabase (`public.profiles.employee_id` ->
  `auth.users.encrypted_password`, bcrypt). CRM passwords and password reset are then off. A Job ID
  with no CRM user gets one on first sign-in with a role mapped from Supabase `profiles.role`
  (ADMIN -> Admin, TL -> Team Leader, CR -> Customer Representative, EMPLOYEE and CO -> Sales
  Executive). Unreachable Supabase returns 503, no fallback. Roles, permissions and all data stay in
  the CRM database.
- **Supabase staff import:** `python -m app.supabase_import` (dry run) and `--apply` add every
  missing Supabase staff member as a CRM user. It never changes existing users and does not import
  teams.
- **Employee records:** total experience and real estate experience (years), plus a yearly sales
  target / collection table (one row per year, amounts in BDT, achievement %).
- **Phone-app call-log sync API:** `POST /api/v1/crm/call-sync/match` returns which numbers are leads
  the user can see; `POST /api/v1/crm/call-sync` saves calls on the matching lead (source `app`,
  once per device call id; other numbers ignored). Calls show Connected / Not connected; call
  reports gain Connected / Not connected counts and a Result column. API guide:
  `docs/call-sync-api.md`.
- **Lead fair import category from file name** (`JobID_Category.csv`), as described in Part D.
- **UI/UX:** sidebar lists Dashboard and CRM sections directly (Sales / Marketing / Manage); top bar
  has live lead search and a "New lead" button; search-engine setup for `crm.sunsetgroup.tech`;
  forms keep cursor focus in dialogs; slimmer scrollbars; PostgreSQL-safe import job status.

### Meetings from the Call Dashboard (25 December 2026)

- `POST /api/v1/crm/meetings/sync` takes 1-200 Indoor / Outdoor / Team / MG / Fair meetings per call and
  upserts them by the Dashboard's `external_id`. Older copies are skipped, a bad meeting is listed in `errors`
  while the rest save, and `deleted: true` hides a meeting. Employees match by Job ID; leads by CRM lead id,
  lead code, then mobile (no match = saved without a lead); fairs link to the CRM campaign. The token needs
  CRM View All + Edit. API guide: `docs/meeting-sync-api.md`.
- **Meetings** page in the sidebar (Sales): filters for date range, employee, type and status, status count
  cards, and columns date, time, employee, type, customer, stage, purpose, duration, clients / guests and
  status. Scoped like leads.
- Each lead has a **Meetings** tab; Settings -> Users has a Meetings link per user.

### Security hardening (24 December 2026)

- **Lead reassignment:** only team leaders and View All users can assign, transfer or shuffle leads
  or change SR/CR. Others can create leads only unassigned or assigned to themselves. `/crm/me/scope`
  returns `can_reassign`, and the UI hides these controls when it is false. Deleted leads stay visible
  to their assignee, but bulk actions by filter skip them.
- **Sessions:** changing a user's password, deactivating them, resetting a password, "sign out
  everywhere" and refresh-token reuse all end every session at once. Access tokens are cut off too
  (`users.token_version`). Logout needs only the refresh token.
- **Sign-in limits:** after `LOGIN_IP_MAX_FAILURES` (default 20) failed sign-ins from one IP in
  `LOGIN_RATE_WINDOW_MINUTES` (10), that IP gets 429. Unknown Job IDs lock like real accounts.
  Forgot-password allows 5 per IP per 10 minutes. The limiter runs in memory, for one backend process.
- **Users:** only a Super Admin can create, edit, promote to or deactivate a Super Admin. Nobody can
  change their own role. Audit rows never store password hashes; the migration removes old ones.
- **Files:** attachments accept only office documents, PDF, images and CSV/TXT. The content must match
  the extension, and files always download as attachments. Imports are capped at 10 MB with per-field
  length limits; broken files return 422.
- **Facebook webhook:** the body size is capped (`WEBHOOK_MAX_BYTES`) before the signature check, and
  audit rows are rate limited per IP.
- **Headers:** the API and frontend send nosniff, frame-deny, referrer and permissions headers, plus HSTS
  in production. The frontend auth routes refuse cross-site requests, and the sign-in redirect accepts
  only same-site paths.
- **Docker:** the backend runs as a non-root user. Uvicorn trusts `X-Forwarded-For` from
  `FORWARDED_ALLOW_IPS` (default `*`, so keep `BIND_HOST=127.0.0.1`, now the default).

---

## 4. Not implemented or not connected (by design)

| Item | State | What is needed to finish |
| --- | --- | --- |
| SMS gateway | Not connected — sends saved in queue as `disabled` | Provider credentials + sender adapter |
| Facebook lead fetch | Not connected — webhook verifies only | Meta credentials, then Graph API fetch into the inbox |
| Password reset | Hidden from the sign-in page; off when Supabase sign-in is on | Decide the password policy after Supabase rollout |
| Property inventory (flats, land, share) | Not built; reports show a limits note | Later phase |
| Monthly Tracker integration | Separate product; only Supabase sign-in check is allowed | None (approved exception only) |
| Project / Accounts / Billing / HRM screens | Not added — CRM only | Owner request |

---

## 5. Where to look in the code

- Backend routes: `backend/app/api/v1/crm/` (leads, visits, customers, imports, SMS,
  Facebook, dashboard, call sync, config, exports, `reports/`).
- Backend services: `backend/app/services/` (`crm_assignment`, `crm_bulk`, `crm_followup`,
  `crm_reminders`, `crm_funnel`, `employees`, `supabase_auth`, `supabase_users`, `sms_utils`).
- Frontend pages: `frontend/src/app/(app)/crm/` and `frontend/src/app/(app)/settings/`.
- Tests: `backend/tests/test_crm*.py`, `test_auth.py`, `test_permissions.py`,
  `test_user_employee_link.py`, `test_supabase_login.py`, `test_seed.py`, `test_numbering.py`,
  `test_approvals.py`, `test_crud.py`.
- Related docs: `docs/step-2-crm-report.md`, `docs/call-sync-api.md`,
  `docs/security-audit-2026-12-19.md`, `CLAUDE.md`.
