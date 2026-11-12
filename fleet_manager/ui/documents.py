import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QFrame, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget)

from ..config import DOC_ENTITIES, DOC_TYPES, DOC_WARN_DAYS
from ..database import Database, Row
from ..documents import (EXPIRING_TYPES, DocumentError, add_file, content, expiries, for_entity, human_size,
                         owner_label, sync_record_expiry)
from .responsive import FlowLayout, ResponsiveGrid, fit_to_screen
from .common import StatCard, button, fill_table, label, make_table, more_button

OWNER_SQL = {
    "driver": "SELECT id, name AS label FROM drivers ORDER BY name",
    "vehicle": "SELECT id, reg AS label FROM vehicles ORDER BY reg",
    "dispatch": "SELECT id, ref || '  ' || date AS label FROM dispatches ORDER BY date DESC, id DESC",
    "fuel": """SELECT f.id, v.reg || '  ' || f.date || '  ' || f.litres || ' L' AS label FROM fuel_logs f
               JOIN vehicles v ON v.id=f.vehicle_id ORDER BY f.date DESC, f.id DESC""",
    "trip": """SELECT t.id, v.reg || '  ' || t.date AS label FROM trip_sheets t
               JOIN vehicles v ON v.id=t.vehicle_id ORDER BY t.date DESC, t.id DESC""",
}
# owner names in the same query (one round trip, not one per row: matters on the cloud database)
OWNER_JOINS = """LEFT JOIN drivers o_dr ON d.entity_type='driver' AND o_dr.id=d.entity_id
                 LEFT JOIN vehicles o_v ON d.entity_type='vehicle' AND o_v.id=d.entity_id
                 LEFT JOIN dispatches o_ds ON d.entity_type='dispatch' AND o_ds.id=d.entity_id
                 LEFT JOIN fuel_logs o_f ON d.entity_type='fuel' AND o_f.id=d.entity_id
                 LEFT JOIN vehicles o_fv ON o_fv.id=o_f.vehicle_id
                 LEFT JOIN trip_sheets o_t ON d.entity_type='trip' AND o_t.id=d.entity_id
                 LEFT JOIN vehicles o_tv ON o_tv.id=o_t.vehicle_id"""
OWNER_NAME_SQL = ("COALESCE(o_dr.name, o_v.reg, o_ds.ref, o_fv.reg || ' ' || o_f.date, o_tv.reg || ' ' || o_t.date)")
FILE_FILTER = "Documents & images (*.pdf *.jpg *.jpeg *.png *.heic *.webp *.doc *.docx *.xls *.xlsx *.txt);;All files (*)"


def open_document(parent: QWidget, db: Database, doc_id: int) -> None:
    """Open with the default Windows app (PDF viewer, Photos, Word...) from a private temp copy."""
    try:
        name, data = content(db, doc_id)
    except DocumentError as exc:
        QMessageBox.warning(parent, "Open document", str(exc))
        return
    folder = Path(tempfile.gettempdir()) / "FleetManagerPro" / str(doc_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name or f"document_{doc_id}")
    path.write_bytes(data)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def save_document_as(parent: QWidget, db: Database, doc_id: int) -> None:
    name, data = content(db, doc_id)
    path, _ = QFileDialog.getSaveFileName(parent, "Save document", name, "All files (*)")
    if path:
        Path(path).write_bytes(data)


