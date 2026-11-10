# Driver app → Fleet Manager: integration guide

This guide is for the developer of the Android driver app. The app sends trips, fuel fills, documents
and checklists to **Supabase**. Fleet Manager (desktop) downloads them automatically, every 2 minutes
by default, and creates the matching records.

## 1. Setup (once)

1. Create a Supabase project (or reuse the company's).
2. Run [`supabase/mobile_schema.sql`](../supabase/mobile_schema.sql) in the SQL editor. It creates the
   `mobile_submissions` table, the private `fleet-uploads` storage bucket, and the row-level security rules.
3. Create one Supabase Auth user per driver. Use the **same email** that is on the driver's record in
   Fleet Manager (Drivers › Email).
4. Create one **office** user for Fleet Manager and give it the office role (SQL is in the script header).
   Enter its details in Fleet Manager › Settings › Mobile app.

The Android app only needs the **project URL** and the **anon / publishable key**. Never put the
service-role key in the app.

## 2. How the app submits

1. Sign in the driver with Supabase Auth (email + password).
2. Upload each photo or scan to Storage bucket `fleet-uploads` at path `<auth.uid()>/<unique-name>.<ext>`.
   The first folder **must** be the driver's user id; the storage policy rejects anything else.
3. Insert **one row** into `public.mobile_submissions`:

| column | value |
|---|---|
| `kind` | `trip`, `fuel`, `document` or `checklist` |
| `vehicle_reg` | registration as in Fleet Manager, e.g. `ABC 1234` (spaces and case are ignored) |
| `driver_name` | optional display name |
| `payload` | JSON object, see below |
| `attachments` | JSON array of `{ "path", "filename", "doc_type", "title" }` for the files from step 2 |

Do not set `id`, `submitted_by`, `driver_email`, `status` or `created_at`; the database fills them in.

4. Show the result to the driver. After import, the office app sets `status` to `imported` or `rejected` with
   a human-readable `import_note` (e.g. "unknown vehicle 'ABX 1234'"). Drivers can read their own rows,
   so a "My submissions" screen can poll or subscribe with Realtime.

## 3. Payloads

Dates are `YYYY-MM-DD`; numbers are plain JSON numbers.

### `trip`: a trip sheet, optionally closing a dispatch
```json
{
  "date": "2026-11-12",
  "dispatch_ref": "DSP-261112-0730",
  "start_odometer": 91280,
  "end_odometer": 91740,
  "fuel_litres": 92.5,
  "fuel_cost": 158.20,
  "stops": 3,
  "notes": "Delayed 40 min at Kasumbalesa",
  "completed": true
}
```
With `completed: true` and a known `dispatch_ref`, the dispatch is marked **Completed**. Attach the signed
delivery note with `doc_type: "Delivery note / POD"` and it is filed on the dispatch.

### `fuel`: a fuel fill (attach the receipt!)
```json
{ "date": "2026-11-12", "litres": 210.0, "cost": 357.00, "odometer": 91512, "station": "Total Likasi" }
```
Attach the receipt photo with `doc_type: "Fuel receipt (POP)"`. Fills without one are imported but flagged
**POP missing** in the office.

### `document`: licence, ID, permit, any paperwork
```json
{ "entity": "driver", "doc_type": "Driver licence", "title": "Licence renewal 2026", "expiry_date": "2031-11-01" }
```
`entity` is `driver` (the signed-in driver) or `vehicle` (needs `vehicle_reg`). At least one attachment is required.

### `checklist`: pre-dispatch tick list
```json
{
  "dispatch_ref": "DSP-261112-0730",
  "items": [
    { "item": "Tyres, wheels & spare wheel", "status": "ok" },
    { "item": "Service brakes & parking brake", "status": "defect", "note": "Handbrake weak" }
  ]
}
```
`status` is `ok`, `defect` or `na`. Item names must match the wording in Fleet Manager's checklist
(see `VEHICLE_INSPECTION_CHECKS` and `OPERATIONAL_CHECKS` in `fleet_manager/ui/pre_dispatch.py`).

### Allowed `doc_type` values
`Driver licence`, `ID / passport`, `Medical certificate`, `Training certificate`, `Credentials / permit`,
`Vehicle licence`, `Insurance`, `Certificate of fitness`, `Fuel receipt (POP)`, `Delivery note / POD`,
`Waybill / invoice`, `Pre-dispatch checklist`, `Trip sheet`, `Receipt`, `Incident report`, `Other`.

## 4. Rejections

A submission is rejected (and stays visible to the driver with the reason) when the vehicle registration
or driver email is not known to Fleet Manager, a required value is invalid (e.g. end odometer below start),
or a `document` has no file. Fix the data and submit again as a new row.
