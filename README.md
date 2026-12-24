# Sunset CRM

A single-company real-estate CRM for **Sunset Group**: authentication, permissions,
approvals, settings and audit history, plus the CRM module (leads, follow-ups, visits,
customers, imports, reports, and in-app follow-up reminders and summaries). The
Dashboard shows live CRM data. Later modules (Project, Inventory, Accounts, Billing,
HRM) are not in the navigation until they are built.

## Stack

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 15 (App Router), TypeScript, Tailwind CSS, lucide-react |
| Backend | FastAPI, Python 3.12, SQLAlchemy 2, Alembic, Pydantic v2 |
| Database | SQLite for local development, PostgreSQL for production |
| Auth | Job ID + password; JWT access tokens + rotating hashed refresh tokens; bcrypt passwords; optional read-only Supabase sign-in check |

## Repository layout

```
Sunset_CRM/
├── backend/                 FastAPI application, models, routers, seed, tests
│   ├── alembic/             Alembic migrations (upgrade with `alembic upgrade head`)
│   ├── app/
│   │   ├── api/v1/          Auth, organization, employees, users, roles, approvals,
│   │   │                    settings, notifications/audit/files, and CRM routers
│   │   ├── core/            Config, database, security, permissions, audit,
│   │   │                    numbering, clock, errors
│   │   ├── models/          Core, CRM and supporting tables
│   │   ├── schemas/         Pydantic request/response contracts
│   │   └── services/        Approval and numbering, CRM follow-up, reminders,
│   │                        assignment, workload, imports and auth helpers
│   └── tests/               Pytest API and service tests
├── frontend/                Next.js application
│   └── src/
│       ├── app/             Login, dashboard, CRM, settings and auth routes
│       ├── components/      UI primitives, layout, CRM/settings screens, brand mark
│       └── lib/             API client, formatters, notification links, types
├── docs/                    Design docs, prompt, generated reference schema
├── docker-compose.yml       PostgreSQL + backend + frontend
└── .env.compose.example     Compose environment template
```

## Run locally with SQLite

### 1. Backend

```bash
cd backend
python -m venv .venv

# Windows
.\.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
copy .env.example .env        # Windows (or: cp .env.example .env)
```

Edit `backend/.env` and set at least:

```dotenv
DATABASE_URL=sqlite:///./sunset_erp.db
JWT_SECRET=<a long random string>
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=<your own local password>
ADMIN_NAME=System Administrator
```

Then create the schema, seed it, and start the API:

