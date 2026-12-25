# Meeting sync API (Sunset Call Dashboard -> Sunset CRM)

The Call Dashboard sends every employee's meetings (Indoor, Outdoor, Team, MG, Fair) in one
call. The CRM upserts them and shows them on the **Meetings** page, on each lead's
**Meetings** tab, and per employee (Settings -> Users -> Meetings -> View).

Code: `backend/app/api/v1/crm/meetings.py`. Table: `crm_meetings`.

## Endpoint

```
POST https://crm.sunsetgroup.tech/api/v1/crm/meetings/sync
Authorization: Bearer <token>
Content-Type: application/json
```

- **Token:** the same bearer token the Dashboard already uses. The account behind it needs
  **CRM View All and Edit**, because it writes every employee's meetings. Without them: 403
  `meeting_sync_not_allowed`.
- **Batch:** 1 to 200 meetings. More than 200, an empty list or a body without `meetings` -> 422.

## Behaviour

- **Upsert by `external_id`.** A new id creates a meeting; a known id updates it. Re-sending never
  creates a duplicate.
- **Older data is skipped.** If the CRM's stored `updated_at` is the same or newer, the meeting is
  counted in `skipped`.
- **Partial success.** A meeting with a problem goes to `errors`; the others are still saved.
- **Delete.** `deleted: true` hides the meeting in the CRM. A later, older copy cannot bring it back.
- **Times.** `meeting_date`, `start_time`, `end_time` are Dhaka time. `updated_at` should carry an
  offset (`+06:00`); one without an offset is read as Dhaka time. It is stored as UTC.
- **Lenient input.** `external_id` and `job_id` may be sent as numbers. Enum values are not
  case-sensitive. Unknown fields are ignored. Empty strings count as null.

## Request

```json
{
  "meetings": [
    {
      "external_id": "4512",
      "job_id": "20240057",
      "employee_name": "Abu Jafar",
      "meeting_date": "2026-12-25",
      "type": "indoor",
      "title": "Rahim Uddin",
      "start_time": "11:00",
      "end_time": "11:45",
      "duration_min": 45,
      "status": "done",
      "cancel_reason": null,
      "purpose": "tb",
      "customer": {
        "crm_lead_id": "1f0c2a9e-5b7d-4c1e-9a3f-2d8e6b4c7a10",
        "lead_code": "L000097",
        "name": "Rahim Uddin",
        "mobile": "01712345678",
        "stage": "hp"
      },
      "clients": 2,
      "guests": 1,
      "extra_clients": 0,
      "extra_guests": 0,
      "fair_crm_id": null,
      "note": "Wants corner plot",
      "deleted": false,
      "updated_at": "2026-12-25T11:50:00+06:00"
    }
  ]
}
```

| Field | Required | Rules |
| --- | --- | --- |
| `external_id` | yes | Up to 64 characters. Upsert key. |
| `job_id` | yes | Employee Job ID, matched without case. |
| `employee_name` | no | Up to 150. The CRM user's name is used when empty. |
| `meeting_date` | yes | `YYYY-MM-DD`. |
| `type` | yes | `indoor`, `outdoor`, `team`, `mg`, `fair`. |
| `title` | no | Up to 200. |
| `start_time`, `end_time` | no | `HH:MM`, 24-hour. |
| `duration_min` | no | 0 to 10080. Default 0. |
| `status` | yes | `in_progress`, `done`, `cancelled`. |
| `cancel_reason` | no | Up to 255. Kept only when status is `cancelled`. |
| `purpose` | no | `emi`, `tb`, `new_share`, `visit`, `payment_collection`. |
| `customer` | no | Object below, or null (team / MG). |
| `clients`, `guests`, `extra_clients`, `extra_guests` | no | 0 to 10000. Default 0. |
| `fair_crm_id` | no | CRM campaign id. Unknown ids are ignored (the meeting is still saved). |
| `note` | no | Up to 5000. |
| `deleted` | no | Default false. |
| `updated_at` | yes | ISO 8601 time. |

`customer`: `crm_lead_id`, `lead_code`, `name` (up to 150), `mobile`, `stage` (`hp`, `p`, `fup`,
`ni`, `nr`). All optional.

## Matching

