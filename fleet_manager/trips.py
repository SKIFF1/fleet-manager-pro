"""Live trip monitor and post-trip sheet (no Qt).

A trip keeps its coarse status (Planned / In transit / Completed) and, while on the road, a live trip_state:

    DISPATCHED_EN_ROUTE  > AT_CHECKPOINT_DELAYED / BREAKDOWN_HOLD / ACCIDENT_ALERT > ... > RETURNED_PENDING_TRIPSHEET
                         > CLOSED_RECONCILED (post-trip sheet closed with the custody locks)

Every change is a trip_event (checkpoint, delay, breakdown, accident, handover, trailer swap, arrival, return,
GPS alert, note). An ACCIDENT starts a 24-hour clock for the written accident report (report_due_at); filing the
report (a document) stops it. GPS alerts (speeding over the truck's limit, GPS silent for too long) are derived
from gps_points while the trip is on the road.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .database import Database, Row, div, parse_date

EN_ROUTE, DELAYED, BREAKDOWN, ACCIDENT = "DISPATCHED_EN_ROUTE", "AT_CHECKPOINT_DELAYED", "BREAKDOWN_HOLD", "ACCIDENT_ALERT"
RETURNED, CLOSED = "RETURNED_PENDING_TRIPSHEET", "CLOSED_RECONCILED"
STATES = ("PLANNED", EN_ROUTE, DELAYED, BREAKDOWN, ACCIDENT, RETURNED, CLOSED)
EVENT_STATE = {"DEPARTED": EN_ROUTE, "CHECKPOINT": DELAYED, "DELAY": DELAYED, "RESUMED": EN_ROUTE,
               "BREAKDOWN": BREAKDOWN, "BREAKDOWN_CLEARED": EN_ROUTE, "ACCIDENT": ACCIDENT,
               "ARRIVED_DESTINATION": EN_ROUTE, "RETURNED_BASE": RETURNED}
EVENT_TYPES = ("CHECKPOINT", "DELAY", "RESUMED", "BREAKDOWN", "BREAKDOWN_CLEARED", "ACCIDENT", "ACCIDENT_REPORT_FILED",
               "DRIVER_HANDOVER", "TRAILER_SWAP", "ARRIVED_DESTINATION", "RETURNED_BASE", "GPS_ALERT", "NOTE")
ACCIDENT_REPORT_HOURS = 24
GPS_SILENT_HOURS = 3


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dt(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text[:19]) if text else None
    except ValueError:
        return None


def log(db: Database, dispatch_id: int, event_type: str, *, location: str = "", details: str = "",
        delay_mins: float = 0, from_driver_id: int | None = None, to_driver_id: int | None = None,
        document_id: int | None = None, when: str | None = None, source: str = "Office") -> int:
    """Record a trip event and move the trip's live state."""
    if event_type not in EVENT_TYPES and event_type != "DEPARTED":
        raise ValueError(f"Unknown trip event {event_type}")
    d = db.one("SELECT id, ref, status, trip_state, vehicle_id, driver_id, co_driver_id FROM dispatches WHERE id=?",
               (dispatch_id,))
    if not d or d["status"] != "In transit":
        raise ValueError("Trip events can only be logged on a trip in transit.")
    at = when or _now()
    due = None
    if event_type == "ACCIDENT":
        due = (_dt(at) + timedelta(hours=ACCIDENT_REPORT_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    with db.transaction():
        eid = db.x("""INSERT INTO trip_events (dispatch_id, event_type, at, location, details, delay_mins, from_driver_id,
                      to_driver_id, report_due_at, document_id, reported_by, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (dispatch_id, event_type, at, location, details, delay_mins or 0, from_driver_id, to_driver_id, due,
                    document_id, db.actor(), source))
        new_state = EVENT_STATE.get(event_type)
        if event_type == "ACCIDENT_REPORT_FILED":
            db.exec("""UPDATE trip_events SET report_filed_at=?, document_id=COALESCE(?, document_id)
                       WHERE dispatch_id=? AND event_type='ACCIDENT' AND report_filed_at IS NULL""",
                    (at, document_id, dispatch_id))
            new_state = EN_ROUTE if d["trip_state"] == ACCIDENT else None
        if event_type == "DRIVER_HANDOVER" and to_driver_id:
            # the co-driver takes the wheel: the two swap places on the dispatch
            if to_driver_id == d["co_driver_id"]:
                db.exec("UPDATE dispatches SET driver_id=?, co_driver_id=? WHERE id=?",
                        (to_driver_id, d["driver_id"], dispatch_id))
            else:
                db.exec("UPDATE dispatches SET driver_id=? WHERE id=?", (to_driver_id, dispatch_id))
        if new_state:
            db.exec("UPDATE dispatches SET trip_state=?, trip_state_at=? WHERE id=?", (new_state, at, dispatch_id))
    db.log_update(d["vehicle_id"], "Status" if new_state else "Note",
                  f"Trip {d['ref']}: {event_type.replace('_', ' ').lower()}" + (f" at {location}" if location else "")
                  + (f" ({details})" if details else ""))
    return eid


def events(db: Database, dispatch_id: int) -> list[Row]:
    return db.q("""SELECT e.*, f.name AS from_driver, t.name AS to_driver FROM trip_events e
                   LEFT JOIN drivers f ON f.id = e.from_driver_id LEFT JOIN drivers t ON t.id = e.to_driver_id
                   WHERE e.dispatch_id=? ORDER BY e.at, e.id""", (dispatch_id,))


def accident_clock(db: Database, dispatch_id: int, now: datetime | None = None) -> tuple[str, float | None]:
    """('', None) without an open accident; else ('12:30 left' / 'OVERDUE 3:10', hours left (negative = late))."""
    a = db.one("""SELECT report_due_at FROM trip_events WHERE dispatch_id=? AND event_type='ACCIDENT'
                  AND report_filed_at IS NULL ORDER BY at LIMIT 1""", (dispatch_id,))
    if not a or not a["report_due_at"]:
        return "", None
    left = (_dt(a["report_due_at"]) - (now or datetime.now())).total_seconds() / 3600
    hh, mm = divmod(int(abs(left) * 60), 60)
    return (f"{hh}:{mm:02d} left" if left >= 0 else f"OVERDUE {hh}:{mm:02d}"), left


def gps_alerts(db: Database, d: Row, now: datetime | None = None) -> list[str]:
    """Speeding over the truck's limit, and GPS silent for too long, while the trip is on the road."""
    start = d.get("started_at") or d.get("released_at")
    if not start:
        return []
    end = d.get("completed_at") or (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    v = db.one("SELECT speed_limit_kmh, tracking_enabled FROM vehicles WHERE id=?", (d["vehicle_id"],))
    limit = float(v["speed_limit_kmh"] or 80) if v else 80.0
    pts = db.q("SELECT ts, speed FROM gps_points WHERE vehicle_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
               (d["vehicle_id"], start, end))
    out = []
    fast = [p for p in pts if (p["speed"] or 0) > limit]
    if fast:
        top = max(p["speed"] for p in fast)
        out.append(f"Speeding: {len(fast)} fix(es) over {limit:.0f} km/h, top {top:.0f} km/h")
    if v and v["tracking_enabled"] and d.get("status") == "In transit":
        last = _dt(pts[-1]["ts"]) if pts else _dt(start)
        silent = ((now or datetime.now()) - last).total_seconds() / 3600 if last else 0
        if silent > GPS_SILENT_HOURS:
            out.append(f"GPS silent for {silent:.0f} h (possible tracker tamper or no signal)")
    return out


def board(db: Database, now: datetime | None = None) -> list[Row]:
    """Every trip on the road (and returned trips waiting for their trip sheet) for the Live trips board."""
    rows = db.q("""SELECT d.*, v.asset_code, v.reg, t.asset_code AS trailer_code, t.plate AS trailer_plate,
                          dr.name AS driver, co.name AS co_driver,
                          (SELECT COALESCE(SUM(delay_mins), 0) FROM trip_events e WHERE e.dispatch_id = d.id) AS delay_mins,
                          (SELECT e.event_type || ' ' || substr(e.at, 12, 5) || CASE WHEN e.location <> ''
                                  THEN ' · ' || e.location ELSE '' END FROM trip_events e WHERE e.dispatch_id = d.id
                           ORDER BY e.at DESC, e.id DESC LIMIT 1) AS last_event,
                          (SELECT MAX(ts) FROM gps_points g WHERE g.vehicle_id = d.vehicle_id) AS last_fix
                   FROM dispatches d JOIN vehicles v ON v.id = d.vehicle_id JOIN drivers dr ON dr.id = d.driver_id
                   LEFT JOIN trailers t ON t.id = d.trailer_id LEFT JOIN drivers co ON co.id = d.co_driver_id
                   WHERE d.status = 'In transit' OR (d.status = 'Completed' AND d.trip_state = ?)
                   ORDER BY d.started_at""", (RETURNED,))
    now = now or datetime.now()
    for r in rows:
        r["trip_state"] = r["trip_state"] or (EN_ROUTE if r["status"] == "In transit" else RETURNED)
        since = _dt(r["trip_state_at"] or r["started_at"])
        r["in_state_h"] = (now - since).total_seconds() / 3600 if since else 0
        r["accident_clock"], r["accident_left_h"] = accident_clock(db, r["id"], now)
        r["alerts"] = gps_alerts(db, r, now)
        eta = _dt(r["planned_arrival_at"])
        r["late"] = bool(eta and now > eta and r["trip_state"] not in (RETURNED,))
    return rows


# ───────────────────────────── post-trip sheet ─────────────────────────────
def sheet_defaults(db: Database, dispatch_id: int) -> Row:
    """Pre-filled post-trip sheet: times from the events, delays summed, drivers from the dispatch."""
    d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
    ev = events(db, dispatch_id)

    def first(kind: str) -> str | None:
        return next((e["at"] for e in ev if e["event_type"] == kind), None)

    delay = sum(e["delay_mins"] or 0 for e in ev if e["event_type"] in ("CHECKPOINT", "DELAY", "BREAKDOWN"))
    return {"actual_departure_at": d["started_at"] or d["released_at"],
            "actual_arrival_destination_at": first("ARRIVED_DESTINATION"),
            "actual_return_to_base_at": first("RETURNED_BASE"),
            "total_checkpoint_delay_mins": delay, "actual_payload_t": d["loaded_t"] if d["loaded_t"] is not None else d["tonnage"],
            "handovers": [e for e in ev if e["event_type"] == "DRIVER_HANDOVER"]}


def close_sheet(db: Database, dispatch_id: int, v: Row, when: str | None = None) -> None:
    """Close the trip: custody locks first, then the trip sheet values; the trip becomes CLOSED_RECONCILED.
    `v` holds the trip_sheets columns (see the schema) plus the completion fields handled by the dispatch screen."""
    d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
    missing = [label for key, label in (("keys_returned", "keys returned"), ("logbook_verified", "logbook verified"))
               if not v.get(key)]
    if d["trailer_id"] and not v.get("pouch_returned_to_safe"):
        missing.append("original trailer pouch returned to the safe")
    if missing:
        raise ValueError("Custody closeout incomplete: " + ", ".join(missing) + ".")
    open_accident = db.one("""SELECT 1 AS x FROM trip_events WHERE dispatch_id=? AND event_type='ACCIDENT'
                              AND report_filed_at IS NULL""", (dispatch_id,))
    if open_accident:
        raise ValueError("An accident on this trip has no written report filed yet.")
    at = when or _now()
    cols = ("actual_departure_at", "actual_arrival_destination_at", "actual_return_to_base_at",
            "total_checkpoint_delay_mins", "total_loading_unloading_mins", "actual_fuel_issued_l", "post_trip_refuel_l",
            "actual_payload_t", "waybill_number", "delivery_note_signed", "primary_driver_km", "primary_driver_hours",
            "co_driver_km", "co_driver_hours", "keys_returned", "pouch_returned_to_safe", "logbook_verified")
    sheet = db.one("SELECT id FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (dispatch_id,))
    if not sheet:
        raise ValueError("Complete the trip (odometer, fuel, delivery) before closing the trip sheet.")
    vals = [v.get(c) for c in cols]
    with db.transaction():
        db.exec(f"UPDATE trip_sheets SET {', '.join(f'{c}=?' for c in cols)}, closed_by=?, closed_at=?, "
                "status='Verified' WHERE id=?", (*vals, db.actor(), at, sheet["id"]))
        db.exec("UPDATE dispatches SET trip_state=?, trip_state_at=? WHERE id=?", (CLOSED, at, dispatch_id))
    if d["trailer_id"] and v.get("pouch_returned_to_safe"):
        from .verifier import return_pouch
        t = db.one("SELECT pouch_status FROM trailers WHERE id=?", (d["trailer_id"],))
        if t and t["pouch_status"] == "ISSUED_TO_DRIVER":
            return_pouch(db, d["trailer_id"], f"trip {d['ref']} closed", at)


# ───────────────────────────── variance ─────────────────────────────
def variance(d: Row, sheet: Row | None) -> Row:
    """Planned vs actual for one trip: departure delay (min), transit time (h, %), distance, fuel, payload."""
    s = sheet or {}
    p_dep, a_dep = _dt(d.get("planned_departure_at")), _dt(s.get("actual_departure_at") or d.get("started_at"))
    p_arr, a_arr = _dt(d.get("planned_arrival_at")), _dt(s.get("actual_arrival_destination_at"))
    p_transit = (p_arr - p_dep).total_seconds() / 3600 if p_dep and p_arr else None
    a_transit = (a_arr - a_dep).total_seconds() / 3600 if a_dep and a_arr else None
    p_km = d.get("planned_km") or d.get("distance_km") or 0
    a_km = (s.get("end_odometer") or 0) - (s.get("start_odometer") or 0) if s.get("end_odometer") else None
    p_fuel = d.get("planned_fuel_l")
    a_fuel = (s.get("actual_fuel_issued_l") or 0) + (s.get("post_trip_refuel_l") or 0) or s.get("fuel_litres") or None
    p_t, a_t = d.get("tonnage") or 0, s.get("actual_payload_t") if s.get("actual_payload_t") is not None else d.get("loaded_t")

    def pct(a: float | None, p: float | None) -> float | None:
        return None if a is None or not p else div(a - p, p) * 100

    return {"departure_delay_min": (a_dep - p_dep).total_seconds() / 60 if p_dep and a_dep else None,
            "on_time_departure": None if not (p_dep and a_dep) else (a_dep - p_dep) <= timedelta(minutes=15),
            "planned_transit_h": p_transit, "actual_transit_h": a_transit, "transit_var_pct": pct(a_transit, p_transit),
            "planned_km": p_km, "actual_km": a_km, "distance_var_pct": pct(a_km, p_km),
            "planned_fuel_l": p_fuel, "actual_fuel_l": a_fuel, "fuel_var_pct": pct(a_fuel, p_fuel),
            "planned_t": p_t, "actual_t": a_t, "payload_var_pct": pct(a_t, p_t),
            "l_per_100km": div((a_fuel or 0) * 100, a_km) if a_fuel and a_km else None}


def is_overdue(due: str | None, now: datetime | None = None) -> bool:
    return bool(due) and (parse_date(due[:10]) is not None) and _dt(due) < (now or datetime.now())
