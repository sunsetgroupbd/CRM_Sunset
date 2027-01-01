# Sunset CRM

Single-company real-estate **CRM** for Sunset Group. It is a CRM, not an ERP: do not add
Project, Inventory, Accounts, Billing or HRM screens unless the owner asks.

- Repo: https://github.com/arnab9961/CRM_Sunset (branch `main`)
- Production: Docker Compose on the owner's VPS at `/var/www/CRM_Sunset`, HTTPS at
  `https://crm.sunsetgroup.tech` behind nginx (proxies `/api/v1/` to backend port 8003, rest to frontend 3003)
- Source of truth for features: the owner's "CRM MODULE" document. Its content is covered by
  `docs/step-2-crm-brief.md` and `docs/step-2-crm-report.md`

## Stack

| Part | Tech | Local port | Docker host port |
| --- | --- | --- | --- |
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind, lucide-react | 3000 | 3003 |
| Backend | FastAPI, SQLAlchemy 2, Alembic, Pydantic v2 | 8000 | 8003 |
| Database | SQLite locally (`backend/sunset_erp.db`), PostgreSQL 16 in Docker | n/a | not published |

## Commands

Backend (run from `backend/`; Windows venv at `.venv/Scripts/python.exe`):

```bash
.venv/Scripts/python.exe -m alembic upgrade head
.venv/Scripts/python.exe -m app.seed              # idempotent; also cleans old demo / non-CRM rows
.venv/Scripts/python.exe -m uvicorn app.main:app --port 8000
.venv/Scripts/python.exe -m pytest -q             # full suite ~15 min, 166+ tests
```

Frontend (run from `frontend/`):

```bash
npm run dev
npm run typecheck
npm run lint
npm run build
```

- **`NEXT_DIST_DIR`:** set it (e.g. `.next-build`) to build or run a second copy without touching the
  owner's `.next`.
- **Stale route types:** if `tsc` complains about deleted pages, delete the stale
  `.next*/types` entries. `tsconfig.json` can pick up extra `.next-*` includes during a build; restore it
  with `git checkout frontend/tsconfig.json` before committing.

Docker (on the VPS): `git pull && docker compose up --build -d`. The backend entrypoint runs
`alembic upgrade head` and `python -m app.seed` on every start. **Never run `docker compose down -v`**:
it deletes the database volume.

## Rules that must not be broken

- **Visibility is enforced in the backend.** Hiding a button is never the security. The lead scope is:
  - own = assigned SE or CR, or created by the user and unassigned;
  - a G.L, C.O or T.L also sees the leads of everyone below them in the sales chain (see People below);
  - `view_all` sees everything.
  - Reassigning (assign / transfer / shuffle, changing SR or CR) is only for G.L / C.O / T.L and `view_all`
    users (`require_reassign` in `crm/common.py`). Deleted leads stay visible to their assignee.
- **Sessions:** `end_all_sessions` (`app/services/sessions.py`) revokes refresh tokens and bumps
  `users.token_version` (JWT claim `tv`). Call it whenever a password changes or a user is deactivated.
- **Permission matrix:** View All / View / Edit / Delete per permission group. The CRM groups are `crm`, `crm_config`,
  `crm_reports`, `crm_sold`, `crm_import`, `crm_facebook`.
- **Roles:** 9: the 7 from the owner's document (Super Admin, Admin, CRM Admin, CRM User, Sales Executive,
  Team Leader, Customer Representative) plus Group Leader and Coordinator (owner, 2026-12-28; same starting
  permissions as Team Leader). Leads visibility comes from the designation chain, not the role name.
- **SMS and Facebook:** both stay "Not connected yet" until the owner provides credentials. Never fake a sent
  SMS or a received Facebook lead.
- **No demo data.** No demo users, sample projects or campaigns, DEMO labels or "Coming soon" pages.
  The seed removes old sample/non-CRM rows only when nothing references them.
- **Lead stages:** 17 lead stages in the owner's order; lead code prefix `L` (L000001); customer `CUS-`.
- **Times:** business times are naive Asia/Dhaka (`app/core/clock.py`); `created_at` / `call_time` are UTC.
- **Monthly Tracker:** separate product. Do not integrate it. The one exception, approved by the owner: sign-in
  checks passwords in its Supabase project (see below). Never write to Supabase or read its other tables.
- **Sign-in (Supabase):** when `SUPABASE_DB_URL` is set, Job ID + password are checked only in Supabase
  (`public.profiles.employee_id` -> `auth.users.encrypted_password`, bcrypt), read-only, in
  `app/services/supabase_auth.py`. CRM passwords and password reset are then off. A Job ID with no CRM user gets
  one on first sign-in. Supabase `profiles.role` maps to the CRM role (`ROLE_BY_SUPABASE_ROLE` in
  `app/services/supabase_users.py`: ADMIN -> Admin, GL -> Group Leader, CO -> Coordinator, TL -> Team Leader,
  CR -> Customer Representative, EMPLOYEE -> Sales Executive). A new user's designation also comes from it (`LEVEL_BY_SUPABASE_ROLE` in
  `app/services/sales_chain.py`), only while their employee is still "Employee". `python -m app.supabase_import [--apply]` adds every missing Supabase staff member at once
  (dry run without `--apply`); it never changes existing users or imports teams. Supabase unreachable -> 503, no fallback. Roles, permissions and
  all data stay in the CRM database. `ADMIN_JOB_ID` moves the seeded admin from Job ID `ADMIN` to their Supabase
  Job ID. Unset `SUPABASE_DB_URL` -> CRM passwords (tests force it empty in `tests/conftest.py`).

