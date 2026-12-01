"""Dispatch > Live trips: every trip on the road, its live state, delays, the 24-hour accident clock, GPS alerts;
logging trip events; and the post-trip sheet that closes a trip with the custody locks."""
from datetime import datetime
from typing import Any, Callable

from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QLineEdit, QMessageBox, QScrollArea, QVBoxLayout, QWidget)

from .. import assets, trips
from ..database import Database, Row
from .common import StatCard, button, fill_table, label, make_table, more_button
from .responsive import FlowLayout, ResponsiveGrid, fit_to_screen

STATE_TEXT = {trips.EN_ROUTE: "EN ROUTE", trips.DELAYED: "DELAYED", trips.BREAKDOWN: "BREAKDOWN",
              trips.ACCIDENT: "ACCIDENT", trips.RETURNED: "PENDING TRIP SHEET", trips.CLOSED: "CLOSED"}
EVENT_HELP = {"CHECKPOINT": "Arrived at a checkpoint / border (enter the delay in minutes)",
              "DELAY": "Delay on the road (traffic, roadblock, weather, waiting)",
              "RESUMED": "Moving again after a checkpoint or delay",
              "BREAKDOWN": "Breakdown: truck on hold", "BREAKDOWN_CLEARED": "Breakdown fixed, moving again",
              "ACCIDENT": f"Accident: starts the {trips.ACCIDENT_REPORT_HOURS}-hour written report clock",
              "DRIVER_HANDOVER": "Driver change on the road (co-driver takes the wheel, or a new driver)",
              "TRAILER_SWAP": "Trailer swapped on the road (record the new trailer in Trailers > Couple)",
              "ARRIVED_DESTINATION": "Arrived at the final destination", "RETURNED_BASE": "Back at base",
              "NOTE": "Any other note on the trip"}


def _spin(maximum: float, decimals: int = 0, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setDecimals(decimals)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    if suffix:
        s.setSuffix(suffix)
    return s


def _stamp(text: str | None) -> QDateTimeEdit:
    w = QDateTimeEdit()
    w.setCalendarPopup(True)
    w.setDisplayFormat("yyyy-MM-dd HH:mm")
    value = QDateTime.fromString((text or "")[:16], "yyyy-MM-dd HH:mm")
    w.setDateTime(value if value.isValid() else QDateTime.currentDateTime())
    return w


class EventDialog(QDialog):
    def __init__(self, db: Database, d: Row, kind: str = "CHECKPOINT", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.d = db, d
        self.setWindowTitle(f"Trip event · {d['ref']}")
        fit_to_screen(self, 560, 420)
        self.kind = QComboBox()
        for k in trips.EVENT_TYPES:
            if k not in ("GPS_ALERT", "ACCIDENT_REPORT_FILED"):
                self.kind.addItem(k.replace("_", " ").title(), k)
        self.kind.setCurrentIndex(max(self.kind.findData(kind), 0))
        self.when = _stamp(None)
        self.location, self.details = QLineEdit(), QLineEdit()
        self.location.setPlaceholderText("e.g. Kasumbalesa border, Km 140 Likasi road")
        self.delay = _spin(10000, 0, " min")
        self.to_driver = QComboBox()
        for r in db.q("SELECT id, name FROM drivers WHERE status='Active' ORDER BY name"):
            self.to_driver.addItem(r["name"], r["id"])
        if d.get("co_driver_id"):
            self.to_driver.setCurrentIndex(max(self.to_driver.findData(d["co_driver_id"]), 0))
        self.help = label("", "muted")
        self.help.setWordWrap(True)
        self.form = QFormLayout()
        self.form.setVerticalSpacing(9)
        self.form.addRow("Event", self.kind)
        self.form.addRow("", self.help)
        self.form.addRow("When", self.when)
        self.form.addRow("Where", self.location)
        self.form.addRow("Delay", self.delay)
        self.form.addRow("New driver", self.to_driver)
        self.form.addRow("Details", self.details)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"{d['ref']} · {assets.unit_label(d.get('asset_code'), d.get('reg'))}", "sectionTitle"))
        lay.addLayout(self.form)
        lay.addWidget(box)
        self.kind.currentIndexChanged.connect(self._kind)
        self._kind()

    def _kind(self, *_: Any) -> None:
        k = self.kind.currentData()
        self.help.setText(EVENT_HELP.get(k, ""))
        self.form.setRowVisible(self.delay, k in ("CHECKPOINT", "DELAY", "BREAKDOWN"))
        self.form.setRowVisible(self.to_driver, k == "DRIVER_HANDOVER")

    def _save(self) -> None:
        k = self.kind.currentData()
        if k == "ACCIDENT" and not self.details.text().strip():
            QMessageBox.warning(self, "Accident", "Describe the accident (what happened, injuries, damage).")
            return
        try:
            trips.log(self.db, self.d["id"], k, location=self.location.text().strip(),
                      details=self.details.text().strip(), delay_mins=self.delay.value(),
                      from_driver_id=self.d["driver_id"] if k == "DRIVER_HANDOVER" else None,
                      to_driver_id=self.to_driver.currentData() if k == "DRIVER_HANDOVER" else None,
                      when=self.when.dateTime().toString("yyyy-MM-dd HH:mm:ss"))
        except ValueError as exc:
            QMessageBox.warning(self, "Trip event", str(exc))
            return
        self.accept()