class UploadDialog(QDialog):
    """Pick a file and describe it: type, who/what it belongs to, expiry."""

    def __init__(self, db: Database, parent: QWidget | None = None, entity_type: str | None = None,
                 entity_id: int | None = None, doc_type: str | None = None, lock_owner: bool = False,
                 require_file: bool = True) -> None:
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Upload document")
        self.setMinimumWidth(520)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        self.path.setPlaceholderText("Choose a PDF, photo or scan...")
        browse = button("Browse...", self._browse)
        file_row = QHBoxLayout()
        file_row.addWidget(self.path, 1)
        file_row.addWidget(browse)
        self.title = QLineEdit()
        self.doc_type = QComboBox()
        self.doc_type.addItems(DOC_TYPES)
        if doc_type:
            self.doc_type.setCurrentText(doc_type)
        self.owner_type = QComboBox()
        for key, name in DOC_ENTITIES.items():
            self.owner_type.addItem(name, key)
        self.owner = QComboBox()
        self.owner_type.currentIndexChanged.connect(self._load_owners)
        self.has_expiry = QCheckBox("Expires on")
        self.expiry = QDateEdit(QDate.currentDate().addYears(1))
        self.expiry.setCalendarPopup(True)
        self.expiry.setDisplayFormat("yyyy-MM-dd")
        self.expiry.setEnabled(False)
        self.has_expiry.toggled.connect(self.expiry.setEnabled)
        self.has_expiry.setChecked(self.doc_type.currentText() in EXPIRING_TYPES)
        self.doc_type.currentTextChanged.connect(lambda t: self.has_expiry.setChecked(t in EXPIRING_TYPES))
        exp_row = QHBoxLayout()
        exp_row.addWidget(self.has_expiry)
        exp_row.addWidget(self.expiry, 1)
        self.notes = QLineEdit()
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.addRow("File *", file_row)
        form.addRow("Title", self.title)
        form.addRow("Document type", self.doc_type)
        form.addRow("Belongs to", self.owner_type)
        form.addRow("", self.owner)
        form.addRow("Expiry", exp_row)
        form.addRow("Notes", self.notes)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(label("Upload document", "sectionTitle"))
        lay.addLayout(form)
        lay.addWidget(box)
        self.require_file = require_file
        if entity_type:
            self.owner_type.setCurrentIndex(max(self.owner_type.findData(entity_type), 0))
        self._load_owners()
        if entity_id is not None:
            self.owner.setCurrentIndex(max(self.owner.findData(entity_id), 0))
        if lock_owner:
            self.owner_type.setEnabled(False)
            self.owner.setEnabled(False)

    def _load_owners(self) -> None:
        kind = self.owner_type.currentData()
        self.owner.clear()
        sql = OWNER_SQL.get(kind)
        self.owner.setVisible(bool(sql))
        if sql:
            for r in self.db.q(sql):
                self.owner.addItem(str(r["label"]), r["id"])

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose document", "", FILE_FILTER)
        if path:
            self.set_path(path)

    def set_path(self, path: str) -> None:
        self.path.setText(path)
        if not self.title.text():
            self.title.setText(Path(path).stem.replace("_", " "))

    def values(self) -> Row:
        kind = self.owner_type.currentData()
        return {"path": self.path.text(), "title": self.title.text().strip(), "doc_type": self.doc_type.currentText(),
                "entity_type": kind, "entity_id": self.owner.currentData() if kind in OWNER_SQL else None,
                "expiry_date": self.expiry.date().toString("yyyy-MM-dd") if self.has_expiry.isChecked() else None,
                "notes": self.notes.text().strip()}

    def _ok(self) -> None:
        v = self.values()
        if self.require_file and not v["path"]:
            QMessageBox.warning(self, "Upload document", "Choose a file to upload.")
            return
        if v["entity_type"] in OWNER_SQL and v["entity_id"] is None and self.owner.isEnabled():
            QMessageBox.warning(self, "Upload document", f"Choose which {DOC_ENTITIES[v['entity_type']].lower()} "
                                                         "this document belongs to.")
            return
        self.accept()


def upload(parent: QWidget, db: Database, **kw) -> int | None:
    """Show the upload dialog and store the file; returns the new document id."""
    dlg = UploadDialog(db, parent, **kw)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    v = dlg.values()
    try:
        return add_file(db, v["path"], v["doc_type"], v["entity_type"], v["entity_id"], title=v["title"],
                        expiry_date=v["expiry_date"], notes=v["notes"])
    except (DocumentError, OSError) as exc:
        QMessageBox.warning(parent, "Upload document", str(exc))
        return None


