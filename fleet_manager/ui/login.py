from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ..auth import MIN_PASSWORD, authenticate, create_user, password_problem
from ..config import APP_NAME, APP_VERSION
from ..database import Database, Row
from .common import button, label

CHANGE_DATABASE = 2  # dialog result: the user picked another database, reopen and sign in again
MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 30


def _card(parent: QDialog) -> tuple[QVBoxLayout, QFrame]:
    parent.setMinimumWidth(440)
    outer = QVBoxLayout(parent)
    outer.setContentsMargins(28, 26, 28, 24)
    outer.setSpacing(6)
    outer.addWidget(label("◆  " + APP_NAME, "brand"))
    outer.addWidget(label(f"FLEET OPERATIONS SUITE · v{APP_VERSION}", "brandSub"))
    outer.addSpacing(12)
    card = QFrame()
    card.setObjectName("panel")
    outer.addWidget(card)
    return outer, card


def _form(card: QFrame) -> QFormLayout:
    f = QFormLayout(card)
    f.setContentsMargins(18, 16, 18, 16)
    f.setVerticalSpacing(10)
    f.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return f


def _password() -> QLineEdit:
    le = QLineEdit()
    le.setEchoMode(QLineEdit.EchoMode.Password)
    return le


class LoginDialog(QDialog):
    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.user: Row | None = None
        self.failures = 0
        company = db.company()["name"]
        self.setWindowTitle(f"Sign in - {company or APP_NAME}")
        outer, card = _card(self)
        form = _form(card)
        form.addRow(label(f"Sign in to {company}" if company else "Sign in", "sectionTitle"))
        self.username = QLineEdit()
        self.username.setPlaceholderText("Username")
        self.password = _password()
        self.password.setPlaceholderText("Password")
        form.addRow("Username", self.username)
        form.addRow("Password", self.password)
        self.error = label("", "muted")
        self.error.setStyleSheet("color: #f87171;")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        self.sign_in = button("Sign in", self._try, "primary")
        self.sign_in.setDefault(True)
        form.addRow(self.sign_in)
        foot = QHBoxLayout()
        foot.addWidget(label("Forgotten password? Ask an administrator.", "muted"), 1)
        foot.addWidget(button("Change database...", self._change_db, "ghost", db.label()))
        outer.addLayout(foot)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self._try)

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
            self.error.setText(f"Too many failed attempts. Try again in {LOCKOUT_SECONDS} seconds.")
            QTimer.singleShot(LOCKOUT_SECONDS * 1000, self._unlock)
        else:
            self.error.setText("Incorrect username or password, or the account is disabled.")

    def _unlock(self) -> None:
        self.sign_in.setEnabled(True)
        self.error.setText("")


class SetupDialog(QDialog):
    """First run: company name and the first administrator account."""

    def __init__(self, db: Database, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.user: Row | None = None
        self.setWindowTitle(f"Welcome to {APP_NAME}")
        outer, card = _card(self)
        form = _form(card)
        form.addRow(label("Set up your workspace", "sectionTitle"))
        intro = label("Create the administrator account. You can add more users and complete the company "
                      "profile (address, logo) later under Settings.", "muted")
        intro.setWordWrap(True)
        form.addRow(intro)
        self.company = QLineEdit(db.company()["name"])
        self.company.setPlaceholderText("Shown on reports and printed forms")
        self.full_name = QLineEdit()
        self.username = QLineEdit()
        self.password = _password()
        self.password.setPlaceholderText(f"At least {MIN_PASSWORD} characters, letters and numbers")
        self.confirm = _password()
        for text, w in (("Company name", self.company), ("Your full name", self.full_name),
                        ("Username", self.username), ("Password", self.password), ("Confirm password", self.confirm)):
            form.addRow(text, w)
        self.error = label("", "muted")
        self.error.setStyleSheet("color: #f87171;")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        create = button("Create account and sign in", self._create, "primary")
        create.setDefault(True)
        form.addRow(create)
        foot = QHBoxLayout()
        foot.addWidget(label(f"Database: {db.label()}", "muted"), 1)
        foot.addWidget(button("Change...", self._change_db, "ghost"))
        outer.addLayout(foot)

    def _change_db(self) -> None:
        from .connection import ConnectionDialog
        if ConnectionDialog(self).exec() == QDialog.DialogCode.Accepted:
            self.done(CHANGE_DATABASE)

    def _create(self) -> None:
        if not all(w.text().strip() for w in (self.company, self.full_name, self.username)):
            self.error.setText("Company name, full name and username are required.")
            return
        problem = password_problem(self.password.text(), self.confirm.text())
        if problem:
            self.error.setText(problem)
            return
        self.db.set_setting("company_name", self.company.text().strip())
        create_user(self.db, self.username.text(), self.full_name.text(), self.password.text(), "Admin")
        self.user = authenticate(self.db, self.username.text(), self.password.text())
        self.accept()
