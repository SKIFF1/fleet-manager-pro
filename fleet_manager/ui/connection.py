import sys
from typing import Any

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLineEdit, QMessageBox, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from .. import connection
from ..database import Database, copy_database
from .common import button, label


class ConnectionDialog(QDialog):
    """Choose the database: a local file on this PC, or a PostgreSQL server (e.g. Supabase) shared by everyone."""

    def __init__(self, parent: QWidget | None = None, current: Database | None = None) -> None:
        super().__init__(parent)
        self.current = current
        self.setWindowTitle("Database connection")
        self.setMinimumWidth(560)
        cfg = connection.load()
        self.local = QRadioButton("Local file on this computer (single user)")
        self.server = QRadioButton("PostgreSQL server: Supabase, cloud or office server (shared, remote access)")
        (self.server if cfg["backend"] == "postgres" else self.local).setChecked(True)
        self.path = QLineEdit(cfg["sqlite_path"])
        browse = button("Browse...", self._browse)
        prow = QHBoxLayout()
        prow.addWidget(self.path, 1)
        prow.addWidget(browse)
        self.host, self.dbname, self.user, self.schema = (QLineEdit(str(cfg[k])) for k in ("host", "dbname", "user", "schema"))
        self.host.setPlaceholderText("e.g. aws-0-eu-central-1.pooler.supabase.com")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(cfg["port"]))
        self.password = QLineEdit(cfg["password"])
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ssl = QComboBox()
        self.ssl.addItems(["require", "verify-full", "prefer", "disable"])
        self.ssl.setCurrentText(cfg["sslmode"])
        self.server_box = QFrame()
        self.server_box.setObjectName("panel")
        sf = QFormLayout(self.server_box)
        sf.setContentsMargins(14, 10, 14, 10)
        for text, w in (("Host", self.host), ("Port", self.port), ("Database", self.dbname), ("User", self.user),
                        ("Password", self.password), ("SSL", self.ssl), ("Schema", self.schema)):
            sf.addRow(text, w)
        hint = label("Supabase: Project Settings > Database > Connection parameters (use the Session pooler host "
                     "and user if your network has no IPv6). Keep schema 'fleet' so the tables are not exposed "
                     "through the Supabase web API.", "muted")
        hint.setWordWrap(True)
        sf.addRow(hint)
        self.local_box = QFrame()
        lf = QFormLayout(self.local_box)
        lf.setContentsMargins(0, 0, 0, 0)
        lf.addRow("File", prow)
        for rb in (self.local, self.server):
            rb.toggled.connect(self._mode)
        self.state = label("", "muted")
        self.state.setWordWrap(True)
        tools = QHBoxLayout()
        tools.addWidget(button("Test connection", self.test))
        if current is not None:
            tools.addWidget(button("Copy current data here...", self.copy_data, "ghost",
                                   "Copy everything from the database you are using now into this one"))
        tools.addStretch(1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label("Database connection", "sectionTitle"))
        lay.addWidget(self.local)
        lay.addWidget(self.local_box)
        lay.addWidget(self.server)
        lay.addWidget(self.server_box)
        lay.addLayout(tools)
        lay.addWidget(self.state)
        lay.addWidget(box)
        self._mode()

    def _mode(self) -> None:
        self.local_box.setEnabled(self.local.isChecked())
        self.server_box.setEnabled(self.server.isChecked())

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Database file", self.path.text(), "Database (*.db);;All files (*)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self.path.setText(path)

    def config(self) -> dict[str, Any]:
        return {"backend": "postgres" if self.server.isChecked() else "sqlite", "sqlite_path": self.path.text().strip(),
                "host": self.host.text().strip(), "port": self.port.value(), "dbname": self.dbname.text().strip(),
                "user": self.user.text().strip(), "password": self.password.text(), "sslmode": self.ssl.currentText(),
                "schema": self.schema.text().strip()}

    def _open(self) -> Database | None:
        cfg = self.config()
        if cfg["backend"] == "postgres" and not (cfg["host"] and cfg["user"] and cfg["dbname"]):
            self.state.setText("Enter the host, database and user.")
            return None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return connection.open_database(cfg)
        except Exception as exc:  # show any driver / network error to the user
            self.state.setText(f"<span style='color:#f87171'>Connection failed: {exc}</span>")
            return None
        finally:
            QApplication.restoreOverrideCursor()

    def test(self) -> bool:
        db = self._open()
        if db is None:
            return False
        n = db.one("SELECT COUNT(*) AS n FROM vehicles")["n"]
        users = db.one("SELECT COUNT(*) AS n FROM users")["n"]
        self.state.setText(f"<span style='color:#4ade80'>Connected to {db.label()}</span> · {n} vehicles, {users} users. "
                           "Tables are created automatically on first use.")
        db.close()
        return True

    def copy_data(self) -> None:
        target = self._open()
        if target is None or self.current is None:
            return
        if self.current.label() == target.label():
            QMessageBox.information(self, "Copy data", "That is the database you are already using.")
            return
        if target.one("SELECT 1 AS x FROM vehicles LIMIT 1") or target.one("SELECT 1 AS x FROM users LIMIT 1"):
            QMessageBox.warning(self, "Copy data", "The target database already has data. Copy only into an empty one.")
            return
        if QMessageBox.question(self, "Copy data", f"Copy everything from\n{self.current.label()}\nto\n{target.label()}?"
                                ) != QMessageBox.StandardButton.Yes:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            counts = copy_database(self.current, target)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Copy data", f"Copy failed, nothing was changed:\n{exc}")
            return
        QApplication.restoreOverrideCursor()
        target.close()
        QMessageBox.information(self, "Copy data", "Copied: " + ", ".join(f"{v} {k}" for k, v in counts.items() if v))

    def _save(self) -> None:
        if not self.test():
            if QMessageBox.question(self, "Database connection", "The connection test failed. Save anyway?"
                                    ) != QMessageBox.StandardButton.Yes:
                return
        connection.save(self.config())
        self.accept()


def restart_app() -> None:
    QProcess.startDetached(sys.executable, sys.argv if sys.argv[0].endswith(".py") else ["-m", "fleet_manager"])
    QApplication.quit()


class DatabaseTab(QWidget):
    """Settings > Database: where the data lives, and switching to a shared server."""

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setMaximumWidth(820)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(18, 14, 18, 16)
        pl.addWidget(label("Database", "sectionTitle"))
        self.info = label("", "factValue")
        self.info.setWordWrap(True)
        pl.addWidget(self.info)
        text = label(
            "Use a PostgreSQL server (for example a Supabase project) so several people and offices work on the "
            "same data, and so you can reach it remotely. To move existing data, open the connection settings, "
            "enter the server, press 'Copy current data here', then save and restart.", "muted")
        text.setWordWrap(True)
        pl.addWidget(text)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Change database connection...", self.change, "primary"))
        pl.addLayout(row)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(panel)
        lay.addStretch(1)

    def refresh(self) -> None:
        self.info.setText(f"In use: {self.db.label()}\nSaved setting: {connection.describe()}")

    def change(self) -> None:
        if ConnectionDialog(self, self.db).exec() == QDialog.DialogCode.Accepted:
            self.refresh()
            if QMessageBox.question(self, "Database connection", "Restart Fleet Manager now to use the new database?"
                                    ) == QMessageBox.StandardButton.Yes:
                restart_app()