class PostTripSheetDialog(QDialog):
    """Close the trip: times, delays, fuel, payload, waybill, driver split and the custody locks."""

    def __init__(self, db: Database, did: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.did = db, did
        self.d = db.one("""SELECT d.*, dr.name AS driver, co.name AS co_driver FROM dispatches d
                           JOIN drivers dr ON dr.id=d.driver_id LEFT JOIN drivers co ON co.id=d.co_driver_id
                           WHERE d.id=?""", (did,))
        sheet = db.one("SELECT * FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (did,)) or {}
        df = trips.sheet_defaults(db, did)
        self.setWindowTitle(f"Post-trip sheet · {self.d['ref']}")
        fit_to_screen(self, 720, 860)
        self.dep = _stamp(sheet.get("actual_departure_at") or df["actual_departure_at"])
        self.arr = _stamp(sheet.get("actual_arrival_destination_at") or df["actual_arrival_destination_at"])
        self.ret = _stamp(sheet.get("actual_return_to_base_at") or df["actual_return_to_base_at"]
                          or self.d["completed_at"])
        self.delay = _spin(1e5, 0, " min")
        self.delay.setValue(float(sheet.get("total_checkpoint_delay_mins") or df["total_checkpoint_delay_mins"] or 0))
        self.loading = _spin(1e5, 0, " min")
        self.loading.setValue(float(sheet.get("total_loading_unloading_mins") or 0))
        self.fuel, self.refuel = _spin(1e5, 1, " L"), _spin(1e5, 1, " L")
        self.fuel.setValue(float(sheet.get("actual_fuel_issued_l") or sheet.get("fuel_litres") or 0))
        self.refuel.setValue(float(sheet.get("post_trip_refuel_l") or 0))
        self.payload = _spin(1e4, 3, " t")
        self.payload.setValue(float(sheet.get("actual_payload_t") or df["actual_payload_t"] or 0))
        self.waybill = QLineEdit(sheet.get("waybill_number") or "")
        self.signed = QCheckBox("Delivery note signed by the receiver (scan attached under Trip documents)")
        self.signed.setChecked(bool(sheet.get("delivery_note_signed")))
        km = (sheet.get("end_odometer") or 0) - (sheet.get("start_odometer") or 0)
        self.p_km, self.p_h, self.c_km, self.c_h = (_spin(1e5, 0, " km"), _spin(1000, 1, " h"),
                                                    _spin(1e5, 0, " km"), _spin(1000, 1, " h"))
        self.p_km.setValue(float(sheet.get("primary_driver_km") or (km if not self.d["co_driver_id"] else km / 2)))
        self.c_km.setValue(float(sheet.get("co_driver_km") or (0 if not self.d["co_driver_id"] else km / 2)))
        self.p_h.setValue(float(sheet.get("primary_driver_hours") or 0))
        self.c_h.setValue(float(sheet.get("co_driver_hours") or 0))
        self.keys = QCheckBox("Keys returned")
        self.pouch = QCheckBox("Original trailer pouch returned to the safe")
        self.logbook = QCheckBox("Logbook verified")
        for w, key in ((self.keys, "keys_returned"), (self.pouch, "pouch_returned_to_safe"),
                       (self.logbook, "logbook_verified")):
            w.setChecked(bool(sheet.get(key)))
        self.pouch.setVisible(bool(self.d["trailer_id"]))
        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.addRow(label("Times", "sectionTitle"))
        form.addRow("Actual departure", self.dep)
        form.addRow("Arrived at destination", self.arr)
        form.addRow("Back at base", self.ret)
        form.addRow("Checkpoint / road delays", self.delay)
        form.addRow("Loading + unloading", self.loading)
        form.addRow(label("Load and fuel", "sectionTitle"))
        form.addRow("Fuel issued", self.fuel)
        form.addRow("Refuel after the trip", self.refuel)
        form.addRow("Actual payload", self.payload)
        form.addRow("Waybill number", self.waybill)
        form.addRow("", self.signed)
        form.addRow(label("Drivers", "sectionTitle"))
        form.addRow(f"{self.d['driver']} km", self.p_km)
        form.addRow(f"{self.d['driver']} hours", self.p_h)
        if self.d["co_driver_id"]:
            form.addRow(f"{self.d['co_driver']} km", self.c_km)
            form.addRow(f"{self.d['co_driver']} hours", self.c_h)
        form.addRow(label("Custody closeout (all required)", "sectionTitle"))
        for w in (self.keys, self.pouch, self.logbook):
            form.addRow("", w)
        body = QWidget()
        body.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Close the trip")
        ok.setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"Post-trip sheet · {self.d['ref']} · {self.d['origin']} > {self.d['destination']}",
                            "sectionTitle"))
        lay.addWidget(scroll, 1)
        lay.addWidget(box)

    def _save(self) -> None:
        fmt = "yyyy-MM-dd HH:mm:ss"
        v = {"actual_departure_at": self.dep.dateTime().toString(fmt),
             "actual_arrival_destination_at": self.arr.dateTime().toString(fmt),
             "actual_return_to_base_at": self.ret.dateTime().toString(fmt),
             "total_checkpoint_delay_mins": self.delay.value(), "total_loading_unloading_mins": self.loading.value(),
             "actual_fuel_issued_l": self.fuel.value(), "post_trip_refuel_l": self.refuel.value(),
             "actual_payload_t": self.payload.value(), "waybill_number": self.waybill.text().strip(),
             "delivery_note_signed": int(self.signed.isChecked()), "primary_driver_km": self.p_km.value(),
             "primary_driver_hours": self.p_h.value(), "co_driver_km": self.c_km.value(),
             "co_driver_hours": self.c_h.value(), "keys_returned": int(self.keys.isChecked()),
             "pouch_returned_to_safe": int(self.pouch.isChecked()), "logbook_verified": int(self.logbook.isChecked())}
        if v["actual_arrival_destination_at"] < v["actual_departure_at"] or \
                v["actual_return_to_base_at"] < v["actual_arrival_destination_at"]:
            QMessageBox.warning(self, "Post-trip sheet", "Times are out of order: departure, arrival, return.")
            return
        try:
            trips.close_sheet(self.db, self.did, v)
        except ValueError as exc:
            QMessageBox.warning(self, "Post-trip sheet", str(exc))
            return
        self.accept()


