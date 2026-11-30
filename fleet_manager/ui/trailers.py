"""Fleet > Trailers: the trailer register (asset code + plate), coupling to horses and the coupling history."""
from typing import Callable

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QMessageBox, QVBoxLayout,
                               QWidget)

from .. import assets
from ..config import ASSET_PREFIX, TRAILER_STATUSES
from ..database import Database, IntegrityError, Row
from ..records import TRAILER_FIELDS
from .common import RecordDialog, button, export_table_csv, fill_table, label, make_table, more_button
from .responsive import FlowLayout, fit_to_screen
from .vault import hold_text

HEADERS = ["id", "Asset code", "Plate", "Type", "Capacity t", "Axles", "Coupled to", "Status", "Documents",
           "Original pouch", "Depot", "Chassis"]


class CoupleDialog(QDialog):
    def __init__(self, db: Database, t: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Couple {assets.unit_label(t['asset_code'], t['plate'])}")
        fit_to_screen(self, 520, 260)
        self.horse = QComboBox()
        for v in db.q("""SELECT v.id, v.asset_code, v.reg,
                                (SELECT t.asset_code FROM trailers t WHERE t.current_vehicle_id=v.id) AS has
                         FROM vehicles v WHERE v.truck_type='Tractor_Horse' AND v.status <> 'Retired'
                         ORDER BY v.asset_code"""):
            self.horse.addItem(assets.unit_label(v["asset_code"], v["reg"])
                               + (f"   (has {v['has']})" if v["has"] else ""), v["id"])
        self.horse.setCurrentIndex(max(self.horse.findData(t["current_vehicle_id"]), 0))
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("e.g. trailer swap at Kasumbalesa, puncture, reallocation")
        form = QFormLayout()
        form.addRow("Horse", self.horse)
        form.addRow("Reason", self.reason)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Couple")
        box.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(self.windowTitle(), "sectionTitle"))
        lay.addWidget(label("The horse's current trailer is uncoupled; both changes go into the coupling history.",
                            "muted"))
        lay.addLayout(form)
        lay.addWidget(box)