class DocumentsPanel(QFrame):
    """Attachments for one record (a dispatch, fuel fill, driver...). Files picked before the record exists
    are held and stored by commit() once it has an id."""

    def __init__(self, db: Database, entity_type: str, title: str = "Documents", default_type: str = "Other") -> None:
        super().__init__()
        self.setObjectName("panel")
        self.db, self.entity_type, self.default_type = db, entity_type, default_type
        self.entity_id: int | None = None
        self.pending: list[Row] = []
        self.table = make_table()
        self.table.setMinimumHeight(110)
        self.table.doubleClicked.connect(lambda *_: self._open())
        head = FlowLayout()
        head.addWidget(label(title, "sectionTitle"))
        head.addStretch(1)
        head.addWidget(button("Remove", self._remove, "ghost"))
        head.addWidget(button("Open", self._open, "ghost"))
        head.addWidget(button("+  Attach file", self._attach))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.addLayout(head)
        lay.addWidget(self.table)

    def set_entity(self, entity_id: int | None) -> None:
        self.entity_id = entity_id
        self.refresh()

    def refresh(self) -> None:
        rows = [[d["id"], d["doc_type"], d["title"], human_size(d["size_bytes"]), d["uploaded_by"], d["uploaded_at"]]
                for d in (for_entity(self.db, self.entity_type, self.entity_id) if self.entity_id else [])]
        rows += [["", p["doc_type"], p["title"] + "  (saved with this record)", human_size(Path(p["path"]).stat().st_size),
                  self.db.actor(), "pending"] for p in self.pending]
        fill_table(self.table, ["id", "Type", "Title", "Size", "Uploaded by", "When"], rows)
        self.table.setColumnHidden(0, True)

    def count(self, doc_type: str | None = None) -> int:
        stored = for_entity(self.db, self.entity_type, self.entity_id) if self.entity_id else []
        items = [d["doc_type"] for d in stored] + [p["doc_type"] for p in self.pending]
        return sum(1 for t in items if doc_type is None or t == doc_type)

    def _attach(self) -> None:
        dlg = UploadDialog(self.db, self, self.entity_type, self.entity_id, self.default_type,
                           lock_owner=True, require_file=True)
        if self.entity_id is None:
            dlg.owner.setVisible(False)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        if self.entity_id is None:
            self.pending.append(v)
        else:
            try:
                add_file(self.db, v["path"], v["doc_type"], self.entity_type, self.entity_id, title=v["title"],
                         expiry_date=v["expiry_date"], notes=v["notes"])
            except (DocumentError, OSError) as exc:
                QMessageBox.warning(self, "Attach file", str(exc))
        self.refresh()

    def commit(self, entity_id: int) -> None:
        for v in self.pending:
            add_file(self.db, v["path"], v["doc_type"], self.entity_type, entity_id, title=v["title"],
                     expiry_date=v["expiry_date"], notes=v["notes"])
        self.pending.clear()
        self.set_entity(entity_id)

    def _selected(self) -> int | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            return None
        text = self.table.item(sel[0].row(), 0).text()
        return int(text) if text else None

    def _open(self) -> None:
        did = self._selected()
        if did:
            open_document(self, self.db, did)

    def _remove(self) -> None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            return
        did = self._selected()
        if did is None:  # pending file
            pending_rows = [r for r in range(self.table.rowCount()) if not self.table.item(r, 0).text()]
            idx = pending_rows.index(sel[0].row()) if sel[0].row() in pending_rows else -1
            if idx >= 0:
                self.pending.pop(idx)
        elif QMessageBox.question(self, "Remove document", "Delete this document?") == QMessageBox.StandardButton.Yes:
            self.db.x("DELETE FROM documents WHERE id=?", (did,))
        self.refresh()


class DocumentsDialog(QDialog):
    """All documents of one driver / vehicle / fuel fill, with attach / open / remove."""

    def __init__(self, db: Database, entity_type: str, entity_id: int, default_type: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        owner = owner_label(db, entity_type, entity_id)
        self.setWindowTitle(f"Documents - {owner}")
        fit_to_screen(self, 820, 420)
        self.panel = DocumentsPanel(db, entity_type, f"Documents · {owner}", default_type)
        self.panel.set_entity(entity_id)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.panel, 1)
        lay.addWidget(box)


