from datetime import date, timedelta
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout,
                               QFileDialog, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QSpinBox,
                               QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from .. import assets, planning
from ..analytics import Analytics
from ..config import (ASSET_PREFIX, DEFAULT_SPEED_LIMIT, DOC_WARN_DAYS, TRUCK_TYPE_LABELS, UPDATE_KINDS, VEHICLE_DOCS,
                      VEHICLE_STATUSES)
from ..database import Database, IntegrityError, Row, money, parse_date
from ..records import VEHICLE_FIELDS
from .responsive import AdaptiveSplitter, FlowLayout, ResponsiveGrid
from .vault import hold_text
from .common import (Fld, RecordDialog, StatCard, button, chip, export_table_csv, fill_table, label, make_table)
from .documents import DocumentsPanel
from .gps import TrackView
from .integrations import TrackingService

TRACK_STATES = ("Online", "Idle", "Offline", "No data", "Disabled")
LIST_HEADERS = ["id", "Asset code", "Plate", "Make / model", "Type", "Status", "Tracking", "Last seen",
                "Odometer km", "Service", "Next service", "Depot", "Regular driver", "Trailer", "Documents"]
STATUS_COL, TRACKING_COL = LIST_HEADERS.index("Status"), LIST_HEADERS.index("Tracking")


