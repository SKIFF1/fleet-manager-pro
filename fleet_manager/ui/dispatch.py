from datetime import datetime
from html import escape
from typing import Any, Callable

from PySide6.QtCore import QDate, QDateTime, QTime, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame,
                               QHeaderView, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .. import assets, planning, trips, vault, verifier
from ..config import CURRENCY, DEMAND_TYPES, PRODUCT_LINES, UNITS
from ..database import Database, IntegrityError, Row, haversine_km
from ..records import _dispatch_ref
from .responsive import FlowLayout, ResponsiveGrid, fit_to_screen
from .common import button, export_table_csv, fill_table, label, make_table, more_button
from .documents import DocumentsPanel, TripDocumentsDialog
from .pre_dispatch import CHECKLISTS
from .printing import build_document, print_preview, table_html, view_pdf

STATUSES = ("Planned", "In transit", "Completed", "Cancelled")
TOTAL_CHECKS = sum(len(items) for _, items in CHECKLISTS)
LINE_HEADERS = ["Stop", "Product", "Details", "Unit", "Quantity", "Weight (t)", "Notes"]
STOP_HEADERS = ["Customer", "Delivery location", "Contact / phone", "Notes"]
STOP_OUTCOMES = ("Delivered", "Partial", "Failed")
CHECK_TOTAL_SQL = "SELECT COUNT(*) AS n, SUM(CASE WHEN status='Fail' THEN 1 ELSE 0 END) AS fails, " \
                  "SUM(CASE WHEN status != 'Not checked' THEN 1 ELSE 0 END) AS done FROM dispatch_checks WHERE dispatch_id=?"


def _spin(maximum: float = 1e7, decimals: int = 2, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setDecimals(decimals)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    if suffix:
        s.setSuffix(suffix)
    return s


def _field(text: str, w: QWidget) -> QWidget:
    """Label above input, as one cell for a reflowing grid."""
    cell = QWidget()
    v = QVBoxLayout(cell)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(3)
    v.addWidget(label(text, "factLabel"))
    v.addWidget(w)
    return cell


def _panel(title: str, *items: Any) -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.addWidget(label(title, "sectionTitle"))
    for it in items:
        lay.addLayout(it) if not isinstance(it, QWidget) else lay.addWidget(it)
    return f


class StopsTable(QTableWidget):
    """Delivery stops in order: customer (from the customer list or typed new), location, contact, notes."""

    def __init__(self, db: Database, on_change: Callable[[], None]) -> None:
        super().__init__(0, len(STOP_HEADERS))
        self.db, self.on_change = db, on_change
        self.customers = {r["name"]: r for r in db.q("SELECT * FROM customers WHERE status='Active' ORDER BY name")}
        self.setHorizontalHeaderLabels(STOP_HEADERS)
        self.verticalHeader().setDefaultSectionSize(44)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setMinimumHeight(130)
        h = self.horizontalHeader()
        for c, mode in enumerate((QHeaderView.ResizeMode.Interactive, QHeaderView.ResizeMode.Stretch,
                                  QHeaderView.ResizeMode.Interactive, QHeaderView.ResizeMode.Stretch)):
            h.setSectionResizeMode(c, mode)
        self.setColumnWidth(0, 230)
        self.setColumnWidth(2, 170)

    def add_stop(self, stop: Row | None = None) -> None:
        stop = stop or {}
        r = self.rowCount()
        self.insertRow(r)
        customer = QComboBox()
        customer.setEditable(True)
        customer.addItem("")
        customer.addItems(list(self.customers))
        customer.setCurrentText(stop.get("customer") or "")
        customer.lineEdit().setPlaceholderText("Pick or type a customer")
        location, contact, notes = (QLineEdit(stop.get(k) or "") for k in ("location", "contact", "notes"))
        location.setPlaceholderText("Town, site or address")
        for c, w in enumerate((customer, location, contact, notes)):
            self.setCellWidget(r, c, w)

        def picked(name: str) -> None:  # a known customer fills in its address and contact
            c = self.customers.get(name)
            if c:
                if not location.text():
                    location.setText(c["address"] or "")
                if not contact.text():
                    contact.setText(" ".join(x for x in (c["contact"], c["phone"]) if x))
            self.on_change()

        customer.currentTextChanged.connect(picked)
        self.on_change()

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()} or {self.currentRow()}, reverse=True)
        for r in rows:
            if r >= 0:
                self.removeRow(r)
        self.on_change()

    def move(self, step: int) -> None:
        r = self.currentRow()
        t = r + step
        if r < 0 or not 0 <= t < self.rowCount():
            return
        a, b = self.stops()[r], self.stops()[t]
        for row, data in ((r, b), (t, a)):
            w = [self.cellWidget(row, c) for c in range(len(STOP_HEADERS))]
            w[0].setCurrentText(data["customer"])
            for i, k in ((1, "location"), (2, "contact"), (3, "notes")):
                w[i].setText(data[k])
        self.selectRow(t)
        self.on_change()

    def stops(self) -> list[Row]:
        out = []
        for r in range(self.rowCount()):
            w = [self.cellWidget(r, c) for c in range(len(STOP_HEADERS))]
            out.append({"stop_no": r + 1, "customer": w[0].currentText().strip(), "location": w[1].text().strip(),
                        "contact": w[2].text().strip(), "notes": w[3].text().strip()})
        return out


