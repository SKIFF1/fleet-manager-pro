import csv
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QMenu, QToolButton, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..config import C, TONES
from ..database import Database, IntegrityError, Row
from .responsive import FlowLayout, fit_to_screen

# ───────────────────────────── UI building blocks ─────────────────────────────
def bold_font() -> QFont:
    f = QFont()
    f.setWeight(QFont.Weight.DemiBold)
    return f


def tone_color(tone: str) -> QColor:
    return QColor(C.get(tone, C["text"]))


def button(text: str, fn: Callable[[], Any] | None = None, variant: str = "", tip: str = "") -> QPushButton:
    """Push button; variant is primary | danger | ghost (styled in config.STYLE)."""
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if fn:
        b.clicked.connect(lambda *_: fn())
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def more_button(items: Sequence[tuple[str, Callable[[], Any]] | None], text: str = "More") -> QToolButton:
    """'More ▾' button holding the less frequent actions of a page; None in `items` is a separator.
    Actions whose label starts with 'Delete' or 'Remove' are listed last, after a separator."""
    b = QToolButton()
    b.setText(f"{text}  ▾")
    b.setObjectName("more")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QMenu(b)
    b.setMenu(menu)
    for it in items:
        add_menu_item(b, it)
    return b


def add_menu_item(b: QToolButton, item: tuple[str, Callable[[], Any]] | None) -> None:
    menu = b.menu()
    if item is None:
        menu.addSeparator()
        return
    text, fn = item
    acts = menu.actions()
    danger = [a for a in acts if a.text().startswith(("Delete", "Remove"))]
    a = menu.addAction(text)
    a.triggered.connect(lambda *_: fn())
    if danger and not text.startswith(("Delete", "Remove")):  # keep destructive actions at the bottom
        menu.removeAction(a)
        before = danger[0]
        idx = acts.index(before)
        if idx > 0 and acts[idx - 1].isSeparator():
            before = acts[idx - 1]
        menu.insertAction(before, a)
    elif text.startswith(("Delete", "Remove")) and acts and not danger and not acts[-1].isSeparator():
        menu.insertSeparator(a)


def label(text: str = "", name: str = "") -> QLabel:
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    return lbl


def chip(text: str, tone: str | None = None) -> str:
    """Rich-text status dot + label for QLabels."""
    col = C.get(tone or TONES.get(text, "idle"), C["muted"])
    return f"<span style='color:{col}; font-weight:600;'>&#9679; {text}</span>"


class StatCard(QFrame):
    """KPI tile: small title, big value and an optional hint line. One calm style for every tile."""

    def __init__(self, title: str, tone: str = "accent") -> None:
        super().__init__()
        self.setObjectName("card")
        self.setMinimumHeight(88)
        body = QVBoxLayout(self)
        body.setContentsMargins(16, 12, 16, 12)
        body.setSpacing(2)
        body.addWidget(label(title, "cardTitle"))
        self.value = label("-", "cardValue")
        self.hint = label("", "cardHint")
        body.addWidget(self.value)
        body.addWidget(self.hint)

    def set(self, value: str, hint: str = "") -> None:
        self.value.setText(value)
        self.hint.setText(hint)


def export_table_csv(parent: QWidget, table: QTableWidget, name: str) -> None:
    path, _ = QFileDialog.getSaveFileName(parent, "Export CSV", f"{name}.csv", "CSV (*.csv)")
    if not path:
        return
    cols = [c for c in range(table.columnCount()) if not table.isColumnHidden(c)]
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow([table.horizontalHeaderItem(c).text() for c in cols])
        for r in range(table.rowCount()):
            if not table.isRowHidden(r):
                w.writerow([table.item(r, c).text() if table.item(r, c) else "" for c in cols])


