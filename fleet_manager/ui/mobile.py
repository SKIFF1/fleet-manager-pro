from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QMessageBox, QSpinBox,
                               QVBoxLayout, QWidget)

from .. import android_access
from ..database import Database
from ..mobile import apply_submission, fetch_pending, load_config, mark_remote, save_config
from .responsive import FlowLayout
from .common import button, fill_table, label, make_table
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
        if cfg.get("auto") and self.configured():
            self.timer.start(max(int(cfg.get("interval_s") or 120), 30) * 1000)
        else:
            self.timer.stop()

    def import_now(self, on_done: Callable[[int, str], None] | None = None) -> None:
        if self.busy or not self.configured():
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
        self.url, self.key, self.email, self.password, self.bucket = (QLineEdit() for _ in range(5))
        self.url.setPlaceholderText("https://<project>.supabase.co")
        self.key.setPlaceholderText("anon / publishable key (Project Settings > API)")
        self.email.setPlaceholderText("office account with the 'office' role")
        for w in (self.key, self.password):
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
        intro = label("Drivers submit trips, fuel fills with receipt photos, documents and checklists from the Android "
                      "app. They are stored in Supabase and imported here automatically. Settings are saved on this "
                      "computer only.", "muted")
        intro.setWordWrap(True)
        form.addRow(intro)
        for text, w in (("Project URL", self.url), ("Anon key", self.key), ("Office email", self.email),
                        ("Office password", self.password), ("Storage bucket", self.bucket)):
            form.addRow(text, w)
        form.addRow("", auto)
        actions = FlowLayout()
        actions.addWidget(button("Setup guide & SQL", self.open_setup, "ghost",
                                 "supabase/mobile_schema.sql and docs/MOBILE_APP_API.md"))
        actions.addStretch(1)
        self.state = label("", "muted")
        actions.addWidget(self.state)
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
        al.addWidget(label("Android office app", "sectionTitle"))
        self.android_state = label("", "muted")
        self.android_state.setWordWrap(True)
        al.addWidget(self.android_state)
        abar = FlowLayout()
        abar.addWidget(label("Accounts sign up in the Android app; give them access here.", "muted"))
        abar.addWidget(button("Remove access", lambda: self.set_role(None), "danger"))
        abar.addWidget(button("Grant office access", lambda: self.set_role("office")))
        self.install_btn = button("Enable Android access", self.install_android, "primary",
                                  "Install or update the secure Data API layer in Supabase")
        abar.addWidget(self.install_btn)
        al.addLayout(abar)
        self.accounts = make_table()
        self.accounts.setMinimumHeight(150)
        al.addWidget(self.accounts)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(panel)
        lay.addWidget(android)
        lay.addWidget(label("Recent submissions from the driver app", "sectionTitle"))
        lay.addWidget(self.log, 1)

    def refresh(self) -> None:
        cfg = load_config()
        for w, k in ((self.url, "url"), (self.key, "anon_key"), (self.email, "email"), (self.password, "password"),
                     (self.bucket, "bucket")):
            w.setText(str(cfg.get(k) or ""))
        self.auto.setChecked(bool(cfg.get("auto")))
        self.interval.setValue(int(cfg.get("interval_s") or 120))
        self.state.setText(self.svc.last or ("Not configured" if not self.svc.configured() else ""))
        self._load_android()
        rows = self.db.q("SELECT * FROM mobile_imports ORDER BY received_at DESC LIMIT 300")
        fill_table(self.log, ["Received", "Type", "Vehicle", "Driver", "Result", "Details", "Imported at"],
                   [[r["received_at"], r["kind"], r["vehicle_reg"], r["driver"], r["status"], r["message"],
                     r["imported_at"]] for r in rows])

    def _load_android(self) -> None:
        ready, why = android_access.status(self.db)
        self.android_state.setText(why + ("" if not ready else
                                          " In Supabase add 'fleet' to Project Settings > Data API > Exposed schemas."))
        self.install_btn.setEnabled(ready)
        rows = android_access.accounts(self.db) if ready else []
        fill_table(self.accounts, ["id", "Email", "Name", "Access", "Created", "Last sign-in"],
                   [[r["id"], r["email"], r["full_name"], r["role"].capitalize() if r["role"] else "No access",
                     r["created"], r["last_sign_in"] or "Never"] for r in rows])
        self.accounts.setColumnHidden(0, True)

    def install_android(self) -> None:
        try:
            android_access.install(self.db)
        except Exception as exc:  # show database errors as they are
            QMessageBox.warning(self, "Android access", f"Could not install Android access:\n{exc}")
            return
        QMessageBox.information(self, "Android access", "Android access is installed. Grant office access to the "
                                                        "accounts that should use the Android app.")
        self._load_android()

    def set_role(self, role: str | None) -> None:
        sel = self.accounts.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Android accounts", "Select an account first.")
            return
        android_access.set_role(self.db, self.accounts.item(sel[0].row(), 0).text(), role)
        self._load_android()

    def _cfg(self) -> dict[str, Any]:
        return {"url": self.url.text().strip(), "anon_key": self.key.text().strip(), "email": self.email.text().strip(),
                "password": self.password.text(), "bucket": self.bucket.text().strip() or "fleet-uploads",
                "auto": self.auto.isChecked(), "interval_s": self.interval.value()}

    def save(self) -> None:
        save_config(self._cfg())
        self.svc.apply_settings()
        self.state.setText("Saved")

    def import_now(self) -> None:
        self.save()
        if not self.svc.configured():
            QMessageBox.information(self, "Driver app", "Fill in the Supabase URL, key, office email and password.")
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
