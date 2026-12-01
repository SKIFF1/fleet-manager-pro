"""Release at the gate (PC): actual resources against the plan, the 6-check recheck, and the gate pass."""
from html import escape
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLineEdit, QMessageBox,
                               QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import assets, verifier
from ..config import SUBSTITUTION_REASONS, TRIP_ATTACHMENTS
from ..database import Database, Row
from .common import button, fill_table, label, make_table
from .printing import build_document
from .responsive import FlowLayout, fit_to_screen

RESULT_COLOURS = {"PASS": "#4ade80", "FAIL": "#f87171"}


class ActualResourcesDialog(QDialog):
    """Step 1: what actually leaves (pre-filled with the plan); a different unit or driver needs a reason code."""

    def __init__(self, db: Database, d: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.d = db, d
        self.setWindowTitle(f"Release {d['ref']}: actual resources")
        fit_to_screen(self, 760, 520)
        self.truck, self.trailer, self.driver, self.co = QComboBox(), QComboBox(), QComboBox(), QComboBox()
        for v in db.q("SELECT id, asset_code, reg, truck_type FROM vehicles WHERE status <> 'Retired' ORDER BY asset_code"):
            self.truck.addItem(assets.unit_label(v["asset_code"], v["reg"]), v["id"])
        self.trailer.addItem("No trailer", None)
        for t in db.q("SELECT id, asset_code, plate FROM trailers WHERE status = 'Active' ORDER BY asset_code"):
            self.trailer.addItem(assets.unit_label(t["asset_code"], t["plate"]), t["id"])
        self.co.addItem("No co-driver", None)
        for r in db.q("SELECT id, name FROM drivers WHERE status = 'Active' ORDER BY name"):
            self.driver.addItem(r["name"], r["id"])
            self.co.addItem(r["name"], r["id"])
        self.plan = {"vehicle_id": d["vehicle_id"], "trailer_id": d["trailer_id"], "driver_id": d["driver_id"],
                     "co_driver_id": d["co_driver_id"]}
        for w, key in ((self.truck, "vehicle_id"), (self.trailer, "trailer_id"), (self.driver, "driver_id"),
                       (self.co, "co_driver_id")):
            w.setCurrentIndex(max(w.findData(self.plan[key]), 0))
            w.currentIndexChanged.connect(self._changed)
        self.reason = QComboBox()
        self.reason.addItems([""] + list(SUBSTITUTION_REASONS))
        self.note = QLineEdit()
        self.note.setPlaceholderText("What happened (e.g. HRS-001 gearbox, driver sick)")
        self.alert = label("", "loginError")
        self.alert.setWordWrap(True)
        form = QFormLayout()
        form.setVerticalSpacing(9)
        plan_names = self._names(self.plan)
        for text, w, key in (("Truck / horse", self.truck, "vehicle_id"), ("Trailer", self.trailer, "trailer_id"),
                             ("Driver", self.driver, "driver_id"), ("Co-driver", self.co, "co_driver_id")):
            form.addRow(text, w)
            form.addRow("", label(f"planned: {plan_names[key]}", "faint"))
        form.addRow("Substitution reason", self.reason)
        form.addRow("Note", self.note)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("Next: gate recheck")
        box.button(QDialogButtonBox.StandardButton.Ok).setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"{d['ref']} · step 1 of 4 · what actually leaves", "sectionTitle"))
        lay.addLayout(form)
        lay.addWidget(self.alert)
        lay.addWidget(box)
        self._changed()

    def _names(self, ids: dict[str, Any]) -> dict[str, str]:
        out = {}
        for key, w in (("vehicle_id", self.truck), ("trailer_id", self.trailer), ("driver_id", self.driver),
                       ("co_driver_id", self.co)):
            i = w.findData(ids[key])
            out[key] = w.itemText(i) if i >= 0 else ("none" if ids[key] is None else f"#{ids[key]}")
        return out

    def actual(self) -> dict[str, Any]:
        return {"vehicle_id": self.truck.currentData(), "trailer_id": self.trailer.currentData(),
                "driver_id": self.driver.currentData(), "co_driver_id": self.co.currentData()}

    def _changed(self, *_: Any) -> None:
        subs = verifier.substitutions(self.d, self.actual())
        self.reason.setEnabled(bool(subs))
        self.note.setEnabled(bool(subs))
        self.alert.setText(("Substitution / mismatch: the " + ", ".join(subs) + " differ(s) from the plan. "
                            "A reason code is required and the gate recheck runs on the actual resources.")
                           if subs else "")

    def _ok(self) -> None:
        a = self.actual()
        if a["co_driver_id"] and a["co_driver_id"] == a["driver_id"]:
            QMessageBox.warning(self, "Release", "The co-driver must be a different person from the driver.")
            return
        if verifier.substitutions(self.d, a) and not self.reason.currentText():
            QMessageBox.warning(self, "Release", "Choose the substitution reason code.")
            return
        self.accept()


