from itertools import count
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFrame, QLayout, QMessageBox,
                               QSpinBox, QSplitter, QVBoxLayout, QWidget)

from ..config import TRACK_SYNC_SECONDS
from ..database import Database, Row
from ..tracking import PROVIDERS, ProviderError, SyncResult, apply_devices, make_provider, record_error
from .responsive import FlowLayout
from .common import Fld, RecordDialog, button, fill_table, label, make_table

Callback = Callable[[Any, Exception | None], None]


# ───────────────────────────── background sync ─────────────────────────────
class _Signals(QObject):
    done = Signal(int, object, object)  # job id, result, error


class _Job(QRunnable):
    def __init__(self, job_id: int, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.job_id, self.fn = job_id, fn
        self.signals = _Signals()  # created on the UI thread, so results are delivered there

    def run(self) -> None:
        try:
            result, error = self.fn(), None
        except Exception as exc:  # reported to the user, never raised on the worker thread
            result, error = None, exc
        try:
            self.signals.done.emit(self.job_id, result, error)
        except RuntimeError:
            pass  # the app closed while this job was running: nobody is left to tell


class TrackingService(QObject):
    """Polls every enabled tracking service on a timer. HTTP runs on a worker thread; DB writes on the UI thread."""

    synced = Signal()

    def __init__(self, db: Database, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.pool = QThreadPool.globalInstance()
        self._ids = count(1)
        self._jobs: dict[int, tuple[_Job, Callback]] = {}
        self._busy: set[int] = set()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync_all)
        self.apply_settings()

    @property
    def auto(self) -> bool:
        return self.db.setting("tracking_autosync", "1") == "1"

    @property
    def interval(self) -> int:
        return int(self.db.setting("tracking_interval_s", str(TRACK_SYNC_SECONDS)))

    def apply_settings(self) -> None:
        if self.auto and self.providers() and not self.db.readonly:
            self.timer.start(self.interval * 1000)
        else:
            self.timer.stop()

    def providers(self, enabled_only: bool = True) -> list[Row]:
        return self.db.q("SELECT * FROM tracking_providers" + (" WHERE enabled=1" if enabled_only else "")
                         + " ORDER BY is_primary DESC, name")

    def busy(self) -> bool:
        return bool(self._busy)

    def run(self, fn: Callable[[], Any], callback: Callback) -> None:
        job = _Job(next(self._ids), fn)
        job.setAutoDelete(False)
        job.signals.done.connect(self._job_done)
        self._jobs[job.job_id] = (job, callback)
        self.pool.start(job)

    @Slot(int, object, object)
    def _job_done(self, job_id: int, result: Any, error: Exception | None) -> None:
        _, callback = self._jobs.pop(job_id, (None, None))
        if callback:
            callback(result, error)

    def sync_all(self) -> None:
        if self.db.readonly:
            return
        for row in self.providers():
            self.sync(row)

    def sync(self, row: Row, on_done: Callback | None = None) -> None:
        if row["id"] in self._busy:
            return
        self._busy.add(row["id"])
        client = make_provider(self.db, row)

        def finished(devices: Any, error: Exception | None) -> None:
            self._busy.discard(row["id"])
            result: SyncResult | None = None
            if error is None:
                result = apply_devices(self.db, row, devices)
            else:
                record_error(self.db, row, _message(error))
            self.synced.emit()
            if on_done:
                on_done(result, error)

        self.run(client.devices, finished)

    def test(self, row: Row, on_done: Callback) -> None:
        self.run(make_provider(self.db, row).devices, on_done)

    def status_text(self) -> str:
        rows = self.providers()
        if not rows:
            return "Tracking: no live service connected"
        errors = sum((r["last_status"] or "").startswith("Error") for r in rows)
        last = max((r["last_sync"] or "" for r in rows), default="")
        names = ", ".join(r["name"] for r in rows[:2]) + (f" +{len(rows) - 2}" if len(rows) > 2 else "")
        return (f"Tracking: {names}" + (f" · synced {last[11:]}" if last else " · not synced yet")
                + (f" · {errors} error" + ("s" if errors > 1 else "") if errors else ""))


def _message(error: Exception) -> str:
    return str(error) if isinstance(error, ProviderError) else f"unexpected error: {error}"


# ───────────────────────────── settings page ─────────────────────────────
LABEL_TO_KIND = {cls.label: kind for kind, cls in PROVIDERS.items()}


def _panel(*items: Any) -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 12, 16, 14)
    for it in items:
        lay.addLayout(it) if isinstance(it, QLayout) else lay.addWidget(it)
    return f


