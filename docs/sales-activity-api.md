# Sales activity (from the Call Dashboard)

The CRM pulls two read-only feeds from the Sunset Call Dashboard and shows them on **Sales Activity**
(sidebar, Manage). Code: `backend/app/services/sales_activity_fetch.py`, `backend/app/api/v1/crm/sales_activity.py`.

## Source

```
GET https://callapi.sunsetgroupbd.com/api/v1/integrations/lead-exchanges   every time a lead moved between employees
GET https://callapi.sunsetgroupbd.com/api/v1/integrations/lead-dials       every dial on a lead from the CRM (also after it left New Assignment)
GET https://callapi.sunsetgroupbd.com/api/v1/integrations/junk-leads       leads marked junk, waiting or given out
X-API-Key: <CALL_DASHBOARD_API_KEY>
```

- Same base address and key as the meeting feed (the base is taken from `CALL_DASHBOARD_MEETINGS_URL`).
- Query: `date_from`, `date_to` (at most 366 days), `updated_since`, `page`, `page_size` (500).
- Answer: `{"items": [...], "total", "page", "page_size"}`.
- **When:** with the meeting fetch, every `CALL_DASHBOARD_FETCH_MINUTES`, and on the page's **Refresh**.
  The first pull reads from `CALL_DASHBOARD_HISTORY_FROM`; later pulls ask only for changes.

## Fields

Real exchange row (Dec 2026):

```json
{"id": 1, "crm_lead_id": "124f...", "crm_lead_code": "L000097", "kind": "team",
 "from_job_id": "20240057", "to_job_id": "20240064", "by_admin_job_id": null, "at": "2026-12-26T19:48:44+00:00"}
```

Exchange `kind` `team`: the lead moved because it was not dialed in time (14 hours for the first holder,
24 hours after a move).

Dial and junk rows have not been seen yet. Each field is read from the first of several likely names
(`FIELDS` in `sales_activity_fetch.py`), for example:

| CRM field | Names tried |
| --- | --- |
| id | `external_id`, `id`, `uuid`, ... |
| lead | `crm_lead_id`, `lead_code`, then `mobile` |
| exchange from / to | `from_job_id` / `to_job_id` (or `from.job_id` / `to.job_id`), names likewise |
| dial caller | `job_id`, `caller_job_id`, `caller.job_id`, ... |
| time | `exchanged_at` / `dialed_at`, `called_at`, ..., `created_at` |
| dial result | `connected` (true/false), else `result` / `status` words, else duration > 0 |
| duration | `duration_sec`, `duration` (seconds or `mm:ss`) |
| by admin | `by_admin_job_id`, `given_by_job_id`, ... |
| junk status / holder | `status` (waiting / given); holder `holder_job_id`, `to_job_id`, ...; marked by `from_job_id`, `junked_by_job_id` |
| reason / note | `reason`, `note`, `remarks` |

Every row is also stored whole in `raw`. After changing `FIELDS`, re-read stored rows without fetching:

```bash
docker compose exec backend python -c "from app.core.database import SessionLocal; from app.services.sales_activity_fetch import reparse_all; print(reparse_all(SessionLocal()))"
```

## Saving and visibility

- Upserted by (kind, id): a row sent again unchanged is skipped; a changed row updates; `deleted: true` hides.
- A row deleted in the CRM is emptied and hidden for good: later fetches skip it. Nothing changes on the Dashboard.
- Linked to the CRM lead by `crm_lead_id`, lead code, or mobile; employees by Job ID.
- Visible like leads: your own rows (you dialled, received or gave the lead), your team's if you lead an
  active team, rows on leads you can see, or everything with CRM View All.

## CRM endpoints

- `GET /api/v1/crm/sales-activity?kind=dial|exchange|junk` with `date_from`, `date_to`, `job_id`,
  `connected` (dials), `search`, `page`, `page_size`. Returns items plus
  `summary` (`total`, `connected`, `not_connected`).
- `POST /api/v1/crm/sales-activity/delete` (CRM Delete permission): `{"kind", "ids": [...]}` (up to 200), or
  `{"kind", "all": true}` with the list filters.
- `GET /api/v1/crm/sales-activity/fetch-status`; `POST /api/v1/crm/sales-activity/fetch` (fetch now).