class RecheckDialog(QDialog):
    """Step 2: read the physical documents and the trailer / pouch, run the 6 checks; all must PASS."""

    def __init__(self, db: Database, d: Row, actual: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.d, self.actual = db, d, actual
        self.setWindowTitle(f"Gate recheck {d['ref']}")
        fit_to_screen(self, 1040, 820)
        self.passed = False
        self.items = verifier.recheck_items(db, actual["vehicle_id"], actual.get("trailer_id"), actual["driver_id"],
                                            actual.get("co_driver_id"))
        self.docs = QTableWidget(len(self.items), 4)
        self.docs.setHorizontalHeaderLabels(["Owner", "Document", "Number read from the document", "Check"])
        self.docs.verticalHeader().setVisible(False)
        self.docs.verticalHeader().setDefaultSectionSize(40)
        h = self.docs.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.inputs: list[QLineEdit] = []
        for r, it in enumerate(self.items):
            for c, text in enumerate((it["owner"], it["label"])):
                cell = QTableWidgetItem(text)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.docs.setItem(r, c, cell)
            e = QLineEdit()
            e.setPlaceholderText("not in the vault" if not it["expected"] else "type or scan the number")
            e.textChanged.connect(lambda _t, row=r: self._mark(row))
            self.docs.setCellWidget(r, 2, e)
            self.docs.setItem(r, 3, QTableWidgetItem(""))
            self.inputs.append(e)
        self.docs.setMinimumHeight(min(60 + 40 * len(self.items), 380))
        self.trailer_plate, self.pouch_code, self.pouch_plate = QLineEdit(), QLineEdit(), QLineEdit()
        for w, hint in ((self.trailer_plate, "plate on the trailer itself"), (self.pouch_code, "asset code on the pouch label"),
                        (self.pouch_plate, "plate on the pouch label")):
            w.setPlaceholderText(hint)
        pairing = QFormLayout()
        if actual.get("trailer_id"):
            pairing.addRow("Trailer plate (unit)", self.trailer_plate)
            pairing.addRow("Pouch label: asset code", self.pouch_code)
            pairing.addRow("Pouch label: plate", self.pouch_plate)
        self.results = make_table()
        self.results.setMinimumHeight(220)
        self.mode = verifier.match_mode(db)
        bar = FlowLayout()
        bar.addWidget(label(f"Serial match mode: {self.mode.replace('_', ' ').lower()} · required attachments: "
                            + ", ".join(t for t in TRIP_ATTACHMENTS if actual.get("trailer_id")
                                        or t != "Trailer pairing confirmation"), "muted"), 1)
        bar.addWidget(button("Scan documents...", self._scan, "", "Scan or photograph a document: every vault "
                             "number found in it is filled in"))
        bar.addWidget(button("Attach trip document...", self._attach, "ghost"))
        bar.addWidget(button("Run the 6 checks", self.run, "primary"))
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.addWidget(label("Documents read at the gate", "sectionTitle"))
        bl.addWidget(self.docs)
        if actual.get("trailer_id"):
            bl.addWidget(label("Trailer and original document pouch", "sectionTitle"))
            bl.addLayout(pairing)
        bl.addLayout(bar)
        bl.addWidget(label("Results", "sectionTitle"))
        bl.addWidget(self.results)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = self.box.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Next: hard-stop checklist")
        self.ok.setProperty("variant", "primary")
        self.ok.setVisible(False)  # shown only when all 6 checks pass
        self.box.accepted.connect(self.accept)
        self.box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"{d['ref']} · step 2 of 4 · gate recheck (every check must pass)", "sectionTitle"))
        lay.addWidget(scroll, 1)
        lay.addWidget(self.box)

    def _mark(self, row: int) -> None:
        it, text = self.items[row], self.inputs[row].text()
        ok = bool(text) and bool(it["expected"]) and verifier.serial_matches(text, it["expected"], self.mode)
        self.docs.item(row, 3).setText("" if not text else "match" if ok else "MISMATCH")
        self.ok.setVisible(False)  # anything typed after a run needs a new run

    def _scan(self) -> None:
        from .. import scanner
        from .scan import ScanDialog
        expected = [it["expected"] for it in self.items if it["expected"]]
        dlg = ScanDialog(self, "Scan a document at the gate", expected)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if not dlg.text and dlg.image is not None and scanner.ocr_available():
            dlg.text = scanner.read_text(dlg.image)
        hits = scanner.matches_in(dlg.text, expected, self.mode)
        filled = 0
        for it, e in zip(self.items, self.inputs):
            if it["expected"] in hits and not e.text():
                e.setText(hits[it["expected"]] if verifier.serial_matches(hits[it["expected"]], it["expected"], self.mode)
                          else it["expected"])
                filled += 1
        QMessageBox.information(self, "Gate recheck", f"{filled} document number(s) found in the scan and filled in."
                                if filled else "No vault document number was found in this scan: type the numbers in.")

    def _attach(self) -> None:
        from .documents import upload
        upload(self, self.db, entity_type="dispatch", entity_id=self.d["id"], doc_type=TRIP_ATTACHMENTS[1],
               lock_owner=True)

    def run(self) -> None:
        entered = {(it["owner_type"], it["owner_id"], it["doc_code"]): e.text() for it, e in zip(self.items, self.inputs)}
        res = verifier.run_checks(self.db, self.d["id"], self.actual, entered, self.trailer_plate.text(),
                                  self.pouch_code.text(), self.pouch_plate.text())
        fill_table(self.results, ["#", "Check", "Result", "Detail"],
                   [[r["check_no"], r["check_name"], r["result"], r["detail"]] for r in res])
        for r in range(self.results.rowCount()):
            item = self.results.item(r, 2)
            item.setForeground(Qt.GlobalColor.green if item.text() == "PASS" else Qt.GlobalColor.red)
        self.results.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.passed = all(r["result"] == "PASS" for r in res)
        self.ok.setVisible(self.passed)
        if not self.passed:
            QMessageBox.warning(self, "Gate recheck", "Release blocked: "
                                + ", ".join(f"check {r['check_no']} ({r['check_name']})" for r in res if r["result"] == "FAIL")
                                + " failed. The failure is recorded; fix it and run the checks again.")