1. **Employee:** the CRM user whose linked employee has this Job ID. None -> error `job_id not found`.
2. **Lead:** `customer.crm_lead_id`, then `customer.lead_code`, then `customer.mobile` (normalised;
   matches the lead's mobile or secondary phone, newest lead first). Deleted leads are not matched.
   No match -> a new lead for indoor / outdoor meetings (see below); otherwise saved without a lead.
3. **Fair:** `fair_crm_id` links the meeting to that campaign when it exists.

## Saved onto leads

Indoor and outdoor meetings with a customer are written onto the CRM lead (pushed or pulled alike).
Code: `backend/app/services/meeting_leads.py`.

- **New customer:** a new lead with the customer's name and mobile, source **Call Dashboard**, SE = the
  employee who held the meeting, stage from `customer.stage` (else New Lead). Not created when the mobile is
  invalid or belongs to a deleted lead.
- **Activity:** a `meeting` activity (type, date and time, length, purpose, clients / guests, note) by the
  employee, and Last activity moves to the meeting time. A changed meeting updates the same activity; a
  deleted one removes it.
- **Stage:** `hp` High Potential, `p` Potential, `fup` Follow Up, `ni` Not Interested, `nr` Not
  Received, with a Stage journey entry (reason Call Dashboard). Not for cancelled meetings, and not when the
  lead's stage changed after the meeting's `updated_at`.
- **Never changed:** other lead fields; junk, sold and deleted leads (the meeting is only linked); team,
  MG and fair meetings.

## Response

```json
{
  "received": 120,
  "created": 100,
  "updated": 17,
  "skipped": 2,
  "leads_created": 9,
  "leads_updated": 40,
  "errors": [{ "external_id": "4512", "error": "job_id not found" }]
}
```

Validation problems name the field, e.g. `"type: Input should be 'indoor', 'outdoor', 'team', 'mg' or 'fair'"`.
A meeting without an `external_id` is reported with `"external_id": null`.

| Status | Meaning |
| --- | --- |
| 200 | Batch processed, even if some meetings are in `errors`. |
| 401 | Token missing, wrong or expired. |
| 403 | Token valid but the account lacks CRM View All + Edit. |
| 422 | Body shape wrong, or not 1 to 200 meetings. |
| 500 | Server error. Send the batch again later; upsert prevents duplicates. |

## Pull from the Call Dashboard (CRM fetches)

The CRM can also fetch meetings itself. Code: `backend/app/services/meeting_fetch.py`.

```
GET https://callapi.sunsetgroupbd.com/api/v1/integrations/meetings?date_from=&date_to=&updated_since=&page=&page_size=500
X-API-Key: <key>
```

- **Settings** (VPS `.env`): `CALL_DASHBOARD_API_KEY` (empty = off), `CALL_DASHBOARD_MEETINGS_URL`,
  `CALL_DASHBOARD_FETCH_MINUTES` (default 2). Restart the backend after changing them.
- **When:** every `CALL_DASHBOARD_FETCH_MINUTES` in the background, and when anyone presses **Refresh** on
  the Meetings page (at most once per 15 seconds).
- **Response:** a list of meetings, or an object with the list under `meetings`, `items`, `data` or
  `results`. Each meeting uses the fields above. Paging follows `next` / `next_url` / `links.next`,
  `next_cursor`, or `page` + `total_pages`.
- **Date windows:** the Dashboard filters by meeting date (default last 30 days, at most 366 days per
  request). The first pull reads every date from `CALL_DASHBOARD_HISTORY_FROM` (default 2024-01-01) to a year
  ahead; later pulls read a year either side of today.
- **Changes only:** after the first pull, `updated_since` is the newest `updated_at` seen, minus 10 minutes.
  Paging follows `page` / `page_size` / `total`.
- **Saving:** the same upsert as the push API (no duplicates, older copies skipped, deletes hidden).
- **Status:** `GET /api/v1/crm/meetings/fetch-status`; `POST /api/v1/crm/meetings/fetch` fetches now. The
  Meetings page shows the last fetch time or the error (for example the address cannot be found or the key is
  refused).

## Reading meetings

`GET /api/v1/crm/meetings` (CRM View). Filters: `date_from`, `date_to`, `job_id` (employee Job ID, not
case-sensitive), `user_id`, `type`, `status`,
`purpose`, `lead_id`, `search` (customer, mobile, lead code, employee, Job ID), `page`, `page_size`
(max 200). Returns `items`, `total`, `page`, `page_size` and `summary` (counts per status, total
minutes, clients and guests; cancelled meetings are left out of the minutes and people totals).

Who sees what: your own meetings, meetings with leads you can see, your team's meetings when you
lead an active team, or everything with CRM View All. Deleted meetings never show.
