from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QMessageBox,
                               QSpinBox, QVBoxLayout, QWidget)

from .. import android_access, pairing
from ..auth import password_problem
from ..database import Database
from ..mobile import apply_submission, fetch_pending, load_config, mark_remote, save_config
from .responsive import FlowLayout
from .common import Fld, RecordDialog, button, fill_table, label, make_table
from .integrations import TrackingService

PROJECT_DIR = Path(__file__).resolve().parents[2]


class MobileService(QObject):
    """Pulls driver-app submissions from Supabase on a timer (network on a worker thread, DB writes here)."""

    imported = Signal(int)

    def __init__(self, db: Database, runner: TrackingService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.db, self.runner = db, runner
        self.busy = False
        self.last = ""
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.import_now())
        self.apply_settings()

    def configured(self) -> bool:
        cfg = load_config()
        return all(cfg.get(k) for k in ("url", "anon_key", "email", "password"))

    def apply_settings(self) -> None:
        cfg = load_config()
        if cfg.get("auto") and self.configured() and not self.db.readonly:
            self.timer.start(max(int(cfg.get("interval_s") or 120), 30) * 1000)
        else:
            self.timer.stop()

    def import_now(self, on_done: Callable[[int, str], None] | None = None) -> None:
        if self.busy or not self.configured() or self.db.readonly:
            return
        self.busy = True
        cfg = load_config()

        def fetched(subs: Any, error: Exception | None) -> None:
            if error:
                self._finish(0, f"Import failed: {error}", on_done)
                return
            results = []
            for sub in subs:
                status, msg = apply_submission(self.db, sub)
                results.append((str(sub.row["id"]), status, msg))
            if not results:
                self._finish(0, "No new submissions", on_done)
                return
            ok = sum(1 for _, s, _ in results if s == "imported")
            summary = f"{ok} imported, {len(results) - ok} rejected"
            self.runner.run(lambda: mark_remote(cfg, results),
                            lambda _r, err: self._finish(ok, summary + (f" (could not update the app: {err})" if err else ""),
                                                         on_done))

        self.runner.run(lambda: fetch_pending(cfg), fetched)

    def _finish(self, n: int, text: str, on_done: Callable[[int, str], None] | None) -> None:
        from datetime import datetime
        self.busy = False
        self.last = f"{datetime.now():%H:%M:%S} · {text}"
        self.imported.emit(n)
        if on_done:
            on_done(n, text)

    def status_text(self) -> str:
        if not self.configured():
            return ""
        return "Driver app: " + (self.last or "waiting for first import")


