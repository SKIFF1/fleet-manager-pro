"""Fleet > Workshop: work orders for the workshop, their progress, and the maintenance targets scorecard."""
from datetime import date, timedelta
from html import escape
from typing import Any, Callable

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget)

from .. import workshop
from ..analytics import Analytics
from ..config import CURRENCY, WO_KINDS, WO_PRIORITIES, WO_PRIORITY_DAYS, WO_STATUSES, WO_TARGETS
from ..database import Database, Row
from .common import StatCard, button, export_table_csv, fill_table, label, make_table, more_button
from .printing import build_document, print_preview, table_html
from .responsive import FlowLayout, ResponsiveGrid, fit_to_screen

HEADERS = ["id", "Ref", "Truck", "Type", "Job", "Priority", "Status", "Opened", "Due", "Days open", "Workshop",
           "Assigned to", "Off road", "Cost", "Source"]


def _spin(maximum: float = 1e7, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setDecimals(decimals)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    if suffix:
        s.setSuffix(suffix)
    return s


class WorkOrderDialog(QDialog):
    """New job, or edit an open one."""

    def __init__(self, db: Database, w: Row | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.w = db, w
        self.setWindowTitle(f"Work order {w['ref']}" if w else "New work order")
        fit_to_screen(self, 620, 600)
        self.truck = QComboBox()
        for v in db.q("SELECT id, reg, model FROM vehicles WHERE status <> 'Retired' OR id=? ORDER BY reg",
                      (w["vehicle_id"] if w else None,)):
            self.truck.addItem(f"{v['reg']}  ·  {v['model']}", v["id"])
        self.kind, self.priority = QComboBox(), QComboBox()
        self.kind.addItems(WO_KINDS)
        self.priority.addItems(WO_PRIORITIES)
        self.priority.setCurrentText("Normal")
        self.title = QLineEdit()
        self.title.setPlaceholderText("e.g. Replace front brake pads")
        self.description = QPlainTextEdit()
        self.description.setFixedHeight(80)
        self.due = QDateEdit(QDate.currentDate().addDays(WO_PRIORITY_DAYS["Normal"]))
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("yyyy-MM-dd")
        self.due_km = _spin(1e8, 0, " km")
        self.off_road = QCheckBox("Truck is off the road while this is done (shows In workshop)")
        self.workshop, self.assigned = QLineEdit(), QLineEdit()
        self.workshop.setPlaceholderText("Own workshop, dealer, tyre shop...")
        self.assigned.setPlaceholderText("Mechanic or supplier")
        if w:
            self.truck.setCurrentIndex(max(self.truck.findData(w["vehicle_id"]), 0))
            self.kind.setCurrentText(w["kind"])
            self.priority.setCurrentText(w["priority"])
            self.title.setText(w["title"])
            self.description.setPlainText(w["description"] or "")
            if w["due_date"]:
                self.due.setDate(QDate.fromString(w["due_date"], "yyyy-MM-dd"))
            self.due_km.setValue(float(w["due_km"] or 0))
            self.off_road.setChecked(bool(w["off_road"]))
            self.workshop.setText(w["workshop"] or "")
            self.assigned.setText(w["assigned_to"] or "")
        else:  # a new job's due date follows its priority until the date is changed by hand
            self.priority.currentTextChanged.connect(
                lambda p: self.due.setDate(QDate.currentDate().addDays(WO_PRIORITY_DAYS.get(p, 7))))
        form = QFormLayout()
        form.setVerticalSpacing(9)
        for text, wdg in (("Truck *", self.truck), ("Type", self.kind), ("Job *", self.title),
                          ("Details", self.description), ("Priority", self.priority), ("Due by", self.due),
                          ("Due at odometer", self.due_km), ("", self.off_road), ("Workshop", self.workshop),
                          ("Assigned to", self.assigned)):
            form.addRow(text, wdg)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(self.windowTitle(), "sectionTitle"))
        lay.addLayout(form)
        lay.addWidget(box)

    def _save(self) -> None:
        if self.truck.currentData() is None or not self.title.text().strip():
            QMessageBox.warning(self, "Work order", "Choose the truck and describe the job.")
            return
        v = {"vehicle_id": self.truck.currentData(), "kind": self.kind.currentText(),
             "title": self.title.text().strip(), "description": self.description.toPlainText().strip(),
             "priority": self.priority.currentText(), "due_date": self.due.date().toString("yyyy-MM-dd"),
             "due_km": self.due_km.value() or None, "off_road": self.off_road.isChecked(),
             "workshop": self.workshop.text().strip(), "assigned_to": self.assigned.text().strip()}
        if self.w:
            self.db.x("""UPDATE work_orders SET vehicle_id=?, kind=?, title=?, description=?, priority=?, due_date=?,
                         due_km=?, off_road=?, workshop=?, assigned_to=? WHERE id=?""",
                      (v["vehicle_id"], v["kind"], v["title"], v["description"], v["priority"], v["due_date"],
                       v["due_km"], int(v["off_road"]), v["workshop"], v["assigned_to"], self.w["id"]))
        else:
            vid = v.pop("vehicle_id")
            kind, title, description = v.pop("kind"), v.pop("title"), v.pop("description")
            workshop.open_order(self.db, vid, kind, title, description, **v)
        self.accept()


class CompleteDialog(QDialog):
    """Close a job: what was done, odometer, labour and parts."""

    def __init__(self, db: Database, w: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Complete {w['ref']}")
        fit_to_screen(self, 560, 420)
        odo = db.one("SELECT odometer FROM vehicles WHERE id=?", (w["vehicle_id"],))["odometer"]
        self.work = QPlainTextEdit()
        self.work.setPlaceholderText("Work done, parts fitted, findings")
        self.work.setFixedHeight(90)
        self.odometer = _spin(1e8, 0, " km")
        self.odometer.setValue(float(odo or 0))
        self.labour, self.parts = _spin(), _spin()
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.addRow("Work done", self.work)
        form.addRow("Odometer", self.odometer)
        form.addRow(f"Labour ({CURRENCY})", self.labour)
        form.addRow(f"Parts ({CURRENCY})", self.parts)
        if w["kind"] == "Service":
            form.addRow("", label("Completing a service resets the truck's next service from this odometer and date.",
                                  "muted"))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Complete job")
        box.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"Complete {w['ref']} · {w['reg']} · {w['title']}", "sectionTitle"))
        lay.addLayout(form)
        lay.addWidget(box)


