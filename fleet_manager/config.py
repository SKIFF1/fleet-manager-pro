from pathlib import Path
import os

# ───────────────────────────── CONFIG ─────────────────────────────
APP_NAME = "Fleet Manager Pro"
APP_VERSION = "2.8.0"
APP_DEVELOPER = "Regards Pvt Ltd"
APP_AUTHOR = "Stanley Mutocho"
DB_PATH = Path(os.environ.get("FLEET_DB", Path.home() / "fleet_manager.db"))
CURRENCY = "$"
DOC_WARN_DAYS = 30            # document expiry warning window
SERVICE_WARN_KM = 1000        # service-by-mileage warning window
SERVICE_WARN_DAYS = 14        # service-by-date warning window
TRAINING_WARN_DAYS = 21       # driver training reminder window
MAX_COST_PER_KM = 1.50        # costing check
MIN_MARGIN_PCT = 10.0         # costing check
MIN_LOAD_FACTOR_PCT = 50.0    # under-loaded trip warning
FUEL_DEVIATION_PCT = 20.0     # vehicle km/L worse than fleet average by this much
MILEAGE_VARIANCE_PCT = 15.0   # dispatch km vs GPS km
LOAD_VARIANCE_PCT = 2.0       # actual loaded vs planned: flagged beyond this
WO_KINDS = ("Service", "Defect", "Repair", "Tyres", "Inspection", "Other")
WO_STATUSES = ("Open", "In progress", "Waiting parts", "Done", "Cancelled")
WO_PRIORITIES = ("Low", "Normal", "High", "Urgent")
WO_PRIORITY_DAYS = {"Low": 14, "Normal": 7, "High": 2, "Urgent": 0}  # default due date from the opening day
# workshop targets (changeable in Fleet > Workshop > Targets; stored in app_settings)
WO_TARGETS = {"wo_target_on_time_pct": ("Jobs done by their due date", 90.0, "%"),
              "wo_target_service_on_time_pct": ("Services done before they are overdue", 95.0, "%"),
              "wo_target_max_days": ("Most days a truck may be off the road per job", 3.0, "days"),
              "wo_target_availability_pct": ("Fleet availability (trucks on the road)", 95.0, "%"),
              "wo_target_cost_per_km": ("Maintenance cost per km", 0.15, "/km")}
SUBSTITUTION_REASONS = ("BREAKDOWN", "DOCUMENT_HOLD", "DRIVER_UNAVAILABLE", "IN_WORKSHOP", "CAPACITY_CHANGE",
                        "OPERATIONAL_REQUEST", "OTHER")
LICENCE_CLASSES = ("B", "C", "CE", "D", "E", "Class 1", "Class 2", "Class 3", "Class 4")
SERIAL_MATCH_MODES = ("EXACT", "LAST_6")
TRIP_ATTACHMENTS = ("Trailer pairing confirmation", "Waybill / loading manifest", "HOD request",
                    "Off-site authorization")
POST_TRIP_ATTACHMENTS = ("Delivery note / POD", "Accident report")
DEMAND_TYPES = ("Customer order", "Branch / depot transfer", "Stock replenishment", "Internal request", "Other")
TRACK_ONLINE_MIN = 15         # last GPS fix within this many minutes = Online
TRACK_IDLE_HOURS = 24         # last fix within this many hours = Idle, older = Offline
DEFAULT_SPEED_LIMIT = 80      # km/h, per-vehicle override in vehicle settings
TRACK_SYNC_SECONDS = 60       # default live-tracking poll interval (changeable in Tracking services)
TRACK_HTTP_TIMEOUT = 15       # seconds per request to a tracking service
PRODUCT_LINES = ("Bananas", "Beverages", "Dry Goods", "Frozen", "Fresh Produce", "General")
TRUCK_TYPES = ("Tractor_Horse", "Rigid_Truck", "Unclassified")
TRUCK_TYPE_LABELS = {"Tractor_Horse": "Horse (tractor unit)", "Rigid_Truck": "Rigid truck",
                     "Unclassified": "Unclassified"}
