"""Management analysis: per-truck comparison, monthly trends and summary, driver behaviour per trip and per month.

Driver behaviour combines the GPS track (overspeeding against each truck's speed limit) with the paper trail of the
trip: checklist, release countersign, overload, proof of delivery, delivery outcome, mileage and fuel economy.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterator

from .analytics import Analytics
from .config import DEFAULT_SPEED_LIMIT, FUEL_DEVIATION_PCT, MILEAGE_VARIANCE_PCT
from .database import Row, div

OVERSPEED_GRACE_KMH = 5  # readings up to limit + 5 km/h are not counted (GPS noise)
TOTAL_CHECKS = 21
# score: 100 minus penalties, never below 0
PENALTY = {"overspeed": 8, "major": 10, "minor": 5}
MAX_GAP_MIN = 15  # a fast reading counts until the next reading, at most this long (tracker gaps)


def months(start: str, end: str) -> Iterator[tuple[str, str, str]]:
    """(label 'YYYY-MM', first day, last day) for each calendar month touching [start, end], clipped to it."""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    cur = s.replace(day=1)
    while cur <= e:
        nxt = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield cur.strftime("%Y-%m"), max(cur, s).isoformat(), min(nxt - timedelta(days=1), e).isoformat()
        cur = nxt


def _window(d: Row) -> tuple[str, str]:
    """GPS window of a trip: started..completed, or the whole dispatch day when the times are missing."""
    start = d["started_at"] or f"{d['date']} 00:00:00"
    end = d["completed_at"] or (f"{d['date']} 23:59:59" if not d["started_at"]
                                else datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return str(start).replace("T", " "), str(end).replace("T", " ")


def overspeed(a: Analytics, vid: int, start: str, end: str, limit: float) -> Row:
    """Overspeed events (a run of consecutive readings above the limit counts once), worst speed, minutes over."""
    pts = a.db.q("SELECT ts, speed FROM gps_points WHERE vehicle_id=? AND ts BETWEEN ? AND ? ORDER BY ts",
                 (vid, start, end))
    events, over, worst, minutes = 0, False, 0.0, 0.0
    for i, p in enumerate(pts):
        sp = float(p["speed"] or 0)
        worst = max(worst, sp)
        fast = sp > limit + OVERSPEED_GRACE_KMH
        if fast and not over:
            events += 1
        if fast:
            gap = MAX_GAP_MIN
            if i + 1 < len(pts):
                try:
                    gap = (datetime.fromisoformat(pts[i + 1]["ts"]) - datetime.fromisoformat(p["ts"])).total_seconds() / 60
                except ValueError:
                    pass
            minutes += min(max(gap, 0.0), MAX_GAP_MIN)
        over = fast
    return {"events": events, "max_speed": worst, "minutes_over": minutes, "points": len(pts)}


def trip_behaviour(a: Analytics, d: Row) -> Row:
    """One dispatch: overspeeding plus every non-compliance on record, and a 0-100 score."""
    v = a._veh(d["vehicle_id"]) or {}
    limit = float(v.get("speed_limit_kmh") or DEFAULT_SPEED_LIMIT)
    start, end = _window(d)
    sp = overspeed(a, d["vehicle_id"], start, end, limit) if d["status"] in ("In transit", "Completed") else \
        {"events": 0, "max_speed": 0.0, "minutes_over": 0.0, "points": 0}
    major: list[str] = []
    minor: list[str] = []
    checks = a.db.one("""SELECT SUM(CASE WHEN status IN ('Pass','N/A') THEN 1 ELSE 0 END) AS ok,
                                SUM(CASE WHEN status='Fail' THEN 1 ELSE 0 END) AS fails
                         FROM dispatch_checks WHERE dispatch_id=?""", (d["id"],)) or {}
    released = d["status"] in ("In transit", "Completed")
    if released:
        if int(checks.get("ok") or 0) < TOTAL_CHECKS:
            major.append(f"Left with checklist incomplete ({int(checks.get('ok') or 0)}/{TOTAL_CHECKS})")
        h = a.db.one("SELECT acknowledged FROM dispatch_handover WHERE dispatch_id=?", (d["id"],))
        if not (h and h["acknowledged"]):
            major.append("No driver countersign")
    if int(checks.get("fails") or 0):
        minor.append(f"{int(checks['fails'])} checklist defect(s)")
    cap = float(v.get("capacity_t") or 0)
    if cap and float(d["tonnage"] or 0) > cap:
        major.append(f"Overloaded {float(d['tonnage']):.1f} t on {cap:.1f} t")
    if d["status"] == "Completed":
        pod = a.db.one("""SELECT 1 AS x FROM documents WHERE entity_type='dispatch' AND entity_id=?
                          AND doc_type='Delivery note / POD'""", (d["id"],))
        if not pod:
            minor.append("No proof of delivery")
        stops = a.db.q("SELECT status FROM dispatch_stops WHERE dispatch_id=?", (d["id"],))
        failed = sum(1 for s in stops if s["status"] == "Failed")
        partial = sum(1 for s in stops if s["status"] == "Partial")
        if failed:
            major.append(f"{failed} failed delivery(ies)")
        if partial:
            minor.append(f"{partial} partial delivery(ies)")
        sheet = a.db.one("""SELECT variance_pct, gps_km, fuel_litres, start_odometer, end_odometer FROM trip_sheets
                            WHERE dispatch_id=? ORDER BY id DESC LIMIT 1""", (d["id"],))
        if sheet and sheet["gps_km"] and abs(float(sheet["variance_pct"] or 0)) > MILEAGE_VARIANCE_PCT:
            minor.append(f"Mileage variance {float(sheet['variance_pct']):+.0f}% vs GPS")
        if sheet and sheet["fuel_litres"]:
            km = float(sheet["end_odometer"] or 0) - float(sheet["start_odometer"] or 0)
            trip_kmpl, avg = div(km, sheet["fuel_litres"]), a.fuel_stats(d["vehicle_id"])[0]
            if avg and trip_kmpl and (trip_kmpl / avg - 1) * 100 < -FUEL_DEVIATION_PCT:
                minor.append(f"Fuel economy {trip_kmpl:.2f} km/L vs truck average {avg:.2f}")
    score = max(0, 100 - PENALTY["overspeed"] * sp["events"] - PENALTY["major"] * len(major)
                - PENALTY["minor"] * len(minor))
    return {"limit": limit, **sp, "major": major, "minor": minor, "score": score}


def _rating(score: float) -> str:
    return "Good" if score >= 90 else "Watch" if score >= 75 else "Poor"


# ───────────────────────────── reports (same signature as report_data.REPORTS) ─────────────────────────────
def r_truck_analysis(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Per truck: loads, expenses by type, fuel, and how each compares with the fleet average."""
    rows = a.vehicle_kpis(s, e, vid)
    fleet = a.vehicle_kpis(s, e, None) if vid else rows
    active = [k for k in fleet if k["Trips"]]
    avg_cost_km = div(sum(k["Total cost"] for k in active), sum(k["Distance km"] for k in active))
    avg_kmpl = div(sum(k["Distance km"] for k in active), sum(k["Fuel L"] for k in active))
    ranked = sorted(rows, key=lambda k: -k["Margin"])
    rank = {k["Vehicle"]: i + 1 for i, k in enumerate(ranked)}
    out = []
    for k in rows:
        out.append({
            "Vehicle": k["Vehicle"], "Trips": k["Trips"], "Loads (t)": k["Tonnes"], "Tonne-km": k["Tonne-km"],
            "Distance km": k["Distance km"], "Load factor %": k["Load factor %"], "Utilisation %": k["Utilisation %"],
            "Fuel L": k["Fuel L"], "km/L": k["km/L"], "km/L vs fleet %": (div(k["km/L"], avg_kmpl) - 1) * 100
            if k["km/L"] and avg_kmpl else 0.0,
            "Fuel cost": k["Fuel cost"], "Maintenance": k["Maintenance"], "Driver cost": k["Driver cost"],
            "Tolls": k["Toll"], "Other": k["Other"], "Total expenses": k["Total cost"],
            "Fuel % of expenses": div(k["Fuel cost"], k["Total cost"]) * 100,
            "Revenue": k["Revenue"], "Margin": k["Margin"], "Margin %": k["Margin %"], "Cost/km": k["Cost/km"],
            "Cost/kg": k["Cost/kg"],
            "Cost/km vs fleet %": (div(k["Cost/km"], avg_cost_km) - 1) * 100 if k["Cost/km"] and avg_cost_km else 0.0,
            "Rank (margin)": rank[k["Vehicle"]], "Compliance flags": k["Compliance flags"],
        })
    return out


