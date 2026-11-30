"""Workshop work orders and maintenance targets (no Qt).

A work order is one job for one truck: a service, a checklist defect, a repair. It carries a due date (from its
priority) or a due odometer, who does it, its cost and whether the truck is off the road while it is worked on.

- Checklist defects open a work order by themselves (one per dispatch and item; a new note updates it).
- Trucks due or overdue for service get a Service work order on request.
- While an off-road job is In progress or Waiting parts the truck shows "In workshop"; when the last such job is
  done or cancelled it is Active again. Completing a job writes it to the service history (cost per km), and a
  completed Service job resets the truck's service interval.
- Targets (app_settings) are compared with the actual figures in kpis().
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .config import WO_PRIORITY_DAYS, WO_TARGETS
from .database import Database, Row, div, parse_date

OPEN = ("Open", "In progress", "Waiting parts")
OFF_ROAD_ACTIVE = ("In progress", "Waiting parts")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def next_ref(db: Database, day: str | None = None) -> str:
    d = (day or date.today().isoformat()).replace("-", "")[2:]
    n = db.one("SELECT COUNT(*) AS n FROM work_orders WHERE ref LIKE ?", (f"WO-{d}-%",))["n"] + 1
    while db.one("SELECT 1 AS x FROM work_orders WHERE ref=?", (f"WO-{d}-{n:02d}",)):
        n += 1
    return f"WO-{d}-{n:02d}"


def open_order(db: Database, vehicle_id: int, kind: str, title: str, description: str = "", *,
               source: str = "Office", source_ref: str = "", priority: str = "Normal", due_date: str | None = None,
               due_km: float | None = None, off_road: bool = False, workshop: str = "", assigned_to: str = "",
               when: str | None = None) -> int:
    at = when or _now()
    due = due_date or (date.fromisoformat(at[:10]) + timedelta(days=WO_PRIORITY_DAYS.get(priority, 7))).isoformat()
    wid = db.x("""INSERT INTO work_orders (ref, vehicle_id, kind, title, description, source, source_ref, priority,
                  status, opened_at, due_date, due_km, off_road, workshop, assigned_to, opened_by)
                  VALUES (?,?,?,?,?,?,?,?,'Open',?,?,?,?,?,?,?)""",
               (next_ref(db, at[:10]), vehicle_id, kind, title, description, source, source_ref, priority, at, due,
                due_km, int(off_road), workshop, assigned_to, db.actor()))
    db.log_update(vehicle_id, "Service", f"Work order opened: {title} ({kind}, {priority})")
    return wid


def defect_from_check(db: Database, dispatch_id: int, item: str, note: str) -> int | None:
    """A checklist defect becomes a work order for the truck (High priority); a new note updates the same order."""
    d = db.one("SELECT id, ref, vehicle_id FROM dispatches WHERE id=?", (dispatch_id,))
    if not d:
        return None
    key = f"check:{dispatch_id}:{item}"
    text = f"{note.strip()}\nFound on the pre-dispatch checklist of {d['ref']}."
    existing = db.one(f"SELECT id FROM work_orders WHERE source_ref=? AND status IN {OPEN}", (key,))
    if existing:
        db.x("UPDATE work_orders SET description=? WHERE id=?", (text, existing["id"]))
        return existing["id"]
    title = item if len(item) <= 70 else item[:67].rstrip() + "..."
    return open_order(db, d["vehicle_id"], "Defect", f"Defect: {title}", text, source="Checklist", source_ref=key,
                      priority="High", off_road=True)


def service_due_orders(db: Database, an: object) -> list[int]:
    """Service work orders for every truck due soon or overdue that has no open service job."""
    ids = []
    for v in db.q("SELECT * FROM vehicles WHERE status <> 'Retired' ORDER BY reg"):
        text, level = an.next_service(v)  # type: ignore[attr-defined]
        if level == "OK" or db.one(f"SELECT 1 AS x FROM work_orders WHERE vehicle_id=? AND kind='Service' "
                                   f"AND status IN {OPEN}", (v["id"],)):
            continue
        last = parse_date(v["last_service_date"])
        due = (last + timedelta(days=int(v["service_interval_days"] or 0))).isoformat() if last else None
        due = min(due, date.today().isoformat()) if due and level == "OVERDUE" else due
        ids.append(open_order(db, v["id"], "Service", f"Scheduled service ({level.lower()})",
                              f"Next service: {text}. Interval {v['service_interval_km']:,.0f} km / "
                              f"{v['service_interval_days']} days.", source="Service due",
                              priority="High" if level == "OVERDUE" else "Normal", due_date=due,
                              due_km=(v["last_service_km"] or 0) + (v["service_interval_km"] or 0), off_road=True))
    return ids


def _sync_vehicle(db: Database, vehicle_id: int) -> None:
    """In workshop while an off-road job is being worked on; Active again when none is left."""
    busy = db.one(f"SELECT 1 AS x FROM work_orders WHERE vehicle_id=? AND off_road=1 AND status IN {OFF_ROAD_ACTIVE}",
                  (vehicle_id,))
    v = db.one("SELECT status FROM vehicles WHERE id=?", (vehicle_id,))
    if not v or v["status"] == "Retired":
        return
    if busy and v["status"] != "In workshop":
        db.x("UPDATE vehicles SET status='In workshop' WHERE id=?", (vehicle_id,))
        db.log_update(vehicle_id, "Status", "Status changed from Active to In workshop (work order)")
    elif not busy and v["status"] == "In workshop":
        db.x("UPDATE vehicles SET status='Active' WHERE id=?", (vehicle_id,))
        db.log_update(vehicle_id, "Status", "Status changed from In workshop to Active (work orders done)")


def set_status(db: Database, wid: int, status: str, when: str | None = None) -> None:
    """Open / In progress / Waiting parts / Cancelled (use complete() for Done)."""
    at = when or _now()
    if status == "Done":
        raise ValueError("Use complete() to close a job with its work done and cost")
    w = db.one("SELECT * FROM work_orders WHERE id=?", (wid,))
    if not w or w["status"] == status:
        return
    db.x("""UPDATE work_orders SET status=?, started_at=CASE WHEN ? IN ('In progress', 'Waiting parts')
            THEN COALESCE(started_at, ?) ELSE started_at END,
            completed_at=CASE WHEN ?='Cancelled' THEN ? ELSE NULL END,
            closed_by=CASE WHEN ?='Cancelled' THEN ? ELSE '' END WHERE id=?""",
         (status, status, at, status, at, status, db.actor(), wid))
    db.log_update(w["vehicle_id"], "Service", f"Work order {w['ref']}: {w['status']} → {status}")
    _sync_vehicle(db, w["vehicle_id"])


def complete(db: Database, wid: int, work_done: str, odometer: float | None, labour: float, parts: float,
             when: str | None = None) -> None:
    """Close the job: cost and work into the service history; a Service job also resets the service interval."""
    at = when or _now()
    w = db.one("SELECT * FROM work_orders WHERE id=?", (wid,))
    if not w or w["status"] in ("Done", "Cancelled"):
        return
    v = db.one("SELECT odometer FROM vehicles WHERE id=?", (w["vehicle_id"],))
    odo = odometer if odometer else (v["odometer"] if v else 0)
    with db.transaction():
        db.exec("""UPDATE work_orders SET status='Done', started_at=COALESCE(started_at, opened_at), completed_at=?,
                   odometer=?, labour_cost=?, parts_cost=?, work_done=?, closed_by=? WHERE id=?""",
                (at, odo, labour, parts, work_done, db.actor(), wid))
        db.exec("INSERT INTO service_logs (vehicle_id, date, odometer, description, cost) VALUES (?,?,?,?,?)",
                (w["vehicle_id"], at[:10], odo, f"{w['ref']} {w['title']}" + (f": {work_done}" if work_done else ""),
                 round(labour + parts, 2)))
        if w["kind"] == "Service":
            db.exec("UPDATE vehicles SET last_service_km=?, last_service_date=? WHERE id=?",
                    (odo, at[:10], w["vehicle_id"]))
        if odometer:
            db.exec("UPDATE vehicles SET odometer=? WHERE id=? AND odometer < ?", (odometer, w["vehicle_id"], odometer))
    db.log_update(w["vehicle_id"], "Service", f"Work order {w['ref']} done: {w['title']} "
                                              f"({labour + parts:,.2f} total)")
    _sync_vehicle(db, w["vehicle_id"])


def orders(db: Database, status: str | None = None, vehicle_id: int | None = None) -> list[Row]:
    """Work orders with truck and timing; status 'Open' means every not-closed job."""
    rows = db.q(f"""SELECT w.*, v.reg FROM work_orders w JOIN vehicles v ON v.id = w.vehicle_id
                    WHERE (? IS NULL OR w.vehicle_id = ?)
                      AND (? IS NULL OR (?='Open' AND w.status IN {OPEN}) OR w.status = ?)
                    ORDER BY CASE WHEN w.status IN {OPEN} THEN 0 ELSE 1 END,
                             CASE w.priority WHEN 'Urgent' THEN 0 WHEN 'High' THEN 1 WHEN 'Normal' THEN 2 ELSE 3 END,
                             w.due_date, w.id DESC""", (vehicle_id, vehicle_id, status, status, status))
    today = date.today().isoformat()
    for w in rows:
        end = parse_date((w["completed_at"] or "")[:10]) or date.today()
        w["days_open"] = (end - (parse_date(w["opened_at"][:10]) or end)).days
        w["overdue"] = w["status"] in OPEN and bool(w["due_date"]) and w["due_date"] < today
        w["cost"] = (w["labour_cost"] or 0) + (w["parts_cost"] or 0)
    return rows


# ───────────────────────────── targets and KPIs ─────────────────────────────
def targets(db: Database) -> dict[str, float]:
    out = {}
    for key, (_label, default, _unit) in WO_TARGETS.items():
        try:
            out[key] = float(db.setting(key, str(default)) or default)
        except ValueError:
            out[key] = default
    return out


def set_targets(db: Database, values: dict[str, float]) -> None:
    for key, value in values.items():
        if key in WO_TARGETS:
            db.set_setting(key, value)


def _hours(a: datetime, b: datetime) -> float:
    return max((b - a).total_seconds(), 0) / 3600


def kpis(db: Database, start: str, end: str) -> dict[str, float]:
    """Workshop figures for the period [start, end] (dates)."""
    p0 = datetime.fromisoformat(start)
    p1 = datetime.fromisoformat(end) + timedelta(days=1)
    now = datetime.now()
    rows = db.q("SELECT * FROM work_orders")
    opened = [w for w in rows if start <= w["opened_at"][:10] <= end]
    done = [w for w in rows if w["status"] == "Done" and w["completed_at"] and start <= w["completed_at"][:10] <= end]
    dated = [w for w in done if w["due_date"]]
    services = [w for w in dated if w["kind"] == "Service"]
    downtime_h, longest = 0.0, 0.0
    for w in rows:
        if not w["off_road"] or w["status"] == "Cancelled" or not (w["started_at"] or w["status"] == "Done"):
            continue
        a = datetime.fromisoformat((w["started_at"] or w["opened_at"])[:19])
        b = datetime.fromisoformat(w["completed_at"][:19]) if w["completed_at"] else now
        longest = max(longest, _hours(a, b) / 24)
        downtime_h += _hours(max(a, p0), min(b, p1))
    fleet = db.one("SELECT COUNT(*) AS n FROM vehicles WHERE status <> 'Retired'")["n"]
    capacity_h = fleet * _hours(p0, min(p1, now) if p0 < now else p1)
    km = db.one("SELECT COALESCE(SUM(distance_km), 0) AS km FROM dispatches WHERE status='Completed' AND date BETWEEN ? AND ?",
                (start, end))["km"]
    cost = sum((w["labour_cost"] or 0) + (w["parts_cost"] or 0) for w in done)
    today = date.today().isoformat()
    open_now = [w for w in rows if w["status"] in OPEN]
    return {
        "Jobs opened": len(opened), "Jobs done": len(done), "Open now": len(open_now),
        "Overdue now": sum(1 for w in open_now if w["due_date"] and w["due_date"] < today),
        "Jobs done on time %": div(sum(1 for w in dated if w["completed_at"][:10] <= w["due_date"]), len(dated)) * 100,
        "Services on time %": div(sum(1 for w in services if w["completed_at"][:10] <= w["due_date"]),
                                  len(services)) * 100,
        "Average days to close": div(sum((parse_date(w["completed_at"][:10]) - parse_date(w["opened_at"][:10])).days
                                         for w in done), len(done)),
        "Longest off-road days": round(longest, 1),
        "Downtime days": round(downtime_h / 24, 1),
        "Fleet availability %": (1 - div(downtime_h, capacity_h)) * 100 if capacity_h else 100.0,
        "Workshop cost": round(cost, 2), "Workshop cost per km": div(cost, km),
    }


# KPI shown against each target, and whether higher is better
TARGET_KPI = {"wo_target_on_time_pct": ("Jobs done on time %", True),
              "wo_target_service_on_time_pct": ("Services on time %", True),
              "wo_target_max_days": ("Longest off-road days", False),
              "wo_target_availability_pct": ("Fleet availability %", True),
              "wo_target_cost_per_km": ("Workshop cost per km", False)}


def scorecard(db: Database, start: str, end: str) -> list[Row]:
    """Each target with the actual figure and Met / Missed."""
    k, t = kpis(db, start, end), targets(db)
    out = []
    for key, (label, _default, unit) in WO_TARGETS.items():
        kpi, higher = TARGET_KPI[key]
        actual, target = k[kpi], t[key]
        met = actual >= target if higher else actual <= target
        out.append({"Target": label, "KPI": kpi, "Actual": round(actual, 2), "Target value": target, "Unit": unit,
                    "Status": "Met" if met else "Missed"})
    return out
