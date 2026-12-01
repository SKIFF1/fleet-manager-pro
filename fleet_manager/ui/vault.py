"""Documents > Compliance vault: DRC documents per horse / truck, trailer and driver, with versions, expiry and holds."""
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget)

from .. import vault
from ..config import MAX_UPLOAD_MB
from ..database import Database, Row
from .common import StatCard, button, export_table_csv, fill_table, label, make_table, more_button
from .responsive import FlowLayout, ResponsiveGrid, fit_to_screen

HEADERS = ["id", "Owner type", "Owner", "Document", "Number", "Issued", "Expires", "Days left", "State", "Version",
           "Capture", "Added by", "SHA-256"]
STATE_TEXT = {"VALID": "Valid", "EXPIRING_SOON": "EXPIRING SOON", "EXPIRED": "EXPIRED", "NO_EXPIRY": "No expiry",
              "EXPIRED_ARCHIVED": "Archived"}


def hold_text(hold: str | None) -> str:
    """Short list-column text for an owner's document hold."""
    if not hold:
        return "OK"
    return "EVAL OVERDUE" if hold.startswith("EVALUATION_OVERDUE") else "ON HOLD"


class VaultDocDialog(QDialog):
    """Add a document or renew one: owner, type, number, dates and the scan / file."""

    def __init__(self, db: Database, owner_type: str = "vehicle", owner_id: int | None = None, doc_code: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Add / renew compliance document")
        fit_to_screen(self, 620, 520)
        self.kind = QComboBox()
        for key, (_t, text) in vault.OWNERS.items():
            self.kind.addItem(text, key)
        self.owner, self.doc = QComboBox(), QComboBox()
        self.number = QLineEdit()
        self.number.setPlaceholderText("Exactly as printed (policy / certificate / serial number)")
        self.issue, self.expiry = QDateEdit(QDate.currentDate()), QDateEdit(QDate.currentDate().addYears(1))
        for w in (self.issue, self.expiry):
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd")
        self.has_issue = QCheckBox("Issue date known")
        self.has_issue.setChecked(True)
        self.file = QLineEdit()
        self.file.setReadOnly(True)
        self.file.setPlaceholderText("Scan or photo of the document (PDF, JPG, PNG)")
        self.scanned = QCheckBox("This is a scan / photo taken now (capture mode SCAN)")
        self.notes = QLineEdit()
        self.current = label("", "muted")
        self.current.setWordWrap(True)
        pick = button("Choose file...", self._choose, "ghost")
        scan = button("Scan / photo...", self._scan, "", "Webcam or photo: straightened, cleaned, number and dates read")
        frow = QHBoxLayout()
        frow.addWidget(self.file, 1)
        frow.addWidget(pick)
        frow.addWidget(scan)
        self.suggested = label("", "muted")
        self.suggested.setWordWrap(True)
        self._scan_bytes: bytes | None = None
        form = QFormLayout()
        form.setVerticalSpacing(9)
        for text, w in (("Owner type", self.kind), ("Owner *", self.owner), ("Document *", self.doc),
                        ("", self.current), ("Number *", self.number), ("", self.suggested), ("Issue date", self.issue),
                        ("", self.has_issue), ("Expiry date", self.expiry), ("File *", frow), ("", self.scanned),
                        ("Notes", self.notes)):
            form.addRow(text, w) if not isinstance(w, QHBoxLayout) else form.addRow(text, w)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label("Add / renew compliance document", "sectionTitle"))
        lay.addWidget(label("Renewing archives the current version (kept with its scan and number).", "muted"))
        lay.addLayout(form)
        lay.addWidget(box)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self.owner.currentIndexChanged.connect(self._show_current)
        self.doc.currentIndexChanged.connect(self._doc_changed)
        self.has_issue.toggled.connect(self.issue.setEnabled)
        self.kind.setCurrentIndex(max(self.kind.findData(owner_type), 0))
        self._kind_changed()
        if owner_id is not None:
            self.owner.setCurrentIndex(max(self.owner.findData(owner_id), 0))
        if doc_code:
            self.doc.setCurrentIndex(max(self.doc.findData(doc_code), 0))
        self._path: Path | None = None

    def _kind_changed(self, *_: Any) -> None:
        kind = self.kind.currentData()
        self.owner.blockSignals(True)
        self.owner.clear()
        for o in vault.owners(self.db, kind):
            self.owner.addItem(vault.owner_name(self.db, kind, o["id"]), o["id"])
        self.owner.blockSignals(False)
        self.doc.blockSignals(True)
        self.doc.clear()
        for t in vault.types_for(kind):
            self.doc.addItem(t.label + ("" if t.required else "  (if needed)"), t.code)
        self.doc.blockSignals(False)
        self._doc_changed()

    def _doc_changed(self, *_: Any) -> None:
        t = vault.BY_CODE.get(self.doc.currentData())
        self.expiry.setEnabled(bool(t and t.expires))
        self._show_current()

    def _show_current(self, *_: Any) -> None:
        if self.owner.currentData() is None or not self.doc.currentData():
            self.current.setText("")
            return
        cur = vault.active(self.db, self.kind.currentData(), self.owner.currentData(), self.doc.currentData())
        self.current.setText(f"Current: {cur['document_number']} · version {cur['version']}"
                             + (f" · expires {cur['expiry_date']}" if cur["expiry_date"] else "")
                             + " → this becomes version " + str(cur["version"] + 1) if cur else "No current version.")

    def _scan(self) -> None:
        from PySide6.QtCore import QDate
        from .scan import ScanDialog
        dlg = ScanDialog(self, "Scan " + (self.doc.currentText() or "document"))
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.image is None:
            return
        self._scan_bytes, self._path = dlg.jpeg(), None
        self.file.setText("scan.jpg (cleaned scan)")
        self.scanned.setChecked(True)
        f = dlg.found
        if f["numbers"] and not self.number.text().strip():
            self.number.setText(str(f["numbers"][0]))
        for w, key in ((self.expiry, "expiry"), (self.issue, "issue")):
            if f.get(key):
                w.setDate(QDate.fromString(str(f[key]), "yyyy-MM-dd"))
        if f["numbers"] or f.get("expiry"):
            self.suggested.setText("Filled in from the scan (OCR): check the number and dates against the document. "
                                   + ("Other numbers seen: " + ", ".join(map(str, f["numbers"][1:5])) if len(f["numbers"]) > 1
                                      else ""))

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose the scan", "", "Documents (*.pdf *.jpg *.jpeg *.png)")
        if path:
            p = Path(path)
            if p.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
                QMessageBox.warning(self, "File", f"The file is larger than {MAX_UPLOAD_MB} MB.")
                return
            self._path, self._scan_bytes = p, None
            self.file.setText(p.name)

    def _save(self) -> None:
        if self.owner.currentData() is None:
            QMessageBox.warning(self, "Vault", "Choose the owner.")
            return
        if not self._path and not self._scan_bytes:
            QMessageBox.warning(self, "Vault", "Attach the scan or file of the document.")
            return
        t = vault.BY_CODE[self.doc.currentData()]
        try:
            vault.add_version(
                self.db, self.kind.currentData(), self.owner.currentData(), t.code,
                document_number=self.number.text(),
                expiry_date=self.expiry.date().toString("yyyy-MM-dd") if t.expires else None,
                issue_date=self.issue.date().toString("yyyy-MM-dd") if self.has_issue.isChecked() else None,
                data=self._scan_bytes if self._scan_bytes else self._path.read_bytes(),
                filename=f"{t.code.lower()}_scan.jpg" if self._scan_bytes else self._path.name,
                capture_mode="SCAN" if self.scanned.isChecked() else "FILE_UPLOAD", notes=self.notes.text().strip())
        except (vault.VaultError, OSError) as exc:
            QMessageBox.warning(self, "Vault", str(exc))
            return
        self.accept()


