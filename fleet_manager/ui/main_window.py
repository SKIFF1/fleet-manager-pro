import os
import time
from datetime import datetime
from typing import Any

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QScrollArea, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget)

from .. import vault
from ..analytics import Analytics
from ..config import APP_NAME, APP_VERSION
from ..auth import authenticate, password_problem, set_password
from ..connection import open_database
from ..database import Database, Row
from ..demo import seed_demo
from ..records import CUSTOMER_FIELDS, DRIVER_FIELDS, FUEL_FIELDS, SERVICE_FIELDS
from .common import CrudTab, Fld, RecordDialog, button, label
from .dashboard import DashboardTab
from .gps import GpsTab
from .admin import CompanyTab, UsersTab
from .connection import DatabaseTab, MirrorService
from .dispatch import DispatchesTab
from .documents import DocumentsTab
from .mobile import MobileService, MobileTab
from .integrations import TrackingService, TrackingServicesTab
from .login import LoginDialog
from .pre_dispatch import PreDispatchTab
from .reports import DriverTrainingTab, FuelCalculatorTab, ReportsTab, TripSheetTab
from .responsive import SETTINGS, TEXT_SIZES, apply_text_size
from .updates import UpdateService
from .whatsnew import show_about, show_whats_new
from .vehicles import VehiclesTab
from .trailers import TrailersTab
from .trips import LiveTripsTab
from .vault import VaultTab
from .workshop import WorkshopTab

