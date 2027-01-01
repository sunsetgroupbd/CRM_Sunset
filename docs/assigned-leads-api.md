# Assigned leads API

Every lead assigned to a sales executive, old imported leads included.

```
GET https://crm.sunsetgroup.tech/api/v1/crm/leads/assigned
Authorization: Bearer <access_token>
```

Same login and token as `/crm/leads/new-assignment` (`POST /api/v1/auth/login` with `job_id` and `password`).
The account needs CRM **View All** to receive every lead. Without it, only the leads that account can see are returned.

## Parameters

| Name | Default | Notes |
| --- | --- | --- |
| `page` | 1 | |
| `page_size` | 200 | 1 to 200 |
| `updated_since` | none | ISO datetime. Only leads changed after it. `Z` or an offset is accepted (encode `+` as `%2B`); without one it is read as UTC. |

Oldest first, by `lead_date`.

## How to sync

1. Load everything: no `updated_since`, read pages until you have `total` rows.
2. Keep `server_time` from page 1.
3. Every few minutes, call with `updated_since` = the last `server_time` **minus 10 minutes**, reading all pages.
4. Insert or update by `id`. The overlap repeats some rows; it covers changes that were still being saved.
5. Hide a lead when `is_active` is `false`.

## Removed leads

Removed leads stay in the response, including in `updated_since` results, with a new `updated_at`.

| What happened | `is_active` | `deleted` |
| --- | --- | --- |
| Deleted | false | true |
| Executive removed | false | false |
| Moved to junk (`status` = `junk`) | false | false |
| Restored or assigned again | true | false |

Leads are never erased from the database, so there is no separate deleted-leads endpoint.
Leads that never had an executive are not listed.

## Fields

| Field | Notes |
| --- | --- |
| `id`, `lead_code` | |
| `name`, `mobile` | |
| `source_name` | May be `null` |
| `category_name` | Hot / Warm / Cold. May be `null` |
| `stage_name` | May be `null` |
| `assigned_sr_job_id`, `assigned_sr_name` | `null` once the executive is removed |
| `lead_date` | The lead's own date (`YYYY-MM-DD`) |
| `updated_at` | UTC |
| `campaign_id`, `project_name`, `area_name` | As in new-assignment. May be `null` |
| `status` | `active`, `converted` or `junk` |
| `deleted`, `is_active` | See above |

Renaming an executive, project or area does not change the lead's `updated_at`.

## Source and stage values

Each response carries the current lists in `source_names` and `stage_names`. Admins can edit them in CRM Setup.

**Sources:** Facebook, Lead Fair, Personal, Walk-in, Phone Call, Website, Referral, Call Dashboard

**Stages:** New Assignment, New Lead, Not Interested, Not Received, Cancel, Hold, EMI, Booking, Token,
High Potential, Potential, Follow Up, EXCHANGE, Sold, Interested, Token Lead, Registration & Handover

| Your term | CRM value |
| --- | --- |
| FB | source `Facebook` |
| Fair | source `Lead Fair` |
| Reference | source `Referral` |
| Cold | category `Cold` (not a source) |
| HP | stage `High Potential` |
| P | stage `Potential` |
| FUP | stage `Follow Up` |
| NI | stage `Not Interested` |

## Sample response

Made-up data. `source_names` and `stage_names` are shortened here.

```json
{
  "items": [
    {
      "id": "d9ebde2f-6eb6-4fa1-85ef-d227e11eedb5",
      "lead_code": "L000001",
      "name": "Sample Customer",
      "mobile": "01700000001",
      "source_name": "Lead Fair",
      "category_name": "Cold",
      "stage_name": "High Potential",
      "assigned_sr_job_id": "20270001",
      "assigned_sr_name": "Sample Executive",
      "lead_date": "2025-03-14",
      "campaign_id": null,
      "project_name": null,
      "area_name": "Uttara",
      "status": "active",
      "updated_at": "2027-01-01T05:48:12.643453Z",
      "deleted": false,
      "is_active": true
    },
    {
      "id": "15528a2c-80ba-4ef6-9881-cb57fd589c5f",
      "lead_code": "L000002",
      "name": "Removed Customer",
      "mobile": "01700000002",
      "source_name": null,
      "category_name": null,
      "stage_name": "New Lead",
      "assigned_sr_job_id": "20270001",
      "assigned_sr_name": "Sample Executive",
      "lead_date": "2025-06-01",
      "campaign_id": null,
      "project_name": null,
      "area_name": null,
      "status": "active",
      "updated_at": "2027-01-01T05:48:12.737364Z",
      "deleted": true,
      "is_active": false
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 200,
  "server_time": "2027-01-01T05:48:12.745053Z",
  "source_names": ["Facebook", "Lead Fair", "Personal"],
  "stage_names": ["New Assignment", "New Lead", "Not Interested"]
}
```