class VaultTab(QWidget):
    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.cards = {name: StatCard(name) for name in ("Active documents", "Expiring ≤30 days", "Expired",
                                                         "Owners on hold", "Missing required", "Archived versions")}
        cards = ResponsiveGrid(min_item_width=150, max_columns=6)
        for c in self.cards.values():
            cards.add(c)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search asset code, plate, driver, document, number...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.owner_type = QComboBox()
        self.owner_type.addItem("All owners", None)
        for key, (_t, text) in vault.OWNERS.items():
            self.owner_type.addItem(text + "s", key)
        self.view = QComboBox()
        self.view.addItems(["Active documents", "Expiring and expired", "Expired archive", "All versions"])
        for w in (self.owner_type, self.view):
            w.currentIndexChanged.connect(self.refresh)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.owner_type)
        bar.addWidget(self.view)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        bar.addWidget(button("View scan", self.view_scan, "ghost"))
        bar.addWidget(more_button([
            ("Renew selected...", self.renew), ("Version history", self.history), None,
            ("Missing required documents", self.show_missing), ("Owners on hold", self.show_holds),
            ("Run expiry check now", self.run_check), None,
            ("Export CSV", lambda: export_table_csv(self, self.table, "compliance_vault"))]))
        bar.addWidget(button("+  Add / renew...", self.add, "primary"))
        self.table = make_table()
        self.table.doubleClicked.connect(lambda *_: self.view_scan())
        self.last = label("", "faint")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(cards)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.last)

    def refresh(self) -> None:
        view = self.view.currentText()
        status = {"Active documents": vault.ACTIVE, "Expiring and expired": vault.ACTIVE,
                  "Expired archive": vault.ARCHIVED}.get(view)
        rows = vault.records(self.db, status, self.owner_type.currentData())
        if view == "Expiring and expired":
            rows = [r for r in rows if r["state"] in ("EXPIRING_SOON", "EXPIRED")]
        rows.sort(key=lambda r: (r["days_left"] is None, r["days_left"] if r["days_left"] is not None else 0))
        fill_table(self.table, HEADERS, [
            [r["id"], vault.OWNERS[r["owner_type"]][1], r["owner"], r["label"], r["document_number"],
             r["issue_date"] or "", r["expiry_date"] or "", "" if r["days_left"] is None else r["days_left"],
             STATE_TEXT.get(r["state"], r["state"]), r["version"],
             f"{r['capture_device']} {r['capture_mode'].replace('_', ' ').lower()}", r["created_by"] or "",
             (r["sha256_hash"] or "")[:12]] for r in rows])
        self.table.setColumnHidden(0, True)
        s = vault.summary(self.db)
        self.cards["Active documents"].set(str(s["active"]))
        self.cards["Expiring ≤30 days"].set(str(s["expiring"]), "renew soon")
        self.cards["Expired"].set(str(s["expired"]), "owner on hold")
        self.cards["Owners on hold"].set(str(s["held"]), "blocked from dispatch")
        self.cards["Missing required"].set(str(s["missing"]), "documents not in the vault")
        self.cards["Archived versions"].set(str(s["archived"]))
        last = self.db.setting("vault_last_check", "")
        self.last.setText(f"Expiry check runs on start-up and every {vault.CHECK_EVERY_HOURS} hours"
                          + (f" · last run {last[:16]}" if last else ""))
        self._filter()

    def _filter(self) -> None:
        text = self.search.text().lower()
        for r in range(self.table.rowCount()):
            hit = not text or any(text in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                                  for c in range(1, self.table.columnCount()))
            self.table.setRowHidden(r, not hit)
        self.count.setText(f"{sum(not self.table.isRowHidden(r) for r in range(self.table.rowCount()))} document(s)")

    def _selected(self) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Vault", "Select a document first.")
            return None
        return self.db.one("SELECT * FROM compliance_documents WHERE id=?",
                           (int(self.table.item(sel[0].row(), 0).text()),))

    def add(self) -> None:
        if VaultDocDialog(self.db, parent=self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def renew(self) -> None:
        r = self._selected()
        if r and VaultDocDialog(self.db, r["owner_type"], r["owner_id"], r["doc_code"], self).exec() == \
                QDialog.DialogCode.Accepted:
            self.on_change()

    def view_scan(self) -> None:
        r = self._selected()
        if not r:
            return
        if not r["document_id"]:
            QMessageBox.information(self, "Vault", "No scan is stored with this version.")
            return
        from .documents import open_document
        open_document(self, self.db, r["document_id"])

    def history(self) -> None:
        r = self._selected()
        if not r:
            return
        rows = vault.history(self.db, r["owner_type"], r["owner_id"], r["doc_code"])
        _table_dialog(self, f"Versions · {vault.owner_name(self.db, r['owner_type'], r['owner_id'])} · "
                            f"{vault.BY_CODE[r['doc_code']].label}",
                      ["Version", "Number", "Issued", "Expires", "Status", "Added", "By", "Archived", "Archived by",
                       "SHA-256"],
                      [[x["version"], x["document_number"], x["issue_date"] or "", x["expiry_date"] or "",
                        x["status"], (x["created_at"] or "")[:16], x["created_by"], (x["archived_at"] or "")[:16],
                        x["archived_by"] or "", (x["sha256_hash"] or "")[:16]] for x in rows])

    def show_missing(self) -> None:
        rows = [[vault.OWNERS[t][1], vault.owner_name(self.db, t, o["id"]), m]
                for t in vault.OWNERS for o in vault.owners(self.db, t) for m in vault.missing(self.db, t, o["id"])]
        _table_dialog(self, "Missing required documents", ["Owner type", "Owner", "Document"], rows)

    def show_holds(self) -> None:
        rows = [[vault.OWNERS[t][1], vault.owner_name(self.db, t, o["id"]), o["doc_hold"]]
                for t in vault.OWNERS for o in vault.owners(self.db, t) if o["doc_hold"]]
        _table_dialog(self, "Owners on hold (blocked from dispatch)", ["Owner type", "Owner", "Hold"], rows)

    def run_check(self) -> None:
        c = vault.check_expiries(self.db)
        self.on_change()
        QMessageBox.information(self, "Expiry check", f"{c['held']} owner(s) on hold · {c['expired']} expired · "
                                                      f"{c['expiring']} expiring within 30 days.")


def _table_dialog(parent: QWidget, title: str, headers: list[str], rows: list[list[Any]]) -> None:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    fit_to_screen(dlg, 980, 520)
    t = make_table()
    fill_table(t, headers, rows)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    box.rejected.connect(dlg.reject)
    lay = QVBoxLayout(dlg)
    lay.addWidget(label(title, "sectionTitle"))
    lay.addWidget(t, 1) if rows else lay.addWidget(label("Nothing to show.", "muted"), 1)
    lay.addWidget(box)
    dlg.exec()
