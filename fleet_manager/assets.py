"""Horses, rigid trucks and trailers (no Qt): asset codes, coupling history and how units are shown.

- Every truck has an asset code next to its plate: HRS-001 for a horse (tractor unit), RGD-001 for a rigid truck.
  Trailers have TRL-001. Codes are unique; trucks from before asset codes get one when the database opens.
- A trailer is coupled to at most one horse at a time. Every couple / uncouple is kept in trailer_couplings
  (with the dispatch when it happened for a trip, and a reason for swaps), so a mid-trip swap stays traceable.
- unit_label() is the one way a unit is shown: "HRS-001 · ABC 1234".
"""
from __future__ import annotations

import re
from datetime import datetime

from .config import ASSET_PREFIX
from .database import Database, Row

CODE_RE = re.compile(r"^[A-Z]{2,4}-\d{3,5}$")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def unit_label(code: str | None, plate: str | None) -> str:
    return " · ".join(x for x in (code, plate) if x)


def next_code(db: Database, prefix: str) -> str:
    """The next free code for a prefix: HRS-004 after HRS-003 (gaps are not reused)."""
    table = "trailers" if prefix == ASSET_PREFIX["trailer"] else "vehicles"
    used = [r["asset_code"] for r in db.q(f"SELECT asset_code FROM {table} WHERE asset_code LIKE ?", (f"{prefix}-%",))]
    n = max((int(c.split("-")[1]) for c in used if c and CODE_RE.match(c)), default=0) + 1
    return f"{prefix}-{n:03d}"


def code_problem(db: Database, code: str, table: str, own_id: int | None = None) -> str | None:
    code = code.strip().upper()
    if not CODE_RE.match(code):
        return "Asset code: 2-4 letters, a dash and a number, e.g. HRS-001 or TRL-012."
    if db.one(f"SELECT 1 AS x FROM {table} WHERE UPPER(asset_code)=? AND id <> ?", (code, own_id or -1)):
        return f"Asset code {code} is already used."
    return None


def backfill_asset_codes(db: Database) -> None:
    """Trucks without a code get the next one for their type (runs when the database opens)."""
    for v in db.con.execute("SELECT id, truck_type FROM vehicles WHERE COALESCE(asset_code, '') = '' ORDER BY id"
                            ).fetchall():
        vid, ttype = (v["id"], v["truck_type"]) if not isinstance(v, tuple) else v
        prefix = ASSET_PREFIX.get(ttype or "Rigid_Truck", "RGD")
        code = next_code(db, prefix)
        db.con.execute(db._sql("UPDATE vehicles SET asset_code=? WHERE id=?", True), (code, vid))


# ───────────────────────────── coupling ─────────────────────────────
def coupled_trailer(db: Database, vehicle_id: int | None) -> Row | None:
    return db.one("SELECT * FROM trailers WHERE current_vehicle_id=? AND status <> 'Retired'", (vehicle_id,)) \
        if vehicle_id else None


