"""Dispatch planning (no Qt): where the demand comes from, each truck's regular driver, and planned vs actual loaded.

- Demand source: every dispatch records who asked for the load (demand type, requested by, contact, order ref and
  the date it is required), so the office, depot and customer can coordinate on one reference.
- Regular driver: a truck can have one regular driver, who is filled in on new dispatches. Every change is kept in
  driver_assignments (from / to dates), and a driver is the regular driver of one truck at a time.
- Actual loaded: at Start trip the quantities that really went on the truck are recorded per load line, next to
  the plan, so the variance per line, per dispatch and per customer can be reported.
"""
from datetime import date, datetime
from typing import Iterable

from .config import LOAD_VARIANCE_PCT
from .database import Database, Row, div


def regular_driver(db: Database, vehicle_id: int | None) -> int | None:
    row = db.one("SELECT assigned_driver_id FROM vehicles WHERE id=?", (vehicle_id,)) if vehicle_id else None
    return row["assigned_driver_id"] if row else None


def set_regular_driver(db: Database, vehicle_id: int, driver_id: int | None, when: str | None = None) -> list[str]:
    """Make `driver_id` the truck's regular driver (None: no regular driver). Returns notes for the update log."""
    day = when or date.today().isoformat()
    notes: list[str] = []
    if regular_driver(db, vehicle_id) == driver_id:
        return notes
    with db.transaction():
        db.exec("UPDATE driver_assignments SET to_date=? WHERE vehicle_id=? AND to_date IS NULL", (day, vehicle_id))
        if driver_id:
            # one truck per driver: moving a driver releases them from their previous truck
            for old in db.q("SELECT id, reg FROM vehicles WHERE assigned_driver_id=? AND id<>?", (driver_id, vehicle_id)):
                db.exec("UPDATE driver_assignments SET to_date=? WHERE vehicle_id=? AND to_date IS NULL", (day, old["id"]))
                db.exec("UPDATE vehicles SET assigned_driver_id=NULL WHERE id=?", (old["id"],))
                notes.append(f"moved from {old['reg']}")
            db.exec("INSERT INTO driver_assignments (vehicle_id, driver_id, from_date, assigned_by) VALUES (?,?,?,?)",
                    (vehicle_id, driver_id, day, db.actor()))
        db.exec("UPDATE vehicles SET assigned_driver_id=? WHERE id=?", (driver_id, vehicle_id))
    return notes


def assignment_history(db: Database, vehicle_id: int | None = None, driver_id: int | None = None) -> list[Row]:
    return db.q("""SELECT a.id, v.reg, dr.name AS driver, a.from_date, a.to_date, a.assigned_by
                   FROM driver_assignments a JOIN vehicles v ON v.id=a.vehicle_id JOIN drivers dr ON dr.id=a.driver_id
                   WHERE (? IS NULL OR a.vehicle_id=?) AND (? IS NULL OR a.driver_id=?)
                   ORDER BY a.from_date DESC, a.id DESC""", (vehicle_id, vehicle_id, driver_id, driver_id))


def requesters(db: Database) -> list[str]:
    """Names to offer under 'Requested by': customers plus every requester used before."""
    names = [r["name"] for r in db.q("SELECT name FROM customers WHERE status='Active' ORDER BY name")]
    names += [r["requested_by"] for r in db.q(
        "SELECT DISTINCT requested_by FROM dispatches WHERE COALESCE(requested_by, '') <> '' ORDER BY requested_by")]
    return list(dict.fromkeys(names))


def requester_contact(db: Database, name: str) -> str:
    """Last contact used for this requester, else the customer record's contact and phone."""
    row = db.one("""SELECT requester_contact FROM dispatches WHERE LOWER(requested_by)=LOWER(?)
                    AND COALESCE(requester_contact, '') <> '' ORDER BY date DESC, id DESC LIMIT 1""", (name,))
    if row:
        return row["requester_contact"]
    c = db.one("SELECT contact, phone FROM customers WHERE LOWER(name)=LOWER(?)", (name,))
    return " ".join(x for x in (c["contact"], c["phone"]) if x) if c else ""


def save_customer(db: Database, name: str, address: str = "", contact: str = "") -> int | None:
    """The id of the customer with this name, created on first use so the customer list grows by itself."""
    if not name:
        return None
    row = db.one("SELECT id FROM customers WHERE LOWER(name)=LOWER(?)", (name,))
    if row:
        return row["id"]
    return db.x("INSERT INTO customers (name, address, contact) VALUES (?,?,?)", (name, address, contact))


def weight_for(unit: str, qty: float, fallback: float = 0.0) -> float:
    """Tonnes for a quantity in mass units; other units keep the weight given."""
    return qty if unit == "t" else qty / 1000 if unit == "kg" else fallback


def record_loaded(db: Database, dispatch_id: int, loaded: Iterable[tuple[int, float, float]],
                  when: str | None = None) -> float:
    """Save the actual loaded quantity and weight per line [(line id, qty, weight t)]; returns the loaded tonnes."""
    at = when or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db.transaction():
        for line_id, qty, weight in loaded:
            db.exec("UPDATE dispatch_lines SET loaded_qty=?, loaded_weight_t=? WHERE id=? AND dispatch_id=?",
                    (qty, round(weight, 3), line_id, dispatch_id))
        total = db.one("SELECT COALESCE(SUM(COALESCE(loaded_weight_t, weight_t)), 0) AS t FROM dispatch_lines "
                       "WHERE dispatch_id=?", (dispatch_id,))["t"]
        db.exec("UPDATE dispatches SET loaded_t=?, loaded_at=?, loaded_by=? WHERE id=?",
                (round(total, 3), at, db.actor(), dispatch_id))
    return total


def variance(planned: float | None, actual: float | None) -> tuple[float, float, str]:
    """(difference, % of plan, flag) for one planned / actual pair; flag is SHORT / OVER beyond LOAD_VARIANCE_PCT."""
    p, a = float(planned or 0), float(actual if actual is not None else planned or 0)
    diff = a - p
    pct = div(diff, p) * 100 if p else (100.0 if a else 0.0)
    flag = "" if abs(pct) <= LOAD_VARIANCE_PCT else ("SHORT" if diff < 0 else "OVER")
    return diff, pct, flag
