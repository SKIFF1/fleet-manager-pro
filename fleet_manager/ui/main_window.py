from datetime import datetime
from typing import Any

from PySide6.QtCore import QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from ..analytics import Analytics
from ..config import APP_NAME, APP_VERSION
from ..auth import authenticate, password_problem, set_password
from ..connection import open_database
from ..database import Database, Row
from ..demo import seed_demo
from ..records import DRIVER_FIELDS, FUEL_FIELDS, SERVICE_FIELDS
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
from .vehicles import VehiclesTab

def _scrollable(page: QWidget) -> QScrollArea:
    """Pages keep a usable minimum height and scroll on short screens instead of squashing their tables."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(page)
    return area


DRAWER_BREAKPOINT = 1000  # narrower windows hide the sidebar; the ☰ button opens it as a drawer


class MainWindow(QMainWindow):
    def __init__(self, db: Database | None = None) -> None:
        super().__init__()
        self.prefs = QSettings(*SETTINGS)
        self.setMinimumSize(760, 520)
        self._sidebar_pref: bool | None = None  # None = automatic by window width
        self.db = db or open_database()
        self.an = Analytics(self.db)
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
                                  (SELECT COUNT(*) FROM documents x WHERE x.entity_type='driver' AND x.entity_id=d.id)
                                    AS Documents, d.status AS Status FROM drivers d ORDER BY d.name""",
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

        # (section, nav label, page title, subtitle, widget)
        nav: list[tuple[str, str, str, str, Any]] = [
            ("OVERVIEW", "Dashboard", "Dashboard", "Fleet performance over the last 30 days", self.dashboard),
            ("OVERVIEW", "Vehicles", "Vehicles", "Every vehicle with live tracking, updates and settings", self.vehicles),
            ("OVERVIEW", "Live tracking", "Live tracking", "Latest GPS fixes and route playback", self.gps),
            ("OPERATIONS", "Dispatches", "Dispatches", "Plan loads, routes and costing", self.dispatches),
            ("OPERATIONS", "Trip sheets", "Trip sheets", "Odometer, fuel and stops per trip", self.trip_sheets),
            ("OPERATIONS", "Pre-dispatch checks", "Pre-dispatch checks",
             "Printable inspection checklists and vehicle handover forms", self.pre_dispatch),
            ("FLEET", "Drivers", "Drivers", "Licences, medicals and status", self.drivers),
            ("FLEET", "Driver training", "Driver training", "Training records and refresher schedule",
             self.driver_training),
            ("FLEET", "Fuel", "Fuel log", "Fills, cost and odometer readings", self.fuel),
            ("FLEET", "Service", "Service log", "Maintenance history and costs", self.service),
            ("FLEET", "Documents", "Documents",
             "Licences, IDs, credentials, vehicle papers, receipts, checklists and dispatch paperwork", self.documents),
            ("INSIGHTS", "Reports", "Reports", "KPI, costing and compliance reports - print, PDF or CSV",
             self.reports),
            ("INSIGHTS", "Fuel calculator", "Fuel calculator", "Estimate trip fuel and cost", self.fuel_calc),
            ("SETTINGS", "Company profile", "Company profile",
             "Name, address and logo used on reports and printed forms", self.company),
            ("SETTINGS", "Users", "Users", "Sign-in accounts and roles", self.users),
            ("SETTINGS", "Tracking services", "Tracking services",
             "Connect live GPS tracking (Wialon, Traccar, Samsara) and link devices to vehicles", self.integrations),
            ("SETTINGS", "Mobile app", "Mobile app",
             "Import trips, fuel receipts, documents and checklists from the driver app (Supabase)", self.mobile_tab),
            ("SETTINGS", "Database", "Database", "Local file or shared PostgreSQL / Supabase server", self.database),
        ]
        self.pages: list[Any] = []
        self.meta: list[tuple[str, str]] = []
        self.stack = QStackedWidget()
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setIconSize(QSize(0, 0))
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        section = ""
        for sec, name, title, sub, page in nav:
            if sec != section:
                section = sec
                head = QListWidgetItem(sec)
                head.setFlags(Qt.ItemFlag.NoItemFlags)
                head.setData(Qt.ItemDataRole.UserRole, -1)
                head.setSizeHint(QSize(0, 28))
                f = head.font()
                f.setPointSizeF(7.5)
                f.setBold(True)
                head.setFont(f)
                self.nav.addItem(head)
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, len(self.pages))
            item.setSizeHint(QSize(0, 33))
            self.nav.addItem(item)
            self.pages.append(page)
            self.meta.append((title, sub))
            self.stack.addWidget(_scrollable(page))
        self.nav.currentItemChanged.connect(self._nav_changed)

        self.setCentralWidget(self._build_shell())
        self.updates = UpdateService(self)
        self.updates.ready.connect(self._update_ready)
        if self.updates.installer:
            self._update_ready(self.updates.version)
        self._build_menu()
        self._build_status()
        self.apply_user()
        self._restore_window()
        self.nav.setCurrentRow(1)
        if self.tracking.auto:
            QTimer.singleShot(1500, self.tracking.sync_all)  # first live pull shortly after start-up
        QTimer.singleShot(3000, self.mobile.import_now)  # then anything drivers sent while the app was closed

    # ───────────── shell ─────────────
    def _build_shell(self) -> QWidget:
        side = self.side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(232)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 18, 0, 12)
        sl.setSpacing(0)
        brand = QVBoxLayout()
        brand.setContentsMargins(20, 0, 20, 10)
        brand.setSpacing(0)
        brand.addWidget(label("◆  " + APP_NAME, "brand"))
        self.brand_sub = label("FLEET OPERATIONS SUITE", "brandSub")
        brand.addWidget(self.brand_sub)
        sl.addLayout(brand)
        sl.addWidget(self.nav, 1)
        where = self.db.path.name if self.db.kind == "sqlite" else "PostgreSQL server"
        sl.addWidget(label(f"   v{APP_VERSION}  ·  {where}", "muted"))

        header = QFrame()
        header.setObjectName("header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 14, 20, 12)
        self.menu_btn = button("☰", self.toggle_sidebar, "ghost", "Show / hide the menu (Ctrl+B)")
        self.menu_btn.setFixedWidth(40)
        hl.addWidget(self.menu_btn, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.page_title = label("", "pageTitle")
        self.page_sub = label("", "pageSubtitle")
        self.page_sub.setWordWrap(True)
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_sub)
        hl.addLayout(titles, 1)
        self.updated = label("", "muted")
        hl.addWidget(self.updated)
        hl.addWidget(button("⟳  Refresh", self.refresh_all, tip="Reload data (F5)"))
        hl.addSpacing(8)
        if self.db.readonly:
            from .. import mirror
            last = mirror.info(self.db.path).get("last_sync", "unknown")
            offline = label(f"OFFLINE · read-only local copy · synced {last}", "muted")
            offline.setStyleSheet("color: #04201d; background: #fbbf24; border-radius: 6px; padding: 4px 10px; "
                                  "font-weight: 700;")
            offline.setToolTip("The cloud database could not be reached. You can view and print; changes are "
                               "disabled until you restart with the connection back.")
            hl.addWidget(offline)
        self.update_btn = button("⬆  Update ready", lambda: self.updates.offer(), "primary",
                                 "A new version is downloaded. Click to restart and install it now.")
        self.update_btn.hide()
        hl.addWidget(self.update_btn)
        self.user_label = label("", "muted")
        self.user_label.setTextFormat(Qt.TextFormat.RichText)
        hl.addWidget(self.user_label)
        self.sign_out_btn = button("Sign out", self.sign_out, "ghost")
        hl.addWidget(self.sign_out_btn)

        content = QWidget()
        cl = QVBoxLayout(content)
        self.content_layout = cl
        cl.setContentsMargins(28, 18, 28, 22)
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

    def _build_menu(self) -> None:
        def act(text: str, fn: Any, key: str | QKeySequence.StandardKey | None = None) -> QAction:
            a = QAction(text, self)
            a.triggered.connect(fn)
            if key:
                a.setShortcut(QKeySequence(key))
            return a

        file = self.menuBar().addMenu("&File")
        file.addAction(act("Print...", self.print_current, QKeySequence.StandardKey.Print))
        file.addSeparator()
        self.demo_action = act("Load demo data", self.load_demo)
        file.addAction(self.demo_action)
        file.addSeparator()
        file.addAction(act("Change my password...", self.change_password))
        file.addAction(act("Sign out", self.sign_out))
        file.addAction(act("Exit", self.close, QKeySequence.StandardKey.Quit))
        view = self.menuBar().addMenu("&View")
        view.addAction(act("Refresh", self.refresh_all, "F5"))
        view.addAction(act("Show / hide menu", self.toggle_sidebar, "Ctrl+B"))
        sizes = view.addMenu("Text size")
        group = QActionGroup(self)
        current = self.prefs.value("text_size", "Normal")
        for name in TEXT_SIZES:
            a = act(name, lambda _=False, n=name: self.set_text_size(n))
            a.setCheckable(True)
            a.setChecked(name == current)
            group.addAction(a)
            sizes.addAction(a)
        sizes.addSeparator()
        sizes.addAction(act("Larger", lambda: self.step_text_size(1), QKeySequence.StandardKey.ZoomIn))
        sizes.addAction(act("Smaller", lambda: self.step_text_size(-1), QKeySequence.StandardKey.ZoomOut))
        self.text_actions = group
        view.addSeparator()
        for i, (title, _) in enumerate(self.meta[:9]):
            view.addAction(act(title, lambda _=False, i=i: self.go(i), f"Ctrl+{i + 1}"))
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(act("Check for updates...", lambda: self.updates.check()))
        help_menu.addSeparator()
        help_menu.addAction(act(f"About {APP_NAME}", self.about))

    def _build_status(self) -> None:
        self.status_db = label(f"Database: {self.db.label()}")
        self.status_tracking = label("")
        self.status_fleet = label("")
        self.status_clock = label("")
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        sb.addWidget(self.status_db, 1)
        sb.addPermanentWidget(self.status_tracking)
        sb.addPermanentWidget(self.status_fleet)
        sb.addPermanentWidget(self.status_clock)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)
        self.clock.start(1000)
        self._tick()

    def _tick(self) -> None:
        self.status_clock.setText(datetime.now().strftime("%a %d %b %Y  %H:%M:%S"))

    def go(self, page: int) -> None:
        for r in range(self.nav.count()):
            if self.nav.item(r).data(Qt.ItemDataRole.UserRole) == page:
                self.nav.setCurrentRow(r)
                return

    def current_page(self) -> Any:
        return self.pages[self.stack.currentIndex()]

    def show_page(self, page: Any) -> None:
        self.go(self.pages.index(page))

    def is_admin(self) -> bool:
        return bool(self.db.user) and self.db.user["role"] == "Admin"

    def apply_user(self) -> None:
        """Window title, branding and role-based access for the signed-in user."""
        company = self.db.company()["name"]
        self.setWindowTitle(f"{company} - {APP_NAME}" if company else APP_NAME)
        self.brand_sub.setText((company or "Fleet operations suite").upper())
        u = self.db.user
        self.user_label.setText(f"<b>{u['full_name'] or u['username']}</b> &nbsp;·&nbsp; {u['role']}" if u else "")
        admin = self.is_admin()
        hidden = {self.pages.index(p) for p in self.admin_pages} if not admin else set()
        for r in range(self.nav.count()):
            it = self.nav.item(r)
            idx = it.data(Qt.ItemDataRole.UserRole)
            it.setHidden(idx in hidden or (idx < 0 and it.text() == "SETTINGS" and not admin))
        self.demo_action.setEnabled(admin)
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
        compact = self.width() < 900  # tighter margins and fewer header extras on small windows
        self.content_layout.setContentsMargins(*((12, 10, 12, 12) if compact else (28, 18, 28, 22)))
        self.updated.setVisible(self.width() >= 1150)
        self.user_label.setVisible(self.width() >= 820)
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
        if item is None or item.data(Qt.ItemDataRole.UserRole) < 0:
            return
        if self.narrow() and self._sidebar_pref is None and self.isVisible():
            self.side.hide()  # drawer closes after picking a page
        i = item.data(Qt.ItemDataRole.UserRole)
        self.stack.setCurrentIndex(i)
        self.page_title.setText(self.meta[i][0])
        self.page_sub.setText(self.meta[i][1])
        self.refresh_all()

    def refresh_all(self) -> None:
        self.an.reset()
        self.current_page().refresh()
        n = self.db.one("""SELECT COUNT(*) AS v, SUM(CASE WHEN status='Active' THEN 1 ELSE 0 END) AS a,
                           (SELECT COUNT(*) FROM drivers WHERE status='Active') AS d FROM vehicles""") or {}
        self.status_fleet.setText(f"{n.get('v') or 0} vehicles · {n.get('a') or 0} active · {n.get('d') or 0} drivers")
        self.updated.setText(f"Updated {datetime.now():%H:%M:%S}")
        self.status_tracking.setText(self._status_text())
        self.mirror.request()
        if self.current_page() is self.company:
            self.apply_user()  # company name may have changed

    def _status_text(self) -> str:
        parts = [self.tracking.status_text(), self.mobile.status_text()]
        if self.mirror.active():
            parts.append(self.mirror.status)
        return "   ·   ".join(t for t in parts if t)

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
        self.update_btn.setText(f"⬆  Update {version} ready")
        self.update_btn.show()

    def about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<h3>{APP_NAME} {APP_VERSION}</h3>"
                          "<p>Fleet operations: vehicles, live tracking, dispatch, compliance, "
                          "maintenance and costing.</p>"
                          f"<p style='color:#8a9bb3'>Database: {self.db.label()}</p>")