def couple(db: Database, trailer_id: int, vehicle_id: int, *, dispatch_id: int | None = None, reason: str = "",
           when: str | None = None) -> list[str]:
    """Couple a trailer to a horse. The horse's previous trailer and the trailer's previous horse are released.
    Returns notes for the update log (what was released)."""
    at = when or _now()
    t = db.one("SELECT * FROM trailers WHERE id=?", (trailer_id,))
    v = db.one("SELECT id, asset_code, reg, truck_type FROM vehicles WHERE id=?", (vehicle_id,))
    if not t or not v:
        raise ValueError("Unknown trailer or truck")
    if v["truck_type"] != "Tractor_Horse":
        if v["truck_type"] == "Rigid_Truck":
            raise ValueError(f"{unit_label(v['asset_code'], v['reg'])} is a rigid truck; only a horse pulls a trailer.")
        raise ValueError(f"{unit_label(v['asset_code'], v['reg'])} is not classified as a tractor horse.")
    if t["current_vehicle_id"] == vehicle_id:
        return []
    notes = []
    with db.transaction():
        old = coupled_trailer(db, vehicle_id)
        if old:
            _uncouple(db, old, at)
            notes.append(f"{unit_label(old['asset_code'], old['plate'])} uncoupled")
        if t["current_vehicle_id"]:
            prev = db.one("SELECT asset_code, reg FROM vehicles WHERE id=?", (t["current_vehicle_id"],))
            _uncouple(db, t, at)
            if prev:
                notes.append(f"taken from {unit_label(prev['asset_code'], prev['reg'])}")
        db.exec("UPDATE trailers SET current_vehicle_id=? WHERE id=?", (vehicle_id, trailer_id))
        db.exec("""INSERT INTO trailer_couplings (trailer_id, vehicle_id, coupled_at, dispatch_id, reason, coupled_by)
                   VALUES (?,?,?,?,?,?)""", (trailer_id, vehicle_id, at, dispatch_id, reason, db.actor()))
    db.log_update(vehicle_id, "Note", f"Trailer {unit_label(t['asset_code'], t['plate'])} coupled"
                                      + (f" ({'; '.join(notes)})" if notes else "") + (f": {reason}" if reason else ""))
    return notes


def _uncouple(db: Database, t: Row, at: str) -> None:
    db.exec("UPDATE trailer_couplings SET uncoupled_at=? WHERE trailer_id=? AND uncoupled_at IS NULL", (at, t["id"]))
    db.exec("UPDATE trailers SET current_vehicle_id=NULL WHERE id=?", (t["id"],))


def uncouple(db: Database, trailer_id: int, when: str | None = None) -> None:
    t = db.one("SELECT * FROM trailers WHERE id=?", (trailer_id,))
    if not t or not t["current_vehicle_id"]:
        return
    vid = t["current_vehicle_id"]
    with db.transaction():
        _uncouple(db, t, when or _now())
    db.log_update(vid, "Note", f"Trailer {unit_label(t['asset_code'], t['plate'])} uncoupled")


def coupling_history(db: Database, trailer_id: int | None = None, vehicle_id: int | None = None,
                     dispatch_id: int | None = None) -> list[Row]:
    return db.q("""SELECT c.*, t.asset_code AS trailer_code, t.plate AS trailer_plate, v.asset_code AS horse_code,
                          v.reg AS horse_plate, d.ref AS dispatch_ref
                   FROM trailer_couplings c JOIN trailers t ON t.id=c.trailer_id JOIN vehicles v ON v.id=c.vehicle_id
                   LEFT JOIN dispatches d ON d.id=c.dispatch_id
                   WHERE (? IS NULL OR c.trailer_id=?) AND (? IS NULL OR c.vehicle_id=?) AND (? IS NULL OR c.dispatch_id=?)
                   ORDER BY c.coupled_at DESC, c.id DESC""",
                (trailer_id, trailer_id, vehicle_id, vehicle_id, dispatch_id, dispatch_id))


def capacity(db: Database, vehicle_id: int | None, trailer_id: int | None) -> float:
    """Payload capacity of the unit: the trailer's for a horse with a trailer, else the truck's."""
    if trailer_id:
        t = db.one("SELECT capacity_t FROM trailers WHERE id=?", (trailer_id,))
        if t and t["capacity_t"]:
            return float(t["capacity_t"])
    v = db.one("SELECT capacity_t FROM vehicles WHERE id=?", (vehicle_id,)) if vehicle_id else None
    return float(v["capacity_t"] or 0) if v else 0.0


def find_unit(db: Database, text: str, table: str = "vehicles") -> Row | None:
    """A truck or trailer by asset code or plate (spaces and case ignored), as typed in Excel or a search box."""
    key = text.replace(" ", "").upper()
    if not key:
        return None
    plate = "reg" if table == "vehicles" else "plate"
    for r in db.q(f"SELECT * FROM {table}"):
        if key in ((r["asset_code"] or "").replace(" ", "").upper(), (r[plate] or "").replace(" ", "").upper()):
            return r
    return None
