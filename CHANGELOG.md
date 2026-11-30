# Changelog

Fleet Manager Pro, developed by Regards Pvt Ltd (developer: Stanley Mutocho).
Newest version first. Both apps, Windows and Android, share one version number.

## 2.8.0 (2026-12-01)

Plan vs actual dispatch with a gate recheck, horses and trailers, the compliance document vault, a workshop,
your own KPIs, and simple usernames on the phone.

- **Release at the gate** (Dispatches › Release (gate), replaces Start trip): choose what actually leaves (a
  different horse, trailer or driver needs a **substitution reason code**), read the numbers off the physical
  documents and the trailer pouch, and run the **6 checks**: documents valid until the trip is back, serial
  numbers match the vault, trailer and pouch match, original pouch in the safe, licence class fits (C / CE), trip
  attachments present with a valid SHA-256. Every run is recorded; any FAIL blocks the release. Then the
  checklist, **actual loaded**, and a printable **Off-site gate pass** (GP-yymmdd-nn).
- **Plan on every dispatch:** route, planned departure and arrival, turnaround, planned fuel; who asked for the
  load (**demand type, requested by, order / PO, required by**); and the planned horse, trailer and drivers.
- **Horses and trailers:** asset codes next to plates (HRS-001 · ABC 1234, TRL-001 · TR 7781) everywhere; a
  **Trailers** register with couple / uncouple and swap history; **trailer and co-driver** on dispatches.
- **Compliance vault** (Documents › Compliance vault): DRC documents for trucks, trailers and drivers (SONAS,
  contrôle technique, vignette, carte rose, permits, licence, GoCongo permit, 6-month re-evaluation, medical...).
  Renewing archives the old version with its scan. Expired documents put the owner on **DOCUMENT_HOLD** (or
  EVALUATION_OVERDUE) and block dispatch; the check runs on start-up and every 6 hours.
- **Workshop** (Fleet › Workshop): work orders, checklist defects open jobs by themselves, service jobs for trucks
  due, In workshop while off the road, job cards and targets with a scorecard.
- **Choose your KPIs** (Dashboard › Choose KPIs...): 34 KPIs, compared with the previous period; same set in the
  KPI scorecard report.
- **Excel plan import** (Dispatches › More): download a template, fill in the day's plan, import with a preview
  of every problem.
- **Regular driver per truck**, filled in on new dispatches.
- **Android:** sign in with a **username** (accounts are created by an administrator in Windows); demand,
  trailer, co-driver and actual loaded on the phone.
- **Rules enforced by the database** on Supabase: no trip starts without the checklist, the countersign and
  documents in order, from any device.
- New reports: planned vs actual loaded, demand by requester, substitutions, gate rechecks, trailer couplings,
  vault documents, holds, the expired archive, work orders, workshop targets.
- Fix: number boxes could show blank on newer Qt versions.
- **After updating:** press **Settings › Mobile app › Enable Android access** once (it reports "out of date"
  until you do). Enter the service role key there to add phone accounts.
- **Android, one time only:** this version is signed with a new key, so the phone cannot update over 2.7.0.
  Uninstall Fleet Manager, then install FleetManagerOffice-2.8.0.apk from the Releases page and sign in with
  the username your administrator created. Nothing is lost: everything is on the server. Later updates install
  automatically again.

## 2.7.0 (2026-11-12)

Faster on the cloud database, trip documents in one place, cost per kg.

- **Much faster tab switching** on the cloud database. Pages used to ask the server once per truck (the Dashboard
  about ten times per truck), and each question is a quarter-second round trip. They now read each table once.
  Going back to a page you opened in the last 2 minutes is instant when nothing was saved since; F5 / Refresh
  always reloads.
- **Trip documents** (Dispatches, select a trip): the waybill, POD, trip sheet, fuel receipts on the way and the
  truck's and driver's papers in one list. Missing items show in red: no POD on a completed trip, a fuel fill
  without a receipt, a licence with no file. Save them all to a folder in one go.
- **Expiring documents now include vehicle licences**, insurance, COF, driving licences and medicals from the
  truck and driver records, not only uploaded files. Uploading a renewed licence with a later expiry moves the
  truck's date on. "Expires on" is ticked for document types that expire.
- **Cost per kg** in the truck analysis, monthly reports, KPI, costing and product/route reports, and on the
  Android Summary, Trucks and Months reports.
- **Android: Reports is a tab** at the bottom, like Dispatch and Fleet.
- **Enable Android access** works again: it failed with "cannot change name of view column" after the planned-km
  update. It now also sets up the driver app's inbox on Supabase (the "mobile_submissions" import error). Press
  it once after updating (Settings › Mobile app).