class LinesTable(QTableWidget):
    """Editable load lines: stop, product, details, unit, quantity, weight (auto for t / kg), notes."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        super().__init__(0, len(LINE_HEADERS))
        self.on_change = on_change
        self.stop_names: list[str] = [""]
        self.setHorizontalHeaderLabels(LINE_HEADERS)
        self.verticalHeader().setDefaultSectionSize(44)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setMinimumHeight(170)
        h = self.horizontalHeader()
        for c, mode in enumerate((QHeaderView.ResizeMode.Interactive, QHeaderView.ResizeMode.Interactive,
                                  QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.Fixed,
                                  QHeaderView.ResizeMode.Fixed, QHeaderView.ResizeMode.Fixed,
                                  QHeaderView.ResizeMode.Stretch)):
            h.setSectionResizeMode(c, mode)
        for c, w in ((0, 210), (1, 150), (3, 90), (4, 105), (5, 105)):
            self.setColumnWidth(c, w)

    def set_stops(self, names: list[str]) -> None:
        """Refresh every line's Stop choice after the stops changed; keep each line's stop number."""
        self.stop_names = names or [""]
        for r in range(self.rowCount()):
            self._fill_stop(self.cellWidget(r, 0))

    def _fill_stop(self, combo: QComboBox, want: int | None = None) -> None:
        cur = want or combo.currentData() or 1
        combo.blockSignals(True)
        combo.clear()
        for i, name in enumerate(self.stop_names, start=1):
            combo.addItem(f"{i}  ·  {name}" if name else f"Stop {i}", i)
        combo.setCurrentIndex(max(combo.findData(min(cur, len(self.stop_names))), 0))
        combo.blockSignals(False)

    def add_line(self, line: Row | None = None) -> None:
        line = line or {}
        r = self.rowCount()
        self.insertRow(r)
        stop = QComboBox()
        self._fill_stop(stop, int(line.get("stop_no") or len(self.stop_names)))
        product = QComboBox()
        product.setEditable(True)
        product.addItems(PRODUCT_LINES)
        product.setCurrentText(line.get("product") or PRODUCT_LINES[0])
        details, notes = QLineEdit(line.get("description") or ""), QLineEdit(line.get("notes") or "")
        details.setPlaceholderText("e.g. 120 bunches, grade A")
        unit = QComboBox()
        unit.addItems(UNITS)
        unit.setCurrentText(line.get("unit") or "t")
        qty, weight = _spin(), _spin(1000, 3)
        qty.setValue(float(line.get("quantity") or 0))
        weight.setValue(float(line.get("weight_t") or 0))
        for c, w in enumerate((stop, product, details, unit, qty, weight, notes)):
            self.setCellWidget(r, c, w)

        def sync() -> None:  # weight follows quantity for mass units
            if unit.currentText() == "t":
                weight.setValue(qty.value())
            elif unit.currentText() == "kg":
                weight.setValue(qty.value() / 1000)
            weight.setReadOnly(unit.currentText() in ("t", "kg"))
            self.on_change()

        qty.valueChanged.connect(sync)
        unit.currentTextChanged.connect(sync)
        weight.valueChanged.connect(self.on_change)
        product.currentTextChanged.connect(self.on_change)
        sync()

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.selectedIndexes()} or {self.currentRow()}, reverse=True)
        for r in rows:
            if r >= 0:
                self.removeRow(r)
        self.on_change()

    def lines(self) -> list[Row]:
        out = []
        for r in range(self.rowCount()):
            w = [self.cellWidget(r, c) for c in range(len(LINE_HEADERS))]
            out.append({"line_no": r + 1, "stop_no": w[0].currentData() or 1, "product": w[1].currentText().strip(),
                        "description": w[2].text().strip(), "unit": w[3].currentText(), "quantity": w[4].value(),
                        "weight_t": w[5].value(), "notes": w[6].text().strip()})
        return out


class DispatchDialog(QDialog):
    """Dispatch form: truck, driver, route, delivery stops (customers), load lines per stop, costing, documents."""

    def __init__(self, db: Database, validate: Callable[[Row], bool], dispatch_id: int | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.validate, self.dispatch_id = db, validate, dispatch_id
        d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,)) if dispatch_id else None
        self.setWindowTitle(f"Dispatch {d['ref']}" if d else "New dispatch")
        fit_to_screen(self, 1100, 860)

        self.ref = QLineEdit(d["ref"] if d else _dispatch_ref())
        self.date = QDateEdit(QDate.fromString(d["date"], "yyyy-MM-dd") if d else QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("yyyy-MM-dd")
        self.truck = QComboBox()
        self.horses: set[int] = set()
        for v in db.q("""SELECT id, asset_code, reg, model, capacity_t, status, truck_type FROM vehicles
                         WHERE status != 'Retired' OR id=? ORDER BY asset_code, reg""",
                      (d["vehicle_id"] if d else None,)):
            horse = v["truck_type"] == "Tractor_Horse"
            self.truck.addItem(f"{assets.unit_label(v['asset_code'], v['reg'])}  ·  {v['model']}"
                               + ("  ·  horse" if horse else f"  ·  {v['capacity_t']:g} t")
                               + ("" if v["status"] == "Active" else f"  ({v['status']})"), v["id"])
            if horse:
                self.horses.add(v["id"])
        self.trailer = QComboBox()
        self.trailer.addItem("No trailer", None)
        for t in db.q("""SELECT t.id, t.asset_code, t.plate, t.trailer_type, t.capacity_t, t.status, v.asset_code AS horse
                         FROM trailers t LEFT JOIN vehicles v ON v.id = t.current_vehicle_id
                         WHERE t.status = 'Active' OR t.id=? ORDER BY t.asset_code""",
                      (d["trailer_id"] if d else None,)):
            self.trailer.addItem(f"{assets.unit_label(t['asset_code'], t['plate'])}  ·  {t['trailer_type']}  ·  "
                                 f"{t['capacity_t']:g} t" + (f"  (on {t['horse']})" if t["horse"] else ""), t["id"])
        self.driver = QComboBox()
        self.co_driver = QComboBox()
        self.co_driver.addItem("No co-driver", None)
        for r in db.q("SELECT id, name, status FROM drivers WHERE status='Active' OR id IN (?, ?) ORDER BY name",
                      (d["driver_id"] if d else None, d["co_driver_id"] if d else None)):
            self.driver.addItem(r["name"], r["id"])
            self.co_driver.addItem(r["name"], r["id"])
        if d:
            self.trailer.setCurrentIndex(max(self.trailer.findData(d["trailer_id"]), 0))
            self.co_driver.setCurrentIndex(max(self.co_driver.findData(d["co_driver_id"]), 0))
        self._trailer_by_hand = bool(d)
        self.trailer.activated.connect(lambda *_: setattr(self, "_trailer_by_hand", True))
        self.truck.currentIndexChanged.connect(self._fill_trailer)
        self.trailer.currentIndexChanged.connect(lambda *_: self._update_totals() if hasattr(self, "lines") else None)
        if not d:
            self._fill_trailer()
        self.origin, self.dest = (QLineEdit(d[k] if d else "") for k in ("origin", "destination"))
        self.dest.setPlaceholderText("Final stop if left empty")
        self.status = QComboBox()
        # a trip only goes In transit through Start trip (checklist + driver countersign), never by editing the form
        cur = d["status"] if d else "Planned"
        self.status.addItems({"Completed": STATUSES, "In transit": ("In transit", "Planned", "Cancelled")}.get(
            cur, ("Planned", "Cancelled")))
        if d:
            self.truck.setCurrentIndex(max(self.truck.findData(d["vehicle_id"]), 0))
            self.driver.setCurrentIndex(max(self.driver.findData(d["driver_id"]), 0))
            self.status.setCurrentText(d["status"])
        else:
            self._fill_regular_driver()
        # a new dispatch follows the truck's regular driver until the driver is picked by hand
        self._driver_by_hand = bool(d)
        self.truck.currentIndexChanged.connect(self._fill_regular_driver)
        self.driver.activated.connect(lambda *_: setattr(self, "_driver_by_hand", True))
        self.driver_hint = label("", "faint")
        self._fill_regular_driver()
        grid = ResponsiveGrid(min_item_width=260, max_columns=2, spacing=10)
        for text, w in (("Dispatch ref *", self.ref), ("Date", self.date), ("Truck / horse *", self.truck),
                        ("Trailer", self.trailer), ("Driver *", self.driver), ("Co-driver", self.co_driver),
                        ("Origin", self.origin), ("Destination", self.dest), ("Status", self.status)):
            grid.add(_field(text, w))

        # demand: who asked for this load, so depot, office and customer coordinate on one reference
        self.demand_type = QComboBox()
        self.demand_type.addItems(("",) + DEMAND_TYPES)
        self.demand_type.setCurrentText(d["demand_type"] if d and d["demand_type"] else "")
        self.requested_by = QComboBox()
        self.requested_by.setEditable(True)
        self.requested_by.addItems([""] + planning.requesters(db))
        self.requested_by.setCurrentText(d["requested_by"] if d else "")
        self.requested_by.lineEdit().setPlaceholderText("Customer, branch or department")
        self.requester_contact = QLineEdit(d["requester_contact"] if d else "")
        self.requester_contact.setPlaceholderText("Contact person and phone")
        self.order_ref = QLineEdit(d["order_ref"] if d else "")
        self.order_ref.setPlaceholderText("Order / PO / requisition no.")
        self.required = QDateEdit()
        self.required.setCalendarPopup(True)
        self.required.setDisplayFormat("yyyy-MM-dd")
        self.required.setSpecialValueText("Not set")
        self.required.setMinimumDate(QDate(2000, 1, 1))
        req = QDate.fromString(d["required_date"] or "", "yyyy-MM-dd") if d else QDate()
        self.required.setDate(req if req.isValid() else self.required.minimumDate())
        self.requested_by.currentTextChanged.connect(self._requester_picked)
        # plan: route, times, turnaround and fuel (compared with the actual trip in variance reports)
        self.route = QLineEdit(d["route_name"] if d else "")
        self.route.setPlaceholderText("e.g. Lubumbashi - Kasumbalesa - Ndola")
        self.p_depart, self.p_arrive = QDateTimeEdit(), QDateTimeEdit()
        for w, key in ((self.p_depart, "planned_departure_at"), (self.p_arrive, "planned_arrival_at")):
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd HH:mm")
            w.setMinimumDateTime(QDateTime(QDate(2000, 1, 1), QTime(0, 0)))
            w.setSpecialValueText("Not set")
            value = QDateTime.fromString((d[key] or "")[:16], "yyyy-MM-dd HH:mm") if d else QDateTime()
            w.setDateTime(value if value.isValid() else w.minimumDateTime())
        self.turnaround, self.p_fuel = _spin(1000, 1, " h"), _spin(1e5, 0, " L")
        self.turnaround.setValue(float(d["planned_turnaround_h"] or 0) if d else 0)
        self.p_fuel.setValue(float(d["planned_fuel_l"] or 0) if d else 0)
        plan = ResponsiveGrid(min_item_width=200, max_columns=5, spacing=10)
        for text, w in (("Route", self.route), ("Planned departure", self.p_depart), ("Planned arrival", self.p_arrive),
                        ("Turnaround", self.turnaround), ("Planned fuel", self.p_fuel)):
            plan.add(_field(text, w))
        self.released = bool(d and d["released_at"])
        demand = ResponsiveGrid(min_item_width=230, max_columns=3, spacing=10)
        for text, w in (("Demand type", self.demand_type), ("Requested by", self.requested_by),
                        ("Contact", self.requester_contact), ("Order / PO ref", self.order_ref),
                        ("Required by", self.required)):
            demand.add(_field(text, w))

        self.totals = label("", "muted")
        self.totals.setTextFormat(Qt.TextFormat.RichText)
        self.lines = LinesTable(self._update_totals)
        self.stops = StopsTable(db, self._stops_changed)
        saved = db.q("SELECT * FROM dispatch_stops WHERE dispatch_id=? ORDER BY stop_no", (dispatch_id,)) if d else []
        if d and not saved and d["customer"]:  # dispatch from before delivery stops: its customer is stop 1
            saved = [{"customer": d["customer"], "location": d["destination"]}]
        for stop in saved or [None]:
            self.stops.add_stop(stop)
        stop_bar = FlowLayout()
        stop_bar.addWidget(label("Each load line below is assigned to a stop.", "muted"), 1)
        stop_bar.addWidget(button("Move up", lambda: self.stops.move(-1), "ghost"))
        stop_bar.addWidget(button("Move down", lambda: self.stops.move(1), "ghost"))
        stop_bar.addWidget(button("Remove stop", self.stops.remove_selected, "ghost"))
        stop_bar.addWidget(button("+  Add stop", lambda: self.stops.add_stop(), "primary"))
        existing =db.q("SELECT * FROM dispatch_lines WHERE dispatch_id=? ORDER BY line_no, id", (dispatch_id,)) if d else []
        if d and not existing and d["tonnage"]:  # dispatch created before load lines existed
            existing = [{"product": d["product_line"], "unit": "t", "quantity": d["tonnage"], "weight_t": d["tonnage"]}]
        for line in existing or [None]:
            self.lines.add_line(line)
        line_bar = FlowLayout()
        line_bar.addWidget(self.totals, 1)
        line_bar.addWidget(button("Remove line", self.lines.remove_selected, "ghost"))
        line_bar.addWidget(button("Duplicate line", self._duplicate, "ghost"))
        line_bar.addWidget(button("+  Add line", lambda: self.lines.add_line(), "primary"))
        self.truck.currentIndexChanged.connect(self._update_totals)

        self.distance, self.revenue = _spin(1e5, 1, " km"), _spin()
        self.driver_cost, self.tolls, self.other = _spin(), _spin(), _spin()
        for w, k in ((self.distance, "distance_km"), (self.revenue, "revenue"), (self.driver_cost, "driver_cost"),
                     (self.tolls, "toll_cost"), (self.other, "other_cost")):
            w.setValue(float(d[k] or 0) if d else 0)
        self.notes = QPlainTextEdit(d["notes"] if d else "")
        self.notes.setFixedHeight(58)
        cost = ResponsiveGrid(min_item_width=170, max_columns=5, spacing=10)
        for text, w in (("Distance", self.distance), (f"Revenue ({CURRENCY})", self.revenue),
                        ("Driver cost / allowance", self.driver_cost), ("Tolls & border fees", self.tolls),
                        ("Other costs", self.other)):
            cost.add(_field(text, w))

        self.docs = DocumentsPanel(db, "dispatch", "Dispatch documents (waybill, invoice, permits...)", "Waybill / invoice")
        self.docs.set_entity(dispatch_id)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setSpacing(12)
        bl.addWidget(_panel("Trip", grid, self.driver_hint))
        bl.addWidget(_panel("Demand (who asked for this load)", demand))
        bl.addWidget(_panel("Plan (route, times, fuel)", plan))
        bl.addWidget(_panel("Delivery stops (customers)", self.stops, stop_bar))
        bl.addWidget(_panel("Load lines", self.lines, line_bar))
        bl.addWidget(_panel("Costing & notes", cost, label("Notes", "factLabel"), self.notes))
        bl.addWidget(self.docs)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setProperty("variant", "primary")
        box.button(QDialogButtonBox.StandardButton.Save).setText("Save dispatch")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.addWidget(label(self.windowTitle(), "pageTitle"))
        lay.addWidget(scroll, 1)
        lay.addWidget(box)
        self._update_totals()

    def _fill_regular_driver(self, *_: Any) -> None:
        drv = planning.regular_driver(self.db, self.truck.currentData())
        name = self.driver.itemText(self.driver.findData(drv)) if drv is not None and self.driver.findData(drv) >= 0 else ""
        if hasattr(self, "driver_hint"):
            self.driver_hint.setText(f"Regular driver of this truck: {name}" if name else "This truck has no regular driver")
        if name and not getattr(self, "_driver_by_hand", False):
            self.driver.setCurrentIndex(self.driver.findData(drv))

    def _requester_picked(self, name: str) -> None:
        if name.strip() and not self.requester_contact.text().strip():
            self.requester_contact.setText(planning.requester_contact(self.db, name.strip()))

    def _duplicate(self) -> None:
        r = self.lines.currentRow()
        if r >= 0:
            self.lines.add_line(self.lines.lines()[r])

    def _stops_changed(self) -> None:
        if hasattr(self, "lines"):
            self.lines.set_stops([s["customer"] or s["location"] for s in self.stops.stops()])

    def _fill_trailer(self, *_: Any) -> None:
        """A horse brings the trailer coupled to it (until a trailer is picked by hand); a rigid truck has none."""
        vid = self.truck.currentData()
        if vid not in self.horses:
            self.trailer.setCurrentIndex(0)
            self.trailer.setEnabled(False)
            return
        self.trailer.setEnabled(True)
        if not self._trailer_by_hand:
            t = assets.coupled_trailer(self.db, vid)
            self.trailer.setCurrentIndex(max(self.trailer.findData(t["id"]) if t else 0, 0))

    def _update_totals(self) -> None:
        lines = self.lines.lines()
        tonnes = sum(x["weight_t"] for x in lines)
        cap = assets.capacity(self.db, self.truck.currentData(), self.trailer.currentData())
        pct = tonnes / cap * 100 if cap else 0
        colour = "#f87171" if cap and tonnes > cap else "#fbbf24" if cap and pct < 50 else "#4ade80"
        self.totals.setText(f"{len(lines)} line(s) · <b style='color:{colour}'>{tonnes:,.3f} t</b>"
                            + (f" of {cap:g} t capacity ({pct:.0f}%)" if cap else ""))

    def values(self) -> Row:
        lines = [x for x in self.lines.lines() if x["product"] or x["quantity"] or x["weight_t"]]
        stops = [x for x in self.stops.stops() if x["customer"] or x["location"]]
        products = sorted({x["product"] for x in lines if x["product"]})
        return {"ref": self.ref.text().strip(), "date": self.date.date().toString("yyyy-MM-dd"),
                "vehicle_id": self.truck.currentData(), "driver_id": self.driver.currentData(),
                "trailer_id": self.trailer.currentData(), "co_driver_id": self.co_driver.currentData(),
                "origin": self.origin.text().strip(),
                "destination": self.dest.text().strip() or (stops[-1]["location"] if stops else ""),
                "customer": ", ".join(dict.fromkeys(x["customer"] for x in stops if x["customer"])),
                "product_line": products[0] if len(products) == 1 else ("Mixed" if products else ""),
                "tonnage": round(sum(x["weight_t"] for x in lines), 3), "distance_km": self.distance.value(),
                "revenue": self.revenue.value(), "driver_cost": self.driver_cost.value(),
                "toll_cost": self.tolls.value(), "other_cost": self.other.value(),
                "status": self.status.currentText(), "notes": self.notes.toPlainText().strip(),
                "demand_type": self.demand_type.currentText(), "requested_by": self.requested_by.currentText().strip(),
                "requester_contact": self.requester_contact.text().strip(), "order_ref": self.order_ref.text().strip(),
                "required_date": (None if self.required.date() == self.required.minimumDate()
                                  else self.required.date().toString("yyyy-MM-dd")),
                "route_name": self.route.text().strip(),
                "planned_departure_at": self._when(self.p_depart), "planned_arrival_at": self._when(self.p_arrive),
                "planned_turnaround_h": self.turnaround.value() or None, "planned_fuel_l": self.p_fuel.value() or None,
                # until release the plan follows the form; at release the actual resources may differ
                **({} if self.released else {
                    "planned_vehicle_id": self.truck.currentData(), "planned_trailer_id": self.trailer.currentData(),
                    "planned_driver_id": self.driver.currentData(), "planned_co_driver_id": self.co_driver.currentData()}),
                "_lines": lines, "_stops": stops}

    @staticmethod
    def _when(w: QDateTimeEdit) -> str | None:
        return None if w.dateTime() == w.minimumDateTime() else w.dateTime().toString("yyyy-MM-dd HH:mm:ss")

    def _save(self) -> None:
        v = self.values()
        missing = [n for n, ok in (("dispatch ref", v["ref"]), ("truck", v["vehicle_id"]), ("driver", v["driver_id"]),
                                   ("at least one load line", v["_lines"])) if not ok]
        if missing:
            QMessageBox.warning(self, "Dispatch", "Please complete: " + ", ".join(missing))
            return
        blockers = vault.dispatch_blockers(self.db, v["vehicle_id"], v["trailer_id"], v["driver_id"], v["co_driver_id"])
        if blockers:
            QMessageBox.warning(self, "Document hold", "This dispatch cannot use resources on hold:\n\n"
                                + "\n".join(f"- {b}" for b in blockers)
                                + "\n\nRenew the documents in Documents > Compliance vault, or choose others.")
            return
        if v["co_driver_id"] and v["co_driver_id"] == v["driver_id"]:
            QMessageBox.warning(self, "Dispatch", "The co-driver must be a different person from the driver.")
            return
        if v["vehicle_id"] in self.horses and not v["trailer_id"] and QMessageBox.question(
                self, "Dispatch", "This horse has no trailer on the dispatch. Save anyway?"
        ) != QMessageBox.StandardButton.Yes:
            return
        if any(not x["product"] for x in v["_lines"]):
            QMessageBox.warning(self, "Dispatch", "Every load line needs a product.")
            return
        if len(v["_stops"]) > 1 and any(x["stop_no"] > len(v["_stops"]) for x in v["_lines"]):
            QMessageBox.warning(self, "Dispatch", "A load line points to a stop that was removed. Check the Stop column.")
            return
        if not self.validate(v):
            return
        lines, stops = v.pop("_lines"), v.pop("_stops")
        old = {r["stop_no"]: r for r in self.db.q("SELECT * FROM dispatch_stops WHERE dispatch_id=?",
                                                    (self.dispatch_id,))} if self.dispatch_id else {}
        # actual loaded quantities recorded at Start trip stay with their line when the form is saved again
        loaded = {(r["line_no"], r["product"]): (r["loaded_qty"], r["loaded_weight_t"]) for r in self.db.q(
            "SELECT line_no, product, loaded_qty, loaded_weight_t FROM dispatch_lines WHERE dispatch_id=?",
            (self.dispatch_id,))} if self.dispatch_id else {}
        try:
            with self.db.transaction():
                if self.dispatch_id is None:
                    self.dispatch_id = self.db.x(
                        f"INSERT INTO dispatches ({', '.join(v)}) VALUES ({', '.join('?' * len(v))})", tuple(v.values()))
                else:
                    self.db.x(f"UPDATE dispatches SET {', '.join(f'{k}=?' for k in v)} WHERE id=?",
                              (*v.values(), self.dispatch_id))
                    self.db.exec("DELETE FROM dispatch_lines WHERE dispatch_id=?", (self.dispatch_id,))
                self.db.many("""INSERT INTO dispatch_lines (dispatch_id, line_no, product, description, unit, quantity,
                                weight_t, notes, stop_no, loaded_qty, loaded_weight_t) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                             [(self.dispatch_id, x["line_no"], x["product"], x["description"], x["unit"], x["quantity"],
                               x["weight_t"], x["notes"], min(x["stop_no"], max(len(stops), 1)),
                               *loaded.get((x["line_no"], x["product"]), (None, None))) for x in lines])
                self.db.exec("DELETE FROM dispatch_stops WHERE dispatch_id=?", (self.dispatch_id,))
                for x in stops:
                    cid = save_customer(self.db, x["customer"], x["location"], x["contact"])
                    prev = old.get(x["stop_no"]) if old.get(x["stop_no"], {}).get("customer") == x["customer"] else None
                    self.db.x("""INSERT INTO dispatch_stops (dispatch_id, stop_no, customer_id, customer, location, contact,
                                 notes, status, arrived_at, received_by) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                              (self.dispatch_id, x["stop_no"], cid, x["customer"], x["location"], x["contact"],
                               x["notes"], prev["status"] if prev else "Pending", prev["arrived_at"] if prev else None,
                               prev["received_by"] if prev else ""))
        except IntegrityError as exc:
            QMessageBox.warning(self, "Cannot save", f"The dispatch ref '{v['ref']}' is already used."
                                if "ref" in str(exc) else str(exc))
            return
        self.docs.commit(self.dispatch_id)
        self.accept()


save_customer = planning.save_customer  # kept here for older imports


class CompleteTripDialog(QDialog):
    """Close a dispatch: end odometer, fuel, delivery outcome and proof of delivery."""

    def __init__(self, db: Database, d: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.d = db, d
        self.setWindowTitle(f"Complete trip {d['ref']}")
        fit_to_screen(self, 640, 720)
        veh = db.one("SELECT odometer, reg FROM vehicles WHERE id=?", (d["vehicle_id"],)) or {"odometer": 0, "reg": ""}
        sheet = db.one("SELECT * FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (d["id"],))
        start = sheet["start_odometer"] if sheet and sheet["start_odometer"] else veh["odometer"]
        self.when = QDateTimeEdit(QDateTime.currentDateTime())
        self.when.setCalendarPopup(True)
        self.when.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.start, self.end = _spin(1e8, 0, " km"), _spin(1e8, 0, " km")
        self.start.setValue(start)
        self.end.setValue(sheet["end_odometer"] if sheet and sheet["end_odometer"] else start + (d["distance_km"] or 0))
        self.fuel_l, self.fuel_cost = _spin(1e5, 1, " L"), _spin()
        self.delivered = QCheckBox("Load delivered in full and in good condition")
        self.delivered.setChecked(True)
        self.stop_rows = db.q("SELECT * FROM dispatch_stops WHERE dispatch_id=? ORDER BY stop_no", (d["id"],))
        self.outcomes = QTableWidget(len(self.stop_rows), 4)
        self.outcomes.setHorizontalHeaderLabels(["Stop", "Outcome", "Received by", "Notes"])
        self.outcomes.verticalHeader().setVisible(False)
        self.outcomes.verticalHeader().setDefaultSectionSize(42)
        self.outcomes.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.outcomes.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.outcomes.setColumnWidth(1, 120)
        self.outcomes.setColumnWidth(2, 150)
        self.outcomes.setFixedHeight(min(46 + 42 * len(self.stop_rows), 260))
        for r, s in enumerate(self.stop_rows):
            name = QLineEdit(f"{s['stop_no']}. {s['customer'] or s['location']}")
            name.setReadOnly(True)
            outcome = QComboBox()
            outcome.addItems(STOP_OUTCOMES)
            outcome.setCurrentText(s["status"] if s["status"] in STOP_OUTCOMES else "Delivered")
            for c, w in enumerate((name, outcome, QLineEdit(s["received_by"] or ""), QLineEdit(s["notes"] or ""))):
                self.outcomes.setCellWidget(r, c, w)
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Shortages, damage, delays, receiver comments...")
        self.km = label("", "muted")
        for w in (self.start, self.end):
            w.valueChanged.connect(self._km)
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.addRow("Completed at", self.when)
        form.addRow("Start odometer", self.start)
        form.addRow("End odometer", self.end)
        form.addRow("", self.km)
        form.addRow("Fuel used", self.fuel_l)
        form.addRow(f"Fuel cost ({CURRENCY})", self.fuel_cost)
        if self.stop_rows:
            form.addRow(label("Delivery per stop", "factLabel"))
            form.addRow(self.outcomes)
        else:
            form.addRow("", self.delivered)
        form.addRow("Delivery notes", self.notes)
        self.pod = DocumentsPanel(db, "dispatch", "Proof of delivery (signed delivery note, photos)", "Delivery note / POD")
        self.pod.set_entity(d["id"])
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Complete trip")
        ok.setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"Complete trip {d['ref']} · {veh['reg']} · {d['origin']} to {d['destination']}",
                            "sectionTitle"))
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(form)
        bl.addWidget(self.pod)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)
        fit_to_screen(self, 720, 760 + 42 * min(len(self.stop_rows), 6))
        lay.addWidget(box)
        self._km()

    def _km(self) -> None:
        km = self.end.value() - self.start.value()
        self.km.setText(f"Trip distance {km:,.0f} km (planned {self.d['distance_km'] or 0:,.0f} km)"
                        if km >= 0 else "End odometer is lower than start - check the readings")

    def _ok(self) -> None:
        start, end = self.start.value(), self.end.value()
        if end < start:
            QMessageBox.warning(self, "Complete trip", "End odometer cannot be lower than the start odometer.")
            return
        if not self.pod.count("Delivery note / POD") and QMessageBox.question(
                self, "Complete trip", "No proof of delivery is attached. Complete the trip anyway?"
        ) != QMessageBox.StandardButton.Yes:
            return
        d, when = self.d, self.when.dateTime().toString("yyyy-MM-dd HH:mm:ss")
        day = when[:10]
        pts = self.db.q("SELECT lat, lon FROM gps_points WHERE vehicle_id=? AND substr(ts,1,10)=? ORDER BY ts",
                        (d["vehicle_id"], day))
        gps_km = sum(haversine_km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(pts, pts[1:]))
        km = end - start
        variance = (gps_km - km) / km * 100 if km and gps_km else 0.0
        outcomes = [[self.outcomes.cellWidget(r, c) for c in range(4)] for r in range(len(self.stop_rows))]
        full = (all(w[1].currentText() == "Delivered" for w in outcomes) if outcomes
                else self.delivered.isChecked())
        note = ("Delivered in full. " if full else "Delivery exception. ") + self.notes.text().strip()
        with self.db.transaction():
            self.db.exec("""UPDATE dispatches SET status='Completed', completed_at=?, completed_by=?,
                            trip_state='RETURNED_PENDING_TRIPSHEET', trip_state_at=?,
                            planned_km=COALESCE(planned_km, distance_km),
                            distance_km=CASE WHEN ? > 0 THEN ? ELSE distance_km END,
                            notes=CASE WHEN COALESCE(notes,'')='' THEN ? ELSE notes || ' | ' || ? END WHERE id=?""",
                         (when, self.db.actor(), when, km, km, note, note, d["id"]))
            sheet = self.db.one("SELECT id FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (d["id"],))
            vals = (d["vehicle_id"], d["driver_id"], day, start, end, self.fuel_l.value(), self.fuel_cost.value(),
                    gps_km, variance, note)
            if sheet:
                self.db.exec("""UPDATE trip_sheets SET vehicle_id=?, driver_id=?, date=?, start_odometer=?, end_odometer=?,
                                fuel_litres=?, fuel_cost=?, gps_km=?, variance_pct=?, notes=?, status='Closed' WHERE id=?""",
                             (*vals, sheet["id"]))
            else:
                self.db.exec("""INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer,
                                end_odometer, fuel_litres, fuel_cost, gps_km, variance_pct, notes, status)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,'Closed')""", (d["id"], *vals))
            self.db.exec("UPDATE vehicles SET odometer = CASE WHEN ? > odometer THEN ? ELSE odometer END WHERE id=?",
                         (end, end, d["vehicle_id"]))
            for s, w in zip(self.stop_rows, outcomes):
                self.db.exec("""UPDATE dispatch_stops SET status=?, received_by=?, notes=?,
                                arrived_at=COALESCE(arrived_at, ?) WHERE id=?""",
                             (w[1].currentText(), w[2].text().strip(), w[3].text().strip(), when, s["id"]))
        self.pod.commit(d["id"])
        self.db.log_update(d["vehicle_id"], "Note", f"Trip {d['ref']} completed: {km:,.0f} km, "
                                                    f"{'delivered in full' if full else 'delivery exception'}")
        self.accept()


class LoadedDialog(QDialog):
    """Start trip, last step: what really went on the truck, per load line, against the plan."""

    HEADERS = ["Stop", "Product", "Unit", "Planned qty", "Loaded qty", "Loaded t", "Variance"]

    def __init__(self, db: Database, d: Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db, self.d = db, d
        self.setWindowTitle(f"Actual loaded - {d['ref']}")
        self.lines = db.q("SELECT * FROM dispatch_lines WHERE dispatch_id=? ORDER BY line_no, id", (d["id"],))
        stops = {s["stop_no"]: s["customer"] or s["location"] for s in
                 db.q("SELECT stop_no, customer, location FROM dispatch_stops WHERE dispatch_id=?", (d["id"],))}
        v = db.one("SELECT asset_code, reg FROM vehicles WHERE id=?", (d["vehicle_id"],)) or {"asset_code": "", "reg": ""}
        t = db.one("SELECT asset_code, plate FROM trailers WHERE id=?", (d["trailer_id"],)) if d["trailer_id"] else None
        veh = {"reg": assets.unit_label(v["asset_code"], v["reg"])
                      + (f" + {assets.unit_label(t['asset_code'], t['plate'])}" if t else "")}
        self.capacity = assets.capacity(db, d["vehicle_id"], d["trailer_id"])
        self.table = QTableWidget(len(self.lines), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        for c, w in ((2, 70), (3, 110), (4, 120), (5, 110)):
            self.table.setColumnWidth(c, w)
        self.spins: list[tuple[QDoubleSpinBox, QDoubleSpinBox]] = []
        for r, x in enumerate(self.lines):
            for c, text in enumerate((stops.get(x["stop_no"] or 1, ""), x["product"], x["unit"],
                                      f"{float(x['quantity'] or 0):,.2f}")):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(r, c, item)
            qty, weight = _spin(), _spin(1000, 3)
            qty.setValue(float(x["loaded_qty"] if x["loaded_qty"] is not None else x["quantity"] or 0))
            weight.setValue(float(x["loaded_weight_t"] if x["loaded_weight_t"] is not None else x["weight_t"] or 0))
            mass = x["unit"] in ("t", "kg")
            weight.setReadOnly(mass)

            def sync(_v: float = 0, q: QDoubleSpinBox = qty, w: QDoubleSpinBox = weight, line: Row = x) -> None:
                if line["unit"] in ("t", "kg"):
                    w.setValue(planning.weight_for(line["unit"], q.value()))
                self._update()

            qty.valueChanged.connect(sync)
            weight.valueChanged.connect(self._update)
            self.table.setCellWidget(r, 4, qty)
            self.table.setCellWidget(r, 5, weight)
            self.table.setItem(r, 6, QTableWidgetItem(""))
            self.spins.append((qty, weight))
        self.table.setFixedHeight(min(46 + 42 * len(self.lines), 360))
        self.total = label("", "muted")
        self.total.setTextFormat(Qt.TextFormat.RichText)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Save and start trip")
        ok.setProperty("variant", "primary")
        box.accepted.connect(self._ok)
        box.rejected.connect(self.reject)
        bar = FlowLayout()
        bar.addWidget(self.total, 1)
        bar.addWidget(button("Same as plan", self._as_planned, "ghost", "Set every line to the planned quantity"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.addWidget(label(f"Actual loaded · {d['ref']} · {veh['reg']}", "sectionTitle"))
        hint = label("Enter what really went on the truck. Differences from the plan are reported as short or over.",
                     "muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addWidget(self.table)
        lay.addLayout(bar)
        lay.addWidget(box)
        fit_to_screen(self, 1000, 260 + 42 * min(len(self.lines), 8))
        self._update()

    def _as_planned(self) -> None:
        for (qty, weight), x in zip(self.spins, self.lines):
            qty.setValue(float(x["quantity"] or 0))
            weight.setValue(float(x["weight_t"] or 0))

    def _update(self, *_: Any) -> None:
        planned = loaded = 0.0
        for r, ((qty, weight), x) in enumerate(zip(self.spins, self.lines)):
            diff, pct, flag = planning.variance(x["quantity"], qty.value())
            item = self.table.item(r, 6)
            if item:
                item.setText(f"{diff:+,.2f} ({pct:+.1f}%) {flag}".strip() if diff else "As planned")
            planned += float(x["weight_t"] or 0)
            loaded += weight.value()
        diff, pct, flag = planning.variance(planned, loaded)
        over_cap = self.capacity and loaded > self.capacity
        colour = "#f87171" if flag or over_cap else "#4ade80"
        self.total.setText(f"Planned <b>{planned:,.3f} t</b> · loaded <b style='color:{colour}'>{loaded:,.3f} t</b>"
                           f" ({pct:+.1f}%)" + (f" · <b style='color:#f87171'>over the {self.capacity:g} t capacity</b>"
                                                if over_cap else ""))

    def values(self) -> list[tuple[int, float, float]]:
        return [(x["id"], qty.value(), weight.value()) for (qty, weight), x in zip(self.spins, self.lines)]

    def _ok(self) -> None:
        loaded = sum(w.value() for _, w in self.spins)
        if self.capacity and loaded > self.capacity and QMessageBox.question(
                self, "Actual loaded", f"{loaded:,.3f} t is more than the truck's {self.capacity:g} t capacity. "
                "Start the trip anyway?") != QMessageBox.StandardButton.Yes:
            return
        self.accept()


def dispatch_note(db: Database, did: int) -> Any:
    """Printable dispatch note / waybill with load lines and signatures."""
    d = db.one("""SELECT d.*, v.reg, v.model, v.asset_code, dr.name AS driver, dr.licence_no,
                         t.asset_code AS trailer_code, t.plate AS trailer_plate, t.trailer_type,
                         co.name AS co_driver, co.licence_no AS co_licence
                  FROM dispatches d JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
                  LEFT JOIN trailers t ON t.id=d.trailer_id LEFT JOIN drivers co ON co.id=d.co_driver_id
                  WHERE d.id=?""", (did,))
    lines = db.q("SELECT * FROM dispatch_lines WHERE dispatch_id=? ORDER BY line_no, id", (did,))
    if not lines and d["tonnage"]:
        lines = [{"line_no": 1, "product": d["product_line"], "description": "", "unit": "t", "quantity": d["tonnage"],
                  "weight_t": d["tonnage"], "notes": ""}]
    info = [("Dispatch ref", d["ref"], "Date", d["date"]),
            ("Truck / horse", f"{assets.unit_label(d['asset_code'], d['reg'])} {d['model']}", "Driver",
             f"{d['driver']} ({d['licence_no']})" if d["licence_no"] else d["driver"])]
    if d["trailer_code"] or d["co_driver"]:
        info.append(("Trailer", f"{assets.unit_label(d['trailer_code'], d['trailer_plate'])} {d['trailer_type'] or ''}"
                     if d["trailer_code"] else "", "Co-driver",
                     (f"{d['co_driver']} ({d['co_licence']})" if d["co_licence"] else d["co_driver"]) or ""))
    info += [("From", d["origin"], "To", d["destination"]), ("Customer", d["customer"] or "", "Status", d["status"])]
    if d["requested_by"] or d["order_ref"]:
        info.append(("Requested by", " · ".join(x for x in (d["demand_type"], d["requested_by"]) if x),
                     "Order / PO", " · ".join(x for x in (d["order_ref"], f"required {d['required_date']}"
                                                         if d["required_date"] else "") if x)))
    info_html = "".join(f"<tr><th width='16%'>{a}</th><td width='34%'>{escape(str(b or ''))}</td>"
                        f"<th width='16%'>{c}</th><td width='34%'>{escape(str(e or ''))}</td></tr>" for a, b, c, e in info)
    total = sum(x["weight_t"] or 0 for x in lines)
    stop_names = {s["stop_no"]: s["customer"] or s["location"] for s in
                  db.q("SELECT stop_no, customer, location FROM dispatch_stops WHERE dispatch_id=?", (did,))}
    has_loaded = any(x.get("loaded_qty") is not None for x in lines)
    rows = [[x["line_no"], stop_names.get(x.get("stop_no") or 1, ""), x["product"], x["description"], x["unit"],
             float(x["quantity"] or 0), *([float(x["loaded_qty"]) if x.get("loaded_qty") is not None else None]
                                          if has_loaded else []),
             float(x["weight_t"] or 0), x["notes"]] for x in lines] + [
        ["", "", "Total", "", "", None, *([None] if has_loaded else []), total, ""]]
    heads = ["#", "Deliver to", "Product", "Details", "Unit", "Planned qty" if has_loaded else "Quantity",
             *(["Loaded qty"] if has_loaded else []), "Weight (t)", "Notes"]
    signers = "".join(f"<tr><td width='25%'>{role}</td><td width='30%'>{escape(name)}&nbsp;</td>"
                      "<td width='30%' height='30'>&nbsp;</td><td width='15%'>&nbsp;</td></tr>"
                      for role, name in (("Dispatched by", db.actor()), ("Driver", d["driver"]), ("Received by", "")))
    body = (f"<table class='data' cellspacing='0'>{info_html}</table><h2>Load</h2>"
            + table_html(heads, rows)
            + (f"<p><b>Notes:</b> {escape(d['notes'])}</p>" if d["notes"] else "")
            + "<h2>Signatures</h2><table class='data' cellspacing='0'><thead><tr><th>Role</th><th>Name</th>"
              f"<th>Signature</th><th>Date</th></tr></thead><tbody>{signers}</tbody></table>"
              "<p class='muted'>Receiver: note any shortage or damage before signing.</p>")
    return build_document(db, "Dispatch note", body, f"{d['ref']} · {d['date']}")


class PlanPreviewDialog(QDialog):
    """What an Excel plan would create, and every problem by row. Import only when there are no problems."""

    def __init__(self, plan: list[Any], problems: list[tuple[int, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import plan")
        fit_to_screen(self, 1100, 640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        tonnes = sum(d.tonnes for d in plan)
        lay.addWidget(label(f"{len(plan)} dispatch(es) · {sum(len(d.lines) for d in plan)} load line(s) · "
                            f"{tonnes:,.1f} t", "sectionTitle"))
        if problems:
            head = label(f"{len(problems)} problem(s) to fix in the file first. Nothing has been saved.", "loginError")
            lay.addWidget(head)
            errs = make_table()
            fill_table(errs, ["Row", "Problem"], [[n, msg] for n, msg in problems])
            errs.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            errs.setMaximumHeight(220)
            lay.addWidget(errs)
        table = make_table()
        fill_table(table, ["Ref", "Date", "Truck", "Trailer", "Driver", "Co-driver", "Requested by", "Order ref",
                           "Required by", "Stops", "Lines", "Tonnes", "Rows", "Check"],
                   [[d.ref, d.date, d.reg, d.trailer, d.driver, d.co_driver, d.header["requested_by"], d.header["order_ref"],
                     d.header["required_date"] or "", len(d.stops), len(d.lines), d.tonnes,
                     ", ".join(map(str, d.rows)), "; ".join(d.warnings) or "OK"] for d in plan])
        lay.addWidget(table, 1)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText(f"Import {len(plan)} dispatch(es)")
        ok.setProperty("variant", "primary")
        ok.setVisible(bool(plan) and not problems)  # hidden, not just disabled: nothing to import until fixed
        if problems:
            box.button(QDialogButtonBox.StandardButton.Cancel).setText("Close")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


class DispatchesTab(QWidget):
    def __init__(self, db: Database, validate: Callable[[Row], bool], on_change: Callable[[], None],
                 open_checklist: Callable[[int], None]) -> None:
        super().__init__()
        self.db, self.validate, self.on_change, self.open_checklist = db, validate, on_change, open_checklist
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search ref, requested by, order, truck, driver, route, product...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.status = QComboBox()
        self.status.addItems(["All statuses", "Open (planned + in transit)", *STATUSES])
        self.status.currentIndexChanged.connect(self._filter)
        self.count = label("", "muted")
        bar = FlowLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(self.status)
        bar.addWidget(self.count)
        bar.addSpacing(8)
        # trip buttons appear only when they apply to the selected dispatch
        self.start_btn = button("▶  Release (gate)", self.start_trip)
        self.complete_btn = button("✓  Complete trip", self.complete_trip)
        bar.addWidget(self.start_btn)
        bar.addWidget(self.complete_btn)
        bar.addWidget(button("Trip summary", self.trip_summary, "ghost",
                             "One-page PDF of the trip: details, KPIs, deliveries, costing, checks and documents"))
        bar.addWidget(button("Trip documents", self.trip_documents, "ghost",
                             "Every document for the trip in one list: waybill, POD, trip sheet, fuel receipts, "
                             "truck and driver papers, and what is missing"))
        bar.addWidget(more_button([
            ("Open dispatch form", self.edit), ("Pre-dispatch checklist", self._checklist),
            ("Print dispatch note", self.print_note), ("Gate pass (PDF)", self.print_gate_pass), None,
            ("Download plan template (Excel)...", self.plan_template),
            ("Import plan from Excel...", self.import_plan), None,
            ("Export CSV", lambda: export_table_csv(self, self.table, "dispatches")), ("Delete dispatch", self.delete)]))
        bar.addWidget(button("+  New dispatch", self.add, "primary"))
        self.table = make_table()
        self.table.setMinimumHeight(260)
        self.table.doubleClicked.connect(lambda *_: self.edit())
        self.table.itemSelectionChanged.connect(self._buttons)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        sel = self.selected_id(quiet=True)
        rows = self.db.q(
            """SELECT d.id, d.ref, d.date, v.reg, v.asset_code, dr.name AS driver, d.origin, d.destination,
                      d.product_line, d.tonnage, d.distance_km, d.status, d.requested_by, d.order_ref, d.loaded_t,
                      t.asset_code AS trailer_code, t.plate AS trailer_plate, co.name AS co_driver,
                      (SELECT COUNT(*) FROM dispatch_stops s WHERE s.dispatch_id=d.id) AS stops,
                      (SELECT COUNT(*) FROM documents x WHERE x.entity_type='dispatch' AND x.entity_id=d.id) AS docs,
                      (SELECT SUM(CASE WHEN c.status != 'Not checked' THEN 1 ELSE 0 END) FROM dispatch_checks c
                        WHERE c.dispatch_id=d.id) AS checked
               FROM dispatches d JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
               LEFT JOIN trailers t ON t.id=d.trailer_id LEFT JOIN drivers co ON co.id=d.co_driver_id
               ORDER BY d.date DESC, d.id DESC""")
        self.table.blockSignals(True)
        fill_table(self.table, ["id", "Ref", "Date", "Requested by", "Order ref", "Truck", "Trailer", "Driver",
                                "Co-driver", "Route", "Product", "Stops", "Planned t", "Loaded t", "km", "Docs",
                                "Checks", "Status"],
                   [[r["id"], r["ref"], r["date"], r["requested_by"] or "", r["order_ref"] or "",
                     assets.unit_label(r["asset_code"], r["reg"]),
                     assets.unit_label(r["trailer_code"], r["trailer_plate"]), r["driver"], r["co_driver"] or "",
                     f"{r['origin']} > {r['destination']}", r["product_line"], r["stops"] or 1, r["tonnage"],
                     r["loaded_t"] if r["loaded_t"] is not None else "-", r["distance_km"], r["docs"],
                     f"{int(r['checked'] or 0)}/{TOTAL_CHECKS}", r["status"]] for r in rows])
        self.table.setColumnHidden(0, True)
        if sel is not None:
            for r in range(self.table.rowCount()):
                if self.table.item(r, 0).text() == str(sel):
                    self.table.selectRow(r)
        self.table.blockSignals(False)
        self._filter()
        self._buttons()

    def _filter(self) -> None:
        text, st = self.search.text().lower(), self.status.currentText()
        shown = 0
        last = self.table.columnCount() - 1  # Status is the last column
        for r in range(self.table.rowCount()):
            status = self.table.item(r, last).text()
            hit = ((not text or any(text in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                                    for c in range(1, last)))
                   and (st == "All statuses" or status == st
                        or (st.startswith("Open") and status in ("Planned", "In transit"))))
            self.table.setRowHidden(r, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()}")

    def selected_id(self, quiet: bool = False) -> int | None:
        sel = self.table.selectionModel().selectedRows()
        if not sel:
            if not quiet:
                QMessageBox.information(self, "Dispatches", "Select a dispatch first.")
            return None
        return int(self.table.item(sel[0].row(), 0).text())

    def _current(self) -> Row | None:
        did = self.selected_id()
        return self.db.one("SELECT * FROM dispatches WHERE id=?", (did,)) if did else None

    def _buttons(self) -> None:
        did = self.selected_id(quiet=True)
        st = self.db.one("SELECT status FROM dispatches WHERE id=?", (did,))["status"] if did else ""
        for b, on in ((self.start_btn, st == "Planned"), (self.complete_btn, st == "In transit")):
            b.setEnabled(on)
            b.setVisible(on)

    def plan_template(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        from .. import plan_import
        path, _ = QFileDialog.getSaveFileName(self, "Save plan template", "dispatch-plan.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            plan_import.write_template(self.db, path)
        except OSError as exc:
            QMessageBox.warning(self, "Plan template", f"Could not save the template:\n{exc}")
            return
        QMessageBox.information(self, "Plan template", "Saved. Fill in one row per load line (the How to tab "
                                "explains each column), then use More > Import plan from Excel.")

    def import_plan(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        from .. import plan_import
        path, _ = QFileDialog.getOpenFileName(self, "Import dispatch plan", "", "Excel (*.xlsx)")
        if not path:
            return
        try:
            plan, problems = plan_import.read_plan(self.db, path)
        except Exception as exc:  # unreadable or not an Excel file
            QMessageBox.warning(self, "Import plan", f"Could not read the file:\n{exc}")
            return
        if PlanPreviewDialog(plan, problems, self).exec() != QDialog.DialogCode.Accepted:
            return
        try:
            ids = plan_import.import_plan(self.db, plan)
        except IntegrityError as exc:
            QMessageBox.warning(self, "Import plan", f"Nothing was imported:\n{exc}")
            return
        self.on_change()
        QMessageBox.information(self, "Import plan", f"{len(ids)} dispatch(es) imported as Planned.")

    def trip_documents(self) -> None:
        did = self.selected_id()
        if did:
            TripDocumentsDialog(self.db, did, self).exec()
            self.refresh()  # attachments change the Docs column

    def add(self) -> None:
        if DispatchDialog(self.db, self.validate, None, self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def edit(self) -> None:
        did = self.selected_id()
        if did and DispatchDialog(self.db, self.validate, did, self).exec() == QDialog.DialogCode.Accepted:
            self.on_change()

    def delete(self) -> None:
        d = self._current()
        if not d or QMessageBox.question(self, "Delete dispatch", f"Delete {d['ref']} with its load lines, checks and "
                                         "documents?") != QMessageBox.StandardButton.Yes:
            return
        try:
            with self.db.transaction():
                self.db.exec("DELETE FROM documents WHERE entity_type='dispatch' AND entity_id=?", (d["id"],))
                for t in ("dispatch_lines", "dispatch_stops", "dispatch_checks", "dispatch_handover"):
                    self.db.exec(f"DELETE FROM {t} WHERE dispatch_id=?", (d["id"],))
                self.db.exec("DELETE FROM dispatches WHERE id=?", (d["id"],))
        except IntegrityError:
            QMessageBox.warning(self, "Cannot delete", f"{d['ref']} has a trip sheet. Cancel it instead.")
            return
        self.on_change()

    def _checklist(self) -> None:
        did = self.selected_id()
        if did:
            self.open_checklist(did)

    def trip_summary(self) -> None:
        did = self.selected_id()
        if did:
            from ..analytics import Analytics
            from .trip_summary import trip_summary
            doc, name = trip_summary(self.db, Analytics(self.db), did)
            view_pdf(self, doc, name)

    def print_note(self) -> None:
        did = self.selected_id()
        if did:
            print_preview(self, dispatch_note(self.db, did))

    def start_trip(self) -> None:
        """Release at the gate: 1 actual resources (substitution reason), 2 the 6-check recheck, 3 the hard-stop
        checklist and the driver's countersign, 4 actual loaded; then gate pass, trailer pouch issued, In transit."""
        d = self._current()
        if not d or d["status"] != "Planned":
            return
        from .pre_dispatch import ReleaseDialog, release_state
        from .release import ActualResourcesDialog, RecheckDialog, gate_pass
        step1 = ActualResourcesDialog(self.db, d, self)
        if step1.exec() != QDialog.DialogCode.Accepted:
            return
        actual = step1.actual()
        if RecheckDialog(self.db, d, actual, self).exec() != QDialog.DialogCode.Accepted:
            self.on_change()  # failed runs are recorded
            return
        if ReleaseDialog(self.db, d["id"], self).exec() != QDialog.DialogCode.Accepted:
            self.on_change()  # ticks and the countersign are kept for next time
            return
        if not release_state(self.db, d["id"])[0]:
            return
        loaded = None
        if self.db.one("SELECT 1 AS x FROM dispatch_lines WHERE dispatch_id=? LIMIT 1", (d["id"],)):
            dlg = LoadedDialog(self.db, {**d, **actual}, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                self.on_change()
                return
            loaded = dlg.values()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            gate = verifier.release(self.db, d["id"], actual, step1.reason.currentText(), step1.note.text().strip(), now)
        except ValueError as exc:
            QMessageBox.warning(self, "Release", str(exc))
            return
        if loaded is not None:
            planning.record_loaded(self.db, d["id"], loaded, now)
        self.db.x("UPDATE dispatches SET status='In transit', started_at=? WHERE id=?", (now, d["id"]))
        trips.log(self.db, d["id"], "DEPARTED", details=f"gate pass {gate}", when=now)
        if actual.get("trailer_id"):  # the trailer that leaves is the one coupled; a different one is a recorded swap
            try:
                assets.couple(self.db, actual["trailer_id"], actual["vehicle_id"], dispatch_id=d["id"],
                              reason=f"Dispatch {d['ref']}", when=now)
            except ValueError as exc:
                QMessageBox.warning(self, "Trailer", str(exc))
        self.db.log_update(actual["vehicle_id"], "Status", f"Trip {d['ref']} released ({gate}): {d['origin']} to "
                                                           f"{d['destination']}")
        self.on_change()
        if QMessageBox.question(self, "Released", f"{d['ref']} is in transit. Gate pass {gate}.\n\nOpen the gate pass "
                                "to print?") == QMessageBox.StandardButton.Yes:
            view_pdf(self, gate_pass(self.db, d["id"]), gate)

    def print_gate_pass(self) -> None:
        d = self._current()
        if not d:
            return
        if not d["gate_pass_no"]:
            QMessageBox.information(self, "Gate pass", "This dispatch has not been released yet.")
            return
        from .release import gate_pass
        view_pdf(self, gate_pass(self.db, d["id"]), d["gate_pass_no"])

    def complete_trip(self) -> None:
        d = self._current()
        if d and d["status"] == "In transit":
            if CompleteTripDialog(self.db, d, self).exec() == QDialog.DialogCode.Accepted:
                self.on_change()
                from .trips import PostTripSheetDialog  # close it now, or later from Live trips
                if QMessageBox.question(self, "Post-trip sheet", f"{d['ref']} is back. Fill in the post-trip sheet "
                                        "and custody closeout now?") == QMessageBox.StandardButton.Yes:
                    if PostTripSheetDialog(self.db, d["id"], self).exec() == QDialog.DialogCode.Accepted:
                        self.on_change()
