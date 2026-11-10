import base64
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QMessageBox,
                               QVBoxLayout, QWidget)

from ..auth import ROLE_HELP, ROLES, admin_count, create_user, password_problem, set_password
from ..database import Database, IntegrityError, Row
from .responsive import FlowLayout
from .common import Fld, RecordDialog, button, fill_table, label, make_table
from .printing import build_document, print_preview, table_html

COMPANY_FIELDS = (("company_name", "Company name"), ("company_reg", "Registration line"),
                  ("company_address", "Address"), ("company_phone", "Phone"), ("company_email", "Email"),
                  ("company_website", "Website"), ("report_footer", "Report footer note"))
MAX_LOGO_BYTES = 1_500_000


class CompanyTab(QWidget):
    """Company profile used on every report, printed form and the window title."""

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.on_change = db, on_change
        self.inputs: dict[str, QLineEdit] = {}
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMaximumWidth(760)
        form = QFormLayout(panel)
        form.setContentsMargins(20, 16, 20, 18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.addRow(label("Company details", "sectionTitle"))
        hints = {"company_reg": "e.g. RCCM: 13-B-1024 | IDNat: 6-2-N53694A",
                 "report_footer": "e.g. Confidential - for internal use only"}
        for key, text in COMPANY_FIELDS:
            le = QLineEdit()
            le.setPlaceholderText(hints.get(key, ""))
            self.inputs[key] = le
            form.addRow(text, le)
        self.logo = label("No logo")
        self.logo.setFixedSize(220, 80)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setStyleSheet("border: 1px dashed #2f4361; border-radius: 8px; background: transparent;")
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo)
        logo_col = QVBoxLayout()
        logo_col.addWidget(button("Choose logo...", self.choose_logo))
        logo_col.addWidget(button("Remove logo", self.remove_logo, "ghost"))
        logo_col.addStretch(1)
        logo_row.addLayout(logo_col)
        logo_row.addStretch(1)
        form.addRow("Logo", logo_row)
        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(button("Preview letterhead", self.preview, "ghost"))
        actions.addWidget(button("Save company profile", self.save, "primary"))
        form.addRow(actions)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(panel)
        lay.addStretch(1)

    def refresh(self) -> None:
        for key, le in self.inputs.items():
            le.setText(self.db.setting(key))
        self._show_logo()

    def _show_logo(self) -> None:
        data = self.db.setting("company_logo")
        pix = QPixmap()
        if data and pix.loadFromData(QByteArray(base64.b64decode(data))):
            self.logo.setPixmap(pix.scaled(self.logo.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        else:
            self.logo.setPixmap(QPixmap())
            self.logo.setText("No logo")

    def choose_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose company logo", "", "Images (*.png *.jpg *.jpeg *.bmp)")
        if not path:
            return
        raw = Path(path).read_bytes()
        if len(raw) > MAX_LOGO_BYTES or not QPixmap().loadFromData(raw):
            QMessageBox.warning(self, "Logo", "Choose a PNG or JPG image under 1.5 MB.")
            return
        self.db.set_setting("company_logo", base64.b64encode(raw).decode())  # stored in the DB so it travels with it
        self._show_logo()

    def remove_logo(self) -> None:
        self.db.set_setting("company_logo", "")
        self._show_logo()

    def save(self) -> None:
        if not self.inputs["company_name"].text().strip():
            QMessageBox.warning(self, "Company profile", "Company name is required.")
            return
        for key, le in self.inputs.items():
            self.db.set_setting(key, le.text().strip())
        self.on_change()
        QMessageBox.information(self, "Company profile", "Saved. Reports and printed forms now use these details.")

    def preview(self) -> None:
        self.save()
        doc = build_document(self.db, "Sample report", table_html(
            ["Vehicle", "Trips", "Distance km", "Revenue"], [["ABC 1234", 20, 16160.0, 14535.68]]),
            "Letterhead preview")
        print_preview(self, doc)


class UsersTab(QWidget):
    """Admin-only user management."""

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.table = make_table()
        self.table.doubleClicked.connect(lambda *_: self.edit())
        bar = FlowLayout()
        bar.addWidget(label("  ·  ".join(f"<b>{r}</b>: {h}" for r, h in ROLE_HELP.items()), "muted"))
        bar.addStretch(1)
        bar.addWidget(button("Delete", self.delete, "danger"))
        bar.addWidget(button("Reset password", self.reset_password))
        bar.addWidget(button("Edit", self.edit))
        bar.addWidget(button("+  New user", self.add, "primary"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        rows = self.db.q("SELECT * FROM users ORDER BY active DESC, role, full_name")
        me = self.db.user["id"] if self.db.user else None
        fill_table(self.table, ["id", "Full name", "Username", "Role", "Status", "Last sign-in", "Created"],
                   [[r["id"], r["full_name"] + ("  (you)" if r["id"] == me else ""), r["username"], r["role"],
                     "Active" if r["active"] else "Inactive", r["last_login"] or "Never", r["created_at"] or ""]
                    for r in rows])
        self.table.setColumnHidden(0, True)

    def _selected(self) -> Row | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Users", "Select a user first.")
            return None
        return self.db.one("SELECT * FROM users WHERE id=?", (int(self.table.item(sel[0].row(), 0).text()),))

    def _ask_password(self, title: str) -> str | None:
        while True:
            dlg = RecordDialog(self.db, title, [Fld("password", "New password", "secret", required=True),
                                                Fld("confirm", "Confirm password", "secret", required=True)], parent=self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return None
            v = dlg.values()
            problem = password_problem(v["password"], v["confirm"])
            if not problem:
                return v["password"]
            QMessageBox.warning(self, "Password", problem)

    def add(self) -> None:
        dlg = RecordDialog(self.db, "New user", [
            Fld("full_name", "Full name", required=True), Fld("username", "Username", required=True),
            Fld("role", "Role", "choice", ROLES, default="Controller")], parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        password = self._ask_password(f"Password for {v['username']}")
        if password is None:
            return
        try:
            create_user(self.db, v["username"], v["full_name"], password, v["role"])
        except IntegrityError:
            QMessageBox.warning(self, "New user", f"The username '{v['username']}' is already taken.")
            return
        self.refresh()

    def edit(self) -> None:
        u = self._selected()
        if not u:
            return
        dlg = RecordDialog(self.db, f"Edit {u['username']}", [
            Fld("full_name", "Full name", required=True), Fld("role", "Role", "choice", ROLES),
            Fld("status", "Status", "choice", ("Active", "Inactive"))],
            {**u, "status": "Active" if u["active"] else "Inactive"}, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        active = int(v["status"] == "Active")
        if u["role"] == "Admin" and (v["role"] != "Admin" or not active) and admin_count(self.db, u["id"]) == 0:
            QMessageBox.warning(self, "Users", "Keep at least one active administrator.")
            return
        self.db.x("UPDATE users SET full_name=?, role=?, active=? WHERE id=?", (v["full_name"], v["role"], active, u["id"]))
        self.refresh()

    def reset_password(self) -> None:
        u = self._selected()
        password = self._ask_password(f"Reset password - {u['username']}") if u else None
        if password:
            set_password(self.db, u["id"], password)
            QMessageBox.information(self, "Users", f"Password changed for {u['username']}.")

    def delete(self) -> None:
        u = self._selected()
        if not u:
            return
        if self.db.user and u["id"] == self.db.user["id"]:
            QMessageBox.warning(self, "Users", "You cannot delete your own account.")
            return
        if u["role"] == "Admin" and admin_count(self.db, u["id"]) == 0:
            QMessageBox.warning(self, "Users", "Keep at least one active administrator.")
            return
        if QMessageBox.question(self, "Delete user", f"Delete {u['username']}? Records they created keep their name."
                                ) == QMessageBox.StandardButton.Yes:
            self.db.x("DELETE FROM users WHERE id=?", (u["id"],))
            self.refresh()