class TargetsDialog(QDialog):
    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Workshop targets")
        current = workshop.targets(db)
        self.spins: dict[str, QDoubleSpinBox] = {}
        form = QFormLayout()
        form.setVerticalSpacing(9)
        for key, (text, _default, unit) in WO_TARGETS.items():
            s = _spin(1e6, 2, f" {unit}")
            s.setValue(current[key])
            self.spins[key] = s
            form.addRow(text, s)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label("Targets the workshop is measured against", "sectionTitle"))
        lay.addLayout(form)
        lay.addWidget(box)

    def _save(self) -> None:
        workshop.set_targets(self.db, {k: s.value() for k, s in self.spins.items()})
        self.accept()


def job_card(db: Database, wid: int) -> Any:
    """Printable job card for the workshop, with sign-off lines."""
    w = next(x for x in workshop.orders(db) if x["id"] == wid)
    v = db.one("SELECT reg, model, odometer FROM vehicles WHERE id=?", (w["vehicle_id"],))
    info = [("Job card", w["ref"], "Truck", f"{v['reg']} {v['model']}"),
            ("Type", w["kind"], "Priority", w["priority"]), ("Opened", w["opened_at"][:16], "Due by", w["due_date"] or ""),
            ("Odometer", f"{v['odometer']:,.0f} km", "Due at", f"{w['due_km']:,.0f} km" if w["due_km"] else ""),
            ("Workshop", w["workshop"] or "", "Assigned to", w["assigned_to"] or ""),
            ("Status", w["status"], "Off the road", "Yes" if w["off_road"] else "No")]
    rows = "".join(f"<tr><th width='16%'>{a}</th><td width='34%'>{escape(str(b or ''))}</td>"
                   f"<th width='16%'>{c}</th><td width='34%'>{escape(str(d or ''))}</td></tr>" for a, b, c, d in info)
    lines = "".join("<tr><td height='26'>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td><td>&nbsp;</td></tr>" for _ in range(6))
    body = (f"<table class='data' cellspacing='0'>{rows}</table>"
            f"<h2>{escape(w['title'])}</h2><p>{escape(w['description'] or '').replace(chr(10), '<br>')}</p>"
            "<h2>Work done and parts</h2><table class='data' cellspacing='0'><thead><tr><th>Work / part</th>"
            f"<th width='12%'>Qty</th><th width='16%'>Hours</th><th width='18%'>Cost</th></tr></thead><tbody>{lines}"
            "</tbody></table>" + (f"<p><b>Recorded:</b> {escape(w['work_done'])}</p>" if w["work_done"] else "")
            + "<h2>Sign-off</h2><table class='data' cellspacing='0'><thead><tr><th>Role</th><th>Name</th>"
              "<th>Signature</th><th>Date</th></tr></thead><tbody>"
            + "".join(f"<tr><td width='25%'>{r}</td><td width='30%'>&nbsp;</td><td width='30%' height='30'>&nbsp;</td>"
                      "<td width='15%'>&nbsp;</td></tr>" for r in ("Mechanic", "Workshop supervisor", "Fleet controller"))
            + "</tbody></table>")
    return build_document(db, "Workshop job card", body, f"{w['ref']} · {v['reg']}")


