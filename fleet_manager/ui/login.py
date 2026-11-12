from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from ..auth import MIN_PASSWORD, authenticate, create_user, password_problem
from ..config import APP_DEVELOPER, APP_NAME, APP_VERSION
from ..database import Database, Row
from .common import button, label

CHANGE_DATABASE = 2  # dialog result: the user picked another database, reopen and sign in again
MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 30


ICON = Path(__file__).resolve().parents[1] / "assets" / "icon.png"


def _shell(dlg: QDialog, title: str, subtitle: str) -> QVBoxLayout:
    """Centred single column: logo, title, subtitle; returns the layout to add the fields to."""
    dlg.setObjectName("login")
    dlg.setFixedWidth(420)
    outer = QVBoxLayout(dlg)
    outer.setContentsMargins(44, 40, 44, 22)
    outer.setSpacing(0)
    logo = QLabel()
    logo.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    pix = QPixmap(str(ICON))
    if not pix.isNull():
        logo.setPixmap(pix.scaled(56, 56, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation))
    outer.addWidget(logo)
    outer.addSpacing(16)
    head = label(title, "loginTitle")
    head.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    head.setWordWrap(True)
    outer.addWidget(head)
    outer.addSpacing(4)
    sub = label(subtitle, "muted")
    sub.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    sub.setWordWrap(True)
    outer.addWidget(sub)
    outer.addSpacing(26)
    return outer


def _field(lay: QVBoxLayout, text: str, w: QWidget) -> QWidget:
    lay.addWidget(label(text, "fieldLabel"))
    lay.addSpacing(5)
    w.setMinimumHeight(38)
    lay.addWidget(w)
    lay.addSpacing(14)
    return w


def _error(lay: QVBoxLayout) -> QLabel:
    err = label("", "loginError")
    err.setWordWrap(True)
    err.hide()
    lay.addWidget(err)
    return err


def _footer(dlg: QDialog, lay: QVBoxLayout, db: Database, change: object) -> None:
    lay.addSpacing(22)
    line = QFrame()
    line.setObjectName("loginRule")
    line.setFixedHeight(1)
    lay.addWidget(line)
    lay.addSpacing(10)
    foot = QHBoxLayout()
    kind = "Local database" if db.kind == "sqlite" else "Cloud database"
    where = button(f"{kind}  ·  Change", change, "link", db.label())
    foot.addWidget(where)
    foot.addStretch(1)
    credit = label(f"v{APP_VERSION}  ·  {APP_DEVELOPER}", "faint")
    credit.setToolTip(f"{APP_NAME} by {APP_DEVELOPER}")
    foot.addWidget(credit)
    lay.addLayout(foot)


def _password() -> QLineEdit:
    le = QLineEdit()
    le.setEchoMode(QLineEdit.EchoMode.Password)
    return le


def _say(err: QLabel, text: str) -> None:
    err.setText(text)
    err.setVisible(bool(text))


class LoginDialog(QDialog):
    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.user: Row | None = None
        self.failures = 0
        company = db.company()["name"]
        self.setWindowTitle(f"Sign in - {company or APP_NAME}")
        lay = _shell(self, company or APP_NAME, "Sign in to continue")
        self.username = _field(lay, "Username", QLineEdit())
        self.password = _field(lay, "Password", _password())
        self.error = _error(lay)
        lay.addSpacing(6)
        self.sign_in = button("Sign in", self._try, "primary")
        self.sign_in.setObjectName("bigButton")
        self.sign_in.setDefault(True)
        lay.addWidget(self.sign_in)
        lay.addSpacing(10)
        hint = label("Forgot your password? Ask an administrator.", "faint")
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(hint)
        _footer(self, lay, db, self._change_db)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._try)
        self.username.setFocus()

    def _change_db(self) -> None:
        from .connection import ConnectionDialog
        if ConnectionDialog(self).exec() == QDialog.DialogCode.Accepted:
            self.done(CHANGE_DATABASE)

    def _try(self) -> None:
        if not self.sign_in.isEnabled():
            return
        user = authenticate(self.db, self.username.text(), self.password.text())
        if user:
            self.user = user
            self.accept()
            return
        self.failures += 1
        self.password.clear()
        if self.failures >= MAX_ATTEMPTS:
            self.failures = 0
            self.sign_in.setEnabled(False)
            _say(self.error, f"Too many failed attempts. Try again in {LOCKOUT_SECONDS} seconds.")
            QTimer.singleShot(LOCKOUT_SECONDS * 1000, self._unlock)
        else:
            _say(self.error, "Incorrect username or password.")

    def _unlock(self) -> None:
        self.sign_in.setEnabled(True)
        _say(self.error, "")


class SetupDialog(QDialog):
    """First run: company name and the first administrator account."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.user: Row | None = None
        self.setWindowTitle(f"Welcome to {APP_NAME}")
        lay = _shell(self, f"Welcome to {APP_NAME}", "Create the administrator account. You can add users and "
                                                      "the company address and logo later in Settings.")
        self.company = _field(lay, "Company name", QLineEdit(db.company()["name"]))
        self.company.setPlaceholderText("Shown on reports and printed forms")
        self.full_name = _field(lay, "Your full name", QLineEdit())
        self.username = _field(lay, "Username", QLineEdit())
        self.password = _field(lay, "Password", _password())
        self.password.setPlaceholderText(f"At least {MIN_PASSWORD} characters, letters and numbers")
        self.confirm = _field(lay, "Confirm password", _password())
        self.error = _error(lay)
        lay.addSpacing(6)
        create = button("Create account and sign in", self._create, "primary")
        create.setObjectName("bigButton")
        create.setDefault(True)
        lay.addWidget(create)
        _footer(self, lay, db, self._change_db)

    def _change_db(self) -> None:
        from .connection import ConnectionDialog
        if ConnectionDialog(self).exec() == QDialog.DialogCode.Accepted:
            self.done(CHANGE_DATABASE)

    def _create(self) -> None:
        if not all(w.text().strip() for w in (self.company, self.full_name, self.username)):
            _say(self.error, "Company name, full name and username are required.")
            return
        problem = password_problem(self.password.text(), self.confirm.text())
        if problem:
            _say(self.error, problem)
            return
        self.db.set_setting("company_name", self.company.text().strip())
        create_user(self.db, self.username.text(), self.full_name.text(), self.password.text(), "Admin")
        self.user = authenticate(self.db, self.username.text(), self.password.text())
        self.accept()