TRAILER_TYPES = ("Flatbed", "Tipper", "Lowbed", "Box", "Tanker", "Cattle", "Other")
TRAILER_STATUSES = ("Active", "In workshop", "Not inspected", "Retired")
ASSET_PREFIX = {"Tractor_Horse": "HRS", "Rigid_Truck": "RGD", "Unclassified": "RGD", "trailer": "TRL"}
VEHICLE_TYPES = ("Heavy duty", "Light duty", "Service van", "Utility")
VEHICLE_STATUSES = ("Active", "In workshop", "Not inspected", "Retired")
UNITS = ("t", "kg", "L", "m\u00b3", "pallets", "cartons", "crates", "bags", "bunches", "units")
DOC_TYPES = ("Trailer pairing confirmation", "Waybill / loading manifest", "HOD request", "Off-site authorization",
             "Gate pass", "Accident report", "Driver licence", "ID / passport", "Medical certificate", "Training certificate", "Credentials / permit",
             "Vehicle licence", "Insurance", "Certificate of fitness", "Fuel receipt (POP)", "Delivery note / POD",
             "Waybill / invoice", "Pre-dispatch checklist", "Trip sheet", "Receipt", "Incident report", "Other")
DOC_ENTITIES = {"driver": "Driver", "vehicle": "Vehicle", "trailer": "Trailer", "dispatch": "Dispatch", "fuel": "Fuel fill",
                "trip": "Trip sheet", "general": "Company"}
MAX_UPLOAD_MB = 15
UPDATE_KINDS = ("Note", "Status", "Service", "Fuel", "Incident", "Inspection", "Tracking", "Settings")
VEHICLE_DOCS = (("licence_expiry", "Vehicle licence"), ("insurance_expiry", "Insurance"),
                ("cof_expiry", "Certificate of fitness"))
DRIVER_DOCS = (("licence_expiry", "Driving licence"), ("medical_expiry", "Medical / defensive driving"))

# ───────────────────────────── THEME ─────────────────────────────
C = {
    "bg": "#0a0f1a", "surface": "#0f1724", "panel": "#131d2d", "raised": "#18243a",
    "border": "#223047", "border_hi": "#2f4361", "text": "#e6edf7", "muted": "#8a9bb3",
    "accent": "#3dd6c6", "accent_dim": "#14535a", "blue": "#5b9cff",
    "ok": "#4ade80", "warn": "#fbbf24", "bad": "#f87171", "idle": "#94a3b8",
}

# status text -> tone used for coloured cells and chips
TONES = {
    "Active": "ok", "Online": "ok", "Pass": "ok", "Completed": "ok", "Current": "ok", "Closed": "ok",
    "Verified": "ok", "OK": "ok",
    "In workshop": "warn", "Idle": "warn", "DUE SOON": "warn", "Planned": "blue", "In transit": "blue",
    "Open": "blue", "Due soon": "warn", "In progress": "blue", "Waiting parts": "warn", "Done": "ok",
    "PASS": "ok", "FAIL": "bad", "ISSUED_TO_DRIVER": "warn", "DISPATCH_SAFE": "ok",
    "Met": "ok", "Missed": "bad", "Urgent": "bad", "High": "warn", "ON HOLD": "bad", "EVAL OVERDUE": "bad",
    "EXPIRED": "bad", "EXPIRING SOON": "warn", "Valid": "ok", "Archived": "idle", "No expiry": "ok", "Not checked": "idle", "N/A": "idle",
    "Retired": "idle", "Not inspected": "idle", "Offline": "bad", "Disabled": "idle", "No data": "idle",
    "OVERDUE": "bad", "Fail": "bad", "Cancelled": "idle", "Suspended": "bad", "Left": "idle",
    "Expired": "bad", "CHECK": "bad", "Good": "ok", "Watch": "warn", "Poor": "bad", "Delivered": "ok",
    "Partial": "warn", "Failed": "bad",
    "Missing": "bad", "Attached": "ok", "Imported": "ok", "Rejected": "bad", "Pending": "warn",
    "Enabled": "ok", "Primary": "accent", "Admin": "accent", "Controller": "blue", "Inactive": "idle", "Linked": "ok", "Unlinked": "warn", "Error": "bad",
}