def fill_table(table: QTableWidget, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    table.setSortingEnabled(False)
    table.clear()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.setRowCount(len(rows))
    places = [4 if str(h).endswith("/kg") else 2 for h in headers]  # cost per kg is a few cents
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            item = QTableWidgetItem()
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                item.setData(Qt.ItemDataRole.DisplayRole, round(val, places[c]) if isinstance(val, float) else val)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            else:
                text = "" if val is None else str(val)
                item.setText(text)
                if text in TONES:
                    item.setForeground(tone_color(TONES[text]))
                    item.setFont(bold_font())
            table.setItem(r, c, item)
    table.setSortingEnabled(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)


def make_table() -> QTableWidget:
    t = QTableWidget()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    t.setWordWrap(False)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(34)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    t.horizontalHeader().setHighlightSections(False)
    return t


@dataclass(frozen=True)
class Fld:
    name: str
    label: str
    kind: str = "text"  # text | secret | int | float | coord | date | choice | fk
    choices: tuple[str, ...] = ()
    fk: str = ""  # SQL returning (id, label)
    default: Any = None  # value, or a zero-arg callable evaluated when the form opens
    required: bool = False
    editable: bool = False
    blank: str = ""  # fk only: a first choice meaning "none" (stored as NULL), e.g. "No regular driver"

    def initial(self) -> Any:
        return self.default() if callable(self.default) else self.default


class RecordDialog(QDialog):
    def __init__(self, db: Database, title: str, fields: Sequence[Fld], values: Row | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self.fields = fields
        self.widgets: dict[str, QWidget] = {}
        body = QWidget()
        form = QFormLayout(body)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        for f in fields:
            w = self._make(f, db)
            self.widgets[f.name] = w
            form.addRow(f.label + (" *" if f.required else ""), w)
            init = values[f.name] if values and f.name in values else f.initial()
            if init is not None:
                self._set(w, init)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setMinimumHeight(min(60 + 44 * len(fields), 560))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(label(title, "sectionTitle"))
        lay.addWidget(scroll, 1)
        lay.addWidget(box)
        fit_to_screen(self, 520, 120 + min(60 + 44 * len(fields), 560))

    @staticmethod
    def _make(f: Fld, db: Database) -> QWidget:
        if f.kind == "int":
            sp = QSpinBox()
            sp.setRange(0, 10_000_000)
            return sp
        if f.kind in ("float", "coord"):
            ds = QDoubleSpinBox()
            if f.kind == "coord":
                ds.setDecimals(6)
                ds.setRange(-180, 180)
            else:
                ds.setDecimals(2)
                ds.setRange(0, 1e9)
            return ds
        if f.kind == "date":
            de = QDateEdit(QDate.currentDate())
            de.setCalendarPopup(True)
            de.setDisplayFormat("yyyy-MM-dd")
            return de
        if f.kind == "choice":
            cb = QComboBox()
            cb.addItems(f.choices)
            cb.setEditable(f.editable)
            return cb
        if f.kind == "secret":
            le = QLineEdit()
            le.setEchoMode(QLineEdit.EchoMode.Password)
            return le
        if f.kind == "fk":
            cb = QComboBox()
            if f.blank:
                cb.addItem(f.blank, None)
            for r in db.q(f.fk):
                cb.addItem(str(r["label"]), r["id"])
            return cb
        return QLineEdit()

    @staticmethod
    def _set(w: QWidget, v: Any) -> None:
        if isinstance(w, QLineEdit):
            w.setText("" if v is None else str(v))
        elif isinstance(w, QSpinBox):
            w.setValue(int(v or 0))
        elif isinstance(w, QDoubleSpinBox):
            w.setValue(float(v or 0))
        elif isinstance(w, QDateEdit):
            qd = QDate.fromString(str(v), "yyyy-MM-dd")
            if qd.isValid():
                w.setDate(qd)
        elif isinstance(w, QComboBox):
            i = w.findData(v)
            if i >= 0:
                w.setCurrentIndex(i)
            else:
                w.setCurrentText(str(v))

    @staticmethod
    def _get(w: QWidget) -> Any:
        if isinstance(w, QLineEdit):
            return w.text().strip()
        if isinstance(w, (QSpinBox, QDoubleSpinBox)):
            return w.value()
        if isinstance(w, QDateEdit):
            return w.date().toString("yyyy-MM-dd")
        if isinstance(w, QComboBox):
            d = w.currentData()
            return d if d is not None else w.currentText()
        return None

    def _value(self, f: Fld) -> Any:
        w = self.widgets[f.name]
        if f.kind == "fk" and f.blank and isinstance(w, QComboBox) and w.currentIndex() == 0:
            return None
        return self._get(w)

    def values(self) -> Row:
        return {f.name: self._value(f) for f in self.fields}

    def _ok(self) -> None:
        for f in self.fields:
            v = self._value(f)
            if (f.required and v in ("", None)) or (f.kind == "fk" and not f.blank and not isinstance(v, int)):
                QMessageBox.warning(self, "Missing value", f"Please complete: {f.label}")
                return
        self.accept()


class CrudTab(QWidget):
    def __init__(self, db: Database, table: str, title: str, fields: Sequence[Fld], list_sql: str,
                 on_change: Callable[[], None], validate: Callable[[Row], bool] | None = None,
                 post_save: Callable[[str, Row], None] | None = None,
                 attach: tuple[str, str, bool] | None = None) -> None:
        """attach = (document owner type, default document type, required on create)."""
        super().__init__()
        self.db, self.name, self.title, self.fields, self.attach = db, table, title, fields, attach
        self.list_sql, self.on_change, self.validate, self.post_save = list_sql, on_change, validate, post_save
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText(f"Search {title.lower()} records...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        self.more = more_button([("Edit", self.edit), ("Export CSV", lambda: export_table_csv(self, self.table, table)),
                                 ("Delete", self.delete)])
        bar.addWidget(self.more)
        self.bar = bar
        bar.addWidget(button(f"+  New {title.lower()}", self.add, "primary"))
        self.table = make_table()
        self.table.setMinimumHeight(260)
        self.table.doubleClicked.connect(lambda *_: self.edit())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table)
        if attach:
            self.add_action("Documents", self.documents, "Open, attach or remove files for the selected record")

    def refresh(self) -> None:
        headers, rows = self.db.table(self.list_sql)
        fill_table(self.table, headers, rows)
        self.table.setColumnHidden(0, True)
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        t = text.lower()
        shown = 0
        for r in range(self.table.rowCount()):
            hit = not t or any(t in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                               for c in range(self.table.columnCount()))
            self.table.setRowHidden(r, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()}")

    def add_action(self, text: str, fn: Callable[[], Any], tip: str = "") -> None:
        """Extra action for the selected row, listed in the page's 'More' menu."""
        add_menu_item(self.more, (text, fn))

    def selected_id(self) -> int | None:
        return self._selected()

    def _selected(self) -> int | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, self.title, "Select a row first.")
            return None
        item = self.table.item(sel[0].row(), 0)
        return int(item.text()) if item else None

    def add(self) -> None:
        dlg = RecordDialog(self.db, f"Add {self.title}", self.fields, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        upload = None
        if self.attach and self.attach[2]:  # a supporting document is mandatory (e.g. fuel POP)
            from .documents import UploadDialog
            up = UploadDialog(self.db, self, self.attach[0], None, self.attach[1], lock_owner=True)
            up.setWindowTitle(f"{self.attach[1]} required")
            up.owner.setVisible(False)
            if up.exec() != QDialog.DialogCode.Accepted:
                QMessageBox.warning(self, self.title, f"Not saved: a {self.attach[1]} must be uploaded with every "
                                                      f"{self.title.lower()}.")
                return
            upload = up.values()
        rid = self._save(dlg.values(), None)
        if rid and upload:
            from ..documents import add_file
            add_file(self.db, upload["path"], upload["doc_type"], self.attach[0], rid, title=upload["title"],
                     expiry_date=upload["expiry_date"], notes=upload["notes"])
            self.on_change()

    def documents(self) -> None:
        rid = self._selected()
        if rid is not None and self.attach:
            from .documents import DocumentsDialog
            DocumentsDialog(self.db, self.attach[0], rid, self.attach[1], self).exec()
            self.on_change()

    def edit(self) -> None:
        rid = self._selected()
        row = self.db.one(f"SELECT * FROM {self.name} WHERE id=?", (rid,)) if rid else None
        if row:
            dlg = RecordDialog(self.db, f"Edit {self.title}", self.fields, row, self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                self._save(dlg.values(), rid)

    def _save(self, vals: Row, rid: int | None) -> int | None:
        if self.validate and not self.validate(vals):
            return None
        try:
            if rid is None:
                cols = ", ".join(vals)
                rid = self.db.x(f"INSERT INTO {self.name} ({cols}) VALUES ({', '.join('?' * len(vals))})",
                                tuple(vals.values()))
            else:
                sets = ", ".join(f"{k}=?" for k in vals)
                self.db.x(f"UPDATE {self.name} SET {sets} WHERE id=?", (*vals.values(), rid))
        except IntegrityError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return None
        if self.post_save:
            self.post_save(self.name, vals)
        self.on_change()
        return rid

    def delete(self) -> None:
        rid = self._selected()
        if rid is None:
            return
        if QMessageBox.question(self, "Delete", "Delete the selected record?") != QMessageBox.StandardButton.Yes:
            return
        try:
            with self.db.transaction():
                if self.attach:
                    self.db.exec("DELETE FROM documents WHERE entity_type=? AND entity_id=?", (self.attach[0], rid))
                self.db.exec(f"DELETE FROM {self.name} WHERE id=?", (rid,))
        except IntegrityError:
            QMessageBox.warning(self, "Cannot delete", "This record is linked to other data (e.g. dispatches).")
            return
        self.on_change()