class WorkshopTab(QWidget):
    def __init__(self, db: Database, an: Analytics, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.an, self.on_change = db, an, on_change
        self.cards = {name: StatCard(name, tone) for name, tone in (
            ("Open jobs", "blue"), ("Overdue", "bad"), ("Off the road", "warn"),
            ("On time (30 days)", "ok"), ("Availability (30 days)", "accent"))}
        cards = ResponsiveGrid(min_item_width=150, max_columns=5)
        for c in self.cards.values():
            cards.add(c)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search ref, truck, job, workshop...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.status = QComboBox()
        self.status.addItems(["Open jobs", "All", *WO_STATUSES])
        self.status.currentIndexChanged.connect(self.refresh)
        self.count = label("", "muted")
        self.start_btn = button("▶  Start", lambda: self._set("In progress"))
        self.parts_btn = button("Waiting parts", lambda: self._set("Waiting parts"), "ghost")
        self.done_btn = button("✓  Complete...", self.complete)
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        for b in (self.start_btn, self.parts_btn, self.done_btn):
            bar.addWidget(b)
        bar.addWidget(more_button([
            ("Open / edit job", self.edit), ("Print job card", self.print_card), None,
            ("Service jobs for trucks due", self.service_due), ("Targets...", self.edit_targets),
            ("Targets scorecard", self.print_scorecard), None,
            ("Export CSV", lambda: export_table_csv(self, self.table, "work_orders")),
            ("Remove (cancel) job", lambda: self._set("Cancelled"))]))
        bar.addWidget(button("+  New job", self.add, "primary"))
        self.table = make_table()
        self.table.setMinimumHeight(260)
        self.table.doubleClicked.connect(lambda *_: self.edit())
        self.table.itemSelectionChanged.connect(self._buttons)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(cards)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        choice = self.status.currentText()
        status = "Open" if choice == "Open jobs" else None if choice == "All" else choice
        rows = workshop.orders(self.db, status)
        fill_table(self.table, HEADERS, [
            [w["id"], w["ref"], w["reg"], w["kind"], w["title"], w["priority"],
             "OVERDUE" if w["overdue"] else w["status"], w["opened_at"][:10], w["due_date"] or "", w["days_open"],
             w["workshop"] or "", w["assigned_to"] or "", "Yes" if w["off_road"] else "", w["cost"] or "",
             w["source"]] for w in rows])
        self.table.setColumnHidden(0, True)
        everything = workshop.orders(self.db, "Open")
        today = date.today()
        k = workshop.kpis(self.db, (today - timedelta(days=30)).isoformat(), today.isoformat())
        t = workshop.targets(self.db)
        off = self.db.one("SELECT COUNT(*) AS n FROM vehicles WHERE status='In workshop'")["n"]
        self.cards["Open jobs"].set(str(len(everything)), f"{sum(w['priority'] in ('High', 'Urgent') for w in everything)}"
                                                         " high or urgent")
        self.cards["Overdue"].set(str(k["Overdue now"]), "past their due date")
        self.cards["Off the road"].set(str(off), "trucks in the workshop")
        self.cards["On time (30 days)"].set(f"{k['Jobs done on time %']:.0f}%", f"target {t['wo_target_on_time_pct']:g}%")
        self.cards["Availability (30 days)"].set(f"{k['Fleet availability %']:.1f}%",
                                                 f"target {t['wo_target_availability_pct']:g}%")
        self._filter()
        self._buttons()

    def _filter(self) -> None:
        text = self.search.text().lower()
        for r in range(self.table.rowCount()):
            hit = not text or any(text in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                                  for c in range(1, self.table.columnCount()))
            self.table.setRowHidden(r, not hit)
        self.count.setText(f"{sum(not self.table.isRowHidden(r) for r in range(self.table.rowCount()))} job(s)")

    def _selected(self, quiet: bool = False) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            if not quiet:
                QMessageBox.information(self, "Workshop", "Select a job first.")
            return None
        wid = int(self.table.item(sel[0].row(), 0).text())
        return next((w for w in workshop.orders(self.db) if w["id"] == wid), None)

    def _buttons(self) -> None:
        w = self._selected(quiet=True)
        st = w["status"] if w else ""
        self.start_btn.setVisible(st in ("Open", "Waiting parts"))
        self.parts_btn.setVisible(st in ("Open", "In progress"))
        self.done_btn.setVisible(st in workshop.OPEN)

    def add(self) -> None:
        if WorkOrderDialog(self.db, None, self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def edit(self) -> None:
        w = self._selected()
        if w and WorkOrderDialog(self.db, w, self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def _set(self, status: str) -> None:
        w = self._selected()
        if not w or w["status"] not in workshop.OPEN:
            return
        if status == "Cancelled" and QMessageBox.question(
                self, "Cancel job", f"Cancel {w['ref']} ({w['title']})?") != QMessageBox.StandardButton.Yes:
            return
        workshop.set_status(self.db, w["id"], status)
        self.on_change()

    def complete(self) -> None:
        w = self._selected()
        if not w or w["status"] not in workshop.OPEN:
            return
        dlg = CompleteDialog(self.db, w, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            workshop.complete(self.db, w["id"], dlg.work.toPlainText().strip(), dlg.odometer.value() or None,
                              dlg.labour.value(), dlg.parts.value())
            self.on_change()

    def service_due(self) -> None:
        ids = workshop.service_due_orders(self.db, self.an)
        self.on_change()
        QMessageBox.information(self, "Workshop", f"{len(ids)} service job(s) opened." if ids else
                                "No truck is due for service without an open service job.")

    def edit_targets(self) -> None:
        if TargetsDialog(self.db, self).exec() == QDialog.DialogCode.Accepted:
            self.refresh()

    def print_card(self) -> None:
        w = self._selected()
        if w:
            print_preview(self, job_card(self.db, w["id"]))

    def print_scorecard(self) -> None:
        today = date.today()
        s, e = (today - timedelta(days=30)).isoformat(), today.isoformat()
        rows = workshop.scorecard(self.db, s, e)
        body = table_html(["Target", "Actual", "Target value", "Unit", "Status"],
                          [[r["Target"], r["Actual"], r["Target value"], r["Unit"], r["Status"]] for r in rows])
        print_preview(self, build_document(self.db, "Workshop targets scorecard", body, f"{s} to {e}"))
