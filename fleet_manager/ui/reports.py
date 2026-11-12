import csv
import os
from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (QApplication, QComboBox, QDateEdit, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QMessageBox, QVBoxLayout, QWidget)

from ..analytics import Analytics
from ..database import Database, Row, haversine_km
from ..records import TRAINING_FIELDS, TRIP_ACTIVITY_FIELDS, TRIP_SHEET_FIELDS
from ..report_data import REPORTS
from .responsive import AdaptiveBox, FlowLayout
from .common import RecordDialog, StatCard, button, export_table_csv, fill_table, label, make_table, more_button
from .printing import build_document, company_name, print_preview, save_pdf, table_html


def _month_start(d: date, back: int = 0) -> date:
    y, m = d.year, d.month - back
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1)


PERIODS = {
    "Last 30 days": lambda t: (t - timedelta(days=30), t),
    "This month": lambda t: (_month_start(t), t),
    "Last month": lambda t: (_month_start(t, 1), _month_start(t) - timedelta(days=1)),
    "Last 3 months": lambda t: (_month_start(t, 2), t),
    "Last 6 months": lambda t: (_month_start(t, 5), t),
    "This year": lambda t: (date(t.year, 1, 1), t),
    "Last 12 months": lambda t: (_month_start(t, 11), t),
}


class FuelCalculatorTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.engine = QDoubleSpinBox(); self.engine.setRange(0, 50); self.engine.setValue(5.0)
        self.distance = QDoubleSpinBox(); self.distance.setRange(0, 10000); self.distance.setValue(250.0)
        self.load = QDoubleSpinBox(); self.load.setRange(0, 50000); self.load.setValue(6000)
        self.economy = QDoubleSpinBox(); self.economy.setRange(1, 50); self.economy.setValue(8.5)
        self.price = QDoubleSpinBox(); self.price.setRange(0, 100); self.price.setValue(1.65)
        self.idle = QDoubleSpinBox(); self.idle.setRange(0, 100); self.idle.setValue(10)
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMaximumWidth(460)
        form = QFormLayout(panel)
        form.setContentsMargins(18, 16, 18, 16)
        form.setVerticalSpacing(10)
        form.addRow(label("Trip inputs", "sectionTitle"))
        for text, widget in (("Engine size (L)", self.engine), ("Distance (km)", self.distance),
                             ("Load (kg)", self.load), ("Fuel economy (km/L)", self.economy),
                             ("Fuel price ($/L)", self.price), ("Idle factor (%)", self.idle)):
            form.addRow(text, widget)
            widget.valueChanged.connect(self._calc)
        self.cards = {n: StatCard(n, t) for n, t in (("Fuel needed", "accent"), ("Fuel cost", "warn"),
                                                    ("Load per km", "blue"), ("Litres per engine L", "idle"))}
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, card in enumerate(self.cards.values()):
            grid.addWidget(card, i // 2, i % 2)
        results = QVBoxLayout()
        results.addLayout(grid)
        results.addWidget(label("Results update as you type. Idle factor adds a percentage for idling and "
                                "stop-start running.", "muted"))
        results.addStretch(1)
        box = AdaptiveBox(breakpoint=820, spacing=16)
        res_w = QWidget()
        res_w.setLayout(results)
        box.add(panel, 0)
        box.add(res_w, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(box)
        lay.addStretch(1)
        self._calc()

    def refresh(self) -> None:
        self._calc()

    def _calc(self) -> None:
        engine = self.engine.value() or 1.0
        distance = self.distance.value() or 0.0
        load = self.load.value() or 0.0
        economy = self.economy.value() or 1.0
        price = self.price.value() or 0.0
        idle = self.idle.value() or 0.0
        litres = (distance / economy) * (1 + idle / 100)
        cost = litres * price
        kg_per_km = load / distance if distance else 0.0
        per_engine = litres / engine if engine else 0.0
        self.cards["Fuel needed"].set(f"{litres:,.1f} L", f"{distance:,.0f} km at {economy:.1f} km/L")
        self.cards["Fuel cost"].set(f"${cost:,.2f}", f"${price:.2f} per litre")
        self.cards["Load per km"].set(f"{kg_per_km:,.1f} kg", "load carried per km")
        self.cards["Litres per engine L"].set(f"{per_engine:.2f}", f"{engine:.1f} L engine")


class TripSheetTab(QWidget):
    def __init__(self, db: Database, on_change) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.table = make_table()
        bar = FlowLayout()
        bar.addWidget(label("GPS km and variance are calculated from the vehicle's GPS track on the trip date.", "muted"))
        bar.addStretch(1)
        bar.addWidget(button("Export CSV", lambda: export_table_csv(self, self.table, "trip_sheets"), "ghost"))
        bar.addWidget(button("Add activity", self.add_activity, tip="Log a stop, delivery or fuel on the selected trip"))
        bar.addWidget(button("+  New trip sheet", self.add_trip, "primary"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        rows = self.db.q(
            """SELECT t.id, v.reg AS vehicle, dr.name AS driver, t.date, t.start_odometer, t.end_odometer,
                      (t.end_odometer - t.start_odometer) AS distance_km, t.gps_km, t.variance_pct, t.fuel_litres,
                      t.stop_count, t.status FROM trip_sheets t JOIN vehicles v ON v.id = t.vehicle_id
                      JOIN drivers dr ON dr.id = t.driver_id ORDER BY t.date DESC, t.id DESC""")
        fill_table(self.table, ["id", "Vehicle", "Driver", "Date", "Start", "End", "Distance km", "GPS km",
                                "Variance %", "Fuel (L)", "Stops", "Status"],
                   [[r[h] for h in ("id", "vehicle", "driver", "date", "start_odometer", "end_odometer",
                                    "distance_km", "gps_km", "variance_pct", "fuel_litres", "stop_count", "status")]
                    for r in rows])
        self.table.setColumnHidden(0, True)

    def add_trip(self) -> None:
        dlg = RecordDialog(self.db, "Add trip sheet", TRIP_SHEET_FIELDS, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            start = float(vals.get("start_odometer") or 0)
            end = float(vals.get("end_odometer") or 0)
            gps_km = 0.0
            pts = self.db.q(
                "SELECT lat, lon FROM gps_points WHERE vehicle_id=? AND substr(ts,1,10)=? ORDER BY ts",
                (vals["vehicle_id"], vals["date"]),
            )
            if len(pts) >= 2:
                gps_km = sum(haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(pts, pts[1:]))
            diff = end - start
            variance = ((gps_km - diff) / diff * 100) if diff else 0.0
            self.db.x(
                "INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer, end_odometer, fuel_litres, fuel_cost, stop_count, gps_km, variance_pct, notes, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (vals.get("dispatch_id"), vals["vehicle_id"], vals["driver_id"], vals["date"], start, end,
                 vals.get("fuel_litres") or 0, vals.get("fuel_cost") or 0, vals.get("stop_count") or 0,
                 gps_km, variance, vals.get("notes") or "", vals.get("status") or "Open"),
            )
            self.on_change()
            self.refresh()

    def add_activity(self) -> None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Trip sheets", "Select a trip sheet first.")
            return
        trip_id = int(self.table.item(sel[0].row(), 0).text())
        dlg = RecordDialog(self.db, "Add trip activity", TRIP_ACTIVITY_FIELDS, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            vals["trip_sheet_id"] = trip_id
            self.db.x(
                "INSERT INTO trip_activities (trip_sheet_id, ts, kind, odometer, location, notes, fuel_litres, fuel_cost) VALUES (?,?,?,?,?,?,?,?)",
                (trip_id, vals["ts"], vals["kind"], vals.get("odometer") or 0, vals.get("location") or "",
                 vals.get("notes") or "", vals.get("fuel_litres") or 0, vals.get("fuel_cost") or 0),
            )
            self.db.x(
                "UPDATE trip_sheets SET stop_count = (SELECT COUNT(*) FROM trip_activities WHERE trip_sheet_id=? AND kind='Stop') WHERE id=?",
                (trip_id, trip_id),
            )
            self.on_change()
            self.refresh()


class DriverTrainingTab(QWidget):
    def __init__(self, db: Database, on_change) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.table = make_table()
        bar = FlowLayout()
        bar.addWidget(label("Next due date is derived from the last date and interval when left blank.", "muted"))
        bar.addStretch(1)
        bar.addWidget(button("Export CSV", lambda: export_table_csv(self, self.table, "driver_training"), "ghost"))
        bar.addWidget(button("+  New training record", self.add_training, "primary"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table)
        self.refresh()

    def refresh(self) -> None:
        rows = self.db.q(
            """SELECT dt.id, dr.name AS driver, dt.title, dt.interval_days, dt.last_date, dt.next_due_date,
                      dt.trained_by, dt.status FROM driver_training dt JOIN drivers dr ON dr.id = dt.driver_id
                 ORDER BY dt.next_due_date ASC, dt.id DESC""")
        fill_table(self.table, ["id", "Driver", "Training", "Interval (days)", "Last date", "Next due", "Trainer", "Status"],
                   [[r[h] for h in ("id", "driver", "title", "interval_days", "last_date", "next_due_date", "trained_by", "status")]
                    for r in rows])
        self.table.setColumnHidden(0, True)

    def add_training(self) -> None:
        dlg = RecordDialog(self.db, "Add driver training", TRAINING_FIELDS, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.values()
            last_date = vals.get("last_date") or ""
            next_due = vals.get("next_due_date") or ""
            if not next_due and last_date:
                next_due = (date.fromisoformat(last_date) + timedelta(days=int(vals.get("interval_days") or 180))).isoformat()
            if not last_date and next_due:
                last_date = (date.fromisoformat(next_due) - timedelta(days=int(vals.get("interval_days") or 180))).isoformat()
            self.db.x(
                "INSERT INTO driver_training (driver_id, title, interval_days, last_date, next_due_date, trained_by, status, notes) VALUES (?,?,?,?,?,?,?,?)",
                (vals["driver_id"], vals["title"], vals.get("interval_days") or 180, last_date, next_due,
                 vals.get("trained_by") or "", vals.get("status") or "Current", vals.get("notes") or ""),
            )
            self.on_change()
            self.refresh()


class ReportsTab(QWidget):
    def __init__(self, db: Database, an: Analytics) -> None:
        super().__init__()
        self.db, self.an = db, an
        self.rows: list[Row] = []
        self.report = QComboBox()
        self.report.addItems(list(REPORTS))
        self.vehicle = QComboBox()
        self.start = QDateEdit(QDate.currentDate().addDays(-30))
        self.end = QDateEdit(QDate.currentDate())
        for de in (self.start, self.end):
            de.setCalendarPopup(True)
            de.setDisplayFormat("yyyy-MM-dd")
        self.report.setMinimumWidth(260)
        self.period = QComboBox()
        self.period.addItems(list(PERIODS) + ["Custom dates"])
        self.period.setCurrentText("Last 30 days")
        self.period.currentTextChanged.connect(self._period)
        for de in (self.start, self.end):
            de.dateChanged.connect(lambda *_: self._custom())
        bar = FlowLayout()
        for w in (self.report, self.vehicle, self.period, self.start, label("to", "muted"), self.end):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(more_button([("This report (.xlsx)", self.export_excel),
                                   ("All reports, one tab each (.xlsx)", self.export_excel_pack)], "Export to Excel"))
        bar.addWidget(more_button([("Print...", self.print_report), ("Save PDF...", self.export_pdf),
                                   ("Export CSV", self.export_csv)]))
        bar.addWidget(button("Run report", self.run, "primary"))
        self.status = label("", "muted")
        self.table = make_table()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table)
        lay.addWidget(self.status)

    def refresh(self) -> None:
        cur = self.vehicle.currentData()
        self.vehicle.clear()
        self.vehicle.addItem("All vehicles", None)
        for v in self.db.q("SELECT id, reg FROM vehicles ORDER BY reg"):
            self.vehicle.addItem(v["reg"], v["id"])
        i = self.vehicle.findData(cur)
        self.vehicle.setCurrentIndex(max(i, 0))
        self.run()

    def run(self) -> None:
        self.an.reset()
        fn = REPORTS[self.report.currentText()]
        self.rows = fn(self.an, self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd"),
                       self.vehicle.currentData())
        headers = list(self.rows[0]) if self.rows else []
        fill_table(self.table, headers, [[r[h] for h in headers] for r in self.rows])
        self.status.setText(f"{len(self.rows)} rows · {self.report.currentText()} · "
                            f"{self.start.date().toString('yyyy-MM-dd')} to {self.end.date().toString('yyyy-MM-dd')}")

    def _period(self, name: str) -> None:
        if name in PERIODS:
            s, e = PERIODS[name](date.today())
            for de, d in ((self.start, s), (self.end, e)):
                de.blockSignals(True)
                de.setDate(QDate(d.year, d.month, d.day))
                de.blockSignals(False)
            self.run()

    def _custom(self) -> None:
        self.period.blockSignals(True)
        self.period.setCurrentText("Custom dates")
        self.period.blockSignals(False)

    def _span(self) -> tuple[str, str]:
        return self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd")

    def _excel_path(self, what: str) -> str | None:
        s, e = self._span()
        name = "".join(ch for ch in f"{company_name(self.db)} - {what} {s} to {e}.xlsx" if ch not in '\\/:*?"<>|')
        path, _ = QFileDialog.getSaveFileName(self, "Export to Excel", name, "Excel workbook (*.xlsx)")
        return path or None

    def excel_sheets(self, all_reports: bool) -> list[tuple[str, list[Row]]]:
        s, e = self._span()
        names = [self.report.currentText()] + ([n for n in REPORTS if n != self.report.currentText()]
                                               if all_reports else [])
        sheets = []
        for n in names:
            self.an.reset()
            sheets.append((n, REPORTS[n](self.an, s, e, self.vehicle.currentData())))
        return sheets

    def write_excel(self, path: str, all_reports: bool) -> str:
        from ..excel import write_workbook
        s, e = self._span()
        return write_workbook(path, self.excel_sheets(all_reports), company_name(self.db), f"{s} to {e}",
                              self.vehicle.currentText(), self.db.actor())

    def export_excel(self) -> None:
        self._excel(False)

    def export_excel_pack(self) -> None:
        self._excel(True)

    def _excel(self, all_reports: bool) -> None:
        path = self._excel_path("management report" if all_reports else self.report.currentText()[:40])
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.write_excel(path, all_reports)
        except PermissionError:
            QMessageBox.warning(self, "Export to Excel", "The file is open in Excel. Close it and try again.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def export_csv(self) -> None:
        if not self.rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", f"{self.report.currentText()[:30]}.csv", "CSV (*.csv)")
        if path:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=list(self.rows[0]))
                w.writeheader()
                w.writerows(self.rows)

    def _document(self) -> tuple[QTextDocument, bool]:
        heads = list(self.rows[0])
        landscape = len(heads) > 7
        font = 9 if len(heads) <= 8 else 8 if len(heads) <= 14 else 6.5
        period = (f"{self.start.date().toString('dd MMM yyyy')} to {self.end.date().toString('dd MMM yyyy')}"
                  f" · {self.vehicle.currentText()} · {len(self.rows)} rows")
        doc = build_document(self.db, self.report.currentText(),
                             table_html(heads, [[r[h] for h in heads] for r in self.rows]), period, font)
        return doc, landscape

    def print_report(self) -> None:
        if not self.rows:
            QMessageBox.information(self, "Print", "Run a report with results first.")
            return
        doc, landscape = self._document()
        print_preview(self, doc, landscape)

    def export_pdf(self) -> None:
        if not self.rows:
            QMessageBox.information(self, "Save PDF", "Run a report with results first.")
            return
        doc, landscape = self._document()
        name = f"{company_name(self.db)} - {self.report.currentText()[:40]} {self.end.date().toString('yyyy-MM-dd')}"
        save_pdf(self, doc, "".join(ch for ch in name if ch not in '\\/:*?"<>|') + ".pdf", landscape)
