# Fleet Manager Pro

Developed by **Regards Pvt Ltd**. Developer: **Stanley Mutocho**. See [CHANGELOG.md](CHANGELOG.md) for what
changed in each version.

Fleet operations for dispatch, vehicles, drivers, compliance, documents and costing:

- **Windows app** (PySide6): the full system, on a **local database file** or a shared
  **PostgreSQL / Supabase server**.
- **Android office / management app** (Kotlin, Jetpack Compose): dispatches with load lines, Start / Complete
  trip, tick-box checklists with the driver's countersign, fuel with receipt photos, documents, **reports** (fleet
  summary, truck analysis, monthly summary, driver behaviour) and **adding or editing trucks and drivers**, on the
  same Supabase data.
- **Driver app import**: trips, fuel receipts and documents sent by drivers through Supabase.

## Download

Get the latest files from **Releases**:

- `FleetManagerPro-<version>-Setup.exe`: Windows installer. It installs for the current user, so no
  administrator rights are needed.
- `FleetManagerOffice-<version>.apk`: Android office app. To install it, allow "Install unknown apps"
  for your browser or file manager.

## Automatic updates

Both apps update themselves from the public repo
[SKIFF1/fleet-manager-pro-releases](https://github.com/SKIFF1/fleet-manager-pro-releases). It holds only the
installers and `latest.json`; the source code stays private.

- **Windows:** checks 15 seconds after start and every 6 hours, downloads the new installer in the background
  and checks its SHA-256. An **Update ready** button then appears at the top. Press it to restart and update
  (about a minute; the app opens again by itself), or carry on: the update installs when you close the app.
  **Help › Check for updates** checks straight away.
- **Android:** checks at start and every 6 hours and downloads the new APK. An **Install** banner then appears.
  Android always asks you to confirm an install; the first time it also asks you to allow Fleet Manager to
  install apps. **Settings › App updates** shows the version and checks straight away.

To publish an update: raise `APP_VERSION` in `fleet_manager/config.py` (the Android version follows it), add
the version's section to `CHANGELOG.md`, then

```powershell
python packaging/release.py
```

The release notes come from the changelog. After updating, the Windows app shows that version's notes once; the
full history is under your name (top right) › **What's new**.

## Android office app: setup

The Android app works on the shared Supabase database, so the Windows app must use it too.
**Settings › Mobile app** shows a checklist with each step marked done or not done.

1. In the Windows app, open **Settings › Database**. Paste the Supabase connection string (in Supabase:
   **Connect** › **Session pooler**), put in your database password, then restart. Keep schema `fleet`.
2. Open **Settings › Mobile app**, enter the project URL, the anon key and the service role key (Supabase:
   **Project Settings › API keys**; it stays on this computer and is only used to manage Android accounts),
   then press **Save** and **Enable Android access**.
3. In Supabase, add `fleet` to **Project Settings › Data API › Exposed schemas**.
4. Under **Android accounts**, press **Add account** and give each person a username, a password and their
   access (Office or Admin). **Reset password** and **Delete account** are next to it.
5. On the phone, tap **Scan QR code** and photograph the QR code from **Settings › Mobile app › Connect a
   phone**. Then sign in with the username and password. Nobody needs an email address.

Older accounts made with an email address keep working: type the full email address in the Username box.

## Local copy

While the Windows app uses a cloud database, it keeps an exact copy in
`%USERPROFILE%\.fleet_manager\local_copy.db`. The cloud controls the copy: new and changed records are copied
in, and anything deleted in the cloud is deleted locally. The copy syncs every 5 minutes, soon after any
change, and on **Settings › Database › Sync now**.

If the cloud can't be reached at start-up, the app offers to open the local copy **read-only**. You can view
and print, but you can't change anything until the connection is back.

## Build

```powershell
python packaging/build_windows.py      # dist/FleetManagerPro-<version>-Setup.exe (self-tests the exe first)
cd android; .\gradlew.bat assembleRelease   # android/app/build/outputs/apk/release/app-release.apk
```

Windows builds need PyInstaller and Inno Setup 6. Android builds need JDK 17 and the Android SDK (API 36).

The Android release build is signed with the key described in `android/keystore.properties`. That file is
not in git: keep the key and its password backed up, because updates must be signed with the same key.

## Run from source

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
| **Dispatches** | Dispatch form with **delivery stops** (several customers per trip) and **load lines** assigned to each stop (product, details, unit of measure, quantity, tonnage), capacity check, costing, attached documents. **Start trip** / **Complete trip** (outcome per stop: delivered, partial, failed, received by). One-page **trip summary** PDF with KPIs. Printable **dispatch note** with signatures. |
| **Customers** | Customer list with contacts and delivery locations; grows by itself from dispatches. |
| **Pre-dispatch checks** | Compact **tick-box** checklist (OK / Defect + note), saved and signed as you tick, "Tick all OK" per section, one-page printable form (filled or blank), **View PDF**. **No load goes out before the checklist:** Start trip requires every item OK, no open defect, and the driver's countersign. |
| **Documents** | One store for driver licences, IDs, credentials, medicals, vehicle licences, insurance, COF, fuel receipts, delivery notes, waybills, checklists. Linked to a driver, vehicle, dispatch, fuel fill or trip; expiry dates feed the reminders. Files live **inside the database**, so every connected computer sees them. |
| **Fuel** | Every fuel fill entered in the office **requires a receipt (POP)** upload. Fills from the app without one are flagged *Missing*. |
| **Vehicles** | Fleet list with status, live tracking, update log, documents and settings per vehicle. |
| **Live tracking** | Wialon, Traccar or Samsara (one primary, others optional), synced in the background. |
| **Reports** | Truck analysis and comparison, monthly trends and monthly summary, **driver behaviour** per trip and per month (overspeeding from GPS, non-compliance, score), KPI, costing, fuel, mileage, compliance and more. Period presets; print with letterhead, PDF, CSV and **Excel with one tab per report** (summary tab and charts). |

## Database: local or server

**Settings › Database** (or **Change database…** on the sign-in screen):

- **Local file**: one computer, no setup.
- **PostgreSQL server**: Supabase, any cloud PostgreSQL, or an office server. Several users and offices
  share the same data and can work remotely. Tables are created automatically.
  - For Supabase use *Project Settings › Database › Connection parameters* (the Session pooler host if
    your network has no IPv6) and keep schema **`fleet`** so the tables are not exposed through Supabase's
    public web API.
  - **Copy current data here…** moves an existing local database to the server.
- **Import a fleet report**: in **Fleet › Vehicles**, choose **Import fleet report…** and select the Excel
  report. The importer adds vehicle and trailer records to an empty fleet register and retains every workbook
  tab and source row in the `fleet_audit_imports` / `fleet_audit_rows` tables. Report-only document and fault
  details remain audit data (document rows are not scans; vehicle fault rows also create open work orders);
  trailer faults remain audit-only, and empty dispatch and trip tabs create no records.
  Trucks are left **Unclassified** until their tractor/rigid type is reviewed, and assets marked **Not inspected**
  remain blocked at dispatch checks.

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

Keyboard: `F5` refresh, `Ctrl+P` print, `Ctrl+1`..`Ctrl+8` jump to a section, `Ctrl+B` show or hide the sidebar.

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