class TimelineDialog(QDialog):
    def __init__(self, db: Database, d: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Trip timeline · {d['ref']}")
        fit_to_screen(self, 980, 560)
        t = make_table()
        fill_table(t, ["When", "Event", "Where", "Delay min", "Details", "Driver change", "By", "Report due",
                       "Report filed"],
                   [[e["at"][:16], e["event_type"].replace("_", " "), e["location"] or "", e["delay_mins"] or "",
                     e["details"] or "", f"{e['from_driver'] or ''} > {e['to_driver']}" if e["to_driver"] else "",
                     e["reported_by"] or "", (e["report_due_at"] or "")[:16], (e["report_filed_at"] or "")[:16]]
                    for e in trips.events(db, d["id"])])
        alerts = trips.gps_alerts(db, d)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"{d['ref']} · {d['origin']} > {d['destination']}", "sectionTitle"))
        lay.addWidget(t, 1)
        if alerts:
            a = label("GPS: " + " · ".join(alerts), "loginError")
            a.setWordWrap(True)
            lay.addWidget(a)
        lay.addWidget(box)


class LiveTripsTab(QWidget):
    HEADERS = ["id", "Ref", "Horse", "Trailer", "Driver", "Co-driver", "Route", "State", "In state", "Delay",
               "Accident report", "Last event", "Last GPS", "Alerts", "ETA"]

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.cards = {n: StatCard(n) for n in ("On the road", "Delayed", "Breakdowns", "Accidents open",
                                               "Report overdue", "Pending trip sheet")}
        cards = ResponsiveGrid(min_item_width=150, max_columns=6)
        for c in self.cards.values():
            cards.add(c)
        bar = FlowLayout()
        self.updated = label("", "muted")
        bar.addWidget(self.updated, 1)
        for text, kind in (("Checkpoint / delay", "CHECKPOINT"), ("Breakdown", "BREAKDOWN"), ("Accident", "ACCIDENT")):
            bar.addWidget(button(text, lambda k=kind: self.log_event(k), "danger" if kind == "ACCIDENT" else ""))
        bar.addWidget(more_button([
            ("Resumed / moving again", lambda: self.log_event("RESUMED")),
            ("Breakdown cleared", lambda: self.log_event("BREAKDOWN_CLEARED")),
            ("Driver handover", lambda: self.log_event("DRIVER_HANDOVER")),
            ("Trailer swap", lambda: self.log_event("TRAILER_SWAP")),
            ("Arrived at destination", lambda: self.log_event("ARRIVED_DESTINATION")),
            ("Returned to base", lambda: self.log_event("RETURNED_BASE")), None,
            ("File accident report...", self.file_report), ("Timeline", self.timeline), ("Note", lambda: self.log_event("NOTE"))]))
        bar.addWidget(button("Post-trip sheet...", self.close_trip, "primary",
                             "Close a returned trip with times, fuel, driver split and custody locks"))
        self.table = make_table()
        self.table.doubleClicked.connect(lambda *_: self.timeline())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(cards)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)
        self.timer = QTimer(self)  # countdowns and GPS move on by themselves
        self.timer.timeout.connect(self.refresh)
        self.timer.start(60_000)

    def refresh(self) -> None:
        if not self.isVisible() and self.table.rowCount():
            return
        rows = trips.board(self.db)
        self._rows = {r["id"]: r for r in rows}
        fill_table(self.table, self.HEADERS, [
            [r["id"], r["ref"], assets.unit_label(r["asset_code"], r["reg"]),
             assets.unit_label(r["trailer_code"], r["trailer_plate"]), r["driver"], r["co_driver"] or "",
             r["route_name"] or f"{r['origin']} > {r['destination']}", STATE_TEXT.get(r["trip_state"], r["trip_state"]),
             f"{r['in_state_h']:.1f} h", f"{r['delay_mins']:.0f} min" if r["delay_mins"] else "",
             r["accident_clock"], r["last_event"] or "", (r["last_fix"] or "")[11:16] or "-",
             " · ".join(r["alerts"]), "LATE" if r["late"] else (r["planned_arrival_at"] or "")[:16]] for r in rows])
        self.table.setColumnHidden(0, True)
        for i, r in enumerate(rows):  # colour the state, the accident clock and alerts
            for col, red in ((7, r["trip_state"] in (trips.BREAKDOWN, trips.ACCIDENT)), (10, (r["accident_left_h"] or 0) < 0
                             or r["accident_left_h"] is not None and r["accident_left_h"] < 4), (13, bool(r["alerts"])),
                             (14, r["late"])):
                item = self.table.item(i, col)
                if item and red:
                    item.setForeground(Qt.GlobalColor.red)
        st = [r["trip_state"] for r in rows]
        self.cards["On the road"].set(str(sum(r["status"] == "In transit" for r in rows)))
        self.cards["Delayed"].set(str(st.count(trips.DELAYED)), f"{sum(r['late'] for r in rows)} past their ETA")
        self.cards["Breakdowns"].set(str(st.count(trips.BREAKDOWN)), "on hold")
        self.cards["Accidents open"].set(str(sum(1 for r in rows if r["accident_clock"])),
                                         f"{trips.ACCIDENT_REPORT_HOURS} h to file the report")
        self.cards["Report overdue"].set(str(sum(1 for r in rows if (r["accident_left_h"] or 0) < 0)))
        self.cards["Pending trip sheet"].set(str(st.count(trips.RETURNED)), "close with custody locks")
        self.updated.setText(f"Updated {datetime.now():%H:%M} · refreshes every minute")

    def _selected(self) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Live trips", "Select a trip first.")
            return None
        return self._rows.get(int(self.table.item(sel[0].row(), 0).text()))

    def log_event(self, kind: str) -> None:  # not "event": that would replace QWidget.event
        d = self._selected()
        if not d:
            return
        if d["status"] != "In transit":
            QMessageBox.information(self, "Live trips", "This trip is back; close it with the post-trip sheet.")
            return
        if EventDialog(self.db, d, kind, self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def file_report(self) -> None:
        d = self._selected()
        if not d or not d["accident_clock"]:
            if d:
                QMessageBox.information(self, "Accident report", "No open accident on this trip.")
            return
        from .documents import upload
        doc_id = upload(self, self.db, entity_type="dispatch", entity_id=d["id"], doc_type="Accident report",
                        lock_owner=True)
        if doc_id:
            trips.log(self.db, d["id"], "ACCIDENT_REPORT_FILED", document_id=doc_id)
            self.on_change()

    def timeline(self) -> None:
        d = self._selected()
        if d:
            TimelineDialog(self.db, d, self).exec()

    def close_trip(self) -> None:
        d = self._selected()
        if not d:
            return
        if d["trip_state"] != trips.RETURNED:
            QMessageBox.information(self, "Post-trip sheet", "First complete the trip (Dispatches > Complete trip): "
                                    "odometer, fuel and proof of delivery. It then waits here for its trip sheet.")
            return
        if PostTripSheetDialog(self.db, d["id"], self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()