## Other behaviour to know

- **People (Settings -> People, `/settings/users`):** employees and users are one screen and one API
  (`/people`, `app/api/v1/people.py`, permission `user_management`). A person is an employee; a role gives them a
  sign-in account (name, email, status and branch are kept in step). `/settings/employees` redirects here.
- **Sales chain:** designation on the employee: Admin, G.L > C.O > T.L > Employee (`employees.level`). Each person
  may name anyone above their level (`gl_employee_id`, `co_employee_id`, `tl_employee_id`), all optional:
  C.O -> G.L; T.L -> G.L, C.O; Employee -> G.L, C.O, T.L. Picking a T.L fills their C.O / G.L in the form.
  A level change or deactivation drops links that no longer fit. Code: `app/services/sales_chain.py`.
- **Dynamic Assign page (People -> Dynamic Assign, `/settings/users/assign`):** drag a person onto a G.L / C.O / T.L (or tap the
  person, then "Assign here" on touch). `GET /people/board`, `PUT /people/{id}/chain` set only the links; the person
  gets the leader plus the leader's own links, and `cascade_down` makes everyone below them follow. The manual form
  (`PUT /people/{id}`) does not cascade.
- **Groups replace teams:** `sync_groups` builds one `crm_teams` row per active G.L / C.O / T.L with a CRM user;
  members = the leader + everyone below (directly or through someone in between). Called on every People / user /
  employee save, Supabase user creation and the seed. Teams cannot be edited by hand. A lead's `team_id` is the
  nearest group (own, then T.L, C.O, G.L); team filters use membership (`lead_in_team` in `crm/common.py`), so a
  G.L's group finds the T.L groups' leads too. Migration `e8f9a0b1c2d3` turned old team leaders into T.L.
- **My account:** every signed-in user can open `/account` from the profile menu to see their own details (read-only) and upload, change or remove their profile picture (`/auth/me/avatar`). No other account field can be edited by the user.
- **Job ID:** users sign in with the Job ID of their linked employee (case-insensitive) plus password; email is not
  accepted. Every user keeps a linked employee. The seed creates one for any user without it: the admin gets
  `ADMIN_JOB_ID` (default `ADMIN`), others the next `YYYYNNNN`. "Employee code" is called Job ID everywhere.
  Employees also hold experience (years) and a yearly sales target / collection table.
- **Employee JSON import:** `python -m app.employee_import <file> [--apply]` (`-` reads stdin) validates
  mandatory BD mobiles, matches by Job ID and name, adds missing employees and fills only missing
  details on existing ones (job IDs, phones, joining date, department, designation). Dry-run by default.
- **Call-log sync (phone app):** `POST /crm/call-sync/match` (which numbers are leads the user can see) and
  `POST /crm/call-sync` (save calls on the matching lead, source `app`, once per device call id; other numbers are
  ignored). Calls show Connected / Not connected; call reports have Connected and Not connected counts. API doc:
  `docs/call-sync-api.md`, code in `backend/app/api/v1/crm/call_sync.py`.
- **Assigned leads feed (Dashboard):** `GET /crm/leads/assigned` returns every lead that has or had an SE, with
  `updated_since` polling. Deleted, junked and unassigned leads stay listed with `is_active: false`. API doc:
  `docs/assigned-leads-api.md`.
- **Assistant (chat button, bottom-right of every page, `components/crm/AssistantWidget.tsx`):** staff chat answered by Claude (`app/services/assistant.py`). Lookup tools go
  through `lead_scope`. Changes (`assistant_actions.py`) are only proposed; Confirm in the chat sends the
  ordinary CRM request, so endpoint permissions apply. "Not connected yet" until `ANTHROPIC_API_KEY` is set; daily cap per person.
