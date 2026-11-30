from datetime import datetime
from html import escape
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QMessageBox, QScrollArea, QVBoxLayout, QWidget)

from ..database import Database, Row
from .responsive import AdaptiveBox, FlowLayout, fit_to_screen
from .common import Fld, RecordDialog, button, label, more_button
from .printing import build_document, print_preview, save_pdf, view_pdf

VEHICLE_INSPECTION_CHECKS = (
    "Tyres, wheels & spare wheel",
    "Service brakes & parking brake",
    "Lights, indicators & reflectors",
    "Windscreen, mirrors & wipers",
    "Horn, seat belts, doors & cab controls",
    "No leaks; oil, coolant & fluid levels OK",
    "Steering & suspension",
    "Chassis, body, coupling & load restraints",
    "Load within capacity and secured",
    "Triangles, first-aid kit & fire extinguisher",
    "Registration, insurance & papers on board",
    "Odometer, fuel level & damage recorded",
)
OPERATIONAL_CHECKS = (
    "Truck & driver match the dispatch",
    "Driver licence, fitness & training valid",
    "Known defects reviewed; vehicle is safe",
    "Route reviewed: fuel, checkpoints, roadblocks",
    "Schedule & movement log ready",
    "Company & local route rules reviewed",
    "Driver briefed on safety & driving standards",
    "Trip monitoring & support contact arranged",
    "Recovery & repair escalation known",
)
CHECKLISTS = (("Vehicle inspection", VEHICLE_INSPECTION_CHECKS), ("Operational", OPERATIONAL_CHECKS))

# wording used before v2.1 -> current wording (same order), so existing checklists keep their results
_OLD_WORDING = (
    "Tyres, wheels, and spare wheel are present and appear serviceable.",
    "Service brakes and parking brake operate correctly; no brake warning is showing.",
    "Headlights, brake lights, indicators, hazard lights, and reflectors work.",
    "Windscreen, windows, mirrors, and wipers provide clear visibility.",
    "Horn, seat belts, doors, and cab controls work correctly.",
    "No visible fluid leaks; engine oil, coolant, and other required fluid levels are acceptable.",
    "Steering and suspension show no obvious damage or unsafe condition.",
    "Chassis, body, trailer coupling, and load restraints are secure and undamaged.",
    "Load is within vehicle capacity, secured, and does not obstruct visibility.",
    "Required warning triangles, first-aid kit, fire extinguisher, and safety equipment are present.",
    "Vehicle registration, insurance, and other required documents are available and valid.",
    "Odometer reading, fuel level, and visible damage have been recorded.",
    "Vehicle and driver assignment match the dispatch plan.",
    "Driver licence, fitness for duty, and required training have been checked.",
    "Vehicle condition and known maintenance issues have been reviewed; vehicle is safe to operate.",
    "Route has been reviewed for fuel needs, delays, downtime, roadblocks, and checkpoints.",
    "Dispatch schedule and movement log are ready and accurate.",
    "Applicable company transport policies and local route requirements have been reviewed.",
    "Driver has been briefed on safety and expected driving standards.",
    "Trip monitoring and a support contact are arranged for the active trip.",
    "Recovery and repair escalation arrangements are known for this trip.",
)
BOX, TICK, CROSS = "&#9744;", "&#9745;", "&#9746;"  # rendered with Segoe UI Symbol in print


def migrate_wording(db: Database) -> None:
    if db.readonly:
        return
    new = VEHICLE_INSPECTION_CHECKS + OPERATIONAL_CHECKS
    if not db.one(f"SELECT 1 AS x FROM dispatch_checks WHERE item IN ({','.join('?' * len(_OLD_WORDING))}) LIMIT 1",
                  _OLD_WORDING):
        return
    with db.transaction():
        for old, cur in zip(_OLD_WORDING, new):
            db.exec("""UPDATE dispatch_checks SET item=? WHERE item=? AND NOT EXISTS (
                         SELECT 1 FROM dispatch_checks c2 WHERE c2.dispatch_id=dispatch_checks.dispatch_id AND c2.item=?)""",
                    (cur, old, cur))
            db.exec("DELETE FROM dispatch_checks WHERE item=?", (old,))


