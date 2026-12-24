"""Dispatch plan in Excel (no Qt): a template to fill in, and an import that checks every row before saving.

The plan sheet has one row per load line. Rows with the same dispatch ref, or with no ref and the same date and
truck, make one dispatch; each different customer / delivery location in it becomes a delivery stop, in the
order they first appear. An empty driver means the truck's regular driver.

Nothing is saved unless the whole file is clean: read_plan() returns the dispatches it would create plus a
list of problems by row, and import_plan() saves them in one transaction.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from . import assets, planning
from .config import APP_NAME, DEMAND_TYPES, PRODUCT_LINES, UNITS
from .database import Database

# (header, key, width, required, help)
COLUMNS = (
    ("Date", "date", 12, True, "Dispatch date, e.g. 2026-12-01"),
    ("Dispatch ref", "ref", 16, False, "Optional. Rows with the same ref are one dispatch; empty: one per date + truck"),
    ("Truck", "truck", 12, True, "Horse / truck asset code (HRS-001) or plate"),
    ("Trailer", "trailer", 12, False, "Trailer asset code (TRL-001) or plate; empty: the trailer coupled to the horse"),
    ("Driver", "driver", 18, False, "Empty: the truck's regular driver"),
    ("Co-driver", "co_driver", 18, False, "Optional second driver"),
    ("From", "origin", 14, False, "Loading point / depot"),
    ("Customer", "customer", 22, False, "Delivery stop: customer (new names are added to Customers)"),
    ("Delivery location", "location", 20, False, "Town, site or address of the stop"),
    ("Product", "product", 14, True, "Product line"),
    ("Details", "description", 18, False, "e.g. 120 bunches, grade A"),
    ("Unit", "unit", 8, True, "t, kg, pallets, cartons, ..."),
    ("Quantity", "quantity", 10, True, "Planned quantity in the unit"),
    ("Weight (t)", "weight_t", 10, False, "Only for units other than t / kg"),
    ("Demand type", "demand_type", 20, False, "Customer order, branch transfer, ..."),
    ("Requested by", "requested_by", 20, False, "Customer, branch or department that asked for the load"),
    ("Contact", "requester_contact", 20, False, "Requester's contact person and phone"),
    ("Order / PO ref", "order_ref", 14, False, "Order, PO or requisition number"),
    ("Required by", "required_date", 12, False, "Date the load must arrive"),
    ("Distance (km)", "distance_km", 11, False, "Planned trip distance"),
    ("Revenue", "revenue", 11, False, "Trip revenue"),
    ("Notes", "notes", 24, False, ""),
)
HEADERS = [c[0] for c in COLUMNS]
KEYS = {c[0].lower(): c[1] for c in COLUMNS}
SHEET = "Plan"


@dataclass
class PlannedDispatch:
    ref: str
    date: str
    vehicle_id: int
    reg: str  # shown as "HRS-001 · ABC 1234"
    driver_id: int | None
    driver: str
    header: dict[str, Any]
    trailer_id: int | None = None
    trailer: str = ""
    co_driver_id: int | None = None
    co_driver: str = ""
    stops: list[dict[str, str]] = field(default_factory=list)
    lines: list[dict[str, Any]] = field(default_factory=list)
    rows: list[int] = field(default_factory=list)  # sheet rows it came from
    warnings: list[str] = field(default_factory=list)

    @property
    def tonnes(self) -> float:
        return round(sum(x["weight_t"] for x in self.lines), 3)


# ───────────────────────────── template ─────────────────────────────
def write_template(db: Database, path: Path | str) -> Path:
    """A plan workbook with drop-down lists from this database and two example rows."""
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    head_fill, head_font = PatternFill("solid", fgColor="E6EDF3"), Font(bold=True, color="1D3447")
    for c, (title, _key, width, required, help_text) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=c, value=title + (" *" if required else ""))
        cell.fill, cell.font = head_fill, head_font
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.freeze_panes = "A2"

    trucks = [r["asset_code"] or r["reg"] for r in db.q(
        "SELECT asset_code, reg FROM vehicles WHERE status <> 'Retired' ORDER BY asset_code, reg")]
    trailers = [r["asset_code"] for r in db.q("SELECT asset_code FROM trailers WHERE status = 'Active' ORDER BY asset_code")]
    drivers = [r["name"] for r in db.q("SELECT name FROM drivers WHERE status = 'Active' ORDER BY name")]
    customers = [r["name"] for r in db.q("SELECT name FROM customers WHERE status = 'Active' ORDER BY name")]
    lists = wb.create_sheet("Lists")
    for c, (title, values) in enumerate((("Trucks", trucks), ("Drivers", drivers), ("Products", list(PRODUCT_LINES)),
                                         ("Units", list(UNITS)), ("Demand types", list(DEMAND_TYPES)),
                                         ("Customers", customers), ("Trailers", trailers)), start=1):
        lists.cell(row=1, column=c, value=title).font = head_font
        for r, v in enumerate(values, start=2):
            lists.cell(row=r, column=c, value=v)
        lists.column_dimensions[get_column_letter(c)].width = 22
    lists.sheet_state = "hidden"

    def pick(col_key: str, list_col: int, n: int, strict: bool) -> None:
        if not n:
            return
        letter = get_column_letter([c[1] for c in COLUMNS].index(col_key) + 1)
        ref = f"Lists!${get_column_letter(list_col)}$2:${get_column_letter(list_col)}${n + 1}"
        dv = DataValidation(type="list", formula1=ref, allow_blank=True, showErrorMessage=strict,
                            errorTitle="Not in the list", error="Pick a value from the list.")
        dv.add(f"{letter}2:{letter}2000")
        ws.add_data_validation(dv)

    pick("truck", 1, len(trucks), False)  # asset codes listed; a plate is accepted too
    pick("trailer", 7, len(trailers), False)
    pick("driver", 2, len(drivers), True)
    pick("co_driver", 2, len(drivers), True)
    pick("product", 3, len(PRODUCT_LINES), False)  # new product names are allowed
    pick("unit", 4, len(UNITS), True)
    pick("demand_type", 5, len(DEMAND_TYPES), True)
    pick("customer", 6, len(customers), False)
    pick("requested_by", 6, len(customers), False)

    day = date.today().isoformat()
    t = trucks[0] if trucks else "ABC 1234"
    examples = [
        {"date": day, "ref": "", "truck": t, "driver": "", "origin": "Harare", "customer": customers[0] if customers
         else "Fresh Mart Wholesale", "location": "Mutare", "product": PRODUCT_LINES[0], "description": "",
         "unit": "t", "quantity": 6, "weight_t": None, "demand_type": DEMAND_TYPES[0],
         "requested_by": customers[0] if customers else "Fresh Mart Wholesale", "requester_contact": "",
         "order_ref": "PO-1001", "required_date": day, "distance_km": 265, "revenue": None, "notes": "Example row"},
        {"date": day, "ref": "", "truck": t, "driver": "", "origin": "Harare", "customer": "Agri Hub Co-op",
         "location": "Mutare industrial area", "product": PRODUCT_LINES[1 % len(PRODUCT_LINES)],
         "description": "", "unit": "pallets", "quantity": 8, "weight_t": 2.4, "demand_type": DEMAND_TYPES[0],
         "requested_by": customers[0] if customers else "Fresh Mart Wholesale", "requester_contact": "",
         "order_ref": "PO-1001", "required_date": day, "distance_km": None, "revenue": None,
         "notes": "Same date and truck: second stop of the same dispatch"},
    ]
    for r, ex in enumerate(examples, start=2):
        for c, (_t, key, *_rest) in enumerate(COLUMNS, start=1):
            ws.cell(row=r, column=c, value=ex.get(key))

    how = wb.create_sheet("How to")
    how.column_dimensions["A"].width = 20
    how.column_dimensions["B"].width = 90
    how.cell(row=1, column=1, value=f"{APP_NAME}: dispatch plan").font = Font(size=14, bold=True)
    notes = [
        ("One row", "= one load line. Delete the two example rows before importing."),
        ("One dispatch", "= rows with the same Dispatch ref, or (no ref) the same Date and Truck."),
        ("Stops", "Each different Customer / Delivery location in a dispatch becomes a stop, in row order."),
        ("Driver", "Leave empty to use the truck's regular driver (Fleet > vehicle > Regular driver)."),
        ("Import", "Dispatches > More > Import plan from Excel. You see a preview and every problem by row; "
                   "nothing is saved until the file is clean."),
        ("", ""),
    ] + [(title + (" *" if req else ""), help_text) for title, _k, _w, req, help_text in COLUMNS]
    for r, (a, b) in enumerate(notes, start=3):
        how.cell(row=r, column=1, value=a).font = Font(bold=True)
        how.cell(row=r, column=2, value=b)
    path = Path(path)
    wb.save(path)
    return path


# ───────────────────────────── reading ─────────────────────────────
def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _date(v: Any) -> str | None:
    """ISO date from an Excel date, 'YYYY-MM-DD', 'DD/MM/YYYY' or 'DD-MM-YYYY'; None if not a date."""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = _text(v)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _number(v: Any) -> float | None:
    if v is None or _text(v) == "":
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def read_plan(db: Database, path: Path | str) -> tuple[list[PlannedDispatch], list[tuple[int, str]]]:
    """Dispatches the file would create, and problems as (sheet row, message). Saves nothing."""
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None)
    if not header:
        return [], [(1, "The sheet is empty.")]
    cols: dict[str, int] = {}
    for i, h in enumerate(header):
        key = KEYS.get(_text(h).rstrip("*").strip().lower())
        if key:
            cols[key] = i
    problems: list[tuple[int, str]] = []
    missing = [c[0] for c in COLUMNS if c[3] and c[1] not in cols]
    if missing:
        return [], [(1, "Missing column(s): " + ", ".join(missing) + ". Use the template (Dispatches > More).")]

    def keyed(rows: list[Any], plate: str) -> dict[str, Any]:  # by asset code and by plate, spaces / case ignored
        out = {}
        for r in rows:
            for k in (r["asset_code"], r[plate]):
                if k:
                    out[k.replace(" ", "").upper()] = r
        return out

    vehicle_rows = db.q("SELECT id, asset_code, reg, truck_type, capacity_t, status, assigned_driver_id FROM vehicles")
    trailer_rows = db.q("SELECT id, asset_code, plate, capacity_t, status, current_vehicle_id FROM trailers")
    trucks, trailers = keyed(vehicle_rows, "reg"), keyed(trailer_rows, "plate")
    coupled = {r["current_vehicle_id"]: r for r in trailer_rows if r["current_vehicle_id"] and r["status"] == "Active"}
    truck_label = {r["id"]: assets.unit_label(r["asset_code"], r["reg"]) for r in vehicle_rows}
    trailer_label = {r["id"]: assets.unit_label(r["asset_code"], r["plate"]) for r in trailer_rows}
    trailer_cap = {r["id"]: r["capacity_t"] or 0 for r in trailer_rows}
    drivers = {r["name"].strip().lower(): r for r in db.q("SELECT id, name, status FROM drivers")}
    driver_names = {r["id"]: r["name"] for r in drivers.values()}
    used_refs = {r["ref"].lower() for r in db.q("SELECT ref FROM dispatches")}
    groups: dict[str, PlannedDispatch] = {}
    auto_n: dict[str, int] = {}

    for n, raw in enumerate(rows, start=2):
        v = {k: raw[i] if i < len(raw) else None for k, i in cols.items()}
        if all(_text(x) == "" for x in v.values()):
            continue  # blank row
        bad = len(problems)
        day = _date(v.get("date"))
        if not day:
            problems.append((n, f"Date '{_text(v.get('date'))}' is not a date (use YYYY-MM-DD)."))
        truck = trucks.get(_text(v.get("truck")).replace(" ", "").upper())
        if not truck:
            problems.append((n, f"Truck '{_text(v.get('truck'))}' is not in the fleet."))
        elif truck["status"] == "Retired":
            problems.append((n, f"Truck {truck_label[truck['id']]} is retired."))
        elif truck["status"] == "Not inspected":
            problems.append((n, f"Truck {truck_label[truck['id']]} has not been inspected."))
        tname = _text(v.get("trailer"))
        trailer = trailers.get(tname.replace(" ", "").upper()) if tname else None
        if tname and not trailer:
            problems.append((n, f"Trailer '{tname}' is not in Trailers."))
        elif trailer and trailer["status"] != "Active":
            problems.append((n, f"Trailer {trailer_label[trailer['id']]} is {trailer['status'].lower()}."))
        elif trailer and truck and truck["truck_type"] != "Tractor_Horse":
            problems.append((n, f"{truck_label[truck['id']]} is a rigid truck; only a horse pulls a trailer."))
        if not tname and truck and truck["truck_type"] == "Tractor_Horse":
            trailer = coupled.get(truck["id"])  # the trailer on the horse now
        co_name = _text(v.get("co_driver"))
        co = drivers.get(co_name.lower()) if co_name else None
        if co_name and not co:
            problems.append((n, f"Co-driver '{co_name}' is not in Drivers."))
        elif co and co["status"] != "Active":
            problems.append((n, f"Co-driver {co['name']} is {co['status'].lower()}."))
        dname = _text(v.get("driver"))
        if dname:
            drv = drivers.get(dname.lower())
            if not drv:
                problems.append((n, f"Driver '{dname}' is not in Drivers."))
            elif drv["status"] != "Active":
                problems.append((n, f"Driver {drv['name']} is {drv['status'].lower()}."))
            driver_id = drv["id"] if drv else None
        else:
            # a later row of the same dispatch keeps that dispatch's driver; else the truck's regular driver
            same = groups.get(_text(v.get("ref")).lower() if _text(v.get("ref")) else
                              f"{day}|{truck['id']}" if truck and day else "")
            driver_id = same.driver_id if same else truck["assigned_driver_id"] if truck else None
            if truck and not driver_id:
                problems.append((n, f"No driver given and {truck_label[truck['id']]} has no regular driver."))
        if co and driver_id and co["id"] == driver_id:
            problems.append((n, "The co-driver must be a different person from the driver."))
        product = _text(v.get("product"))
        if not product:
            problems.append((n, "Product is empty."))
        unit = _text(v.get("unit")) or "t"
        if unit not in UNITS:
            problems.append((n, f"Unit '{unit}' is not one of: {', '.join(UNITS)}."))
        qty = _number(v.get("quantity"))
        if qty is None or qty <= 0:
            problems.append((n, "Quantity must be a number above zero."))
        weight = _number(v.get("weight_t"))
        if unit not in ("t", "kg") and qty and not weight:
            problems.append((n, f"Weight (t) is needed for unit '{unit}' (for the capacity check and reports)."))
        required = None
        if _text(v.get("required_date")):
            required = _date(v.get("required_date"))
            if not required:
                problems.append((n, f"Required by '{_text(v.get('required_date'))}' is not a date."))
        demand_type = _text(v.get("demand_type"))
        if demand_type and demand_type not in DEMAND_TYPES:
            problems.append((n, f"Demand type '{demand_type}' is not one of: {', '.join(DEMAND_TYPES)}."))
        for key, label in (("distance_km", "Distance"), ("revenue", "Revenue")):
            if _text(v.get(key)) and _number(v.get(key)) is None:
                problems.append((n, f"{label} '{_text(v.get(key))}' is not a number."))
        if len(problems) > bad or not truck or not day:
            continue

        ref = _text(v.get("ref"))
        key = ref.lower() if ref else f"{day}|{truck['id']}"
        d = groups.get(key)
        if d is None:
            if not ref:  # same naming as the dispatch form, one number per truck and day
                auto_n[day] = auto_n.get(day, 0) + 1
                ref = f"DSP-{day[2:4]}{day[5:7]}{day[8:10]}-{(truck['asset_code'] or truck['reg']).replace(' ', '')}"
                while ref.lower() in used_refs:
                    ref = f"{ref}-{auto_n[day]}"
                    auto_n[day] += 1
            elif ref.lower() in used_refs:
                problems.append((n, f"Dispatch ref {ref} already exists."))
                continue
            used_refs.add(ref.lower())
            d = groups[key] = PlannedDispatch(
                ref=ref, date=day, vehicle_id=truck["id"], reg=truck_label[truck["id"]], driver_id=driver_id,
                driver=driver_names.get(driver_id, ""), trailer_id=trailer["id"] if trailer else None,
                trailer=trailer_label[trailer["id"]] if trailer else "", co_driver_id=co["id"] if co else None,
                co_driver=co["name"] if co else "", header={
                    "origin": _text(v.get("origin")), "demand_type": demand_type,
                    "requested_by": _text(v.get("requested_by")),
                    "requester_contact": _text(v.get("requester_contact")), "order_ref": _text(v.get("order_ref")),
                    "required_date": required, "distance_km": _number(v.get("distance_km")) or 0.0,
                    "revenue": _number(v.get("revenue")) or 0.0, "notes": _text(v.get("notes"))})
        else:
            if d.vehicle_id != truck["id"]:
                problems.append((n, f"Dispatch {d.ref} is on {d.reg} in an earlier row, not {truck_label[truck['id']]}."))
                continue
            if tname and trailer and trailer["id"] != d.trailer_id:
                problems.append((n, f"Dispatch {d.ref} has trailer {d.trailer or 'none'} in an earlier row."))
                continue
            if co and co["id"] != d.co_driver_id:
                problems.append((n, f"Dispatch {d.ref} has co-driver {d.co_driver or 'none'} in an earlier row."))
                continue
            if dname and driver_id != d.driver_id:
                problems.append((n, f"Dispatch {d.ref} has driver {d.driver} in an earlier row."))
                continue
            for k in ("origin", "demand_type", "requested_by", "requester_contact", "order_ref", "notes"):
                if not d.header[k]:
                    d.header[k] = {"demand_type": demand_type, "required_date": required}.get(k, _text(v.get(k)))
            d.header["required_date"] = d.header["required_date"] or required
            d.header["distance_km"] = d.header["distance_km"] or _number(v.get("distance_km")) or 0.0
            d.header["revenue"] += _number(v.get("revenue")) or 0.0
        customer, location = _text(v.get("customer")), _text(v.get("location"))
        stop_no = 1
        if customer or location:
            names = [(s["customer"], s["location"]) for s in d.stops]
            if (customer, location) not in names:
                d.stops.append({"customer": customer, "location": location, "contact": "", "notes": ""})
                names.append((customer, location))
            stop_no = names.index((customer, location)) + 1
        d.lines.append({"product": product, "description": _text(v.get("description")), "unit": unit,
                        "quantity": qty, "weight_t": round(planning.weight_for(unit, qty or 0, weight or 0), 3),
                        "notes": "", "stop_no": stop_no})
        d.rows.append(n)
    wb.close()

    caps = {r["id"]: r["capacity_t"] or 0 for r in vehicle_rows}
    horses = {r["id"] for r in vehicle_rows if r["truck_type"] == "Tractor_Horse"}
    for d in groups.values():
        cap = trailer_cap.get(d.trailer_id) or caps.get(d.vehicle_id, 0)
        if cap and d.tonnes > cap:
            d.warnings.append(f"{d.tonnes:g} t is over the {cap:g} t capacity")
        if d.vehicle_id in horses and not d.trailer_id:
            d.warnings.append("horse without a trailer")
    if not groups and not problems:
        problems.append((2, "No plan rows found under the header."))
    return list(groups.values()), problems


# ───────────────────────────── saving ─────────────────────────────
def import_plan(db: Database, plan: list[PlannedDispatch]) -> list[int]:
    """Save the dispatches (all or nothing) as Planned; returns their ids."""
    ids = []
    with db.transaction():
        for d in plan:
            stops = d.stops
            last = stops[-1] if stops else {}
            values = {"ref": d.ref, "date": d.date, "vehicle_id": d.vehicle_id, "driver_id": d.driver_id,
                      "trailer_id": d.trailer_id, "co_driver_id": d.co_driver_id,
                      "origin": d.header["origin"], "destination": last.get("location") or last.get("customer") or "",
                      "customer": ", ".join(dict.fromkeys(s["customer"] for s in stops if s["customer"])),
                      "product_line": (lambda p: p[0] if len(p) == 1 else "Mixed")(
                          sorted({x["product"] for x in d.lines})),
                      "tonnage": d.tonnes, "distance_km": d.header["distance_km"], "revenue": d.header["revenue"],
                      "status": "Planned", "notes": d.header["notes"], "demand_type": d.header["demand_type"],
                      "requested_by": d.header["requested_by"], "requester_contact": d.header["requester_contact"],
                      "order_ref": d.header["order_ref"], "required_date": d.header["required_date"]}
            did = db.x(f"INSERT INTO dispatches ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                       tuple(values.values()))
            db.many("""INSERT INTO dispatch_lines (dispatch_id, line_no, product, description, unit, quantity, weight_t,
                       notes, stop_no) VALUES (?,?,?,?,?,?,?,?,?)""",
                    [(did, i, x["product"], x["description"], x["unit"], x["quantity"], x["weight_t"], x["notes"],
                      x["stop_no"]) for i, x in enumerate(d.lines, start=1)])
            for i, s in enumerate(stops, start=1):
                cid = planning.save_customer(db, s["customer"], s["location"])
                db.x("""INSERT INTO dispatch_stops (dispatch_id, stop_no, customer_id, customer, location, status)
                        VALUES (?,?,?,?,?,'Pending')""", (did, i, cid, s["customer"], s["location"]))
            ids.append(did)
    return ids
