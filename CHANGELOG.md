# Changelog

Fleet Manager Pro, developed by Regards Pvt Ltd (developer: Stanley Mutocho).
Newest version first. Both apps, Windows and Android, share one version number.

## 2.3.0 (2026-11-12)

Cleaner design.

- Sign-in screen redesigned: one centred column with the logo, the company name, the two fields and one button.
- The sidebar has 8 sections instead of 18 links: Dashboard, Dispatch, Fleet, Drivers, Fuel, Documents,
  Reports and Settings. Related pages are tabs inside a section (for example Dispatch has Dispatches, Trip
  sheets and Pre-dispatch checks).
- The menu bar is gone. Your name at the top right opens a menu with your password, text size, print, check for
  updates, What's new, About and Sign out. All keyboard shortcuts still work (Ctrl+1 to Ctrl+8 for the sections).
- List pages have one toolbar row: search, filters, a **More** menu for less frequent actions (edit, export,
  print, delete) and the main button. Start trip and Complete trip only appear when they apply.
- The status bar shows only where the data lives and the sync status (no clock, no file paths).
- KPI tiles in one calm style. The Mobile app settings list only the setup steps still to do.
- Credits for Regards Pvt Ltd and Stanley Mutocho in About, the installer and the Android app.
- This changelog, shown in the app under **What's new** and after each update.

## 2.2.0 (2026-11-10)

- Automatic updates. The Windows app downloads new versions in the background and installs them on
  **Restart and update** or when it is closed. The Android app downloads them and shows an **Install** banner.
- The Android app's version now follows the Windows app's.
- Includes the fix from 2.1.2.

## 2.1.2 (2026-11-10)

- Fixed: **Enable Android access** failed in the installed Windows app ("No such file: android_api.sql").

## 2.1.1 (2026-11-10)

- Fixed: the server fields in the Database connection dialog could not be typed in. The Local/Server choice
  is now clearly visible, and typing in a field selects it.

## 2.1.0 (2026-11-10)

First release of the Windows desktop app and the Android office app.

- Sign-in with Admin and Controller roles; the signed-in user's name is printed on forms and reports.
- Company profile (name, address, logo) on every printed report and form.
- Dispatch form with several load lines (product, unit, quantity, tonnage), Start trip / Complete trip, and a
  printable dispatch note.
- Tick-box pre-dispatch checklist, printable filled or blank, with handover signatures.
- Documents: driver licences, IDs, vehicle papers, fuel receipts, delivery notes and more, stored in the
  database. Every fuel fill needs its receipt (POP).
- Vehicles with live tracking from Wialon, Traccar or Samsara.
- Local database file or shared PostgreSQL / Supabase server, with a local copy controlled by the cloud.
- Driver app import from Supabase.
- Android office app: dispatches, checklists, fuel with receipt photos, documents and fleet lists; connect a
  phone by scanning a QR code.
- Windows installer (no administrator rights needed) and signed Android APK.
