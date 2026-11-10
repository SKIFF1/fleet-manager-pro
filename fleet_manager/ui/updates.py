"""Background update checks: download new versions quietly, install on "Restart and update" or on exit."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from .. import updater
from ..config import APP_NAME, APP_VERSION
from .integrations import _Job

CHECK_EVERY_MS = 6 * 3600 * 1000


class UpdateService(QObject):
    ready = Signal(str)  # version downloaded and waiting to be installed

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.window = parent
        self.pool = QThreadPool.globalInstance()
        self.installer: Path | None = None
        self.version = ""
        self.busy = False
        self.installing = False
        self._jobs: list[_Job] = []
        if not updater.can_self_update():
            return
        try:
            updater.cleanup()
            if (p := updater.pending()) is not None:
                self._set_ready(p, p.name[len("FleetManagerPro-"):-len("-Setup.exe")])
        except OSError:
            pass
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.check(quiet=True))
        self.timer.start(CHECK_EVERY_MS)
        QTimer.singleShot(15_000, lambda: self.check(quiet=True))

    def _set_ready(self, path: Path, version: str) -> None:
        self.installer, self.version = path, version
        self.ready.emit(version)

    def check(self, quiet: bool = False) -> None:
        if not updater.can_self_update():
            if not quiet:
                QMessageBox.information(self.window, "Updates", f"This copy of {APP_NAME} {APP_VERSION} runs from "
                                        "source code. Update it with git pull; installed copies update themselves.")
            return
        if self.busy or self.installer:
            if not quiet and self.installer:
                self.offer()
            return
        self.busy = True

        def work() -> Any:
            info = updater.check()
            return (info, updater.download(info)) if info else (None, None)

        job = _Job(0, work)
        job.signals.done.connect(lambda _id, result, error: self._done(result, error, quiet))
        self._jobs.append(job)
        self.pool.start(job)

    def _done(self, result: Any, error: Exception | None, quiet: bool) -> None:
        self.busy = False
        self._jobs.clear()
        if error is not None:
            if not quiet:
                QMessageBox.warning(self.window, "Updates", f"Could not check for updates:\n{error}")
            return
        info, path = result
        if not info:
            if not quiet:
                QMessageBox.information(self.window, "Updates", f"{APP_NAME} {APP_VERSION} is the latest version.")
            return
        self._set_ready(path, info["version"])
        if not quiet:
            self.offer()

    def offer(self) -> None:
        if not self.installer:
            return
        box = QMessageBox(self.window)
        box.setWindowTitle("Update ready")
        box.setText(f"{APP_NAME} {self.version} is downloaded.\n\nRestart now to install it? It takes about a "
                    "minute and the app opens again by itself. If you choose Later, it installs when you close "
                    "the app.")
        now = box.addButton("Restart and update", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is now:
            self.install(relaunch=True)
            self.window.close()

    def install(self, relaunch: bool) -> None:
        if self.installing or not self.installer or not self.installer.exists():
            return
        self.installing = True
        try:
            updater.install(self.installer, relaunch=relaunch)
        except OSError:
            self.installing = False