class TripDocumentsDialog(QDialog):
    """Everything that belongs with one trip in one list: the dispatch's files, trip sheet, fuel receipts on the
    way, and the truck's and driver's papers, with what is missing shown in red."""

    def __init__(self, db: Database, dispatch_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.dispatch_id = db, dispatch_id
        d = db.one("""SELECT d.ref, d.date, d.status, v.reg, dr.name AS driver FROM dispatches d
                      JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id WHERE d.id=?""",
                   (dispatch_id,)) or {}
        self.ref = d.get("ref", "")
        self.setWindowTitle(f"Trip documents - {self.ref}")
        fit_to_screen(self, 980, 520)
        self.summary = label("", "muted")
        self.table = make_table()
        self.table.doubleClicked.connect(lambda *_: self._open())
        head = FlowLayout()
        head.addWidget(label(f"{self.ref} · {d.get('reg', '')} · {d.get('driver', '')} · {d.get('date', '')} · "
                             f"{d.get('status', '')}", "sectionTitle"))
        head.addStretch(1)
        head.addWidget(button("Open", self._open, "ghost"))
        head.addWidget(button("Save all to folder...", self._save_all, "ghost"))
        head.addWidget(button("+  Attach to trip", self._attach))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(self.summary)
        lay.addWidget(self.table, 1)
        lay.addWidget(box)
        self.refresh()

    def refresh(self) -> None:
        from ..documents import trip_documents
        self.rows = trip_documents(self.db, self.dispatch_id)
        fill_table(self.table, ["id", "Group", "Type", "Title", "Details", "Expiry", "Uploaded by", "Uploaded"],
                   [[r["id"] or "", r["group"], r["doc_type"], r["title"], r["detail"], r["expiry_date"] or "",
                     r["uploaded_by"], r["uploaded_at"]] for r in self.rows])
        self.table.setColumnHidden(0, True)
        for i, r in enumerate(self.rows):
            bad = r["missing"] or "expired" in r["detail"]
            if bad:
                for c in range(1, self.table.columnCount()):
                    it = self.table.item(i, c)
                    if it:
                        it.setForeground(Qt.GlobalColor.red)
        have = sum(1 for r in self.rows if not r["missing"])
        gaps = [r for r in self.rows if r["missing"]]
        self.summary.setText(f"{have} document{'s' if have != 1 else ''} on file" +
                             (f" · {len(gaps)} missing: " + ", ".join(sorted({r['doc_type'] for r in gaps}))
                              if gaps else " · nothing missing"))

    def _row(self) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        return self.rows[sel[0].row()] if sel else None

    def _open(self) -> None:
        r = self._row()
        if r is None:
            QMessageBox.information(self, "Trip documents", "Select a document first.")
        elif r["id"] is None:
            QMessageBox.information(self, "Trip documents", f"No {r['doc_type'].lower()} has been uploaded yet "
                                                             f"({r['detail']}).")
        else:
            open_document(self, self.db, r["id"])

    def _attach(self) -> None:
        if upload(self, self.db, entity_type="dispatch", entity_id=self.dispatch_id, doc_type="Delivery note / POD",
                  lock_owner=True):
            self.refresh()

    def _save_all(self) -> None:
        files = [r for r in self.rows if r["id"] is not None]
        if not files:
            QMessageBox.information(self, "Trip documents", "There are no files to save yet.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Save all trip documents to")
        if not folder:
            return
        out = Path(folder) / self.ref
        out.mkdir(parents=True, exist_ok=True)
        saved, failed = 0, []
        for n, r in enumerate(files, start=1):
            try:
                name, data = content(self.db, r["id"])
            except DocumentError as exc:
                failed.append(f"{r['title']}: {exc}")
                continue
            safe = "".join(ch if ch.isalnum() or ch in " ._-()" else "_" for ch in (name or r["title"]))
            (out / f"{n:02d} {r['group']} - {safe}").write_bytes(data)
            saved += 1
        QMessageBox.information(self, "Trip documents", f"Saved {saved} file{'s' if saved != 1 else ''} to {out}" +
                                ("\n\nNot saved:\n" + "\n".join(failed) if failed else ""))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))