```bash
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

- API: <http://localhost:8000/api/v1>
- Interactive docs: <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>

The seed is idempotent. It creates the permission groups, built-in roles,
default matrix, modules, settings, document sequences, approval workflows,
SMS/print templates, and the single admin user from `ADMIN_EMAIL` /
`ADMIN_PASSWORD`. No password is hardcoded.

### 2. Frontend

```bash
cd frontend
npm install
copy .env.local.example .env.local    # Windows (or: cp .env.local.example .env.local)
npm run dev
```

Open <http://localhost:3000> and sign in with the admin credentials you put in
`backend/.env`.

The browser calls `NEXT_PUBLIC_API_URL`. The Next.js route handlers under
`src/app/api/auth/*` read `API_URL` (falling back to `NEXT_PUBLIC_API_URL`) so
they can reach the backend inside Docker.

## Tests and checks

```bash
# Backend
cd backend
.\.venv\Scripts\python.exe -m pytest

# Frontend
cd frontend
npx tsc --noEmit
npm run lint
npm run build
```

## Run in production with PostgreSQL (Docker Compose)

```bash
copy .env.compose.example .env     # Windows (or: cp .env.compose.example .env)
# Edit .env: set POSTGRES_PASSWORD, JWT_SECRET, ADMIN_PASSWORD and real URLs.

docker compose up --build -d
docker compose logs -f backend
```

| Service | Host port | Inside Docker |
| --- | --- | --- |
| Frontend (Next.js) | **3003** → <http://SERVER:3003> | 3000 |
| Backend (FastAPI) | **8003** → <http://SERVER:8003/api/v1> | 8000 |
| PostgreSQL 16 | not published (backend reaches it as `db:5432`) | 5432 |

- Change host ports with `FRONTEND_HOST_PORT` / `BACKEND_HOST_PORT` in `.env`.
- Set `BIND_HOST=127.0.0.1` when Nginx/Caddy on the VPS proxies to the app.
- To reach Postgres from the VPS itself (backups, `psql`), uncomment the `db`
  `ports` block; it binds to `127.0.0.1:${DB_HOST_PORT:-5433}` only.
- PostgreSQL data and uploads are kept in named volumes (`db_data`, `uploads`).
  Never run `docker compose down -v` in production; it deletes them.
- On the VPS set `NEXT_PUBLIC_API_URL=http://SERVER_IP:8003/api/v1` (or your
  HTTPS API domain) and `CORS_ORIGINS=http://SERVER_IP:3003` (or the frontend
  domain) in `.env` **before** `docker compose up --build`.

The backend image runs `alembic upgrade head` and the idempotent seed before
starting Uvicorn. For a real deployment, put both services behind HTTPS, set
`CORS_ORIGINS` to the public frontend origin, and set `NEXT_PUBLIC_API_URL` to
the public API URL **at build time** (it is inlined into the browser bundle).

## CRM (Step 2)

The CRM module covers configuration masters, leads, the follow-up workspace, visits,
junk, customers, Excel and CSV-fair import, lead export, an SMS queue, a Facebook lead inbox, a dashboard
and 14 reports. SMS sending and live Facebook sync are **not connected yet** (see below).

### Set up

```bash
cd backend
.\.venv\Scripts\python.exe -m alembic upgrade head      # CRM and other tables
.\.venv\Scripts\python.exe -m app.seed                   # masters, 17 stages, statuses + mappings, roles (safe to repeat)
```

If a local database was created from an older draft schema, use a fresh database file (for example
`DATABASE_URL=sqlite:///./sunset_crm.db`) or recreate `sunset_erp.db*` before running the two commands above.

### Main screens

The sidebar lists Dashboard and the CRM sections directly, grouped Sales / Marketing / Manage:
Dashboard (`/crm`), Leads and lead detail (`/crm/leads`), Follow-ups queue, Visits (list + calendar),
Customers, Junk Leads, Transfers (history), Import (Excel and CSV fair), SMS Queue, Facebook Inbox,
Reports (14) and CRM Settings (masters, stages, statuses, teams, auto-assign). Dashboard cards link to
the lead list with filters, for example `/crm/leads?status=converted`, `?lead_type=sold`,
`?stage_id=...` and `?new=1` (opens the new-lead form).

### Follow-up reminders

The notification bell (polled every 60 seconds) and **Settings → Notifications** show in-app follow-up
reminders. No SMS, email or push messages are sent.

- **Personal reminders:** one per scheduled follow-up, 15 minutes before `next_activity_at`; if the first
  poll happens after the due time, the reminder uses overdue wording. The owner is the next assignee,
  otherwise the assigned SE, assigned CR, or creator of an unassigned lead — only if that user is active,
  has CRM view permission and can see the lead. Clicking opens the lead.
- **Daily summaries:** CRM `view_all` users and active team leaders get one scoped summary per local day
  after 09:00 Asia/Dhaka, showing due today, overdue, unassigned and the top 3 overdue employees
  (`+N more`). Team leaders see only their own/team leads and get the title
  `Team follow-up summary — 24 Dec`. Clicking opens the Follow-up queue on Overdue when there is overdue
  work, otherwise Due today.
- **Cleanup:** unread personal reminders are cleared when the schedule, owner, lead status, assignment or
  visit changes (reschedule, stop, completion, junk, conversion, delete, transfer, sale).
- **Rollout safety:** reminders only start for schedules due after reminder activation, so pre-existing
  overdue leads are not sent in a burst; they still appear in the Follow-up queue and daily summaries.
- **Private and idempotent:** notifications are visible only to their user, and repeated polls never create
  duplicates.

### API overview

CRM routes are under `/api/v1/crm/...`; notifications are under `/api/v1/notifications`.

| Area | Endpoints |
| --- | --- |
| Config | `GET /lookups`, `/config/{entity}` CRUD, `/teams` CRUD, `PUT /settings/{key}` |
| Leads | `/leads` list/create, `/leads/{id}` get/update/delete, `/stage`, `/follow-ups`, `/junk`, `/restore`, `/undelete`, `/sold`, `/convert`, `/requirements`, `/notes`, `/leads/check-mobile`, `/leads/export` |
| Bulk | `/leads/bulk/assign`, `/transfer`, `/shuffle` (with `dry_run` preview), `/junk`, `/delete`, `/convert` |
| Queue and history | `/follow-ups/queue`, `/transfers`, `/call-logs` |
| Visits | `/visits`, `/visits/summary`, `/visits/calendar`, `/visits/{id}/complete`, `/cancel`, `/missed` |
| Customers | `/customers` |
| Import | `/imports/template`, `/imports/leads(/preview)`, `/imports/fair(/preview)`, `/imports/history`, `/imports/{job}/errors(.xlsx)` |
| SMS | `/sms/templates`, `/sms/preview`, `/sms/send` (queues as `disabled`), `/sms/logs` |
| Facebook | `/facebook/webhook`, `/facebook/inbox` (+ convert, transfer, delete, test) |
| Dashboard and reports | `/dashboard`, `/dashboard/calendar`, `/reports`, `/reports/{slug}`, `/reports/{slug}/export?format=xlsx` or `pdf` |
| Notifications | `/api/v1/notifications` (`?unread_only=&notification_type=`), `/notifications/unread-count`, `POST /notifications/{id}/read`, `POST /notifications/read-all` |

Visibility is enforced in the backend for every list and detail call: Sales Executive and CRM User see
their assigned leads, a Team Leader sees the team plus their own, a Customer Representative sees leads
assigned to them as CR, and CRM Admin / Admin / Super Admin see everything. Another user's lead id returns 404.
Every create, update, delete, assignment, import and export writes an audit-log row.

### Turning on the disabled integrations later

**Facebook lead intake** (disabled until credentials exist):
1. In **Settings, Integrations**, open `facebook` and save the `verify_token` and the `app_secret`
   (both are stored encrypted; set `INTEGRATION_ENCRYPTION_KEY` first in production).
2. In the Meta developer console, set the webhook URL to `https://<your-api-host>/api/v1/crm/facebook/webhook`
   and use the same verify token. Meta signs each delivery with `X-Hub-Signature-256`; the endpoint checks it.
3. In **CRM Settings, Campaigns**, enter each lead form's **Facebook Form ID** so leads map to a campaign.
4. Native Meta notifications only carry a lead id. The next step is a Graph API fetch (page access token)
   that reads the lead details and calls the existing inbox intake (`ingest_leads` in `crm/facebook.py`).
   Until then they are logged as "Graph API not connected" and no lead is invented. The labelled
   **TEST** button in the inbox lets reviewers practise the review flow.
5. Auto-assign is OFF by default: turn it on and pick eligible users in CRM Settings.

**SMS gateway** (disabled): confirming a send creates `MessageLog` rows with status `disabled` and the message
"SMS gateway is not connected yet. Messages are saved in the queue and will not be sent." To enable, add a
gateway adapter (a small module that reads `MessageLog` rows where `channel='sms'` and `status='disabled'`,
calls the provider, then sets `sent` or `failed` with the provider response), store its credentials in
Settings, Integrations, and run it from a background job. Templates, recipient selection, segment counting
and history already work.

## Authentication and permissions

- Users sign in with the Job ID of their linked employee (case-insensitive) and password; email is not
  accepted. Every user has a linked employee (the seed creates one when missing).
- When `SUPABASE_DB_URL` is set, Job ID + password are checked read-only against the Monthly Tracker's
  Supabase project; unreachable Supabase returns 503 with no fallback. Roles, permissions and all CRM data
  stay in the CRM database.
- Access tokens expire after `ACCESS_TOKEN_MINUTES`; refresh tokens rotate on
  every use and only their SHA-256 hash is stored.
- Five failed sign-ins lock the account for `LOGIN_LOCK_MINUTES`.
- Forgot/reset flows store only a token hash and never reveal whether an email
  exists.
- Permissions are `view_all`, `view`, `edit` and `delete` per module group.
  `view_all` widens a list to every record; otherwise scoped records are limited
  to the signed-in user (own branch/employee/creator where applicable).
- `Super Admin` bypasses the matrix. Other roles use the seeded or edited matrix.
- Every mutating endpoint writes an audit log entry. Passwords and secrets are
  never written to the log.
- Integration credentials are encrypted at rest; the API returns only
  `masked_hint` values and “Not connected yet” states.

## Approvals and document numbers

- A workflow has ordered layers; each layer names a role or a specific user.
- A workflow with no layers auto-approves.
- Super Admin may act on any pending layer; other users must match the exact
  approver user or role.
- Submitting, approving and rejecting are recorded with full history.
- The document-number service produces values equivalent to the PostgreSQL
  numbering function inside the application transaction, so it works on both
  SQLite and PostgreSQL.

## Notes about the reference SQL

`docs/sunset-erp-phase0-schema.sql` was referenced in the brief but was not
present in the workspace. The Phase 0 schema was reconstructed from the design
document, then generated back to PostgreSQL reference SQL at
`docs/sunset-erp-phase0-schema.generated.sql` so the intended production shape
is reviewable. The runtime schema is owned by SQLAlchemy and the Alembic
migrations.

## Brand

The Sunset Group logo (sun, towers, palm, birds and wave) is
`frontend/public/brand/sunset-group-emblem.png`, shown via
`frontend/src/components/brand/LogoMark.tsx`. The favicon is
`frontend/src/app/icon.png`.

## Current deliverables

Implemented: Job ID authentication (with optional Supabase check), login/refresh/logout/forgot/reset,
current user, branches, departments, designations, employees, users, roles and permission matrix,
approval workflows and requests, modules, financial years, settings, SMS/print templates, encrypted
integrations, notifications with follow-up reminders and daily summaries, audit logs, attachments,
import-job history, and the dashboard. The CRM module includes leads, follow-ups, visits, customers,
Excel and CSV-fair import, exports, SMS queue, Facebook inbox, 14 reports, workload/auto-assign tools
and call-log sync.

Deliberately out of scope: Project, Inventory, Requisition, Accounts, Billing and HRM screens/APIs,
attendance, Monthly Tracker integration (except the approved Supabase sign-in check), live
SMS/Facebook delivery, and property inventory.