def _stamp(lbl: Any, who: str | None, when: str | None) -> None:
    """Compact 'SM 15:05' signature (initials + time); the full name and timestamp are in the tooltip."""
    if not who:
        lbl.setText("")
        lbl.setToolTip("")
        return
    initials = "".join(w[0] for w in who.replace("(mobile)", "").split()[:3]).upper()
    lbl.setText(f"{initials} {(when or '')[11:16]}")
    lbl.setToolTip(f"Checked by {who} at {when or ''}")


class CheckRow:
    """One checklist line: tick = OK, Defect box, short note. Saves on every change."""

    def __init__(self, tab: "PreDispatchTab", grid: QGridLayout, r: int, item: str) -> None:
        self.tab, self.item = tab, item
        self.ok = QCheckBox(item.replace("&", "&&"))  # a single & would become a keyboard shortcut
        self.defect = QCheckBox("Defect")
        self.defect.setStyleSheet("QCheckBox { color: #f87171; } QCheckBox::indicator:checked "
                                  "{ background: #f87171; border-color: #f87171; }")
        self.note = QLineEdit()
        self.note.setMinimumWidth(110)
        self.note.setPlaceholderText("note")
        self.who = label("", "muted")
        self.who.setStyleSheet("font-size: 8pt;")
        grid.addWidget(self.ok, r, 0)
        grid.addWidget(self.defect, r, 1)
        grid.addWidget(self.note, r, 2)
        grid.addWidget(self.who, r, 3)
        self.ok.toggled.connect(lambda on: self._changed("ok", on))
        self.defect.toggled.connect(lambda on: self._changed("defect", on))
        self.note.editingFinished.connect(lambda: self._changed("note", None))

    def show(self, row: Row) -> None:
        for w in (self.ok, self.defect, self.note):
            w.blockSignals(True)
        self.ok.setChecked(row["status"] == "Pass")
        self.defect.setChecked(row["status"] == "Fail")
        self.note.setText(row["notes"] or ("N/A" if row["status"] == "N/A" else ""))
        for w in (self.ok, self.defect, self.note):
            w.blockSignals(False)
        _stamp(self.who, row["checked_by"], row["checked_at"])
        self._style()

    def _style(self) -> None:
        need = self.defect.isChecked() and not self.note.text().strip()
        self.note.setStyleSheet("border: 1px solid #f87171;" if need else "")
        self.note.setPlaceholderText("describe the defect" if self.defect.isChecked() else "note")

    def _changed(self, what: str, on: bool | None) -> None:
        if what == "ok" and on:
            self.defect.blockSignals(True)
            self.defect.setChecked(False)
            self.defect.blockSignals(False)
        if what == "defect" and on:
            self.ok.blockSignals(True)
            self.ok.setChecked(False)
            self.ok.blockSignals(False)
            self.note.setFocus()
        note = self.note.text().strip()
        status = ("Pass" if self.ok.isChecked() else "Fail" if self.defect.isChecked()
                  else "N/A" if note.upper() == "N/A" else "Not checked")
        self.tab.save_check(self.item, status, note)
        self._style()