def gate_pass(db: Database, did: int) -> Any:
    """Single-page Off-Site Gate Pass."""
    d = db.one("""SELECT d.*, v.asset_code AS horse_code, v.reg, t.asset_code AS trailer_code, t.plate AS trailer_plate,
                         dr.name AS driver, dr.licence_no, co.name AS co_driver, co.licence_no AS co_licence
                  FROM dispatches d JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
                  LEFT JOIN trailers t ON t.id=d.trailer_id LEFT JOIN drivers co ON co.id=d.co_driver_id
                  WHERE d.id=?""", (did,))
    run = verifier.runs(db, did)
    last = [r for r in run if r["run_no"] == run[0]["run_no"]] if run else []
    rows = [("Gate pass", d["gate_pass_no"] or "(not released)", "Dispatch", d["ref"]),
            ("Released", (d["released_at"] or "")[:16], "Released by", d["released_by"] or ""),
            ("Horse / truck", assets.unit_label(d["horse_code"], d["reg"]), "Trailer",
             assets.unit_label(d["trailer_code"], d["trailer_plate"]) or "none"),
            ("Driver", f"{d['driver']} ({d['licence_no'] or 'no licence no.'})", "Co-driver",
             f"{d['co_driver']} ({d['co_licence'] or '-'})" if d["co_driver"] else "none"),
            ("Route", d["route_name"] or f"{d['origin']} > {d['destination']}", "Requested by",
             " · ".join(x for x in (d["requested_by"], d["order_ref"]) if x)),
            ("Cargo", f"{d['product_line']} · {d['loaded_t'] if d['loaded_t'] is not None else d['tonnage']:g} t",
             "Expected back", (d["planned_arrival_at"] or d["required_date"] or "")[:16]),
            ("Substitution", f"{d['substitution_reason']}: {d['substitution_note']}" if d["substitution_reason"] else "none",
             "Trailer pouch", "Original issued to driver" if d["trailer_id"] else "-")]
    info = "".join(f"<tr><th width='17%'>{a}</th><td width='33%'>{escape(str(b or ''))}</td>"
                   f"<th width='17%'>{c}</th><td width='33%'>{escape(str(e or ''))}</td></tr>" for a, b, c, e in rows)
    checks = "".join(f"<tr><td>{r['check_no']}</td><td>{escape(r['check_name'])}</td><td><b>{r['result']}</b></td>"
                     f"<td>{escape(r['detail'][:120])}</td></tr>" for r in last)
    sign = "".join(f"<tr><td width='28%'>{role}</td><td width='32%'>&nbsp;</td><td width='25%' height='30'>&nbsp;</td>"
                   f"<td width='15%'>&nbsp;</td></tr>" for role in ("Dispatcher", "Gate security", "Driver", "Co-driver"))
    body = (f"<table class='data' cellspacing='0'>{info}</table><h2>Gate recheck</h2>"
            "<table class='data' cellspacing='0'><thead><tr><th>#</th><th>Check</th><th>Result</th><th>Detail</th></tr>"
            f"</thead><tbody>{checks}</tbody></table><h2>Signatures</h2>"
            "<table class='data' cellspacing='0'><thead><tr><th>Role</th><th>Name</th><th>Signature</th><th>Time</th>"
            f"</tr></thead><tbody>{sign}</tbody></table>"
            "<p class='muted'>Valid for this trip only. Security: check the horse and trailer plates and asset codes "
            "against this pass before opening the gate.</p>")
    return build_document(db, "Off-site gate pass", body, f"{d['gate_pass_no'] or ''} · {d['ref']}")