def r_monthly_trend(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Month by truck: how loads, fuel, expenses and margin move over time."""
    out = []
    for label, ms, me in months(s, e):
        a.reset()
        for k in a.vehicle_kpis(ms, me, vid):
            if not k["Trips"] and not k["Fuel L"] and not k["Maintenance"]:
                continue  # truck idle that month: no row
            out.append({"Month": label, "Vehicle": k["Vehicle"], "Trips": k["Trips"], "Distance km": k["Distance km"],
                        "Loads (t)": k["Tonnes"], "Fuel L": k["Fuel L"], "km/L": k["km/L"],
                        "Fuel cost": k["Fuel cost"], "Maintenance": k["Maintenance"],
                        "Other costs": k["Driver cost"] + k["Toll"] + k["Other"], "Total expenses": k["Total cost"],
                        "Revenue": k["Revenue"], "Margin": k["Margin"], "Margin %": k["Margin %"],
                        "Cost/km": k["Cost/km"], "Cost/kg": k["Cost/kg"]})
    return out


def _dispatches(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return [d for d in a.dispatch_rows(s, e, vid) if d["status"] != "Cancelled"]


def r_monthly_summary(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """One row per month for the whole fleet (or one truck): operations, money, fuel, behaviour, compliance."""
    out = []
    for label, ms, me in months(s, e):
        a.reset()
        ks = a.vehicle_kpis(ms, me, vid)
        ds = _dispatches(a, ms, me, vid)
        beh = [trip_behaviour(a, d) for d in ds]
        stops = a.db.q("""SELECT s.status FROM dispatch_stops s JOIN dispatches d ON d.id=s.dispatch_id
                           WHERE d.date BETWEEN ? AND ? AND d.status='Completed' AND (? IS NULL OR d.vehicle_id=?)""",
                       (ms, me, vid, vid))
        km, fuel = sum(k["Distance km"] for k in ks), sum(k["Fuel L"] for k in ks)
        rev, cost = sum(k["Revenue"] for k in ks), sum(k["Total cost"] for k in ks)
        delivered = sum(1 for x in stops if x["status"] == "Delivered")
        out.append({
            "Month": label, "Trips": len(ds), "Completed": sum(1 for d in ds if d["status"] == "Completed"),
            "Distance km": km, "Loads (t)": sum(k["Tonnes"] for k in ks), "Deliveries": len(stops),
            "Delivered in full %": div(delivered, len(stops)) * 100, "Fuel L": fuel, "km/L": div(km, fuel),
            "Fuel cost": sum(k["Fuel cost"] for k in ks), "Maintenance": sum(k["Maintenance"] for k in ks),
            "Total expenses": cost, "Revenue": rev, "Margin": rev - cost, "Margin %": div(rev - cost, rev) * 100,
            "Cost/km": div(cost, km), "Cost/kg": div(cost, sum(k["Tonnes"] for k in ks) * 1000.0),
            "Overspeed events": sum(b["events"] for b in beh),
            "Non-compliance": sum(len(b["major"]) + len(b["minor"]) for b in beh),
            "Avg driver score": div(sum(b["score"] for b in beh), len(beh)) if beh else 0.0,
        })
    return out


def r_driver_trips(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Driver behaviour per trip: overspeeding and non-compliance, with a score."""
    out = []
    for d in _dispatches(a, s, e, vid):
        if d["status"] == "Planned":
            continue
        b = trip_behaviour(a, d)
        out.append({"Date": d["date"], "Ref": d["ref"], "Driver": d["driver"], "Vehicle": d["reg"],
                    "Status": d["status"], "km": d["distance_km"], "Limit km/h": b["limit"],
                    "Overspeed events": b["events"], "Max speed": b["max_speed"],
                    "Minutes over limit": b["minutes_over"], "Major issues": len(b["major"]),
                    "Minor issues": len(b["minor"]), "Score": b["score"], "Rating": _rating(b["score"]),
                    "Details": "; ".join(b["major"] + b["minor"]) or ("No GPS data" if not b["points"] else "")})
    return out


def r_driver_monthly(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Per driver per month: trips, distance, overspeeding per 100 km, non-compliance, average score."""
    out = []
    for label, ms, me in months(s, e):
        a.reset()
        per: dict[str, Row] = {}
        for d in _dispatches(a, ms, me, vid):
            if d["status"] == "Planned":
                continue
            b = trip_behaviour(a, d)
            g = per.setdefault(d["driver"], {"Month": label, "Driver": d["driver"], "Trips": 0, "Distance km": 0.0,
                                             "Overspeed events": 0, "Max speed": 0.0, "Major issues": 0,
                                             "Minor issues": 0, "_scores": []})
            g["Trips"] += 1
            g["Distance km"] += float(d["distance_km"] or 0)
            g["Overspeed events"] += b["events"]
            g["Max speed"] = max(g["Max speed"], b["max_speed"])
            g["Major issues"] += len(b["major"])
            g["Minor issues"] += len(b["minor"])
            g["_scores"].append(b["score"])
        for g in sorted(per.values(), key=lambda x: x["Driver"]):
            scores = g.pop("_scores")
            g["Overspeed per 100 km"] = div(g["Overspeed events"] * 100, g["Distance km"])
            g["Avg score"] = div(sum(scores), len(scores))
            g["Rating"] = _rating(g["Avg score"])
            out.append(g)
    return out


ANALYSIS_REPORTS = {
    "Truck analysis (loads, expenses, fuel, vs fleet)": r_truck_analysis,
    "Monthly trend per truck": r_monthly_trend,
    "Monthly summary": r_monthly_summary,
    "Driver behaviour per trip": r_driver_trips,
    "Driver behaviour per month": r_driver_monthly,
}