class HistoryDialog(QDialog):
    def __init__(self, rows: list[Row], title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        fit_to_screen(self, 900, 520)
        table = make_table()
        fill_table(table, ["Trailer", "Horse", "Coupled", "Uncoupled", "Dispatch", "Reason", "By"],
                   [[assets.unit_label(r["trailer_code"], r["trailer_plate"]),
                     assets.unit_label(r["horse_code"], r["horse_plate"]), r["coupled_at"][:16],
                     (r["uncoupled_at"] or "")[:16] or "coupled now", r["dispatch_ref"] or "", r["reason"] or "",
                     r["coupled_by"] or ""] for r in rows])
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(label(title, "sectionTitle"))
        lay.addWidget(table, 1)
        lay.addWidget(box)


class TrailersTab(QWidget):
    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search asset code, plate, type, horse...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.status = QComboBox()
        self.status.addItems(["All statuses", *TRAILER_STATUSES, "Coupled", "Not coupled"])
        self.status.currentIndexChanged.connect(self._filter)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        bar.addWidget(button("Couple to horse...", self.couple))
        bar.addWidget(button("Uncouple", self.uncouple, "ghost"))
        bar.addWidget(more_button([
            ("Edit trailer", self.edit), ("Original pouch returned to safe", self.return_pouch),
            ("Coupling history", self.history), ("All coupling history", self.all_history),
            None, ("Export CSV", lambda: export_table_csv(self, self.table, "trailers")),
            ("Delete trailer", self.delete)]))
        bar.addWidget(button("+  New trailer", self.add, "primary"))
        self.table = make_table()
        self.table.doubleClicked.connect(lambda *_: self.edit())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        rows = self.db.q("""SELECT t.*, v.asset_code AS horse_code, v.reg AS horse_plate FROM trailers t
                            LEFT JOIN vehicles v ON v.id = t.current_vehicle_id ORDER BY t.asset_code""")
        fill_table(self.table, HEADERS,
                   [[t["id"], t["asset_code"], t["plate"], t["trailer_type"], t["capacity_t"], t["axles"],
                     assets.unit_label(t["horse_code"], t["horse_plate"]) or "-", t["status"], hold_text(t["doc_hold"]),
                     t["pouch_status"] or "DISPATCH_SAFE", t["home_depot"] or "",
                     t["chassis_no"] or ""] for t in rows])
        self.table.setColumnHidden(0, True)
        self._filter()

    def _filter(self) -> None:
        text, st = self.search.text().lower(), self.status.currentText()
        col_coupled, col_status = HEADERS.index("Coupled to"), HEADERS.index("Status")
        shown = 0
        for r in range(self.table.rowCount()):
            cells = [self.table.item(r, c).text() if self.table.item(r, c) else "" for c in range(len(HEADERS))]
            hit = ((not text or any(text in c.lower() for c in cells[1:]))
                   and (st == "All statuses" or cells[col_status] == st
                        or (st == "Coupled" and cells[col_coupled] != "-")
                        or (st == "Not coupled" and cells[col_coupled] == "-")))
            self.table.setRowHidden(r, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()}")

    def _selected(self) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Trailers", "Select a trailer first.")
            return None
        return self.db.one("SELECT * FROM trailers WHERE id=?", (int(self.table.item(sel[0].row(), 0).text()),))

    def _form(self, title: str, values: Row, own_id: int | None) -> Row | None:
        while True:
            dlg = RecordDialog(self.db, title, TRAILER_FIELDS, values, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            values = dlg.values()
            values["asset_code"] = str(values["asset_code"]).strip().upper()
            values["plate"] = str(values["plate"]).strip().upper()
            problem = assets.code_problem(self.db, values["asset_code"], "trailers", own_id)
            if not problem and self.db.one("SELECT 1 AS x FROM trailers WHERE UPPER(plate)=? AND id <> ?",
                                           (values["plate"], own_id or -1)):
                problem = f"Plate {values['plate']} is already on another trailer."
            if not problem:
                return values
            QMessageBox.warning(self, "Trailer", problem)

    def add(self) -> None:
        v = self._form("New trailer", {"asset_code": assets.next_code(self.db, ASSET_PREFIX["trailer"])}, None)
        if v:
            self.db.x(f"INSERT INTO trailers ({', '.join(v)}) VALUES ({', '.join('?' * len(v))})", tuple(v.values()))
            self.on_change()

    def edit(self) -> None:
        t = self._selected()
        v = self._form(f"Edit {assets.unit_label(t['asset_code'], t['plate'])}", t, t["id"]) if t else None
        if t and v:
            self.db.x(f"UPDATE trailers SET {', '.join(f'{k}=?' for k in v)} WHERE id=?", (*v.values(), t["id"]))
            if v["status"] == "Retired" and t["current_vehicle_id"]:
                assets.uncouple(self.db, t["id"])
            self.on_change()

    def couple(self) -> None:
        t = self._selected()
        if not t:
            return
        if t["status"] != "Active":
            QMessageBox.warning(self, "Couple trailer", f"{t['asset_code']} is {t['status'].lower()}.")
            return
        dlg = CoupleDialog(self.db, t, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.horse.currentData() is not None:
            try:
                assets.couple(self.db, t["id"], dlg.horse.currentData(), reason=dlg.reason.text().strip())
            except ValueError as exc:
                QMessageBox.warning(self, "Couple trailer", str(exc))
                return
            self.on_change()

    def uncouple(self) -> None:
        t = self._selected()
        if t and t["current_vehicle_id"]:
            assets.uncouple(self.db, t["id"])
            self.on_change()

    def return_pouch(self) -> None:
        t = self._selected()
        if not t:
            return
        if t["pouch_status"] != "ISSUED_TO_DRIVER":
            QMessageBox.information(self, "Original pouch", f"The pouch of {t['asset_code']} is already in the safe.")
            return
        from ..verifier import return_pouch
        return_pouch(self.db, t["id"], "returned to the dispatch safe")
        self.on_change()

    def history(self) -> None:
        t = self._selected()
        if t:
            HistoryDialog(assets.coupling_history(self.db, trailer_id=t["id"]),
                          f"Coupling history - {assets.unit_label(t['asset_code'], t['plate'])}", self).exec()

    def all_history(self) -> None:
        HistoryDialog(assets.coupling_history(self.db), "Coupling history - all trailers", self).exec()

    def delete(self) -> None:
        t = self._selected()
        if not t or QMessageBox.question(self, "Delete trailer", f"Delete {t['asset_code']} ({t['plate']})?"
                                         ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.db.x("DELETE FROM trailers WHERE id=?", (t["id"],))
        except IntegrityError:
            QMessageBox.warning(self, "Cannot delete", "The trailer is on dispatches. Set it to Retired instead.")
            return
        self.on_change()
