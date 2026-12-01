import sys
import tempfile
from getpass import getpass
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from .auth import has_users, password_problem, set_password
from .config import APP_NAME, STYLE
from .connection import open_database
from . import mirror
from .database import Database, ReadOnlyError
from .demo import seed_demo
from .ui.connection import ConnectionDialog
from .ui.login import CHANGE_DATABASE, LoginDialog, SetupDialog
from .ui.responsive import SETTINGS, apply_text_size
from .ui.main_window import MainWindow


def reset_password(db: Database, username: str) -> None:
    """Console recovery: python -m fleet_manager --reset-password USERNAME"""
    user = db.one("SELECT id, username FROM users WHERE LOWER(username)=LOWER(?)", (username,))
    if not user:
        sys.exit(f"No user named '{username}'.")
    while True:
        pw = getpass(f"New password for {user['username']}: ")
        problem = password_problem(pw, getpass("Confirm: "))
        if not problem:
            break
        print(problem)
    set_password(db, user["id"], pw)
    db.x("UPDATE users SET active=1 WHERE id=?", (user["id"],))
    print(f"Password reset for {user['username']}.")


def connect(parent_app: QApplication | None) -> Database | None:
    """Open the configured database; if that fails, let the user fix the connection (or quit)."""
    while True:
        try:
            return open_database()
        except Exception as exc:  # unreachable server, wrong password, missing driver...
            if parent_app is None:
                sys.exit(f"Cannot open the database: {exc}")
            last = mirror.info().get("last_sync")
            if last and QMessageBox.question(
                    None, APP_NAME, f"Cannot reach the cloud database:\n\n{exc}\n\nOpen this computer's local copy "
                    f"instead? It was last synced {last} and opens read-only (view and print, no changes).",
                    QMessageBox.StandardButton.Open | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Open:
                return Database(mirror.default_path(), readonly=True)
            QMessageBox.warning(None, APP_NAME, f"Cannot open the database:\n\n{exc}\n\nCheck the connection settings.")
            if ConnectionDialog().exec() != QDialog.DialogCode.Accepted:
                return None


ICON = Path(__file__).resolve().parent / "assets" / "icon.png"


def smoke_test(report: str) -> int:
    """Open every page on a throwaway demo database and write the outcome to `report` (used to verify builds)."""
    from .auth import authenticate, create_user
    from .database import Database
    lines = []
    try:
        db = Database(Path(tempfile.mkdtemp()) / "smoke.db")
        seed_demo(db)
        create_user(db, "smoke", "Smoke Test", "Smoke2026x", "Admin")
        db.user = authenticate(db, "smoke", "Smoke2026x")
        window = MainWindow(db)
        window.show()
        for i, (title, _) in enumerate(window.meta):
            window.go(i)
            QApplication.processEvents()
            lines.append(f"page ok: {title}")
        __import__("psycopg")  # the PostgreSQL driver must be bundled
        lines.append("psycopg ok")
        __import__("openpyxl")  # Excel export must be bundled too
        lines.append("openpyxl ok")
        from . import scanner  # scanning: numpy clean-up, webcam, Windows OCR (OCR depends on the PC)
        from PySide6.QtMultimedia import QMediaDevices  # noqa: F401
        out, _ = scanner.process(scanner.from_gray(__import__("numpy").full((60, 80), 200, dtype="uint8")))
        lines.append(f"scanner ok ({out.width()}x{out.height()}), OCR {'available' if scanner.ocr_available() else 'missing'}")
        from .android_access import GATE_SQL_FILE, MGMT_SQL_FILE, SQL_FILE  # data files the exe needs at run time
        from .ui.whatsnew import CHANGELOG
        for needed in (SQL_FILE, MGMT_SQL_FILE, GATE_SQL_FILE, ICON, CHANGELOG):
            if not needed.is_file():
                raise FileNotFoundError(f"not bundled: {needed}")
        lines.append("data files ok")
        lines.append("SMOKE OK")
        code = 0
    except Exception as exc:  # report everything, the build check reads this file
        import traceback
        lines.append("SMOKE FAILED: " + "".join(traceback.format_exception(exc)))
        code = 1
    Path(report).write_text("\n".join(lines), encoding="utf-8")
    return code


def main() -> None:
    args = sys.argv[1:]
    if sys.platform == "win32":  # own taskbar group + icon instead of python.exe's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FleetManagerPro.Desktop")
        except (AttributeError, OSError):
            pass
    if "--reset-password" in args:
        db = connect(None)
        i = args.index("--reset-password")
        if i + 1 >= len(args):
            sys.exit("Usage: python -m fleet_manager --reset-password USERNAME")
        reset_password(db, args[i + 1])
        return

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    # the .ico carries every size drawn sharp (16-256 px) for the taskbar, title bar and Alt+Tab
    ico = ICON.with_suffix(".ico")
    app.setWindowIcon(QIcon(str(ico if ico.exists() else ICON)))
    previous_hook = sys.excepthook

    def friendly_errors(kind: type, exc: BaseException, tb: object) -> None:
        if isinstance(exc, ReadOnlyError):  # a change attempted while offline
            QMessageBox.information(QApplication.activeWindow(), APP_NAME, str(exc))
            return
        previous_hook(kind, exc, tb)

    sys.excepthook = friendly_errors
    if "--smoke-test" in args:
        i = args.index("--smoke-test")
        sys.exit(smoke_test(args[i + 1] if i + 1 < len(args) else "smoke-test.txt"))
    apply_text_size(str(QSettings(*SETTINGS).value("text_size", "Normal")))

    while True:  # sign in; the login screen can switch to another database
        db = connect(app)
        if db is None:
            return
        if "--demo" in args:
            seed_demo(db)
        dlg = LoginDialog(db) if has_users(db) else SetupDialog(db)
        result = dlg.exec()
        if result == CHANGE_DATABASE:
            db.close()
            continue
        if result != QDialog.DialogCode.Accepted or not dlg.user:
            return
        break
    db.user = dlg.user
    window = MainWindow(db)
    window.show()
    sys.exit(app.exec())
