# Fleet Manager Pro

Desktop fleet operations system (PySide6) for dispatch, vehicles, drivers, compliance, documents and
costing. It runs on a **local database file** or a shared **PostgreSQL / Supabase server**, and imports
trips, fuel receipts and documents sent from the **driver Android app**.

## Run

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m fleet_manager
```

Requires Python 3.11 or newer. On first start you create the company name and the administrator account.

Try it with sample data in a separate file:

```powershell
$env:FLEET_DB = "$HOME\fleet_demo.db"; python -m fleet_manager --demo
```

Forgotten admin password: `python -m fleet_manager --reset-password USERNAME` (asks for the new password).

## What's in it

| Area | Highlights |
|---|---|
| **Sign-in & users** | Accounts with salted PBKDF2 password hashes; **Admin** and **Controller** roles; 30 s lockout after 5 failed attempts. The signed-in user's name is recorded on checks, updates and documents, and printed on forms and reports. |
| **Company profile** | Name, registration line, address, contacts and logo, shown on every printed report and form. |
| **Dispatches** | Dispatch form with **multiple load lines** (product, details, unit of measure, quantity, tonnage), capacity check, costing, attached documents. **Start trip** / **Complete trip** buttons; completing records end odometer, fuel and proof of delivery, writes the trip sheet and updates the vehicle. Printable **dispatch note** with signatures. |
| **Pre-dispatch checks** | Compact **tick-box** checklist (OK / Defect + note), saved and signed as you tick, "Tick all OK" per section, one-page printable form (filled or blank) with handover signatures. |
| **Documents** | One store for driver licences, IDs, credentials, medicals, vehicle licences, insurance, COF, fuel receipts, delivery notes, waybills, checklists. Linked to a driver, vehicle, dispatch, fuel fill or trip; expiry dates feed the reminders. Files live **inside the database**, so every connected computer sees them. |
| **Fuel** | Every fuel fill entered in the office **requires a receipt (POP)** upload. Fills from the app without one are flagged *Missing*. |
| **Vehicles** | Fleet list with status, live tracking, update log, documents and settings per vehicle. |
| **Live tracking** | Wialon, Traccar or Samsara (one primary, others optional), synced in the background. |
| **Reports** | KPI, costing, fuel, mileage, compliance and more; print preview with letterhead, PDF and CSV. |

## Database: local or server

**Settings › Database** (or **Change database…** on the sign-in screen):

- **Local file**: one computer, no setup.
- **PostgreSQL server**: Supabase, any cloud PostgreSQL, or an office server. Several users and offices
  share the same data and can work remotely. Tables are created automatically.
  - For Supabase use *Project Settings › Database › Connection parameters* (the Session pooler host if
    your network has no IPv6) and keep schema **`fleet`** so the tables are not exposed through Supabase's
    public web API.
  - **Copy current data here…** moves an existing local database to the server.

Connection settings are saved per Windows user in `%USERPROFILE%\.fleet_manager\connection.json`
(including the password, so protect the account). `FLEET_PG_DSN` / `FLEET_PG_SCHEMA` or `FLEET_DB`
environment variables override them.

## Driver app (Android → Supabase → Fleet Manager)

Drivers submit trip sheets, fuel fills with receipt photos, documents and checklists from the app. They
land in Supabase and Fleet Manager imports them automatically (every 2 minutes by default), creating
the trip sheets, fuel fills and documents, closing dispatches, and reporting each result back to the app.

1. Run [`supabase/mobile_schema.sql`](supabase/mobile_schema.sql) in the Supabase SQL editor.
2. Give each driver a Supabase login with the **same email** as on their driver record.
3. Create an office login with the `office` role and enter it under **Settings › Mobile app**.
4. Hand [`docs/MOBILE_APP_API.md`](docs/MOBILE_APP_API.md) to the app developer: payload formats,
   storage paths and rejection rules.

## Live tracking

Under **Settings › Tracking services**:

| Service | What you need |
|---|---|
| Wialon (Gurtam): Hosting or Wialon Local | Access token (and your server URL for Wialon Local) |
| Traccar: self-hosted or cloud | Server URL plus an API token, or a username and password |
| Samsara | API token with read access to vehicles (EU accounts: `https://api.eu.samsara.com`) |
| Demo simulator | Nothing; moves active vehicles so you can try the app |

Devices are matched to vehicles by tracker ID (IMEI / device ID) or by registration in the device name;
unmatched devices can be linked by hand. Another service (Cartrack, MiX, Geotab...) is one `Provider`
subclass in `fleet_manager/tracking/providers.py`.

Keyboard: `F5` refresh, `Ctrl+P` print, `Ctrl+1`..`Ctrl+9` jump to a page.

## Modules

- `config.py`: thresholds, document types, schema (written once, translated for PostgreSQL), theme
- `database.py`: SQLite / PostgreSQL access, migrations, `copy_database`
- `connection.py`: which database this computer uses
- `auth.py`: users, roles, password hashing
- `documents.py`: document store
- `mobile.py`: Supabase client and driver-app import
- `analytics.py`, `report_data.py`: KPIs, costing, compliance, reminders, reports
- `tracking/`: GPS service clients and device-to-vehicle sync
- `ui/`: `main_window` (shell), `login`, `admin` (company, users), `connection`, `dispatch`, `pre_dispatch`,
  `documents`, `vehicles`, `gps`, `integrations`, `mobile`, `dashboard`, `reports`, `printing`, `common`