class MobileTab(QWidget):
    """Settings > Mobile app: Supabase connection for the driver app and the import log."""

    def __init__(self, db: Database, service: MobileService, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.svc, self.on_change = db, service, on_change
        self.url, self.key, self.email, self.password, self.bucket, self.service_key = (QLineEdit() for _ in range(6))
        self.url.setPlaceholderText("https://<project>.supabase.co")
        self.key.setPlaceholderText("anon / publishable key (Project Settings > API)")
        self.email.setPlaceholderText("username of an account with office access")
        self.service_key.setPlaceholderText("service_role / secret key: only to add Android accounts")
        for w in (self.key, self.password, self.service_key):
            w.setEchoMode(QLineEdit.EchoMode.Password)
        self.auto = QCheckBox("Import automatically every")
        self.interval = QSpinBox()
        self.interval.setRange(30, 3600)
        self.interval.setSuffix(" s")
        auto = QHBoxLayout()
        auto.addWidget(self.auto)
        auto.addWidget(self.interval)
        auto.addStretch(1)
        panel = QFrame()
        panel.setObjectName("panel")
        form = QFormLayout(panel)
        form.setContentsMargins(18, 14, 18, 14)
        form.setVerticalSpacing(9)
        form.addRow(label("Driver app (Supabase)", "sectionTitle"))
        intro = label("Trips, fuel receipts, documents and checklists sent from phones are imported automatically. "
                      "Saved on this computer only.", "muted")
        intro.setWordWrap(True)
        form.addRow(intro)
        for text, w in (("Project URL", self.url), ("Anon key", self.key), ("Service role key", self.service_key),
                        ("Office username", self.email), ("Office password", self.password),
                        ("Storage bucket", self.bucket)):
            form.addRow(text, w)
        form.addRow("", auto)
        actions = FlowLayout()
        self.state = label("", "muted")
        actions.addWidget(self.state)
        actions.addStretch(1)
        actions.addWidget(button("Setup guide", self.open_setup, "ghost",
                                 "supabase/mobile_schema.sql and docs/MOBILE_APP_API.md"))
        actions.addWidget(button("Save", self.save))
        actions.addWidget(button("Import now", self.import_now, "primary"))
        form.addRow(actions)
        self.log = make_table()
        self.log.setMinimumHeight(200)

        # Android office app: same database through the Supabase Data API
        android = QFrame()
        android.setObjectName("panel")
        al = QVBoxLayout(android)
        al.setContentsMargins(18, 14, 18, 14)
        al.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Android office app", "sectionTitle"))
        self.progress = label("", "muted")
        head.addWidget(self.progress)
        head.addStretch(1)
        head.addWidget(button("Check again", self._load_android, "ghost"))
        self.install_btn = button("Enable Android access", self.install_android, "primary",
                                  "Install or update the secure Data API layer in Supabase")
        head.addWidget(self.install_btn)
        al.addLayout(head)
        self.android_state = label("", "muted")
        self.android_state.setWordWrap(True)
        self.android_state.setTextFormat(Qt.TextFormat.RichText)
        al.addWidget(self.android_state)
        abar = FlowLayout()
        abar.addWidget(label("Accounts: phones sign in with the username and password set here", "muted"))
        abar.addStretch(1)
        abar.addWidget(button("Delete account", self.delete_account, "danger"))
        abar.addWidget(button("Remove access", lambda: self.set_role(None), "ghost"))
        abar.addWidget(button("Grant office access", lambda: self.set_role("office"), "ghost"))
        abar.addWidget(button("Reset password", self.reset_account_password))
        abar.addWidget(button("+  Add account", self.add_account, "primary"))
        al.addLayout(abar)
        self.accounts = make_table()
        self.accounts.setMinimumHeight(150)
        al.addWidget(self.accounts)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(panel)
        lay.addWidget(android)

        # Connect a phone: one QR code carries the server address and public key to the Android app
        phone = QFrame()
        phone.setObjectName("panel")
        pl = QHBoxLayout(phone)
        pl.setContentsMargins(18, 14, 18, 14)
        pl.setSpacing(18)
        self.qr = label("")
        self.qr.setFixedSize(220, 220)
        self.qr.setStyleSheet("background: #ffffff; border-radius: 10px;")
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pl.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignTop)
        right = QVBoxLayout()
        right.addWidget(label("Connect a phone", "sectionTitle"))
        steps = label("On the phone tap <b>Scan QR code</b> and point it at this code (or paste the text below). "
                      "Then sign in with a username and password from <b>Add account</b> above.", "muted")
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        right.addWidget(steps)
        self.code = QLineEdit()
        self.code.setReadOnly(True)
        right.addWidget(self.code)
        cbar = FlowLayout()
        cbar.addWidget(button("Copy code", self.copy_code))
        cbar.addWidget(button("Save QR image...", self.save_qr, "ghost"))
        right.addLayout(cbar)
        right.addStretch(1)
        pl.addLayout(right, 1)
        lay.addWidget(phone)
        lay.addWidget(label("Recent submissions from the driver app", "sectionTitle"))
        lay.addWidget(self.log, 1)

    def refresh(self) -> None:
        cfg = load_config()
        for w, k in ((self.url, "url"), (self.key, "anon_key"), (self.email, "email"), (self.password, "password"),
                     (self.bucket, "bucket"), (self.service_key, "service_key")):
            w.setText(str(cfg.get(k) or ""))
        self.auto.setChecked(bool(cfg.get("auto")))
        self.interval.setValue(int(cfg.get("interval_s") or 120))
        self.state.setText(self.svc.last or ("Not configured" if not self.svc.configured() else ""))
        self._load_android()
        self._load_pairing()
        rows = self.db.q("SELECT * FROM mobile_imports ORDER BY received_at DESC LIMIT 300")
        fill_table(self.log, ["Received", "Type", "Vehicle", "Driver", "Result", "Details", "Imported at"],
                   [[r["received_at"], r["kind"], r["vehicle_reg"], r["driver"], r["status"], r["message"],
                     r["imported_at"]] for r in rows])

    def _load_pairing(self) -> None:
        cfg = load_config()
        try:
            code = pairing.make_code(cfg.get("url", ""), cfg.get("anon_key", ""), self.db.company()["name"])
        except pairing.PairingError as exc:
            self.code.setText("")
            self.qr.setPixmap(QPixmap())
            self.qr.setText(f"<span style='color:#172033'>{exc}</span>")
            self.qr.setWordWrap(True)
            return
        self.code.setText(code)
        pix = QPixmap()
        pix.loadFromData(pairing.qr_png(code))
        self.qr.setPixmap(pix.scaled(210, 210, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.FastTransformation))

    def copy_code(self) -> None:
        if self.code.text():
            QGuiApplication.clipboard().setText(self.code.text())
            self.state.setText("Connection code copied")

    def save_qr(self) -> None:
        if not self.code.text():
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Save QR code", "fleet-manager-connect.png", "PNG (*.png)")
        if path:
            with open(path, "wb") as fh:
                fh.write(pairing.qr_png(self.code.text(), scale=12))

    def _load_android(self) -> None:
        ready, why = android_access.status(self.db)
        self.install_btn.setEnabled(ready)
        rows = android_access.accounts(self.db) if ready else []
        fill_table(self.accounts, ["id", "Username", "Name", "Access", "Created", "Last sign-in"],
                   [[r["id"], r["username"], r["full_name"], r["role"].capitalize() if r["role"] else "No access",
                     r["created"], r["last_sign_in"] or "Never"] for r in rows])
        self.accounts.setColumnHidden(0, True)
        cfg = load_config()
        url, key = cfg.get("url", ""), cfg.get("anon_key", "")
        steps = [
            (bool(url and key), "Supabase project URL and anon key entered above",
             "Copy them from Supabase > Project Settings > API, then press Save."),
            (android_access.same_project(self.db, url), "This app uses that Supabase project's database",
             "Settings > Database: paste the Supabase connection string (Connect > Session pooler) and restart."),
            (ready and why == "Android access is installed.", "Android access installed and up to date",
             why if not ready or "again" in why else "Press 'Enable Android access' below."),
            (None, "Schema 'fleet' exposed to the phone app",
             "Supabase > Project Settings > Data API > Exposed schemas: add 'fleet' and save."),
            (any(r["role"] in android_access.ROLES for r in rows), "At least one account has office access",
             "Enter the service role key above, then press 'Add account' below."),
        ]
        self._steps = steps
        self._render_steps()
        if url and key:  # the schema check needs the network: do it in the background
            self.svc.runner.run(lambda: android_access.schema_exposed(url, key), self._schema_checked)

    def _schema_checked(self, result: Any, error: Exception | None) -> None:
        ok, detail = result if result else (False, str(error))
        self._steps[3] = (ok, self._steps[3][1], self._steps[3][2] if ok else f"{detail}: {self._steps[3][2]}")
        self._render_steps()

    def _render_steps(self) -> None:
        """Only the steps still to do are listed; finished ones collapse into the 'n of 5 done' count."""
        done = sum(1 for ok, _, _ in self._steps if ok)
        total = len(self._steps)
        self.progress.setText(f"·  setup {done} of {total} done" if done < total else "·  ready")
        lines = []
        for ok, title, fix in self._steps:
            if ok:
                continue
            mark, col = ("…", "#94a3b8") if ok is None else ("○", "#fbbf24")
            lines.append(f"<span style='color:{col}; font-weight:700'>{mark}</span>&nbsp; "
                         f"<span style='color:#e6edf7'>{title}</span> <span style='color:#8a9bb3'>— {fix}</span>")
        self.android_state.setText("<br>".join(lines))
        self.android_state.setVisible(bool(lines))

    def install_android(self) -> None:
        try:
            android_access.install(self.db)
        except Exception as exc:  # show database errors as they are
            QMessageBox.warning(self, "Android access", f"Could not install Android access:\n{exc}")
            return
        QMessageBox.information(self, "Android access", "Android access is installed. Grant office access to the "
                                                        "accounts that should use the Android app.")
        self._load_android()

    def _selected_account(self) -> tuple[str, str] | None:
        """(user id, username) of the selected Android account."""
        sel = self.accounts.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Android accounts", "Select an account first.")
            return None
        row = sel[0].row()
        return self.accounts.item(row, 0).text(), self.accounts.item(row, 1).text()

    def set_role(self, role: str | None) -> None:
        acc = self._selected_account()
        if acc:
            android_access.set_role(self.db, acc[0], role)
            self._load_android()

    def _account_job(self, job: Callable[[str, str], None], done_text: str) -> None:
        """Run an Auth admin API call (network) in the background, then report and reload the list."""
        url, key = self.url.text().strip(), self.service_key.text().strip()
        if not (url and key):
            QMessageBox.information(self, "Android accounts", "Enter the project URL and the service role key "
                                    "(Supabase > Project Settings > API keys), then try again.")
            return
        self.save()

        def finished(_result: Any, error: Exception | None) -> None:
            if error:
                QMessageBox.warning(self, "Android accounts", str(error))
                return
            self._load_android()
            QMessageBox.information(self, "Android accounts", done_text)

        self.svc.runner.run(lambda: job(url, key), finished)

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

    def add_account(self) -> None:
        fields = [Fld("full_name", "Full name", required=True), Fld("username", "Username", required=True),
                  Fld("role", "Access", "choice", ("Office", "Admin"), default="Office")]
        v: dict[str, Any] | None = None
        while True:  # reopen with what was typed until the username is acceptable
            dlg = RecordDialog(self.db, "New Android account", fields, v, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            v = dlg.values()
            v["username"] = str(v["username"]).strip().lower()
            problem = android_access.username_problem(v["username"])
            if not problem:
                break
            QMessageBox.warning(self, "Username", problem)
        password = self._ask_password(f"Password for {v['username']}")
        if password is None:
            return
        name, username, role = str(v["full_name"]).strip(), v["username"], str(v["role"]).lower()
        self._account_job(
            lambda url, key: android_access.create_account(url, key, username, name, password, role),
            f"Account '{username}' created. On the phone, sign in with this username and password.")

    def reset_account_password(self) -> None:
        acc = self._selected_account()
        password = self._ask_password(f"Reset password - {acc[1]}") if acc else None
        if acc and password:
            self._account_job(lambda url, key: android_access.reset_password(url, key, acc[0], password),
                              f"Password changed for {acc[1]}. Their phone signs in again with the new password.")

    def delete_account(self) -> None:
        acc = self._selected_account()
        if acc and QMessageBox.question(
                self, "Delete account", f"Delete the Android account '{acc[1]}'? They can no longer sign in. "
                "Records they made keep their name.") == QMessageBox.StandardButton.Yes:
            self._account_job(lambda url, key: android_access.delete_account(url, key, acc[0]),
                              f"Account '{acc[1]}' deleted.")

    def _cfg(self) -> dict[str, Any]:
        return {"url": self.url.text().strip(), "anon_key": self.key.text().strip(), "email": self.email.text().strip(),
                "password": self.password.text(), "bucket": self.bucket.text().strip() or "fleet-uploads",
                "auto": self.auto.isChecked(), "interval_s": self.interval.value(),
                "service_key": self.service_key.text().strip()}

    def save(self) -> None:
        save_config(self._cfg())
        self.svc.apply_settings()
        self._load_pairing()
        self.state.setText("Saved")

    def import_now(self) -> None:
        self.save()
        if not self.svc.configured():
            QMessageBox.information(self, "Driver app", "Fill in the Supabase URL, key, office username and password.")
            return
        self.state.setText("Importing...")

        def done(n: int, text: str) -> None:
            self.refresh()
            self.on_change()
            (QMessageBox.warning if text.startswith("Import failed") else QMessageBox.information)(
                self, "Driver app", text)

        self.svc.import_now(done)

    def open_setup(self) -> None:
        for p in (PROJECT_DIR / "docs" / "MOBILE_APP_API.md", PROJECT_DIR / "supabase"):
            if p.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