class FactGrid(QWidget):
    """Two-column label/value grid used for the vehicle detail panes."""

    def __init__(self, keys: list[str], cols: int = 2) -> None:
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(12)
        self.values: dict[str, Any] = {}
        for i, key in enumerate(keys):
            cell = QVBoxLayout()
            cell.setSpacing(1)
            cell.addWidget(label(key, "factLabel"))
            val = label("-", "factValue")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cell.addWidget(val)
            self.values[key] = val
            grid.addLayout(cell, i // cols, i % cols)
        grid.setRowStretch(len(keys) // cols + 1, 1)

    def set(self, key: str, text: str) -> None:
        self.values[key].setText(text)


def _panel(*widgets: QWidget, title: str = "") -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    if title:
        lay.addWidget(label(title, "sectionTitle"))
    for w in widgets:
        lay.addWidget(w)
    return f


def _doc_state(expiry: str | None) -> str:
    exp = parse_date(expiry)
    if not exp:
        return chip("Not set", "idle")
    left = (exp - date.today()).days
    if left < 0:
        return chip(f"{exp}  (expired)", "bad")
    if left <= DOC_WARN_DAYS:
        return chip(f"{exp}  ({left} days)", "warn")
    return chip(str(exp), "ok")


class VehiclesTab(QWidget):
    """Fleet register with per-vehicle overview, live tracking, update log and settings."""

    def __init__(self, db: Database, an: Analytics, on_change: Callable[[], None], tracking: TrackingService,
                 open_services: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.an, self.on_change, self.tracking = db, an, on_change, tracking
        self.open_services = open_services
        self.current_vid: int | None = None
        self._settings_vid: int | None = None  # vehicle whose values are loaded in the Settings form

        # ── summary cards ──
        self.cards = {name: StatCard(name, tone) for name, tone in (
            ("Fleet size", "blue"), ("Active", "ok"), ("In workshop", "warn"),
            ("Tracking online", "accent"), ("Service attention", "bad"))}
        cards = ResponsiveGrid(min_item_width=150, max_columns=5)
        for c in self.cards.values():
            cards.add(c)

        # ── list toolbar ──
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search asset code, plate, model, depot, trailer...")
        self.search.setClearButtonEnabled(True)
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All statuses", *VEHICLE_STATUSES])
        self.track_filter = QComboBox()
        self.track_filter.addItems(["All tracking", *TRACK_STATES])
        for w in (self.status_filter, self.track_filter):
            w.currentIndexChanged.connect(self._filter)
        self.search.textChanged.connect(self._filter)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status_filter)
        bar.addWidget(self.track_filter)
        bar.addWidget(self.count)
        bar.addWidget(button("Export CSV", lambda: export_table_csv(self, self.table, "vehicles"), "ghost"))
        bar.addWidget(button("Import fleet report...", self.import_fleet_report, "ghost"))
        bar.addWidget(button("+  New vehicle", self.add, "primary"))

        self.table = make_table()
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda *_: self.edit())

        # ── detail panel ──
        self.detail = QStackedWidget()
        self.detail.addWidget(_panel(label("Select a vehicle to see its overview, live tracking, updates and "
                                           "settings.", "muted")))
        self.detail.addWidget(self._build_detail())

        split = AdaptiveSplitter(breakpoint=1150)
        split.setMinimumHeight(520)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([760, 560])

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addWidget(cards)
        root.addLayout(bar)
        root.addWidget(split, 1)

        # live tracking refresh while the page is on screen
        self.timer = QTimer(self)
        self.timer.setInterval(30_000)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def import_fleet_report(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import fleet report", "", "Excel workbook (*.xlsx)")
        if not path:
            return
        from ..fleet_report_import import import_fleet_report, read_fleet_report
        try:
            report = read_fleet_report(path)
        except Exception as exc:
            QMessageBox.warning(self, "Import fleet report", f"Could not read the report:\n{exc}")
            return
        trucks = sum(sheet == "Trucks" for sheet, _, _ in report.asset_rows)
        unplated = sum(not str(row.get("plate") or "").strip() for _, _, row in report.asset_rows)
        message = (f"Report: {report.filename}\nSite: {report.site or 'not recorded'}\n"
                   f"Report date: {report.report_date or 'not recorded'}\n\n"
                   f"Vehicles: {report.counts['vehicles']} (including {trucks} unclassified trucks)\n"
                   f"Trailers: {report.counts['trailers']}\nDrivers: {report.counts['drivers']}\n"
                   f"Document register rows: {report.counts['documents']}\n"
                   f"Open fault rows: {report.counts['faults']}\n\n"
                   f"{unplated} assets have no source plate; the importer will assign temporary identifiers. "
                   "All workbook tabs and their source rows will be retained for audit. The document register "
                   "does not include document files; vehicle faults become open work orders, while trailer faults "
                   "remain in the audit register. Empty dispatch/trip tabs create no records. Import requires an "
                   "empty fleet register and never overwrites existing assets.\n\n"
                   "Import into this database?")
        if QMessageBox.question(self, "Import fleet report", message) != QMessageBox.StandardButton.Yes:
            return
        try:
            result = import_fleet_report(self.db, report)
        except Exception as exc:
            QMessageBox.warning(self, "Import fleet report", f"Import failed; no data was committed:\n{exc}")
            return
        self.on_change()
        QMessageBox.information(
            self, "Import fleet report",
            f"Imported {result['vehicles']} vehicles, {result['trailers']} trailers, {result['drivers']} drivers, "
            f"and {result['work_orders']} vehicle fault work orders. Retained {result['report_rows']} source rows.")

    # ───────────── detail panel construction ─────────────
    def _build_detail(self) -> QWidget:
        self.title = label("", "pageTitle")
        self.subtitle = label("", "muted")
        self.badges = label("")
        self.badges.setTextFormat(Qt.TextFormat.RichText)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        titles.addWidget(self.badges)
        head.addLayout(titles, 1)
        head.addWidget(button("Edit", self.edit), 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(button("Delete", self.delete, "danger"), 0, Qt.AlignmentFlag.AlignTop)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_overview(), "Overview")
        self.tabs.addTab(self._build_tracking(), "Tracking")
        self.tabs.addTab(self._build_updates(), "Updates")
        self.vdocs = DocumentsPanel(self.db, "vehicle", "Vehicle documents (licence, insurance, COF, permits...)",
                                    "Vehicle licence")
        self.tabs.addTab(self.vdocs, "Documents")
        self.tabs.addTab(self._build_settings(), "Settings")

        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 0, 0, 0)
        lay.addLayout(head)
        lay.addWidget(self.tabs, 1)
        return w

    def _build_overview(self) -> QWidget:
        self.specs = FactGrid(["Vehicle type", "Fuel", "Capacity", "Payload", "Engine", "Odometer",
                               "Home depot", "Tracker ID", "Regular driver", "Driver since"])
        self.service = FactGrid(["Last service", "Service interval", "Next service in", "Service status"])
        self.docs = FactGrid([label for _, label in VEHICLE_DOCS], cols=1)
        for g in (self.service, self.docs):
            for v in g.values.values():
                v.setTextFormat(Qt.TextFormat.RichText)
        self.perf = FactGrid(["Trips (30d)", "Distance (30d)", "Tonnes (30d)", "Fuel economy",
                              "Revenue (30d)", "Margin (30d)"])
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(12)
        lay.addWidget(_panel(self.specs, title="Specifications"))
        lay.addWidget(_panel(self.perf, title="Performance - last 30 days"))
        lay.addWidget(_panel(self.service, title="Maintenance"))
        lay.addWidget(_panel(self.docs, title="Documents & compliance"))
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        return scroll

    def _build_tracking(self) -> QWidget:
        self.track_view = TrackView()
        self.telemetry = FactGrid(["Tracking status", "Last fix", "Position", "Current speed", "Distance (24h)",
                                   "Max / avg speed (24h)", "Over limit (24h)", "Source"], cols=4)
        self.telemetry.values["Tracking status"].setTextFormat(Qt.TextFormat.RichText)
        self.track_note = label("", "muted")
        self.track_note.setWordWrap(True)
        bar = FlowLayout()
        bar.addWidget(self.track_note, 1)
        self.services_btn = button("Tracking services", self.open_services, "ghost")
        bar.addWidget(self.services_btn)
        bar.addWidget(button("Sync now", self._sync_now, "primary", "Pull the latest positions from your tracking services"))
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(_panel(self.telemetry))
        lay.addWidget(self.track_view, 1)
        lay.addLayout(bar)
        return w

    def _build_updates(self) -> QWidget:
        self.updates = make_table()
        self.update_kind = QComboBox()
        self.update_kind.addItems(["All types", *UPDATE_KINDS])
        self.update_kind.currentIndexChanged.connect(self._load_updates)
        bar = FlowLayout()
        bar.addWidget(self.update_kind)
        bar.addStretch(1)
        bar.addWidget(button("Delete", self._delete_update, "danger"))
        bar.addWidget(button("+  Post update", self._post_update, "primary"))
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addLayout(bar)
        lay.addWidget(self.updates, 1)
        return w

    def _build_settings(self) -> QWidget:
        self.s_tracking = QCheckBox("GPS tracking enabled")
        self.s_provider = QComboBox()
        self.s_tracker = QLineEdit()
        self.s_tracker.setPlaceholderText("Device ID or IMEI in the tracking service (blank = match registration)")
        self.s_interval = QSpinBox()
        self.s_interval.setRange(5, 86_400)
        self.s_interval.setSuffix(" s")
        self.s_limit = QDoubleSpinBox()
        self.s_limit.setRange(0, 200)
        self.s_limit.setDecimals(0)
        self.s_limit.setSuffix(" km/h")
        self.s_svc_km = QDoubleSpinBox()
        self.s_svc_km.setRange(0, 1e6)
        self.s_svc_km.setDecimals(0)
        self.s_svc_km.setSuffix(" km")
        self.s_svc_days = QSpinBox()
        self.s_svc_days.setRange(0, 3650)
        self.s_svc_days.setSuffix(" days")
        self.s_status = QComboBox()
        self.s_status.addItems(VEHICLE_STATUSES)
        self.s_depot = QLineEdit()
        self.s_notes = QPlainTextEdit()
        self.s_notes.setFixedHeight(80)

        def form(*rows: tuple[str, QWidget]) -> QWidget:
            w = QWidget()
            f = QFormLayout(w)
            f.setContentsMargins(0, 0, 0, 0)
            f.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            f.setHorizontalSpacing(14)
            f.setVerticalSpacing(9)
            for text, widget in rows:
                f.addRow(text, widget)
            return w

        save = QHBoxLayout()
        save.addStretch(1)
        save.addWidget(button("Discard changes", self._load_settings, "ghost"))
        save.addWidget(button("Save settings", self._save_settings, "primary"))
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(12)
        lay.addWidget(_panel(form(("", self.s_tracking), ("Tracking service", self.s_provider),
                                  ("Tracker / device ID", self.s_tracker),
                                  ("Reporting interval", self.s_interval), ("Speed limit alert", self.s_limit)),
                             title="Tracking"))
        lay.addWidget(_panel(form(("Service every", self.s_svc_km), ("or every", self.s_svc_days)),
                             title="Maintenance schedule"))
        lay.addWidget(_panel(form(("Status", self.s_status), ("Home depot", self.s_depot), ("Notes", self.s_notes)),
                             title="General"))
        lay.addLayout(save)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        return scroll

    # ───────────── data ─────────────
    def refresh(self) -> None:
        vehicles = self.db.q("""SELECT v.*, COALESCE(dr.name, '') AS regular_driver,
                                       COALESCE((SELECT MIN(t.asset_code || ' · ' || t.plate) FROM trailers t
                                                 WHERE t.current_vehicle_id = v.id), '') AS trailer
                                FROM vehicles v LEFT JOIN drivers dr ON dr.id = v.assigned_driver_id
                                ORDER BY v.asset_code, v.reg""")
        rows, online, attention = [], 0, 0
        for v in vehicles:
            t = self.an.tracking(v)
            svc_text, svc_level = self.an.next_service(v)
            online += t["status"] == "Online"
            attention += svc_level != "OK" and v["status"] != "Retired"
            rows.append([v["id"], v["asset_code"] or "", v["reg"], v["model"],
                         TRUCK_TYPE_LABELS.get(v["truck_type"], v["truck_type"] or ""), v["status"], t["status"],
                         t["age"] or "-", v["odometer"], svc_level, svc_text, v["home_depot"] or "",
                         v["regular_driver"] or "-", v["trailer"] or ("-" if v["truck_type"] == "Tractor_Horse" else ""),
                         hold_text(v["doc_hold"])])
        self.table.blockSignals(True)  # keep the current selection while the table is rebuilt
        fill_table(self.table, LIST_HEADERS, rows)
        self.table.setColumnHidden(0, True)
        n = len(vehicles)
        by_status = {s: sum(v["status"] == s for v in vehicles) for s in VEHICLE_STATUSES}
        self.cards["Fleet size"].set(str(n), f"{by_status['Retired']} retired")
        self.cards["Active"].set(str(by_status["Active"]), f"{by_status['Active'] / n * 100:.0f}% of fleet" if n else "")
        self.cards["In workshop"].set(str(by_status["In workshop"]), "off the road")
        tracked = sum(bool(v["tracking_enabled"]) for v in vehicles)
        self.cards["Tracking online"].set(f"{online} / {tracked}", "reporting in the last 15 min")
        self.cards["Service attention"].set(str(attention), "overdue or due soon")
        self._filter()
        if self.current_vid is not None:
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0).text() == str(self.current_vid):
                    self.table.selectRow(r)
                    break
            else:
                self.current_vid = None
        self.table.blockSignals(False)
        self._show_detail()

    def _filter(self) -> None:
        text = self.search.text().lower()
        status = self.status_filter.currentText()
        track = self.track_filter.currentText()
        shown = 0
        for r in range(self.table.rowCount()):
            cells = [self.table.item(r, c).text() if self.table.item(r, c) else "" for c in range(self.table.columnCount())]
            hit = ((not text or any(text in c.lower() for c in cells))
                   and (status == "All statuses" or cells[STATUS_COL] == status)
                   and (track == "All tracking" or cells[TRACKING_COL] == track))
            self.table.setRowHidden(r, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()}")

    def _selection_changed(self) -> None:
        sel = self.table.selectionModel().selectedRows()
        vid = int(self.table.item(sel[0].row(), 0).text()) if sel else None
        if vid != self.current_vid:
            self.current_vid = vid
            self._show_detail()

    def _vehicle(self) -> Row | None:
        return self.db.one("SELECT * FROM vehicles WHERE id=?", (self.current_vid,)) if self.current_vid else None

    def _show_detail(self) -> None:
        v = self._vehicle()
        self.detail.setCurrentIndex(1 if v else 0)
        if not v:
            return
        t = self.an.tracking(v)
        self.title.setText(v["reg"])
        self.subtitle.setText(" · ".join(x for x in (v["model"], v["vehicle_type"], v["home_depot"]) if x))
        self.badges.setText(f"{chip(v['status'])} &nbsp;&nbsp; {chip('Tracking: ' + t['status'], self._tone(t['status']))}")
        self._load_overview(v)
        self._refresh_tracking(v, t)
        self._load_updates()
        if self.vdocs.entity_id != v["id"]:
            self.vdocs.set_entity(v["id"])
        if self._settings_vid != v["id"]:
            self._load_settings()

    @staticmethod
    def _tone(status: str) -> str:
        return {"Online": "ok", "Idle": "warn", "Offline": "bad"}.get(status, "idle")

    def _load_overview(self, v: Row) -> None:
        s = self.specs
        s.set("Vehicle type", v["vehicle_type"] or "-")
        s.set("Fuel", v["fuel_type"] or "-")
        s.set("Capacity", f"{v['capacity_t']:,.1f} t")
        s.set("Payload", f"{v['payload_kg']:,.0f} kg" if v["payload_kg"] else "-")
        s.set("Engine", f"{v['engine_size_l']:,.1f} L" if v["engine_size_l"] else "-")
        s.set("Odometer", f"{v['odometer']:,.0f} km")
        s.set("Home depot", v["home_depot"] or "-")
        s.set("Tracker ID", v["tracker_id"] or "-")
        current = next((a for a in planning.assignment_history(self.db, vehicle_id=v["id"]) if not a["to_date"]), None)
        s.set("Regular driver", current["driver"] if current else "None")
        s.set("Driver since", current["from_date"] if current else "-")
        svc_text, level = self.an.next_service(v)
        self.service.set("Last service", f"{v['last_service_date'] or '-'} at {v['last_service_km']:,.0f} km")
        self.service.set("Service interval", f"{v['service_interval_km']:,.0f} km / {v['service_interval_days']} days")
        self.service.set("Next service in", svc_text)
        self.service.set("Service status", chip(level, {"OK": "ok", "DUE SOON": "warn"}.get(level, "bad")))
        for key, name in VEHICLE_DOCS:
            self.docs.set(name, _doc_state(v[key]))
        today = date.today()
        k = self.an.vehicle_kpis((today - timedelta(days=30)).isoformat(), today.isoformat(), v["id"])
        k = k[0] if k else {}
        p = self.perf
        p.set("Trips (30d)", f"{k.get('Trips', 0)}")
        p.set("Distance (30d)", f"{k.get('Distance km', 0):,.0f} km")
        p.set("Tonnes (30d)", f"{k.get('Tonnes', 0):,.1f} t")
        p.set("Fuel economy", f"{k.get('km/L', 0):.2f} km/L" if k.get("km/L") else "-")
        p.set("Revenue (30d)", money(k.get("Revenue", 0)))
        p.set("Margin (30d)", f"{money(k.get('Margin', 0))}  ({k.get('Margin %', 0):.1f}%)")

    def _refresh_tracking(self, v: Row | None = None, t: Row | None = None) -> None:
        v = v or self._vehicle()
        if not v:
            return
        t = t or self.an.tracking(v)
        limit = v["speed_limit_kmh"] or DEFAULT_SPEED_LIMIT
        g = self.telemetry
        g.set("Tracking status", chip(t["status"], self._tone(t["status"])))
        g.set("Last fix", f"{t['last_fix']}  ({t['age']})" if t["last_fix"] else "No fixes received")
        g.set("Position", f"{t['lat']:.5f}, {t['lon']:.5f}" if t["lat"] is not None else "-")
        g.set("Current speed", f"{t['speed']:.0f} km/h")
        g.set("Distance (24h)", f"{t['km_24h']:,.1f} km")
        g.set("Max / avg speed (24h)", f"{t['max_24h']:.0f} / {t['avg_24h']:.0f} km/h")
        g.set("Over limit (24h)", f"{t['speeding_24h']} fixes > {limit:.0f} km/h")
        g.set("Source", t["source"] or "-")
        services = self.tracking.providers()
        self.services_btn.setVisible(bool(self.db.user) and self.db.user["role"] == "Admin")
        if not services:
            self.track_note.setText("No live tracking service connected. Add Wialon, Traccar or Samsara under "
                                    "Settings > Tracking services.")
        else:
            pinned = next((s["name"] for s in services if s["id"] == v["provider_id"]), "")
            source = pinned or services[0]["name"] + (f" +{len(services) - 1}" if len(services) > 1 else "")
            self.track_note.setText(
                f"Live: {source} · every {self.tracking.interval} s" + ("" if self.tracking.auto else " (auto off)")
                + (f" · tracker {v['tracker_id']}" if v["tracker_id"] else " · matched by registration"))
        pts = self.db.q("SELECT lat, lon, speed FROM gps_points WHERE vehicle_id=? ORDER BY ts DESC LIMIT 500",
                        (v["id"],))[::-1]
        self.track_view.set_points([(p["lat"], p["lon"]) for p in pts], [p["speed"] or 0.0 for p in pts], limit,
                                   v["reg"])

    def _load_updates(self) -> None:
        if not self.current_vid:
            return
        kind = self.update_kind.currentText()
        rows = self.db.q(
            """SELECT id, ts, kind, message, author FROM vehicle_updates
               WHERE vehicle_id=? AND (?='All types' OR kind=?) ORDER BY ts DESC, id DESC""",
            (self.current_vid, kind, kind))
        fill_table(self.updates, ["id", "When", "Type", "Update", "By"],
                   [[r["id"], r["ts"], r["kind"], r["message"], r["author"]] for r in rows])
        self.updates.setColumnHidden(0, True)

    def _load_settings(self) -> None:
        v = self._vehicle()
        if not v:
            return
        self.s_tracking.setChecked(bool(v["tracking_enabled"]))
        self.s_provider.clear()
        self.s_provider.addItem("Any connected service (primary first)", None)
        for p in self.tracking.providers(enabled_only=False):
            self.s_provider.addItem(p["name"], p["id"])
        self.s_provider.setCurrentIndex(max(self.s_provider.findData(v["provider_id"]), 0))
        self.s_tracker.setText(v["tracker_id"] or "")
        self.s_interval.setValue(int(v["report_interval_s"] or 300))
        self.s_limit.setValue(float(v["speed_limit_kmh"] or DEFAULT_SPEED_LIMIT))
        self.s_svc_km.setValue(float(v["service_interval_km"] or 0))
        self.s_svc_days.setValue(int(v["service_interval_days"] or 0))
        self.s_status.setCurrentText(v["status"])
        self.s_depot.setText(v["home_depot"] or "")
        self.s_notes.setPlainText(v["notes"] or "")
        self._settings_vid = v["id"]

    # ───────────── actions ─────────────
    def _save_settings(self) -> None:
        v = self._vehicle()
        if not v:
            return
        new = {"tracking_enabled": int(self.s_tracking.isChecked()), "provider_id": self.s_provider.currentData(),
               "tracker_id": self.s_tracker.text().strip(),
               "report_interval_s": self.s_interval.value(), "speed_limit_kmh": self.s_limit.value(),
               "service_interval_km": self.s_svc_km.value(), "service_interval_days": self.s_svc_days.value(),
               "status": self.s_status.currentText(), "home_depot": self.s_depot.text().strip(),
               "notes": self.s_notes.toPlainText().strip()}
        self._apply(v, new, "Settings")
        QMessageBox.information(self, "Vehicle settings", f"Settings saved for {v['reg']}.")

    def _apply(self, old: Row, new: Row, kind: str) -> None:
        """Persist changed columns and record what changed in the vehicle's update log."""
        changed = {k: val for k, val in new.items() if old.get(k) != val}
        if "assigned_driver_id" in changed:  # kept with its history, not as a plain column update
            self._assign(old["id"], changed.pop("assigned_driver_id"))
            if not changed:
                self.on_change()
                return
        if not changed:
            return
        try:
            self.db.x(f"UPDATE vehicles SET {', '.join(f'{k}=?' for k in changed)} WHERE id=?",
                      (*changed.values(), old["id"]))
        except IntegrityError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        if "status" in changed:
            self.db.log_update(old["id"], "Status", f"Status changed from {old['status']} to {changed['status']}")
        rest = [k for k in changed if k != "status"]
        if rest:
            labels = {f.name: f.label for f in VEHICLE_FIELDS} | {
                "tracking_enabled": "Tracking", "provider_id": "Tracking service",
                "report_interval_s": "Reporting interval",
                "speed_limit_kmh": "Speed limit", "notes": "Notes"}
            self.db.log_update(old["id"], kind, "Updated " + ", ".join(labels.get(k, k) for k in rest))
        self.on_change()

    def _assign(self, vid: int, driver_id: int | None) -> None:
        notes = planning.set_regular_driver(self.db, vid, driver_id)
        name = self.db.one("SELECT name FROM drivers WHERE id=?", (driver_id,))["name"] if driver_id else ""
        self.db.log_update(vid, "Note", f"Regular driver: {name} ({', '.join(notes)})" if notes and name
                           else f"Regular driver: {name}" if name else "Regular driver removed")

    def _form(self, title: str, values: Row, own_id: int | None) -> Row | None:
        """Vehicle form; reopens with what was typed until the asset code is valid and unique."""
        while True:
            dlg = RecordDialog(self.db, title, VEHICLE_FIELDS, values, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            values = dlg.values()
            values["asset_code"] = str(values["asset_code"]).strip().upper()
            values["reg"] = str(values["reg"]).strip().upper()
            problem = assets.code_problem(self.db, values["asset_code"], "vehicles", own_id)
            if not problem:
                return values
            QMessageBox.warning(self, "Asset code", problem)

    def add(self) -> None:
        vals = self._form("New vehicle", {"asset_code": assets.next_code(self.db, ASSET_PREFIX["Tractor_Horse"]),
                                          "truck_type": "Tractor_Horse"}, None)
        if vals is None:
            return
        driver_id = vals.pop("assigned_driver_id", None)
        try:
            vid = self.db.x(f"INSERT INTO vehicles ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                            tuple(vals.values()))
        except IntegrityError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        self.db.log_update(vid, "Note", f"Vehicle {assets.unit_label(vals['asset_code'], vals['reg'])} added to the fleet")
        if driver_id:
            self._assign(vid, driver_id)
        self.current_vid = vid
        self.on_change()

    def edit(self) -> None:
        v = self._vehicle()
        if not v:
            return
        vals = self._form(f"Edit {assets.unit_label(v['asset_code'], v['reg'])}", v, v["id"])
        if vals is not None:
            self._apply(v, vals, "Note")

    def delete(self) -> None:
        v = self._vehicle()
        if not v:
            return
        if QMessageBox.question(self, "Delete vehicle",
                                f"Delete {v['reg']} and its GPS history and updates?\n\n"
                                "Vehicles with dispatches, fuel or service records cannot be deleted - "
                                "set their status to Retired instead.") != QMessageBox.StandardButton.Yes:
            return
        try:
            with self.db.transaction():
                self.db.exec("DELETE FROM gps_points WHERE vehicle_id=?", (v["id"],))
                self.db.exec("DELETE FROM vehicle_updates WHERE vehicle_id=?", (v["id"],))
                self.db.exec("DELETE FROM vehicles WHERE id=?", (v["id"],))
        except IntegrityError:
            QMessageBox.warning(self, "Cannot delete", f"{v['reg']} is linked to dispatches, fuel or service "
                                                       "records. Set its status to Retired instead.")
            return
        self.current_vid = None
        self.on_change()

    def _post_update(self) -> None:
        v = self._vehicle()
        if not v:
            return
        fields = [Fld("kind", "Type", "choice", UPDATE_KINDS, default="Note"),
                  Fld("message", "Update", required=True), Fld("author", "Posted by")]
        dlg = RecordDialog(self.db, f"Post update - {v['reg']}", fields, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            self.db.log_update(v["id"], vals["kind"], vals["message"], vals["author"] or "User")
            self._load_updates()

    def _delete_update(self) -> None:
        sel = self.updates.selectionModel().selectedRows()
        if not sel:
            return
        if QMessageBox.question(self, "Delete update", "Delete the selected update?") == QMessageBox.StandardButton.Yes:
            self.db.x("DELETE FROM vehicle_updates WHERE id=?", (int(self.updates.item(sel[0].row(), 0).text()),))
            self._load_updates()

    def _sync_now(self) -> None:
        if not self.tracking.providers():
            self.open_services()
            return
        self.track_note.setText("Syncing with tracking services...")
        self.tracking.sync_all()

    def _tick(self) -> None:
        if self.isVisible():
            self.an.reset()
            self.refresh()