class PreDispatchTab(QWidget):
    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        migrate_wording(db)
        self.dispatch = QComboBox()
        self.dispatch.currentIndexChanged.connect(self.load_checks)
        self.summary = label("", "muted")
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        self.bar = QWidget()
        bar = FlowLayout(self.bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(label("Dispatch", "muted"))
        bar.addWidget(self.dispatch, 1)
        bar.addWidget(more_button([("Save PDF...", self.export_pdf), ("Print blank form", self.print_blank),
                                   ("Record handover", self.record_handover)]))
        bar.addWidget(button("View PDF", self.view_form, "ghost", "Open this checklist as a PDF"))
        bar.addWidget(button("Print checklist...", self.print_form, "primary"))
        self.rows: dict[str, CheckRow] = {}
        sections = AdaptiveBox(breakpoint=1150)
        for category, items in CHECKLISTS:
            panel = QFrame()
            panel.setObjectName("panel")
            pl = QVBoxLayout(panel)
            pl.setContentsMargins(14, 10, 14, 12)
            head = QHBoxLayout()
            head.addWidget(label(f"{category} ({len(items)})", "sectionTitle"))
            head.addStretch(1)
            head.addWidget(button("Clear", lambda c=category: self.set_all(c, False), "ghost"))
            head.addWidget(button("Tick all OK", lambda c=category: self.set_all(c, True)))
            pl.addLayout(head)
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(4)
            grid.setColumnStretch(0, 3)
            grid.setColumnStretch(2, 3)
            for r, item in enumerate(items):
                self.rows[item] = CheckRow(self, grid, r, item)
            pl.addLayout(grid)
            pl.addStretch(1)
            sections.add(panel, 1)
        body = sections
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.bar)
        layout.addWidget(self.summary)
        layout.addWidget(scroll, 1)
        self.refresh()

    def show_dispatch(self, dispatch_id: int) -> None:
        self.refresh()
        i = self.dispatch.findData(dispatch_id)
        if i >= 0:
            self.dispatch.setCurrentIndex(i)

    def refresh(self) -> None:
        current_id = self.dispatch.currentData()
        self.dispatch.blockSignals(True)
        self.dispatch.clear()
        for row in self.db.q(
            """SELECT d.id, d.ref, d.date, d.status, v.reg, dr.name AS driver FROM dispatches d
               JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
               WHERE d.status != 'Cancelled' ORDER BY CASE WHEN d.status='Completed' THEN 1 ELSE 0 END,
                     d.date DESC, d.id DESC"""):
            self.dispatch.addItem(f"{row['ref']}  ·  {row['date']}  ·  {row['reg']}  ·  {row['driver']}  ·  "
                                  f"{row['status']}", row["id"])
        index = self.dispatch.findData(current_id)
        self.dispatch.setCurrentIndex(index if index >= 0 else (0 if self.dispatch.count() else -1))
        self.dispatch.blockSignals(False)
        self.load_checks()

    def _ensure_checks(self, dispatch_id: int) -> None:
        if self.db.readonly:
            return
        for category, checks in CHECKLISTS:
            self.db.many("INSERT OR IGNORE INTO dispatch_checks (dispatch_id, category, item) VALUES (?,?,?)",
                         [(dispatch_id, category, item) for item in checks])

    def _checks(self, dispatch_id: int) -> list[Row]:
        self._ensure_checks(dispatch_id)
        return self.db.q("""SELECT * FROM dispatch_checks WHERE dispatch_id=?
                            ORDER BY CASE category WHEN 'Vehicle inspection' THEN 0 ELSE 1 END, id""", (dispatch_id,))

    def load_checks(self) -> None:
        dispatch_id = self.dispatch.currentData()
        for r in self.rows.values():
            r.ok.setEnabled(dispatch_id is not None)
            r.defect.setEnabled(dispatch_id is not None)
        if dispatch_id is None:
            self.summary.setText("No dispatches yet. Create a dispatch first, or print a blank form.")
            return
        rows = {r["item"]: r for r in self._checks(dispatch_id)}
        for item, w in self.rows.items():
            if item in rows:
                w.show(rows[item])
        self._summary(list(rows.values()))

    def _summary(self, rows: list[Row]) -> None:
        done = sum(r["status"] != "Not checked" for r in rows)
        fails = [r for r in rows if r["status"] == "Fail"]
        col = "#f87171" if fails else "#4ade80" if done == len(rows) else "#fbbf24"
        self.summary.setText(
            f"<span style='color:{col}; font-weight:600'>{done}/{len(rows)} checked · {len(fails)} defect(s)</span>"
            f" &nbsp;·&nbsp; Ticks save immediately and are signed as <b>{escape(self.db.actor())}</b>. "
            "Tick the box when the item is OK; tick Defect and add a note when it is not.")

    def save_check(self, item: str, status: str, note: str) -> None:
        dispatch_id = self.dispatch.currentData()
        if dispatch_id is None:
            return
        checked = status != "Not checked"
        self.db.x("UPDATE dispatch_checks SET status=?, notes=?, checked_by=?, checked_at=? WHERE dispatch_id=? AND item=?",
                  (status, note, self.db.actor() if checked else "",
                   datetime.now().strftime("%Y-%m-%d %H:%M:%S") if checked else None, dispatch_id, item))
        if status == "Fail" and note:  # the workshop gets a job for every described defect
            from ..workshop import defect_from_check
            defect_from_check(self.db, dispatch_id, item, note)
        rows = self._checks(dispatch_id)
        row = next(r for r in rows if r["item"] == item)
        _stamp(self.rows[item].who, row["checked_by"] if checked else "", row["checked_at"])
        self._summary(rows)

    def set_all(self, category: str, ok: bool) -> None:
        dispatch_id = self.dispatch.currentData()
        if dispatch_id is None:
            return
        items = dict(CHECKLISTS)[category]
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.db.transaction():
            for item in items:
                if ok:  # never overwrite a recorded defect when ticking everything
                    self.db.exec("""UPDATE dispatch_checks SET status='Pass', checked_by=?, checked_at=?
                                    WHERE dispatch_id=? AND item=? AND status != 'Fail'""",
                                 (self.db.actor(), now, dispatch_id, item))
                else:
                    self.db.exec("""UPDATE dispatch_checks SET status='Not checked', checked_by='', checked_at=NULL,
                                    notes='' WHERE dispatch_id=? AND item=?""", (dispatch_id, item))
        self.load_checks()

    def record_handover(self) -> None:
        dispatch_id = self.dispatch.currentData()
        if dispatch_id is None:
            return
        existing = self.db.one("SELECT * FROM dispatch_handover WHERE dispatch_id=?", (dispatch_id,))
        driver = self.db.one("SELECT dr.name FROM dispatches d JOIN drivers dr ON dr.id=d.driver_id WHERE d.id=?",
                             (dispatch_id,))
        me = self.db.actor()
        fields = (
            Fld("handed_over_by", "Handed over by", required=True),
            Fld("taken_over_by", "Driver taking over", required=True),
            Fld("inspected_by", "Inspection completed by", required=True),
            Fld("acknowledgement", "Handover/takeover", "choice",
                ("Not acknowledged", "Vehicle and documents handed over; condition reviewed")),
            Fld("notes", "Handover notes"),
        )
        values = {
            "handed_over_by": (existing or {}).get("handed_over_by") or me,
            "taken_over_by": (existing or {}).get("taken_over_by") or (driver["name"] if driver else ""),
            "inspected_by": (existing or {}).get("inspected_by") or me,
            "acknowledgement": ("Vehicle and documents handed over; condition reviewed"
                                if existing and existing["acknowledged"] else "Not acknowledged"),
            "notes": (existing or {}).get("notes") or "",
        }
        dialog = RecordDialog(self.db, "Record vehicle handover", fields, values, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = dialog.values()
        acknowledged = result["acknowledgement"] != "Not acknowledged"
        self.db.x(
            """INSERT INTO dispatch_handover
               (dispatch_id, handed_over_by, taken_over_by, inspected_by, acknowledged, acknowledged_at, notes)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(dispatch_id) DO UPDATE SET handed_over_by=excluded.handed_over_by,
                 taken_over_by=excluded.taken_over_by, inspected_by=excluded.inspected_by,
                 acknowledged=excluded.acknowledged, acknowledged_at=excluded.acknowledged_at,
                 notes=excluded.notes""",
            (dispatch_id, result["handed_over_by"], result["taken_over_by"], result["inspected_by"], int(acknowledged),
             datetime.now().isoformat(timespec="seconds") if acknowledged else None, result["notes"]))

    # ── printable form (one page: compact tick-box layout) ──
    def _form(self, dispatch_id: int | None) -> tuple[QTextDocument, str] | None:
        """Checklist + handover form; dispatch_id None gives a blank form to complete by hand."""
        me = self.db.actor()
        dispatch, handover = None, None
        if dispatch_id is not None:
            dispatch = self.db.one(
                """SELECT d.*, v.reg, v.model, v.odometer, dr.name AS driver FROM dispatches d
                   JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id WHERE d.id=?""",
                (dispatch_id,))
            if dispatch is None:
                return None
            checks = self._checks(dispatch_id)
            handover = self.db.one("SELECT * FROM dispatch_handover WHERE dispatch_id=?", (dispatch_id,))
        else:
            checks = [{"category": c, "item": i, "status": "", "checked_by": "", "notes": ""}
                      for c, items in CHECKLISTS for i in items]

        def v(key: str, f: str = "{}") -> str:
            return escape(f.format(dispatch[key])) if dispatch and dispatch[key] is not None else "&nbsp;"

        sym = "font-family:'Segoe UI Symbol'; font-size:10pt;"
        details = (
            "<table class='data' cellspacing='0'>"
            f"<tr><th width='13%'>Dispatch</th><td width='20%'>{v('ref')}</td><th width='11%'>Date</th>"
            f"<td width='20%'>{v('date')}</td><th width='13%'>Truck</th><td width='23%'>{v('reg')}</td></tr>"
            f"<tr><th>Driver</th><td>{v('driver')}</td><th>Route</th>"
            f"<td>{(v('origin') + ' to ' + v('destination')) if dispatch else '&nbsp;'}</td>"
            f"<th>Odometer</th><td>{v('odometer', '{:,.0f} km')}</td></tr></table>")

        def section(category: str) -> str:
            rows = [r for r in checks if r["category"] == category]
            body = ""
            for n, r in enumerate(rows, 1):
                st = r["status"]
                ok = TICK if st == "Pass" else BOX
                bad = CROSS if st == "Fail" else BOX
                note = escape(r["notes"] or ("N/A" if st == "N/A" else ""))
                body += (f"<tr class='{'alt' if n % 2 == 0 else ''}'><td width='6%' class='nw'>{n}</td>"
                         f"<td width='46%'>{escape(r['item'])}</td>"
                         f"<td width='8%' align='center' style=\"{sym}\">{ok}</td>"
                         f"<td width='12%' align='center' style=\"{sym}\">{bad}</td><td width='28%'>{note}&nbsp;</td></tr>")
            return (f"<h2>{category} checks</h2><table class='data' width='100%' cellspacing='0'><thead><tr><th>#</th>"
                    f"<th>Item</th><th class='nw'>OK</th><th class='nw'>Defect</th><th>Notes</th></tr></thead><tbody>{body}</tbody></table>")

        inspector = ((handover or {}).get("inspected_by")
                     or next((r["checked_by"] for r in checks if r.get("checked_by")), "") or me)
        signers = "".join(
            f"<tr><td width='26%'>{role}</td><td width='30%'>{escape(name or '') or '&nbsp;'}</td>"
            "<td width='28%' height='26'>&nbsp;</td><td width='16%'>&nbsp;</td></tr>"
            for role, name in (("Inspection completed by", inspector),
                               ("Handed over by", (handover or {}).get("handed_over_by") or me),
                               ("Driver taking over", (handover or {}).get("taken_over_by")
                                or (dispatch["driver"] if dispatch else ""))))
        done = sum(1 for r in checks if r["status"] not in ("", "Not checked"))
        fails = sum(1 for r in checks if r["status"] == "Fail")
        status = (f"<p><b>{done}/{len(checks)}</b> checked · <b>{fails}</b> defect(s). Do not release a vehicle with an "
                  "unresolved safety defect.</p>" if dispatch else
                  "<p>Tick OK or Defect for every item. Describe every defect in the notes column.</p>")
        side_by_side = ("<table width='100%' cellspacing='0' cellpadding='0'><tr>"
                        f"<td width='50%' valign='top'>{section('Vehicle inspection')}</td><td width='2%'></td>"
                        f"<td width='48%' valign='top'>{section('Operational')}</td></tr></table>")
        body = (details + status + side_by_side
                + "<h2>Handover &amp; acknowledgement</h2><p>Vehicle, keys, documents and recorded defects reviewed with "
                  "the driver, who accepts the vehicle in the condition recorded above.</p>"
                  "<table class='data' cellspacing='0'><thead><tr><th>Role</th><th>Name</th><th>Signature</th>"
                  f"<th>Date / time</th></tr></thead><tbody>{signers}</tbody></table>"
                + (f"<p><b>Notes:</b> {escape(handover['notes'])}</p>" if handover and handover["notes"] else ""))
        subtitle = (f"Dispatch {dispatch['ref']} · {dispatch['date']}" if dispatch
                    else f"Blank form · issued by {me}")
        name = f"{dispatch['ref']}_pre_dispatch_checklist.pdf" if dispatch else "blank_pre_dispatch_checklist.pdf"
        return build_document(self.db, "Pre-dispatch checklist", body, subtitle, 8), name

    def _current_form(self) -> tuple[QTextDocument, str] | None:
        dispatch_id = self.dispatch.currentData()
        if dispatch_id is None:
            QMessageBox.information(self, "Pre-dispatch checklist", "Select a dispatch first, or print a blank form.")
            return None
        return self._form(dispatch_id)

    def print_form(self) -> None:
        form = self._current_form()
        if form:
            print_preview(self, form[0])

    def view_form(self) -> None:
        form = self._current_form()
        if form:
            view_pdf(self, form[0], form[1])

    def print_blank(self) -> None:
        print_preview(self, self._form(None)[0])

    def export_pdf(self) -> None:
        form = self._current_form()
        if form:
            save_pdf(self, form[0], form[1])


def release_state(db: Database, dispatch_id: int) -> tuple[bool, list[str]]:
    """Can this load go out? Every check OK or N/A, no open defect, and the driver's countersign."""
    rows = db.q("SELECT status FROM dispatch_checks WHERE dispatch_id=?", (dispatch_id,))
    total = sum(len(items) for _, items in CHECKLISTS)
    done = sum(1 for r in rows if r["status"] in ("Pass", "N/A"))
    fails = sum(1 for r in rows if r["status"] == "Fail")
    todo = total - done - fails
    h = db.one("SELECT acknowledged FROM dispatch_handover WHERE dispatch_id=?", (dispatch_id,))
    missing = []
    if todo > 0:
        missing.append(f"{todo} checklist item(s) not ticked")
    if fails:
        missing.append(f"{fails} defect(s) to fix and re-check")
    if not (h and h["acknowledged"]):
        missing.append("driver countersign")
    return not missing, missing


class ReleaseDialog(QDialog):
    """Pops up on 'Start trip': both checklists plus the driver's countersign. The trip only starts when complete."""

    def __init__(self, db: Database, dispatch_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.dispatch_id = db, dispatch_id
        d = db.one("""SELECT d.ref, d.origin, d.destination, v.reg, dr.name AS driver FROM dispatches d
                      JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id WHERE d.id=?""",
                   (dispatch_id,))
        self.driver = d["driver"]
        self.setWindowTitle(f"Release load {d['ref']}")
        fit_to_screen(self, 1250, 900)
        self.checks = PreDispatchTab(db)
        self.checks.show_dispatch(dispatch_id)
        self.checks.bar.hide()
        self.checks.summary.hide()
        h = db.one("SELECT * FROM dispatch_handover WHERE dispatch_id=?", (dispatch_id,))
        self.sign = QCheckBox(f"Driver countersign: I, {self.driver}, inspected this vehicle and load with the "
                              "controller and accept it in the condition recorded above.")
        self.sign.setChecked(bool(h and h["acknowledged"]))
        self.sign.toggled.connect(self._countersign)
        self.state = label("", "muted")
        self.state.setTextFormat(Qt.TextFormat.RichText)
        self.state.setWordWrap(True)
        sign = QFrame()
        sign.setObjectName("panel")
        sl = QVBoxLayout(sign)
        sl.setContentsMargins(16, 12, 16, 12)
        sl.addWidget(label("Release and countersign", "sectionTitle"))
        sl.addWidget(label(f"Released by {db.actor()} (signed in). The driver signs in person: hand them the keyboard "
                           "or use the driver app.", "muted"))
        sl.addWidget(self.sign)
        sl.addWidget(self.state)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("Save and close")
        self.go = box.addButton("Approve and start trip", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setProperty("variant", "primary")
        box.accepted.connect(self._approve)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.addWidget(label(f"Release {d['ref']}  ·  {d['reg']}  ·  {self.driver}  ·  {d['origin']} to "
                            f"{d['destination']}", "pageTitle"))
        lay.addWidget(label("No load goes out before the checklist: tick every item, fix any defect, then the driver "
                            "countersigns.", "muted"))
        lay.addWidget(self.checks, 1)
        lay.addWidget(sign)
        lay.addWidget(box)
        self.timer = QTimer(self)  # ticks save as they are made; re-evaluate the release state continuously
        self.timer.timeout.connect(self._update)
        self.timer.start(400)
        self._update()

    def _countersign(self, on: bool) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        me = self.db.actor()
        self.db.x("""INSERT INTO dispatch_handover (dispatch_id, handed_over_by, taken_over_by, inspected_by,
                     acknowledged, acknowledged_at, notes) VALUES (?,?,?,?,?,?,'')
                     ON CONFLICT(dispatch_id) DO UPDATE SET handed_over_by=excluded.handed_over_by,
                       taken_over_by=excluded.taken_over_by, inspected_by=excluded.inspected_by,
                       acknowledged=excluded.acknowledged, acknowledged_at=excluded.acknowledged_at""",
                  (self.dispatch_id, me, self.driver, me, int(on), now if on else None))
        self._update()

    def _update(self) -> None:
        ok, missing = release_state(self.db, self.dispatch_id)
        self.go.setEnabled(ok)
        self.state.setText("<span style='color:#4ade80; font-weight:600'>Ready to release.</span>" if ok else
                           "<span style='color:#fbbf24; font-weight:600'>Still needed: " + ", ".join(missing) + "</span>")

    def _approve(self) -> None:
        if release_state(self.db, self.dispatch_id)[0]:
            self.timer.stop()
            self.accept()