- **Meeting sync (Call Dashboard):** `POST /crm/meetings/sync` upserts 1-200 meetings by `external_id`
  (older `updated_at` skipped, bad rows in `errors`, `deleted: true` hides). The token needs CRM View All + Edit.
  Shown on the Meetings page (sidebar, Sales), the lead's Meetings tab and per user (Settings -> Users).
  API doc: `docs/meeting-sync-api.md`, code in `backend/app/api/v1/crm/meetings.py`.
  The CRM also pulls from the Dashboard (`GET CALL_DASHBOARD_MEETINGS_URL`, `X-API-Key` =
  `CALL_DASHBOARD_API_KEY`) every `CALL_DASHBOARD_FETCH_MINUTES` and on the Refresh button
  (`app/services/meeting_fetch.py`); empty key = off. Never commit the key.
  Indoor/outdoor meetings are written onto leads (`app/services/meeting_leads.py`): unknown customers become
  leads (source Call Dashboard, SE = the meeting's employee), a `meeting` activity is added or updated, and the
  customer stage moves the lead stage (not for cancelled meetings, junk/sold/deleted leads, or a newer CRM change).
- **Sales Activity (Manage, above Junk Leads):** tabs Lead Dials / Lead Exchanges / Junk Leads, pulled from the
  Dashboard's `lead-dials` / `lead-exchanges` / `junk-leads` (same key, same timer as meetings). Exchange fields are
  confirmed; dial and junk fields are still guessed (`FIELDS` in `app/services/sales_activity_fetch.py`). Rows keep
  `raw`, so fix `FIELDS` then `reparse_all`. Doc: `docs/sales-activity-api.md`.
- **Analytics (Manage, after Reports; `crm_reports` view):** `GET /crm/analytics` (`app/api/v1/crm/analytics.py`)
  returns KPIs vs the previous equal period, trend, sources, pipeline health, speed to first touch, visit effect,
  people, yearly targets, call heatmap, meetings and demand, plus plain-sentence insights (`_insights`). Lead numbers
  use the lead scope; calls / visits / meetings use self + led team (everyone with CRM View All). Filters: period,
  team, person. Page: `frontend/src/app/(app)/crm/analytics/page.tsx` (charts in `components/ui/Charts.tsx`).
- **Auto-assign:** runs only when a Facebook inbox row is converted (off by default; empty eligible list = nobody).
  Performance score or, with workload auto-assign on, fewest upcoming follow-ups. Full rules: `docs/auto-assign.md`.
- **Lead import:** the file name can carry the owner and category, `JobID_Category.csv` (e.g. `20260001_Hot.csv`).
  The Job ID matches case-insensitively and every lead goes to that user. Any word after it that matches an active
  lead category (ignoring case, spaces and hyphens) is the category. Precedence: a Category column per row, then the
  file name, then the page default. The preview shows where the category came from.

## UI conventions

- **Design:** navy sidebar (`--color-primary` #12355B) with orange accent (#F97316). The owner rejected a
  light stone/slate restyle ("V1 is better"), so keep this look unless asked.
- **Theme:** light by default; the moon/sun button in the top bar, profile menu and login page switches to dark mode. The choice is saved in `localStorage` (`sunset.theme`); colours come from CSS variables in `app/globals.css`.
- **Left sidebar:** lists Dashboard plus the CRM sections directly, grouped Sales / Marketing / Manage
  (`components/layout/navigation.tsx`). There is no separate "CRM" menu item or CRM tab bar.
  CRM Setup lives inside Settings.
- **Top bar:** live lead search (name, mobile, code) and a "New lead" button (`/crm/leads?new=1`).
- **Copy:** short and plain. No explanatory paragraphs, and nothing that reads as AI-written.
- **Mobile-first:** check at 390px. Touch targets are at least 44px.
- **Branding:** the product name is "Sunset CRM" (never "ERP" in visible text).

## Gotchas already hit

- **Refresh cookie:** it is `Secure` only when the request is HTTPS (`x-forwarded-proto` / URL).
  Override with `COOKIE_SECURE=true|false`.
- **API docs:** Swagger UI at `/api/v1/docs`, ReDoc at `/api/v1/redoc`. On by default in development;
  in production only with `API_DOCS_ENABLED=true`. If `API_DOCS_USERNAME` and `API_DOCS_PASSWORD` are
  both set, the docs paths require HTTP Basic auth; otherwise they are public.
- **Access tokens:** `ACCESS_TOKEN_MINUTES` (default 30) controls the bearer token lifetime;
  `0` issues non-expiring tokens (all logins), for example for a long-running developer integration.
- **`NEXT_PUBLIC_API_URL`:** it is inlined at build time. Server routes use `API_URL=http://backend:8000/api/v1`
  inside Compose.
- **Percentage padding:** it is measured from the parent's width. This once shrank the sidebar logo to 5px;
  size the SVG instead.
- **Scrollbars:** the `scrollbar-width` / `scrollbar-color` properties disable `::-webkit-scrollbar` styles in
  Chrome, so they live only under `@supports not selector(::-webkit-scrollbar)` (Firefox).
- **Supabase URL:** use the Session pooler string; write `@` in the password as `%40`. The first connection from
  Dhaka takes ~4 s, so `SUPABASE_TIMEOUT_SECONDS` defaults to 10.
- **Local `sunset_erp.db`:** stamped at head but missing `crm_lead_stages.funnel_order`, so the seed fails on it.
  For a clean local run use another file, e.g. `DATABASE_URL=sqlite:///./supabase_try.db`.
- **Test databases:** tests use a unique temp DB per process (`tests/conftest.py`). Projects are not seeded;
  tests that need one create "Test Project".

## Git

- **Before committing:** commit only after tests, typecheck, lint and build pass. End commit messages with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Pushing:** push to `origin main` only when the owner says so.