def _scrollable(page: QWidget) -> QScrollArea:
    """Pages keep a usable minimum height and scroll on short screens instead of squashing their tables."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(page)
    return area


class Section(QWidget):
    """One sidebar entry: its pages as tabs (no tab bar when there is only one page)."""

    changed = Signal()

    def __init__(self, name: str, pages: list[tuple[str, Any]]) -> None:
        super().__init__()
        self.name = name
        self.pages = [w for _, w in pages]
        self.tabs = QTabBar()
        self.tabs.setObjectName("sectionTabs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stack = QStackedWidget()
        for title, w in pages:
            self.tabs.addTab(title)
            self.stack.addWidget(_scrollable(w))
        self.tabs.setVisible(len(pages) > 1)
        self.tabs.currentChanged.connect(self._switch)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        lay.addWidget(self.tabs)
        lay.addWidget(self.stack, 1)

    def _switch(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        self.changed.emit()

    def current(self) -> Any:
        return self.pages[self.tabs.currentIndex()]


PAGE_FRESH_SECONDS = 120  # a page loaded this recently is shown as is when its tab is clicked again
DRAWER_BREAKPOINT = 1000  # narrower windows hide the sidebar; the ☰ button opens it as a drawer


class MainWindow(QMainWindow):
    def __init__(self, db: Database | None = None) -> None:
        super().__init__()
        self.prefs = QSettings(*SETTINGS)
        self.setMinimumSize(760, 520)
        self._sidebar_pref: bool | None = None  # None = automatic by window width
        self.db = db or open_database()
        self.an = Analytics(self.db)
        self._loaded: dict[int, tuple[int, float]] = {}  # page -> (db.writes, when) at its last load
        cb = self.refresh_all
        self.tracking = TrackingService(self.db, self)
        self.tracking.synced.connect(self._on_synced)
        self.mobile = MobileService(self.db, self.tracking, self)
        self.mirror = MirrorService(self.db, self.tracking, self)
        self.mirror.synced.connect(lambda status: self.status_tracking.setText(self._status_text()))
        self.mobile.imported.connect(lambda n: self._on_synced())
        self.dashboard = DashboardTab(self.db, self.an)
        self.vehicles = VehiclesTab(self.db, self.an, cb, self.tracking, lambda: self.show_page(self.integrations))
        self.drivers = CrudTab(self.db, "drivers", "Driver", DRIVER_FIELDS,
                               """SELECT d.id, d.name AS Name, d.licence_no AS "Licence no", d.licence_class AS Class,
                                  d.licence_expiry AS "Licence expiry", d.medical_expiry AS "Medical expiry",
                                  d.phone AS Phone, d.email AS "App email",
                                  COALESCE((SELECT MIN(v.reg) FROM vehicles v WHERE v.assigned_driver_id=d.id), '')
                                    AS "Regular truck",
                                  (SELECT COUNT(*) FROM documents x WHERE x.entity_type='driver' AND x.entity_id=d.id)
                                    AS Files, d.status AS Status,
                                  CASE WHEN COALESCE(d.doc_hold, '') = '' THEN 'OK'
                                       WHEN d.doc_hold LIKE 'EVALUATION_OVERDUE%' THEN 'EVAL OVERDUE'
                                       ELSE 'ON HOLD' END AS "Documents"
                                  FROM drivers d ORDER BY d.name""",
                               cb, attach=("driver", "Driver licence", False))
        self.dispatches = DispatchesTab(self.db, self.validate_dispatch, cb, self._open_checklist)
        self.fuel = CrudTab(self.db, "fuel_logs", "Fuel fill", FUEL_FIELDS,
                            """SELECT f.id, f.date AS Date, v.reg AS Vehicle, COALESCE(dr.name, '') AS Driver,
                               f.litres AS Litres, f.cost AS Cost, f.odometer AS Odometer, f.station AS Station,
                               f.source AS Source,
                               CASE WHEN EXISTS (SELECT 1 FROM documents x WHERE x.entity_type='fuel'
                                    AND x.entity_id=f.id AND x.doc_type='Fuel receipt (POP)')
                                    THEN 'Attached' ELSE 'Missing' END AS POP
                               FROM fuel_logs f JOIN vehicles v ON v.id = f.vehicle_id
                               LEFT JOIN drivers dr ON dr.id = f.driver_id ORDER BY f.date DESC, f.id DESC""",
                            cb, post_save=self.post_save, attach=("fuel", "Fuel receipt (POP)", True))
        self.service = CrudTab(self.db, "service_logs", "Service", SERVICE_FIELDS,
                               """SELECT s.id, s.date AS Date, v.reg AS Vehicle, s.odometer AS Odometer,
                                  s.description AS Work, s.cost AS Cost FROM service_logs s
                                  JOIN vehicles v ON v.id = s.vehicle_id ORDER BY s.date DESC""",
                               cb, post_save=self.post_save)
        self.customers = CrudTab(self.db, "customers", "Customer", CUSTOMER_FIELDS,
                                 """SELECT c.id, c.name AS Customer, c.contact AS Contact, c.phone AS Phone,
                                    c.address AS Location,
                                    (SELECT COUNT(*) FROM dispatch_stops s WHERE s.customer_id=c.id) AS Deliveries,
                                    (SELECT MAX(d.date) FROM dispatch_stops s JOIN dispatches d ON d.id=s.dispatch_id
                                      WHERE s.customer_id=c.id) AS "Last delivery", c.status AS Status
                                    FROM customers c ORDER BY c.name""", cb)
        self.workshop = WorkshopTab(self.db, self.an, cb)
        self.trailers = TrailersTab(self.db, cb)
        self.live_trips = LiveTripsTab(self.db, cb)
        self.vault = VaultTab(self.db, cb)
        self.gps = GpsTab(self.db, self.an, cb, self._sync_now)
        self.integrations = TrackingServicesTab(self.db, self.tracking, cb)
        self.trip_sheets = TripSheetTab(self.db, cb)
        self.driver_training = DriverTrainingTab(self.db, cb)
        self.fuel_calc = FuelCalculatorTab()
        self.pre_dispatch = PreDispatchTab(self.db)
        self.reports = ReportsTab(self.db, self.an)
        self.company = CompanyTab(self.db, cb)
        self.users = UsersTab(self.db)
        self.documents = DocumentsTab(self.db, cb)
        self.mobile_tab = MobileTab(self.db, self.mobile, cb)
        self.database = DatabaseTab(self.db, self.mirror)
        self.admin_pages = (self.company, self.users, self.integrations, self.mobile_tab, self.database)

        # sidebar section -> its pages (tab label, subtitle, widget)
        layout: list[tuple[str, list[tuple[str, str, Any]]]] = [
            ("Dashboard", [("Dashboard", "Fleet performance over the last 30 days", self.dashboard)]),
            ("Dispatch", [
                ("Dispatches", "Plan loads, start and complete trips", self.dispatches),
                ("Live trips", "Trips on the road: state, delays, accidents, GPS alerts, trip sheets",
                 self.live_trips),
                ("Trip sheets", "Odometer, fuel and stops per trip", self.trip_sheets),
                ("Pre-dispatch checks", "Inspection checklists and vehicle handover", self.pre_dispatch),
                ("Customers", "Customers and their delivery locations", self.customers)]),
            ("Fleet", [
                ("Vehicles", "Every vehicle with its tracking, updates and settings", self.vehicles),
                ("Trailers", "Trailer register, coupling to horses and swap history", self.trailers),
                ("Workshop", "Work orders, maintenance targets and job cards", self.workshop),
                ("Live tracking", "Latest positions and route playback", self.gps),
                ("Service log", "Maintenance history and costs", self.service)]),
            ("Drivers", [
                ("Drivers", "Licences, medicals and status", self.drivers),
                ("Training", "Training records and refresher schedule", self.driver_training)]),
            ("Fuel", [
                ("Fuel log", "Fills with receipts, cost and odometer", self.fuel),
                ("Fuel calculator", "Estimate trip fuel and cost", self.fuel_calc)]),
            ("Documents", [
                ("Compliance vault", "DRC documents per horse, trailer and driver: versions, expiry, holds",
                 self.vault),
                ("Documents", "Licences, vehicle papers, receipts and dispatch paperwork", self.documents)]),
            ("Reports", [("Reports", "KPI, costing and compliance reports to print or export", self.reports)]),
            ("Settings", [
                ("Company", "Name, address and logo for reports and forms", self.company),
                ("Users", "Sign-in accounts and roles", self.users),
                ("Tracking", "Live GPS services and device links", self.integrations),
                ("Mobile app", "Driver app import and the Android office app", self.mobile_tab),
                ("Database", "Local file or shared cloud database", self.database)]),
        ]
        self.pages: list[Any] = []
        self.meta: list[tuple[str, str]] = []  # (title, subtitle) per page, same order as self.pages
        self.page_loc: list[tuple[int, int]] = []  # (section, tab) per page
        self.sections: list[Section] = []
        self.stack = QStackedWidget()
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(0, 0))
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for si, (name, pages) in enumerate(layout):
            for ti, (title, sub, page) in enumerate(pages):
                self.pages.append(page)
                self.meta.append((title, sub))
                self.page_loc.append((si, ti))
            sec = Section(name, [(t, w) for t, _, w in pages])
            sec.changed.connect(lambda si=si: self._section_tab_changed(si))
            self.sections.append(sec)
            self.stack.addWidget(sec)
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, si)
            item.setSizeHint(QSize(0, 40))
            self.nav.addItem(item)
        self.settings_section = len(layout) - 1
        self.nav.currentItemChanged.connect(self._nav_changed)

        self.setCentralWidget(self._build_shell())
        self.updates = UpdateService(self)
        self.updates.ready.connect(self._update_ready)
        if self.updates.installer:
            self._update_ready(self.updates.version)
        self._build_actions()
        self._build_status()
        self.apply_user()
        self._restore_window()
        self.nav.setCurrentRow(0)
        if self.prefs.value("seen_version", "") != APP_VERSION:  # first start after an update
            updated = self.prefs.contains("geometry")  # used before; a brand-new install needs no notes
            self.prefs.setValue("seen_version", APP_VERSION)
            if updated and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QTimer.singleShot(800, lambda: show_whats_new(self, only_latest=True))
        if self.tracking.auto:
            QTimer.singleShot(1500, self.tracking.sync_all)  # first live pull shortly after start-up
        QTimer.singleShot(3000, self.mobile.import_now)  # then anything drivers sent while the app was closed
        # compliance vault: expiry check (holds) on start-up and every 6 hours
        self.vault_timer = QTimer(self)
        self.vault_timer.timeout.connect(self._vault_check)
        self.vault_timer.start(vault.CHECK_EVERY_HOURS * 3600 * 1000)
        QTimer.singleShot(2000, self._vault_check)

    # ───────────── shell ─────────────
    def _build_shell(self) -> QWidget:
        side = self.side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(220)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 20, 0, 16)
        sl.setSpacing(0)
        brand = QVBoxLayout()
        brand.setContentsMargins(22, 0, 20, 18)
        brand.setSpacing(2)
        brand.addWidget(label(APP_NAME, "brand"))
        self.brand_sub = label("", "brandSub")
        self.brand_sub.setWordWrap(True)
        brand.addWidget(self.brand_sub)
        sl.addLayout(brand)
        sl.addWidget(self.nav, 1)

        header = QFrame()
        header.setObjectName("header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 14, 24, 14)
        hl.setSpacing(8)
        self.menu_btn = button("☰", self.toggle_sidebar, "ghost", "Show / hide the menu (Ctrl+B)")
        self.menu_btn.setFixedWidth(40)
        hl.addWidget(self.menu_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        self.page_title = label("", "pageTitle")
        self.page_sub = label("", "pageSubtitle")
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_sub)
        hl.addLayout(titles, 1)
        if self.db.readonly:
            from .. import mirror
            last = mirror.info(self.db.path).get("last_sync", "unknown")
            offline = label(f"Offline · read-only copy from {last}", "muted")
            offline.setStyleSheet("color: #04201d; background: #fbbf24; border-radius: 6px; padding: 4px 10px; "
                                  "font-weight: 700;")
            offline.setToolTip("The cloud database could not be reached. You can view and print; changes are "
                               "disabled until you restart with the connection back.")
            hl.addWidget(offline)
        self.update_btn = button("Update ready", lambda: self.updates.offer(), "primary",
                                 "A new version is downloaded. Click to restart and install it now.")
        self.update_btn.hide()
        hl.addWidget(self.update_btn)
        self.refresh_btn = button("Refresh", self.refresh_all, "ghost", "Refresh (F5)")
        hl.addWidget(self.refresh_btn)
        self.user_btn = QToolButton()
        self.user_btn.setObjectName("userMenu")
        self.user_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.user_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.user_btn.setMenu(QMenu(self.user_btn))
        hl.addWidget(self.user_btn)

        content = QWidget()
        cl = QVBoxLayout(content)
        self.content_layout = cl
        cl.setContentsMargins(28, 20, 28, 24)
        cl.addWidget(self.stack)

        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        ml.addWidget(header)
        ml.addWidget(content, 1)

        shell = QWidget()
        lay = QHBoxLayout(shell)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(side)
        lay.addWidget(main, 1)
        return shell

    def _build_actions(self) -> None:
        """No menu bar: keyboard shortcuts live on the window, everything else in the user menu (top right)."""
        def act(text: str, fn: Any, key: str | QKeySequence.StandardKey | None = None) -> QAction:
            a = QAction(text, self)
            a.triggered.connect(fn)
            if key:
                a.setShortcut(QKeySequence(key))
                a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            return a

        self.print_action = act("Print this page", self.print_current, QKeySequence.StandardKey.Print)
        for a in (self.print_action, act("Refresh", self.refresh_all, "F5"),
                  act("Show / hide menu", self.toggle_sidebar, "Ctrl+B"),
                  act("Larger text", lambda: self.step_text_size(1), QKeySequence.StandardKey.ZoomIn),
                  act("Smaller text", lambda: self.step_text_size(-1), QKeySequence.StandardKey.ZoomOut),
                  *(act(sec.name, lambda _=False, i=i: self.nav.setCurrentRow(i), f"Ctrl+{i + 1}")
                    for i, sec in enumerate(self.sections))):
            self.addAction(a)

        menu = self.user_btn.menu()
        self.user_header = menu.addAction("")
        self.user_header.setEnabled(False)
        menu.addSeparator()
        menu.addAction(act("Change my password...", self.change_password))
        sizes = menu.addMenu("Text size")
        group = QActionGroup(self)
        current = self.prefs.value("text_size", "Normal")
        for name in TEXT_SIZES:
            a = act(name, lambda _=False, n=name: self.set_text_size(n))
            a.setCheckable(True)
            a.setChecked(name == current)
            group.addAction(a)
            sizes.addAction(a)
        self.text_actions = group
        menu.addAction(self.print_action)
        menu.addSeparator()
        self.demo_action = act("Load demo data", self.load_demo)
        menu.addAction(self.demo_action)
        menu.addAction(act("Check for updates...", lambda: self.updates.check()))
        menu.addAction(act("What's new", lambda: show_whats_new(self)))
        menu.addAction(act(f"About {APP_NAME}", self.about))
        menu.addSeparator()
        menu.addAction(act("Sign out", self.sign_out))

    def _build_status(self) -> None:
        """One quiet line: where the data lives (left) and sync status (right)."""
        kind = ("Local database" if self.db.kind == "sqlite"
                else "Cloud database" if "supabase" in self.db.label().lower() else "Server database")
        self.status_db = label(("● " if not self.db.readonly else "○ ") + kind)
        self.status_db.setToolTip(self.db.label())
        self.status_tracking = label("")
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        sb.addWidget(self.status_db, 1)
        sb.addPermanentWidget(self.status_tracking)

    def go(self, page: int) -> None:
        si, ti = self.page_loc[page]
        self.sections[si].tabs.setCurrentIndex(ti)
        self.nav.setCurrentRow(si)

    def current_page(self) -> Any:
        return self.sections[self.stack.currentIndex()].current()

    def show_page(self, page: Any) -> None:
        self.go(self.pages.index(page))

    def is_admin(self) -> bool:
        return bool(self.db.user) and self.db.user["role"] == "Admin"

    def apply_user(self) -> None:
        """Window title, branding and role-based access for the signed-in user."""
        company = self.db.company()["name"]
        self.setWindowTitle(f"{company} - {APP_NAME}" if company else APP_NAME)
        self.brand_sub.setText(company or "Fleet operations")
        u = self.db.user
        name = (u["full_name"] or u["username"]) if u else ""
        self.user_btn.setText(f"{name}  ▾" if name else "Account  ▾")
        self.user_header.setText(f"{name} · {u['role']}" if u else "")
        admin = self.is_admin()
        self.nav.item(self.settings_section).setHidden(not admin)
        self.demo_action.setVisible(admin)
        if self.current_page() in self.admin_pages and not admin:
            self.go(0)

    def sign_out(self) -> None:
        self.hide()
        self.db.user = None
        dlg = LoginDialog(self.db)
        if dlg.exec() != LoginDialog.DialogCode.Accepted or not dlg.user:
            self.close()
            return
        self.db.user = dlg.user
        self.apply_user()
        self.show()
        self.refresh_all()

    def change_password(self) -> None:
        u = self.db.user
        if not u:
            return
        dlg = RecordDialog(self.db, "Change my password", [
            Fld("current", "Current password", "secret", required=True),
            Fld("password", "New password", "secret", required=True),
            Fld("confirm", "Confirm new password", "secret", required=True)], parent=self)
        if dlg.exec() != RecordDialog.DialogCode.Accepted:
            return
        v = dlg.values()
        if not authenticate(self.db, u["username"], v["current"]):
            QMessageBox.warning(self, "Change password", "Your current password is incorrect.")
            return
        problem = password_problem(v["password"], v["confirm"])
        if problem:
            QMessageBox.warning(self, "Change password", problem)
            return
        set_password(self.db, u["id"], v["password"])
        QMessageBox.information(self, "Change password", "Your password has been changed.")

    def print_current(self) -> None:
        page = self.current_page()
        for name in ("print_report", "print_form"):
            if hasattr(page, name):
                getattr(page, name)()
                return
        QMessageBox.information(self, "Print", "Printing is available on the Reports and Pre-dispatch checks pages.")

    def _open_checklist(self, dispatch_id: int) -> None:
        self.show_page(self.pre_dispatch)
        self.pre_dispatch.show_dispatch(dispatch_id)

    # ───────────── adaptive layout ─────────────
    def _restore_window(self) -> None:
        geo = self.prefs.value("geometry")
        if geo is not None and self.restoreGeometry(geo):
            return
        screen = self.screen().availableGeometry() if self.screen() else None
        w, h = (1440, 880) if not screen else (min(1440, int(screen.width() * 0.92)), min(900, int(screen.height() * 0.9)))
        self.resize(w, h)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self.prefs.setValue("geometry", self.saveGeometry())
        if self.updates.installer:  # a downloaded update installs quietly once the app is closed
            self.updates.install(relaunch=False)  # no-op when "Restart and update" already started it
        super().closeEvent(event)

    def narrow(self) -> bool:
        return self.width() < DRAWER_BREAKPOINT

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not hasattr(self, "side"):
            return
        narrow = self.narrow()
        if self._sidebar_pref is None:
            self.side.setVisible(not narrow)
        compact = self.width() < 900  # tighter margins on small windows
        self.content_layout.setContentsMargins(*((12, 12, 12, 12) if compact else (28, 20, 28, 24)))
        self.menu_btn.setVisible(narrow)
        self.page_sub.setVisible(self.width() >= 700)

    def toggle_sidebar(self) -> None:
        show = not self.side.isVisible()
        self.side.setVisible(show)
        # on a wide window the choice sticks; on a narrow one the menu behaves like a drawer
        self._sidebar_pref = None if self.narrow() else show

    def set_text_size(self, name: str) -> None:
        self.prefs.setValue("text_size", name)
        apply_text_size(name)
        for a in self.text_actions.actions():
            a.setChecked(a.text() == name)

    def step_text_size(self, step: int) -> None:
        names = list(TEXT_SIZES)
        cur = self.prefs.value("text_size", "Normal")
        i = max(0, min(len(names) - 1, (names.index(cur) if cur in names else 1) + step))
        self.set_text_size(names[i])

    def _nav_changed(self, item: QListWidgetItem | None, _prev: Any = None) -> None:
        if item is None:
            return
        if self.narrow() and self._sidebar_pref is None and self.isVisible():
            self.side.hide()  # drawer closes after picking a page
        self.stack.setCurrentIndex(item.data(Qt.ItemDataRole.UserRole))
        self._page_changed()

    def _section_tab_changed(self, si: int) -> None:
        if self.stack.currentIndex() == si:
            self._page_changed()

    def _page_changed(self) -> None:
        sec = self.sections[self.stack.currentIndex()]
        i = self.pages.index(sec.current())
        self.page_title.setText(sec.name)
        self.page_sub.setText(self.meta[i][1])
        # going back to a page loaded recently, with nothing saved since: show it as it is (instant on the cloud
        # database, where a reload is several round trips). F5 / Refresh always reloads.
        page = self.current_page()
        stamp = self._loaded.get(id(page))
        if stamp and stamp[0] == self.db.writes and time.monotonic() - stamp[1] < PAGE_FRESH_SECONDS:
            return
        self.refresh_all()

    def refresh_all(self) -> None:
        self.an.reset()
        page = self.current_page()
        page.refresh()
        self._loaded[id(page)] = (self.db.writes, time.monotonic())
        self.refresh_btn.setToolTip(f"Refresh (F5) · last refreshed {datetime.now():%H:%M:%S}")
        self.status_tracking.setText(self._status_text())
        self.mirror.request()
        if self.current_page() is self.company:
            self.apply_user()  # company name may have changed

    def _status_text(self) -> str:
        parts = [self.tracking.status_text(), self.mobile.status_text()]
        if self.mirror.active():
            parts.append(self.mirror.status)
        return "   ·   ".join(t for t in parts if t)

    def _vault_check(self) -> None:
        if self.db.readonly:
            return
        try:
            counts = vault.check_expiries(self.db)
        except Exception as exc:  # never let a background check take the app down
            self.statusBar().showMessage(f"Document expiry check failed: {exc}", 10000)
            return
        if counts["held"] or counts["expired"]:
            self.statusBar().showMessage(f"Documents: {counts['held']} owner(s) on hold, {counts['expired']} "
                                         f"expired, {counts['expiring']} expiring within 30 days", 15000)
        self.refresh_all()

    def _sync_now(self) -> None:
        if not self.tracking.providers():
            QMessageBox.information(self, "Live tracking", "No tracking service is connected yet. Add one under "
                                                          "Settings > Tracking services.")
            if self.is_admin():
                self.show_page(self.integrations)
            return
        self.tracking.sync_all()

    def _on_synced(self) -> None:
        # new positions arrived: refresh pages that show live data, leave the others alone
        if self.current_page() in (self.dashboard, self.vehicles, self.gps, self.integrations,
                                          self.dispatches, self.fuel, self.documents, self.mobile_tab, self.trip_sheets):
            self.refresh_all()
        else:
            self.status_tracking.setText(self.tracking.status_text())

    # ───────────── data hooks ─────────────
    def post_save(self, table: str, vals: Row) -> None:
        if table in ("fuel_logs", "service_logs"):
            self.db.x("UPDATE vehicles SET odometer = CASE WHEN ? > odometer THEN ? ELSE odometer END WHERE id = ?",
                      (vals["odometer"], vals["odometer"], vals["vehicle_id"]))
        if table == "service_logs":
            self.db.x("UPDATE vehicles SET last_service_km=?, last_service_date=? WHERE id=? AND ? >= COALESCE(last_service_date,'')",
                      (vals["odometer"], vals["date"], vals["vehicle_id"], vals["date"]))
            self.db.log_update(vals["vehicle_id"], "Service",
                               f"{vals['description']} at {vals['odometer']:,.0f} km ({vals['date']})")
        if table == "fuel_logs":
            self.db.log_update(vals["vehicle_id"], "Fuel",
                               f"{vals['litres']:,.1f} L at {vals['station'] or 'unknown station'} ({vals['date']})")

    def validate_dispatch(self, vals: Row) -> bool:
        self.an.reset()
        issues = self.an.issues(vals)
        if vals["tonnage"] <= 0:
            issues.insert(0, "Tonnage is zero")
        if not issues:
            return True
        msg = "\n".join(f"- {i}" for i in issues) + "\n\nSave anyway?"
        return QMessageBox.question(self, "Compliance / costing warnings", msg) == QMessageBox.StandardButton.Yes

    def load_demo(self) -> None:
        if self.db.one("SELECT 1 AS x FROM vehicles"):
            QMessageBox.information(self, "Demo data", "Demo data only loads into an empty database.")
            return
        seed_demo(self.db)
        self.tracking.apply_settings()
        self.tracking.sync_all()
        self.refresh_all()

    def _update_ready(self, version: str) -> None:
        self.update_btn.setText(f"Update {version} ready")
        self.update_btn.show()

    def about(self) -> None:
        show_about(self, self.db.label())