class TrackingServicesTab(QWidget):
    """Connect live tracking services, choose the primary one, and link reported devices to vehicles."""

    def __init__(self, db: Database, service: TrackingService, on_change: Callable[[], None]) -> None:
        super().__init__()
        self.db, self.svc, self.on_change = db, service, on_change

        self.auto = QCheckBox("Sync automatically every")
        self.interval = QSpinBox()
        self.interval.setRange(15, 3600)
        self.interval.setSuffix(" s")
        self.sync_state = label("", "muted")
        sync = FlowLayout()
        sync.addWidget(self.auto)
        sync.addWidget(self.interval)
        sync.addStretch(1)
        sync.addWidget(self.sync_state)
        sync.addWidget(button("Sync now", self.sync_now, "primary"))
        self.auto.toggled.connect(self._save_sync)
        self.interval.editingFinished.connect(self._save_sync)

        self.providers = make_table()
        self.providers.doubleClicked.connect(lambda *_: self.edit())
        pbar = FlowLayout()
        pbar.addWidget(label("Connected services", "sectionTitle"))
        pbar.addStretch(1)
        pbar.addWidget(button("Delete", self.delete, "danger"))
        pbar.addWidget(button("Make primary", self.make_primary,
                              tip="The primary service wins when two services report the same vehicle"))
        pbar.addWidget(button("Test connection", self.test))
        pbar.addWidget(button("Edit", self.edit))
        pbar.addWidget(button("+  Add service", self.add, "primary"))
        supported = label("Supported: " + " · ".join(f"<b>{c.label}</b>" for c in PROVIDERS.values())
                          + ". Vehicles are matched by their tracker ID (device ID or IMEI) or by registration "
                            "in the device name; anything unmatched is listed below to link by hand.", "muted")
        supported.setWordWrap(True)

        self.devices = make_table()
        self.device_filter = QComboBox()
        self.device_filter.addItems(["All devices", "Unlinked", "Linked"])
        self.device_filter.currentIndexChanged.connect(self._load_devices)
        dbar = FlowLayout()
        dbar.addWidget(label("Devices reported by your services", "sectionTitle"))
        dbar.addStretch(1)
        dbar.addWidget(self.device_filter)
        dbar.addWidget(button("Unlink", self.unlink, "ghost",
                              "Devices named after a registration re-link automatically on the next sync"))
        dbar.addWidget(button("Link to vehicle", self.link, "primary"))

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(_panel(pbar, supported, self.providers))
        split.addWidget(_panel(dbar, self.devices))
        split.setSizes([300, 360])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(_panel(sync))
        lay.addWidget(split, 1)

    # ── data ──
    def refresh(self) -> None:
        for w, v in ((self.auto, self.svc.auto), (self.interval, self.svc.interval)):
            w.blockSignals(True)
            w.setChecked(v) if isinstance(w, QCheckBox) else w.setValue(v)
            w.blockSignals(False)
        rows = self.svc.providers(enabled_only=False)
        fill_table(self.providers, ["id", "Name", "Service", "State", "Role", "Server", "Last sync", "Last result"],
                   [[r["id"], r["name"], PROVIDERS[r["kind"]].label if r["kind"] in PROVIDERS else r["kind"],
                     "Enabled" if r["enabled"] else "Disabled", "Primary" if r["is_primary"] else "",
                     r["base_url"] or "-", r["last_sync"] or "Never", r["last_status"] or ""] for r in rows])
        self.providers.setColumnHidden(0, True)
        self.sync_state.setText("Syncing..." if self.svc.busy() else self.svc.status_text().replace("Tracking: ", ""))
        self._load_devices()

    def _load_devices(self) -> None:
        f = self.device_filter.currentText()
        rows = self.db.q(
            """SELECT td.provider_id, td.device_key, p.name AS service, td.name, td.unique_id, v.reg,
                      td.last_fix, td.speed, td.lat, td.lon FROM tracking_devices td
               JOIN tracking_providers p ON p.id = td.provider_id LEFT JOIN vehicles v ON v.id = td.vehicle_id
               WHERE ?='All devices' OR (?='Linked') = (td.vehicle_id IS NOT NULL)
               ORDER BY td.vehicle_id IS NOT NULL, p.name, td.name""", (f, f))
        fill_table(self.devices, ["pid", "key", "Service", "Device", "Device ID / IMEI", "Link", "Vehicle",
                                  "Last fix", "Speed km/h", "Position"],
                   [[r["provider_id"], r["device_key"], r["service"], r["name"], r["unique_id"] or r["device_key"],
                     "Linked" if r["reg"] else "Unlinked", r["reg"] or "-", r["last_fix"] or "-", r["speed"] or 0.0,
                     f"{r['lat']:.5f}, {r['lon']:.5f}" if r["lat"] is not None else "-"] for r in rows])
        self.devices.setColumnHidden(0, True)
        self.devices.setColumnHidden(1, True)

    def _save_sync(self) -> None:
        self.db.set_setting("tracking_autosync", "1" if self.auto.isChecked() else "0")
        self.db.set_setting("tracking_interval_s", self.interval.value())
        self.svc.apply_settings()

    def _selected_provider(self) -> Row | None:
        sel = self.providers.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Tracking services", "Select a service first.")
            return None
        return self.db.one("SELECT * FROM tracking_providers WHERE id=?", (int(self.providers.item(sel[0].row(), 0).text()),))

    # ── actions ──
    def _form(self, title: str, row: Row | None) -> Row | None:
        fields = [Fld("name", "Display name", required=True, default="Fleet tracking"),
                  Fld("service", "Service", "choice", tuple(LABEL_TO_KIND)),
                  Fld("base_url", "Server URL"), Fld("token", "API token", "secret"),
                  Fld("username", "Username (Traccar)"), Fld("password", "Password (Traccar)", "secret"),
                  Fld("state", "State", "choice", ("Enabled", "Disabled"))]
        values = None
        if row:
            values = {**row, "service": PROVIDERS[row["kind"]].label, "state": "Enabled" if row["enabled"] else "Disabled"}
        dlg = RecordDialog(self.db, title, fields, values, self)
        combo, url = dlg.widgets["service"], dlg.widgets["base_url"]
        hint = label("", "muted")
        hint.setWordWrap(True)
        dlg.layout().insertWidget(dlg.layout().count() - 1, hint)

        def on_service() -> None:
            cls = PROVIDERS[LABEL_TO_KIND[combo.currentText()]]
            hint.setText(cls.help)
            url.setPlaceholderText(cls.default_url or "not needed")
            for name in ("token", "username", "password"):
                dlg.widgets[name].setEnabled(name in cls.fields)
            url.setEnabled("url" in cls.fields)

        combo.currentIndexChanged.connect(on_service)
        on_service()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        v = dlg.values()
        kind = LABEL_TO_KIND[v["service"]]
        return {"name": v["name"], "kind": kind, "base_url": v["base_url"] or PROVIDERS[kind].default_url,
                "token": v["token"], "username": v["username"], "password": v["password"],
                "enabled": int(v["state"] == "Enabled")}

    def add(self) -> None:
        vals = self._form("Add tracking service", None)
        if not vals:
            return
        vals["is_primary"] = int(not self.svc.providers(enabled_only=False))  # first service becomes primary
        pid = self.db.x(f"INSERT INTO tracking_providers ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                        tuple(vals.values()))
        self._after_save(pid)

    def edit(self) -> None:
        row = self._selected_provider()
        vals = self._form(f"Edit {row['name']}", row) if row else None
        if vals:
            self.db.x(f"UPDATE tracking_providers SET {', '.join(f'{k}=?' for k in vals)} WHERE id=?",
                      (*vals.values(), row["id"]))
            self._after_save(row["id"])

    def _after_save(self, pid: int) -> None:
        self.svc.apply_settings()
        self.refresh()
        row = self.db.one("SELECT * FROM tracking_providers WHERE id=?", (pid,))
        if row and row["enabled"]:
            self._run_sync(row, announce=True)

    def test(self) -> None:
        row = self._selected_provider()
        if not row:
            return
        self.sync_state.setText(f"Testing {row['name']}...")
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)

        def done(devices: Any, error: Exception | None) -> None:
            QApplication.restoreOverrideCursor()
            self.refresh()
            if error:
                QMessageBox.warning(self, "Connection failed", _message(error))
            else:
                n_pos = sum(d.fix is not None for d in devices)
                QMessageBox.information(self, "Connection OK",
                                        f"Connected to {row['name']}.\n\n{len(devices)} devices found, "
                                        f"{n_pos} with a current position.")

        self.svc.test(row, done)

    def sync_now(self) -> None:
        rows = self.svc.providers()
        if not rows:
            QMessageBox.information(self, "Tracking services", "Add and enable a tracking service first.")
            return
        for row in rows:
            self._run_sync(row, announce=False)

    def _run_sync(self, row: Row, announce: bool) -> None:
        self.sync_state.setText(f"Syncing {row['name']}...")

        def done(result: SyncResult | None, error: Exception | None) -> None:
            self.refresh()
            if announce and error:
                QMessageBox.warning(self, "Tracking service", f"Saved, but the first sync failed:\n\n{_message(error)}")
            elif announce and result:
                QMessageBox.information(self, "Tracking service", f"{row['name']} connected: {result.summary()}.")

        self.svc.sync(row, done)

    def make_primary(self) -> None:
        row = self._selected_provider()
        if row:
            self.db.x("UPDATE tracking_providers SET is_primary = CASE WHEN id = ? THEN 1 ELSE 0 END", (row["id"],))
            self.refresh()

    def delete(self) -> None:
        row = self._selected_provider()
        if not row or QMessageBox.question(
                self, "Remove service", f"Remove {row['name']}? GPS history already received is kept."
        ) != QMessageBox.StandardButton.Yes:
            return
        with self.db.transaction():
            self.db.exec("DELETE FROM tracking_devices WHERE provider_id=?", (row["id"],))
            self.db.exec("UPDATE vehicles SET provider_id=NULL WHERE provider_id=?", (row["id"],))
            self.db.exec("DELETE FROM tracking_providers WHERE id=?", (row["id"],))
            if row["is_primary"]:
                self.db.exec("UPDATE tracking_providers SET is_primary=1 WHERE id=(SELECT MIN(id) FROM "
                                    "tracking_providers WHERE enabled=1)")
        self.svc.apply_settings()
        self.on_change()

    def _selected_device(self) -> Row | None:
        sel = self.devices.selectionModel().selectedRows()
        if not sel:
            QMessageBox.information(self, "Devices", "Select a device first.")
            return None
        r = sel[0].row()
        return self.db.one("""SELECT td.*, p.name AS service FROM tracking_devices td
                              JOIN tracking_providers p ON p.id=td.provider_id
                              WHERE td.provider_id=? AND td.device_key=?""",
                           (int(self.devices.item(r, 0).text()), self.devices.item(r, 1).text()))

    def link(self) -> None:
        d = self._selected_device()
        if not d:
            return
        dlg = RecordDialog(self.db, f"Link {d['name'] or d['device_key']}", [
            Fld("vehicle_id", "Vehicle", "fk", fk="SELECT id, reg || '  ' || model AS label FROM vehicles ORDER BY reg")],
            {"vehicle_id": d["vehicle_id"]}, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vid = dlg.values()["vehicle_id"]
        tracker = d["unique_id"] or d["device_key"]
        with self.db.transaction():
            self.db.exec("UPDATE vehicles SET tracker_id='' WHERE tracker_id=? AND id!=?", (tracker, vid))
            self.db.exec("UPDATE vehicles SET tracker_id=?, provider_id=? WHERE id=?",
                                (tracker, d["provider_id"], vid))
            self.db.exec("UPDATE tracking_devices SET vehicle_id=NULL WHERE vehicle_id=? AND provider_id=?",
                                (vid, d["provider_id"]))
            self.db.exec("UPDATE tracking_devices SET vehicle_id=? WHERE provider_id=? AND device_key=?",
                                (vid, d["provider_id"], d["device_key"]))
        self.db.log_update(vid, "Tracking", f"Linked to {d['service']} device {d['name'] or tracker} ({tracker})")
        row = self.db.one("SELECT * FROM tracking_providers WHERE id=?", (d["provider_id"],))
        if row and row["enabled"]:
            self.svc.sync(row)
        self.refresh()

    def unlink(self) -> None:
        d = self._selected_device()
        if not d or d["vehicle_id"] is None:
            return
        with self.db.transaction():
            self.db.exec("UPDATE vehicles SET tracker_id='', provider_id=NULL WHERE id=?", (d["vehicle_id"],))
            self.db.exec("UPDATE tracking_devices SET vehicle_id=NULL WHERE provider_id=? AND device_key=?",
                                (d["provider_id"], d["device_key"]))
        self.db.log_update(d["vehicle_id"], "Tracking", f"Unlinked from {d['service']} device {d['name']}")
        self.refresh()
