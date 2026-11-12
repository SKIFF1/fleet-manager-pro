"""About box and the changelog ('What's new'), shown on request and once after each update."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget

from ..config import APP_AUTHOR, APP_DEVELOPER, APP_NAME, APP_VERSION

# source checkout: <root>/CHANGELOG.md; installed app: _internal/CHANGELOG.md (both are parents[2])
CHANGELOG = Path(__file__).resolve().parents[2] / "CHANGELOG.md"


def changelog_text() -> str:
    try:
        return CHANGELOG.read_text(encoding="utf-8")
    except OSError:
        return f"# Changelog\n\nThe changelog is not available in this copy of {APP_NAME} {APP_VERSION}."


def release_notes(version: str = APP_VERSION) -> str:
    """The changelog section of one version (without its heading), or ''."""
    m = re.search(rf"^## {re.escape(version)}\b.*?$\n(.*?)(?=^## |\Z)", changelog_text(), re.M | re.S)
    return m.group(1).strip() if m else ""


def _browser(markdown: str) -> QTextBrowser:
    t = QTextBrowser()
    t.setOpenExternalLinks(True)
    t.setMarkdown(markdown)
    t.document().setDocumentMargin(14)
    return t


def _dialog(parent: QWidget | None, title: str, markdown: str, size: tuple[int, int]) -> QDialog:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(*size)
    lay = QVBoxLayout(dlg)
    lay.addWidget(_browser(markdown), 1)
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    box.rejected.connect(dlg.reject)
    lay.addWidget(box)
    return dlg


def show_whats_new(parent: QWidget | None, only_latest: bool = False) -> None:
    """The full changelog (modal), or after an update just this version's notes (non-blocking)."""
    if only_latest:
        notes = release_notes()
        if not notes:
            return
        text = f"# What's new in {APP_VERSION}\n\n{notes}\n\n*The full history is under your name › What's new.*"
        dlg = _dialog(parent, f"What's new - {APP_NAME}", text, (680, 560))
        dlg.setModal(False)
        dlg.show()
        return
    _dialog(parent, f"What's new - {APP_NAME}", changelog_text(), (720, 620)).exec()


def show_about(parent: QWidget | None, database: str) -> None:
    text = (f"# {APP_NAME}\n\nVersion {APP_VERSION}\n\n"
            f"Developed by **{APP_DEVELOPER}**  \nDeveloper: **{APP_AUTHOR}**\n\n"
            "Fleet operations: dispatch, vehicles, live tracking, drivers, fuel, documents, compliance and "
            f"costing, with an Android office app.\n\n---\n\nDatabase: {database}\n\n"
            f"© {APP_DEVELOPER}. All rights reserved.")
    _dialog(parent, f"About {APP_NAME}", text, (520, 420)).exec()