class DocumentsTab(QWidget):
    """Every stored document: driver licences and IDs, vehicle papers, receipts, checklists, dispatch paperwork."""

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.cards = {n: StatCard(n, t) for n, t in (("Documents", "blue"), ("Expiring soon", "warn"),
                                                    ("Expired", "bad"), ("Fuel fills without POP", "bad"))}
        cards = ResponsiveGrid(min_item_width=170, max_columns=4)
        for c in self.cards.values():
            cards.add(c)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search title, owner, file name...")
        self.search.setClearButtonEnabled(True)
        self.type_filter = QComboBox()
        self.type_filter.addItems(["All types", *DOC_TYPES])
        self.owner_filter = QComboBox()
        self.owner_filter.addItem("Everything", None)
        for key, name in DOC_ENTITIES.items():
            self.owner_filter.addItem(f"{name} documents", key)
        self.expiring = QCheckBox(f"Expiring within {DOC_WARN_DAYS} days")
        for w in (self.type_filter, self.owner_filter):
            w.currentIndexChanged.connect(self.refresh)
        self.expiring.toggled.connect(self.refresh)
        self.search.textChanged.connect(self._filter)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.type_filter)
        bar.addWidget(self.owner_filter)
        bar.addWidget(self.expiring)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        bar.addWidget(more_button([("Open", self.open), ("Edit details", self.edit), ("Save as...", self.save_as),
                                   ("Delete", self.delete)]))
        bar.addWidget(button("+  Upload document", self.add, "primary"))
        self.table = make_table()
        self.table.setMinimumHeight(260)
        self.table.doubleClicked.connect(lambda *_: self.open())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(cards)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        today = date.today().isoformat()
        soon = (date.today() + timedelta(days=DOC_WARN_DAYS)).isoformat()
        t, o = self.type_filter.currentText(), self.owner_filter.currentData()
        rows = self.db.q(
            f"""SELECT d.id, d.title, d.doc_type, d.entity_type, d.entity_id, d.filename, d.size_bytes, d.expiry_date,
                       d.uploaded_by, d.uploaded_at, d.source, {OWNER_NAME_SQL} AS owner_name
                FROM documents d {OWNER_JOINS}
                WHERE (?='All types' OR d.doc_type=?) AND (? IS NULL OR d.entity_type=?)
                ORDER BY d.uploaded_at DESC, d.id DESC""",
            (t, t, o, o))
        exp = expiries(self.db)
        due = [e for e in exp if e["expiry_date"] <= soon]
        if self.expiring.isChecked():
            keep = {e["doc_id"] for e in due if e["doc_id"]}
            rows = [d for d in rows if d["id"] in keep]
            # dates on truck / driver records with no newer uploaded file
            rows += [{"id": "", "title": "(no file uploaded)", "doc_type": e["doc_type"], "owner": e["owner"],
                      "expiry_date": e["expiry_date"], "filename": "", "size_bytes": None, "uploaded_by": "",
                      "uploaded_at": "", "source": "Truck / driver record"}
                     for e in due if not e["doc_id"] and t in ("All types", e["doc_type"])
                     and o in (None, e["entity_type"])]

        def owner(d: Row) -> str:
            if "owner" in d:
                return d["owner"]
            if d["entity_id"] is None:
                return DOC_ENTITIES.get(d["entity_type"], "Company")
            name = d["owner_name"] or f"#{d['entity_id']} (deleted)"
            return f"{DOC_ENTITIES.get(d['entity_type'], d['entity_type'])}: {name}"

        def expiry(d: Row) -> str:
            if not d["expiry_date"]:
                return ""
            return d["expiry_date"] + ("  (expired)" if d["expiry_date"] < today else
                                       "  (soon)" if d["expiry_date"] <= soon else "")

        fill_table(self.table, ["id", "Title", "Type", "Belongs to", "Expiry", "File", "Size", "Uploaded by",
                                "Uploaded", "Source"],
                   [[d["id"], d["title"], d["doc_type"], owner(d), expiry(d), d["filename"],
                     human_size(d["size_bytes"]) if d["size_bytes"] is not None else "", d["uploaded_by"],
                     d["uploaded_at"], d["source"]] for d in rows])
        self.table.setColumnHidden(0, True)
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 4)
            if it and "(expired)" in it.text():
                it.setForeground(Qt.GlobalColor.red)
            elif it and "(soon)" in it.text():
                it.setForeground(Qt.GlobalColor.yellow)
        stats = self.db.one(
            """SELECT COUNT(*) AS n,
                      (SELECT COUNT(*) FROM fuel_logs f WHERE NOT EXISTS (SELECT 1 FROM documents d
                         WHERE d.entity_type='fuel' AND d.entity_id=f.id AND d.doc_type='Fuel receipt (POP)')) AS missing
               FROM documents""") or {}
        self.cards["Documents"].set(str(stats.get("n") or 0), "stored in the database")
        self.cards["Expiring soon"].set(str(sum(1 for e in due if e["expiry_date"] >= today)),
                                        f"within {DOC_WARN_DAYS} days, incl. truck & driver records")
        self.cards["Expired"].set(str(sum(1 for e in due if e["expiry_date"] < today)), "renew and re-upload")
        self.cards["Fuel fills without POP"].set(str(stats.get("missing") or 0), "proof of payment missing")
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        t = text.lower()
        shown = 0
        for r in range(self.table.rowCount()):
            hit = not t or any(t in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                               for c in range(1, self.table.columnCount()))
            self.table.setRowHidden(r, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()}")

    def _selected(self) -> int | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Documents", "Select a document first.")
            return None
        text = self.table.item(sel[0].row(), 0).text()
        if not text:
            QMessageBox.information(self, "Documents", "This expiry date is on the truck or driver record and no file "
                                                       "has been uploaded for it. Use '+ Upload document' to add the scan.")
            return None
        return int(text)

    def add(self) -> None:
        if upload(self, self.db):
            self.refresh()

    def open(self) -> None:
        did = self._selected()
        if did:
            open_document(self, self.db, did)

    def save_as(self) -> None:
        did = self._selected()
        if did:
            save_document_as(self, self.db, did)

    def edit(self) -> None:
        did = self._selected()
        d = self.db.one("SELECT * FROM documents WHERE id=?", (did,)) if did else None
        if not d:
            return
        dlg = UploadDialog(self.db, self, d["entity_type"], d["entity_id"], d["doc_type"], require_file=False)
        dlg.setWindowTitle("Edit document details")
        dlg.path.setText(d["filename"])
        dlg.path.setEnabled(False)
        dlg.title.setText(d["title"])
        dlg.notes.setText(d["notes"] or "")
        dlg.has_expiry.setChecked(bool(d["expiry_date"]))
        if d["expiry_date"]:
            dlg.expiry.setDate(QDate.fromString(d["expiry_date"], "yyyy-MM-dd"))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        self.db.x("UPDATE documents SET title=?, doc_type=?, entity_type=?, entity_id=?, expiry_date=?, notes=? "
                  "WHERE id=?", (v["title"], v["doc_type"], v["entity_type"], v["entity_id"], v["expiry_date"],
                                 v["notes"], did))
        sync_record_expiry(self.db, v["doc_type"], v["entity_type"], v["entity_id"], v["expiry_date"])
        self.refresh()

    def delete(self) -> None:
        did = self._selected()
        if did and QMessageBox.question(self, "Delete document", "Permanently delete this document?"
                                        ) == QMessageBox.StandardButton.Yes:
            self.db.x("DELETE FROM documents WHERE id=?", (did,))
            self.refresh()