STYLE = f"""
QWidget {{
    color: {C['text']};
    background-color: {C['bg']};
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}}
QMainWindow, QDialog {{ background-color: {C['bg']}; }}
QToolTip {{ color: {C['text']}; background-color: {C['raised']}; border: 1px solid {C['border_hi']}; padding: 5px; }}

/* ── shell ── */
QFrame#sidebar {{ background-color: {C['surface']}; border-right: 1px solid {C['border']}; }}
QFrame#sidebar QWidget {{ background-color: transparent; }}
QLabel#brand {{ color: {C['text']}; font-size: 12pt; font-weight: 700; }}
QLabel#brandSub {{ color: {C['muted']}; font-size: 9pt; }}
QLabel#navSection {{ color: #5d6f89; font-size: 7.5pt; font-weight: 700; letter-spacing: 1.5px; padding: 12px 14px 4px 14px; }}
QListWidget#nav {{ border: 0; outline: 0; padding: 0 10px; font-size: 10.5pt; }}
QListWidget#nav::item {{ color: {C['muted']}; padding: 0 14px; border-radius: 8px; margin: 2px 0; }}
QListWidget#nav::item:hover {{ color: {C['text']}; background-color: {C['panel']}; }}
QListWidget#nav::item:selected {{ color: {C['text']}; background-color: {C['raised']}; font-weight: 600;
                                  border-left: 3px solid {C['accent']}; }}
QFrame#header {{ background-color: {C['bg']}; border-bottom: 1px solid {C['border']}; }}
QFrame#header QWidget {{ background-color: transparent; }}
QLabel#pageTitle {{ font-size: 15pt; font-weight: 700; }}
QLabel#pageSubtitle {{ color: {C['muted']}; }}
QLabel#muted {{ color: {C['muted']}; background: transparent; }}
QLabel#sectionTitle {{ font-size: 11pt; font-weight: 700; background: transparent; }}
QStatusBar {{ background-color: {C['bg']}; color: {C['muted']}; border-top: 1px solid {C['border']}; }}
QStatusBar QLabel {{ color: #6b7d97; background: transparent; padding: 2px 10px; font-size: 8.5pt; }}

/* user menu (top right) and the 'More' menu on list pages */
QToolButton#userMenu, QToolButton#more {{ color: {C['text']}; background: transparent; border: 1px solid transparent;
    border-radius: 7px; padding: 7px 12px; font-weight: 600; }}
QToolButton#more {{ border: 1px solid {C['border_hi']}; background-color: {C['raised']}; }}
QToolButton#userMenu:hover, QToolButton#more:hover {{ background-color: {C['panel']}; border-color: {C['border_hi']}; }}
QToolButton#userMenu::menu-indicator, QToolButton#more::menu-indicator {{ image: none; width: 0; }}

/* tabs inside a sidebar section */
QTabBar#sectionTabs {{ background: transparent; border-bottom: 1px solid {C['border']}; }}
QTabBar#sectionTabs::tab {{ color: {C['muted']}; background: transparent; border: 0;
    border-bottom: 2px solid transparent; padding: 8px 2px; margin-right: 22px; font-size: 10pt; }}
QTabBar#sectionTabs::tab:selected {{ color: {C['text']}; border-bottom: 2px solid {C['accent']}; font-weight: 600; }}
QTabBar#sectionTabs::tab:hover:!selected {{ color: {C['text']}; }}

QMenuBar {{ background-color: {C['surface']}; border-bottom: 1px solid {C['border']}; padding: 2px 6px; }}
QMenuBar::item {{ padding: 6px 12px; border-radius: 5px; background: transparent; }}
QMenuBar::item:selected, QMenu::item:selected {{ background-color: {C['raised']}; }}
QMenu {{ background-color: {C['panel']}; border: 1px solid {C['border_hi']}; padding: 5px; }}
QMenu::item {{ padding: 7px 24px; border-radius: 4px; }}
QMenu::separator {{ height: 1px; background: {C['border']}; margin: 4px 8px; }}

/* ── cards ── */
QFrame#card {{ background-color: {C['surface']}; border: 1px solid {C['border']}; border-radius: 10px; }}
QFrame#card QLabel {{ background: transparent; }}
QLabel#cardTitle {{ color: {C['muted']}; font-size: 9pt; }}
QLabel#cardValue {{ font-size: 19pt; font-weight: 700; }}
QLabel#cardHint {{ color: {C['muted']}; font-size: 8.5pt; }}
QFrame#panel {{ background-color: {C['surface']}; border: 1px solid {C['border']}; border-radius: 12px; }}
QFrame#panel QLabel, QFrame#panel QCheckBox {{ background: transparent; }}
QLabel#factLabel {{ color: {C['muted']}; font-size: 8.5pt; background: transparent; }}
QLabel#factValue {{ font-weight: 600; background: transparent; }}

/* ── tabs ── */
QTabWidget::pane {{ background-color: {C['surface']}; border: 1px solid {C['border']}; border-radius: 10px; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ color: {C['muted']}; background: transparent; border: 0; border-bottom: 2px solid transparent;
               padding: 9px 16px; margin-right: 2px; }}
QTabBar::tab:selected {{ color: {C['text']}; border-bottom: 2px solid {C['accent']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {C['text']}; }}

/* ── inputs ── */
QLineEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit {{
    color: {C['text']}; background-color: {C['surface']};
    border: 1px solid {C['border_hi']}; border-radius: 7px; padding: 6px 9px;
    selection-background-color: {C['accent_dim']};
}}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {C['accent']};
}}
QLineEdit#search {{ padding-left: 10px; min-width: 220px; }}
/* number boxes: without explicit arrow sub-controls, newer Qt (6.12) lays out a button-less spin box with a
   1 px wide text area, so the value is invisible */
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; width: 16px; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox QAbstractItemView {{ color: {C['text']}; background-color: {C['panel']}; border: 1px solid {C['border_hi']};
                               selection-background-color: {C['accent_dim']}; outline: 0; }}
QCheckBox {{ background: transparent; spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {C['border_hi']}; background: {C['surface']}; }}
QCheckBox::indicator:checked {{ background: {C['accent']}; border-color: {C['accent']}; }}
QRadioButton {{ background: transparent; spacing: 8px; padding: 3px 0; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; border: 2px solid {C['muted']};
                           background: {C['surface']}; }}
QRadioButton::indicator:checked {{ background: {C['accent']}; border: 4px solid {C['surface']}; }}
QRadioButton:checked {{ color: {C['text']}; font-weight: 600; }}

/* ── buttons ── */
QPushButton {{ color: {C['text']}; background-color: {C['raised']}; border: 1px solid {C['border_hi']};
              border-radius: 7px; padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ background-color: #20304a; border-color: #43597a; }}
QPushButton:pressed {{ background-color: {C['panel']}; }}
QPushButton:disabled {{ color: #56657c; border-color: {C['border']}; }}
QPushButton[variant="primary"] {{ color: #04201d; background-color: {C['accent']}; border: 1px solid {C['accent']}; }}
QPushButton[variant="primary"]:hover {{ background-color: #5ee6d8; }}
QPushButton[variant="danger"] {{ color: {C['bad']}; background-color: transparent; border: 1px solid #5b2a33; }}
QPushButton[variant="danger"]:hover {{ background-color: #2a161b; }}
QPushButton[variant="ghost"] {{ background-color: transparent; border: 1px solid transparent; color: {C['muted']}; }}
QPushButton[variant="ghost"]:hover {{ color: {C['text']}; background-color: {C['panel']}; }}

/* ── tables ── */
QTableWidget {{ color: #dce6f2; background-color: {C['surface']}; alternate-background-color: #111a29;
               gridline-color: transparent; border: 1px solid {C['border']}; border-radius: 10px;
               selection-background-color: #173f4a; selection-color: #f4fbff; outline: 0; }}
QHeaderView {{ background-color: transparent; }}
QHeaderView::section {{ color: {C['muted']}; background-color: {C['panel']}; border: 0;
                       border-bottom: 1px solid {C['border_hi']}; padding: 8px 10px; font-weight: 600; font-size: 9pt; }}
QTableCornerButton::section {{ background-color: {C['panel']}; border: 0; }}
QTableWidget::item {{ padding: 4px 8px; border-bottom: 1px solid #172234; }}

QSplitter::handle {{ background-color: transparent; width: 8px; }}
QScrollArea {{ border: 0; background: transparent; }}
QScrollBar:vertical {{ width: 10px; background: transparent; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2c3d55; min-height: 28px; border-radius: 4px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2c3d55; min-width: 28px; border-radius: 4px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ width: 0; height: 0; background: none; }}
QDialogButtonBox QPushButton {{ min-width: 80px; }}

/* sign-in and first-run screens */
QDialog#login {{ background-color: {C['surface']}; }}
QDialog#login QLabel {{ background: transparent; }}
QDialog#login QLineEdit {{ background-color: {C['bg']}; padding: 8px 12px; font-size: 10.5pt; }}
QLabel#loginTitle {{ font-size: 17pt; font-weight: 700; background: transparent; }}
QLabel#fieldLabel {{ color: {C['muted']}; font-size: 9pt; font-weight: 600; background: transparent; }}
QLabel#loginError {{ color: {C['bad']}; background-color: #2a161b; border: 1px solid #5b2a33; border-radius: 7px;
                     padding: 8px 10px; }}
QLabel#faint {{ color: #6b7d97; font-size: 8.5pt; background: transparent; }}
QPushButton#bigButton {{ padding: 10px 14px; font-size: 10.5pt; }}
QFrame#loginRule {{ background-color: {C['border']}; border: 0; }}
QPushButton[variant="link"] {{ background: transparent; border: 0; color: {C['muted']}; padding: 4px 0;
                               font-weight: 400; font-size: 8.5pt; text-align: left; }}
QPushButton[variant="link"]:hover {{ color: {C['accent']}; }}
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT DEFAULT '',
  role TEXT NOT NULL DEFAULT 'Controller', pw_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS tracking_providers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, base_url TEXT DEFAULT '',
  token TEXT DEFAULT '', username TEXT DEFAULT '', password TEXT DEFAULT '',
  enabled INTEGER DEFAULT 1, is_primary INTEGER DEFAULT 0, last_sync TEXT, last_status TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS vehicles (
  id INTEGER PRIMARY KEY, reg TEXT UNIQUE NOT NULL, model TEXT DEFAULT '', capacity_t REAL DEFAULT 0,
  fuel_type TEXT DEFAULT 'Diesel', vehicle_type TEXT DEFAULT 'Heavy duty', engine_size_l REAL DEFAULT 0,
  payload_kg REAL DEFAULT 0, odometer REAL DEFAULT 0, service_interval_km REAL DEFAULT 10000,
  service_interval_days INTEGER DEFAULT 180, last_service_km REAL DEFAULT 0, last_service_date TEXT,
  licence_expiry TEXT, insurance_expiry TEXT, cof_expiry TEXT, status TEXT DEFAULT 'Active',
  tracker_id TEXT DEFAULT '', tracking_enabled INTEGER DEFAULT 1, report_interval_s INTEGER DEFAULT 300,
  speed_limit_kmh REAL DEFAULT 80, home_depot TEXT DEFAULT '', notes TEXT DEFAULT '',
  provider_id INTEGER REFERENCES tracking_providers(id) ON DELETE SET NULL);
CREATE TABLE IF NOT EXISTS drivers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, licence_no TEXT DEFAULT '', licence_class TEXT DEFAULT '',
  licence_expiry TEXT, medical_expiry TEXT, phone TEXT DEFAULT '', email TEXT DEFAULT '', status TEXT DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS dispatches (
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, date TEXT NOT NULL,
  vehicle_id INTEGER NOT NULL REFERENCES vehicles(id), driver_id INTEGER NOT NULL REFERENCES drivers(id),
  origin TEXT DEFAULT '', destination TEXT DEFAULT '', product_line TEXT DEFAULT '',
  tonnage REAL DEFAULT 0, distance_km REAL DEFAULT 0, revenue REAL DEFAULT 0,
  driver_cost REAL DEFAULT 0, toll_cost REAL DEFAULT 0, other_cost REAL DEFAULT 0,
  status TEXT DEFAULT 'Planned', customer TEXT DEFAULT '', notes TEXT DEFAULT '',
  started_at TEXT, completed_at TEXT, completed_by TEXT DEFAULT '', planned_km REAL,
  demand_type TEXT DEFAULT '', requested_by TEXT DEFAULT '', requester_contact TEXT DEFAULT '',
  order_ref TEXT DEFAULT '', required_date TEXT, loaded_t REAL, loaded_at TEXT, loaded_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, contact TEXT DEFAULT '', phone TEXT DEFAULT '',
  email TEXT DEFAULT '', address TEXT DEFAULT '', notes TEXT DEFAULT '', status TEXT DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS dispatch_lines (
  id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL REFERENCES dispatches(id) ON DELETE CASCADE,
  line_no INTEGER DEFAULT 1, product TEXT DEFAULT '', description TEXT DEFAULT '', unit TEXT DEFAULT 't',
  quantity REAL DEFAULT 0, weight_t REAL DEFAULT 0, notes TEXT DEFAULT '', stop_no INTEGER DEFAULT 1,
  delivered_qty REAL, loaded_qty REAL, loaded_weight_t REAL);
CREATE TABLE IF NOT EXISTS dispatch_stops (
  id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL REFERENCES dispatches(id) ON DELETE CASCADE,
  stop_no INTEGER NOT NULL DEFAULT 1, customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
  customer TEXT DEFAULT '', location TEXT DEFAULT '', contact TEXT DEFAULT '', status TEXT DEFAULT 'Pending',
  arrived_at TEXT, departed_at TEXT, received_by TEXT DEFAULT '', notes TEXT DEFAULT '',
  UNIQUE(dispatch_id, stop_no));
CREATE TABLE IF NOT EXISTS fuel_logs (
  id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id), date TEXT NOT NULL,
  litres REAL DEFAULT 0, cost REAL DEFAULT 0, odometer REAL DEFAULT 0, station TEXT DEFAULT '',
  driver_id INTEGER REFERENCES drivers(id), source TEXT DEFAULT 'Office', external_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS service_logs (
  id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id), date TEXT NOT NULL,
  odometer REAL DEFAULT 0, description TEXT DEFAULT '', cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS gps_points (
  id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id), ts TEXT NOT NULL,
  lat REAL NOT NULL, lon REAL NOT NULL, speed REAL DEFAULT 0, source TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS tracking_devices (
  provider_id INTEGER NOT NULL REFERENCES tracking_providers(id) ON DELETE CASCADE, device_key TEXT NOT NULL,
  name TEXT DEFAULT '', unique_id TEXT DEFAULT '', vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
  last_fix TEXT, lat REAL, lon REAL, speed REAL DEFAULT 0, seen_at TEXT, PRIMARY KEY (provider_id, device_key));
CREATE TABLE IF NOT EXISTS vehicle_updates (
  id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
  ts TEXT NOT NULL, kind TEXT DEFAULT 'Note', message TEXT NOT NULL, author TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS trip_sheets (
  id INTEGER PRIMARY KEY, dispatch_id INTEGER REFERENCES dispatches(id), vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
  driver_id INTEGER NOT NULL REFERENCES drivers(id), date TEXT NOT NULL, start_odometer REAL DEFAULT 0,
  end_odometer REAL DEFAULT 0, fuel_litres REAL DEFAULT 0, fuel_cost REAL DEFAULT 0, stop_count INTEGER DEFAULT 0,
  gps_km REAL DEFAULT 0, variance_pct REAL DEFAULT 0, notes TEXT DEFAULT '', status TEXT DEFAULT 'Open',
  source TEXT DEFAULT 'Office', external_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS trip_activities (
  id INTEGER PRIMARY KEY, trip_sheet_id INTEGER NOT NULL REFERENCES trip_sheets(id), ts TEXT NOT NULL,
  kind TEXT DEFAULT 'stop', odometer REAL DEFAULT 0, location TEXT DEFAULT '', notes TEXT DEFAULT '',
  fuel_litres REAL DEFAULT 0, fuel_cost REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS driver_training (
  id INTEGER PRIMARY KEY, driver_id INTEGER NOT NULL REFERENCES drivers(id), title TEXT NOT NULL,
  interval_days INTEGER DEFAULT 180, last_date TEXT, next_due_date TEXT, trained_by TEXT DEFAULT '',
  status TEXT DEFAULT 'Current', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS dispatch_checks (
  id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL REFERENCES dispatches(id) ON DELETE CASCADE,
  category TEXT NOT NULL DEFAULT 'Operational', item TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'Not checked', checked_by TEXT DEFAULT '',
  checked_at TEXT, notes TEXT DEFAULT '', UNIQUE(dispatch_id, item));
CREATE TABLE IF NOT EXISTS dispatch_handover (
  dispatch_id INTEGER PRIMARY KEY REFERENCES dispatches(id) ON DELETE CASCADE,
  handed_over_by TEXT DEFAULT '', taken_over_by TEXT DEFAULT '', inspected_by TEXT DEFAULT '',
  acknowledged INTEGER NOT NULL DEFAULT 0, acknowledged_at TEXT, notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, doc_type TEXT DEFAULT 'Other',
  entity_type TEXT DEFAULT 'general', entity_id INTEGER, filename TEXT DEFAULT '', mime TEXT DEFAULT '',
  size_bytes INTEGER DEFAULT 0, expiry_date TEXT, notes TEXT DEFAULT '', uploaded_by TEXT DEFAULT '',
  uploaded_at TEXT, source TEXT DEFAULT 'Office', external_id TEXT UNIQUE, content BLOB, storage_path TEXT);
CREATE TABLE IF NOT EXISTS trailers (
  id INTEGER PRIMARY KEY, asset_code TEXT UNIQUE NOT NULL, plate TEXT UNIQUE NOT NULL,
  trailer_type TEXT DEFAULT 'Flatbed', chassis_no TEXT DEFAULT '', capacity_t REAL DEFAULT 0, axles INTEGER DEFAULT 3,
  status TEXT DEFAULT 'Active', current_vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
  home_depot TEXT DEFAULT '', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS trailer_couplings (
  id INTEGER PRIMARY KEY, trailer_id INTEGER NOT NULL REFERENCES trailers(id) ON DELETE CASCADE,
  vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE, coupled_at TEXT NOT NULL,
  uncoupled_at TEXT, dispatch_id INTEGER REFERENCES dispatches(id) ON DELETE SET NULL, reason TEXT DEFAULT '',
  coupled_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS compliance_documents (
  id INTEGER PRIMARY KEY, owner_type TEXT NOT NULL, owner_id INTEGER NOT NULL, doc_code TEXT NOT NULL,
  document_number TEXT DEFAULT '', issue_date TEXT, expiry_date TEXT, status TEXT DEFAULT 'ACTIVE',
  version INTEGER DEFAULT 1, previous_id INTEGER REFERENCES compliance_documents(id) ON DELETE SET NULL,
  document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL, sha256_hash TEXT DEFAULT '',
  file_size_bytes INTEGER DEFAULT 0, capture_device TEXT DEFAULT 'PC', capture_mode TEXT DEFAULT 'FILE_UPLOAD',
  notes TEXT DEFAULT '', created_by TEXT DEFAULT '', created_at TEXT, archived_by TEXT DEFAULT '', archived_at TEXT);
CREATE TABLE IF NOT EXISTS dispatch_verifications (
  id INTEGER PRIMARY KEY, dispatch_id INTEGER NOT NULL REFERENCES dispatches(id) ON DELETE CASCADE,
  run_no INTEGER NOT NULL DEFAULT 1, stage TEXT DEFAULT 'RELEASE', check_no INTEGER NOT NULL, check_name TEXT NOT NULL,
  result TEXT NOT NULL, detail TEXT DEFAULT '', checked_by TEXT DEFAULT '', checked_at TEXT);
CREATE TABLE IF NOT EXISTS pouch_custody (
  id INTEGER PRIMARY KEY, trailer_id INTEGER NOT NULL REFERENCES trailers(id) ON DELETE CASCADE,
  dispatch_id INTEGER REFERENCES dispatches(id) ON DELETE SET NULL, status TEXT NOT NULL, at TEXT NOT NULL,
  by_user TEXT DEFAULT '', driver_id INTEGER REFERENCES drivers(id) ON DELETE SET NULL, notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS driver_assignments (
  id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
  driver_id INTEGER NOT NULL REFERENCES drivers(id) ON DELETE CASCADE, from_date TEXT NOT NULL, to_date TEXT,
  assigned_by TEXT DEFAULT '', notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS work_orders (
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
  kind TEXT DEFAULT 'Repair', title TEXT NOT NULL, description TEXT DEFAULT '', source TEXT DEFAULT 'Office',
  source_ref TEXT DEFAULT '', priority TEXT DEFAULT 'Normal', status TEXT DEFAULT 'Open',
  opened_at TEXT NOT NULL, due_date TEXT, due_km REAL, off_road INTEGER DEFAULT 0, workshop TEXT DEFAULT '',
  assigned_to TEXT DEFAULT '', started_at TEXT, completed_at TEXT, odometer REAL, labour_cost REAL DEFAULT 0,
  parts_cost REAL DEFAULT 0, work_done TEXT DEFAULT '', opened_by TEXT DEFAULT '', closed_by TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS mobile_imports (
  external_id TEXT PRIMARY KEY, kind TEXT, vehicle_reg TEXT DEFAULT '', driver TEXT DEFAULT '',
  received_at TEXT, imported_at TEXT, status TEXT DEFAULT '', message TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS fleet_audit_imports (
  id INTEGER PRIMARY KEY, source_filename TEXT NOT NULL, site TEXT DEFAULT '', report_date TEXT,
  imported_at TEXT NOT NULL, report_data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fleet_audit_rows (
  id INTEGER PRIMARY KEY, import_id INTEGER NOT NULL REFERENCES fleet_audit_imports(id) ON DELETE CASCADE,
  sheet_name TEXT NOT NULL, source_row INTEGER NOT NULL, payload TEXT NOT NULL,
  source_category TEXT DEFAULT '', source_gcf_no TEXT DEFAULT '', source_internal_no TEXT DEFAULT '',
  source_plate TEXT DEFAULT '', source_status TEXT DEFAULT '', canonical_type TEXT DEFAULT '',
  canonical_id INTEGER, UNIQUE(import_id, sheet_name, source_row));
CREATE INDEX IF NOT EXISTS idx_gps ON gps_points(vehicle_id, ts);
CREATE INDEX IF NOT EXISTS idx_updates ON vehicle_updates(vehicle_id, ts);
CREATE INDEX IF NOT EXISTS idx_docs ON documents(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_lines ON dispatch_lines(dispatch_id);
CREATE INDEX IF NOT EXISTS idx_stops ON dispatch_stops(dispatch_id);
CREATE INDEX IF NOT EXISTS idx_vault_owner ON compliance_documents(owner_type, owner_id, doc_code, status);
CREATE INDEX IF NOT EXISTS idx_fleet_audit_rows_owner ON fleet_audit_rows(canonical_type, canonical_id);
"""