## 2.6.0 (2026-11-12)

Management on the phone, and a new FMP icon.

- **Reports on the Android app** (Reports button at the top, or on Home): Fleet summary, Truck analysis,
  Monthly summary, Driver behaviour per driver and per trip, for 30 days, this month, last month, 3 or 6 months
  or this year. The server works them out with the same rules as the Windows app, so both show the same figures.
- **Add trucks and drivers on the spot** from the phone (Fleet tab, Add truck / Add driver), and tap a card to
  edit one. The odometer can only go up; a registration already in the fleet is refused; every change is
  recorded in the truck's update log with the name of whoever made it.
- Press **Enable Android access** once after updating (Settings › Mobile app): the setup checklist now says when
  the phone functions on the server are out of date.
- **New FMP icon** on the taskbar, title bar, desktop and Start menu shortcuts, installer and the Android
  launcher. The icon file now holds every size Windows uses (16 to 256 pixels), each drawn sharp; the installer
  refreshes Windows' icon cache so pinned shortcuts update.

## 2.5.0 (2026-11-12)

Management analysis, driver behaviour and Excel export.

- **Truck analysis**: per truck, loads, tonne-km, load factor, utilisation, fuel and km/L, every expense (fuel,
  maintenance, driver, tolls, other), fuel share of expenses, revenue, margin, cost per km, and how each truck
  compares with the fleet average (km/L and cost per km), ranked by margin.
- **Monthly trend per truck**: the same figures month by month, to see each truck's direction.
- **Monthly summary**: one row per month for the fleet (or one truck): trips, distance, loads, deliveries and
  delivered-in-full %, fuel, expenses, revenue, margin, cost per km, overspeed events, non-compliance and the
  average driver score.
- **Driver behaviour per trip**: overspeeding from the GPS track against each truck's speed limit (events, top
  speed, minutes over the limit) plus non-compliance: left without a complete checklist or driver countersign,
  overload, checklist defects, missing proof of delivery, failed or partial deliveries, mileage variance against
  GPS, poor fuel economy. Each trip gets a score out of 100 and a rating (Good, Watch, Poor).
- **Driver behaviour per month**: per driver, trips, distance, overspeed events per 100 km, top speed, issues and
  average score.
- **Export to Excel** (Reports): *This report* or *All reports, one tab each*. The workbook opens with a Summary
  tab (period, headline figures, links to every tab); each tab has headings, number formats, filters and a frozen
  header row; ratings are coloured; Monthly summary, Truck analysis and Driver behaviour per month include charts.
- **Period** picker on Reports: Last 30 days, This month, Last month, Last 3, 6 or 12 months, This year, or custom.
- The demo data now has realistic trip history (times, checklists, GPS speeds and proofs of delivery), so the
  behaviour and analysis reports show differences between drivers.

## 2.4.0 (2026-11-12)

Several customers per trip, a one-page trip summary, and no load goes out before the checklist.

- **Delivery stops.** A dispatch can deliver to many customers: the dispatch form has a **Delivery stops** table
  (customer, location, contact, notes; reorder with Move up / Move down) and every load line is assigned to a stop.
  The destination defaults to the last stop. The dispatch note shows who each line is delivered to.
- **Customers** list (Dispatch › Customers) with contact, phone, location, number of deliveries and last delivery.
  A customer typed in a dispatch is added to the list automatically; picking a known customer fills in the
  location and contact.
- **Complete trip** records the outcome per stop: Delivered, Partial or Failed, who received it, and notes.
- **Trip summary:** select a dispatch and press **Trip summary** to open a one-page PDF with the trip details, key
  figures (distance, GPS distance and variance, duration, deliveries, load factor, fuel and km/L, revenue,
  margin, cost per km, tonne-km, checklist, documents), each stop with its load and outcome, costing, defects,
  compliance issues and documents. Long multi-drop trips switch to a compact layout so every stop still fits.
- **No load goes out before the checklist.** **Start trip** opens the release window with the vehicle and
  operational checklists. **Approve and start trip** is only possible when every item is ticked OK, no defect is
  open, and the driver has countersigned. A trip can no longer be set to In transit from the dispatch form, and
  Complete trip needs a started trip. The Android office app follows the same rule (re-run **Enable Android
  access** once to update it). A trip sheet from the driver app for a load that was never released is kept but
  does not close the dispatch.
- **View PDF** on Pre-dispatch checks opens the checklist as a PDF.
- The planned distance is kept when a trip is completed, so summaries compare planned and actual km.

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
