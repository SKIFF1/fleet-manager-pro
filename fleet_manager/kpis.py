"""KPI catalogue (no Qt): every KPI the dashboard and the KPI scorecard can show, and each user's choice.

compute() works out every KPI for a period in one pass (one vehicle_kpis call, one workshop.kpis call and a few
queries), so showing 5 or 25 of them costs the same. A user's choice is kept in app_settings under
"kpis:<username>", in the order picked.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .config import CURRENCY, LOAD_VARIANCE_PCT
from .database import Database, Row, div


@dataclass(frozen=True)
class Kpi:
    key: str
    label: str
    group: str
    fmt: str  # int | num | pct | money | rate (money per unit, 2-4 decimals) | days
    higher_is_better: bool | None  # None: neither (a volume)
    hint: str = ""


GROUPS = ("Dispatch", "Loading & demand", "Fleet", "Fuel", "Cost", "Workshop", "Compliance")
CATALOGUE: tuple[Kpi, ...] = (
    Kpi("dispatches", "Dispatches", "Dispatch", "int", None, "planned, started and completed"),
    Kpi("completed", "Trips completed", "Dispatch", "int", True),
    Kpi("open_now", "Open dispatches now", "Dispatch", "int", None, "planned + in transit"),
    Kpi("distance_km", "Distance (km)", "Dispatch", "num", None),
    Kpi("on_time_pct", "Delivered on time %", "Dispatch", "pct", True, "completed by the required date"),
    Kpi("in_full_pct", "Stops delivered in full %", "Dispatch", "pct", True),
    Kpi("tonnes_planned", "Tonnes planned", "Loading & demand", "num", None),
    Kpi("tonnes_loaded", "Tonnes loaded", "Loading & demand", "num", None, "recorded at Start trip"),
    Kpi("load_accuracy_pct", "Load accuracy %", "Loading & demand", "pct", True, "loaded vs planned"),
    Kpi("short_loads", "Short / over loads", "Loading & demand", "int", False, f"beyond ±{LOAD_VARIANCE_PCT:g}%"),
    Kpi("load_factor_pct", "Load factor %", "Loading & demand", "pct", True, "tonnes vs truck capacity"),
    Kpi("requesters", "Requesters served", "Loading & demand", "int", None, "customers, branches, departments"),
    Kpi("active_vehicles", "Active trucks", "Fleet", "int", True, "not in the workshop or retired"),
    Kpi("utilisation_pct", "Utilisation %", "Fleet", "pct", True, "days on a trip"),
    Kpi("availability_pct", "Fleet availability %", "Fleet", "pct", True, "not off the road"),
    Kpi("kg_per_km", "Kg delivered per km", "Fleet", "num", True),
    Kpi("km_per_l", "Fuel economy (km/L)", "Fuel", "num", True),
    Kpi("fuel_l", "Fuel used (L)", "Fuel", "num", None),
    Kpi("fuel_cost", "Fuel cost", "Fuel", "money", False),
    Kpi("fuel_no_pop", "Fuel fills without receipt", "Fuel", "int", False),
    Kpi("revenue", "Revenue", "Cost", "money", True),
    Kpi("total_cost", "Total cost", "Cost", "money", False),
    Kpi("margin_pct", "Margin %", "Cost", "pct", True),
    Kpi("cost_per_km", "Cost per km", "Cost", "rate", False),
    Kpi("cost_per_tonne", "Cost per tonne", "Cost", "rate", False),
    Kpi("wo_open", "Workshop jobs open", "Workshop", "int", False),
    Kpi("wo_overdue", "Workshop jobs overdue", "Workshop", "int", False),
    Kpi("wo_on_time_pct", "Workshop jobs on time %", "Workshop", "pct", True),
    Kpi("svc_on_time_pct", "Services on time %", "Workshop", "pct", True),
    Kpi("downtime_days", "Downtime (truck-days)", "Workshop", "days", False),
    Kpi("maint_per_km", "Maintenance cost per km", "Workshop", "rate", False),
    Kpi("compliance_flags", "Compliance flags", "Compliance", "int", False, "costing, load, checks"),
    Kpi("checks_complete_pct", "Trips released with full checklist %", "Compliance", "pct", True),
    Kpi("reminders_overdue", "Overdue reminders now", "Compliance", "int", False, "documents, services, training"),
)
BY_KEY = {k.key: k for k in CATALOGUE}
DEFAULT = ("dispatches", "tonnes_loaded", "on_time_pct", "load_accuracy_pct", "availability_pct", "km_per_l",
           "cost_per_km", "margin_pct", "wo_overdue", "reminders_overdue")


def selection(db: Database, username: str | None = None) -> list[str]:
    user = username or (db.user["username"] if db.user else "")
    raw = db.setting(f"kpis:{user}", "") if user else ""
    keys = [k for k in raw.split(",") if k in BY_KEY] if raw else []
    return keys or list(DEFAULT)


def set_selection(db: Database, keys: list[str], username: str | None = None) -> None:
    user = username or (db.user["username"] if db.user else "")
    if user:
        db.set_setting(f"kpis:{user}", ",".join(k for k in keys if k in BY_KEY))


def compute(db: Database, an: Any, start: str, end: str) -> dict[str, float]:
    """Every KPI in the catalogue for [start, end]; 'now' KPIs are as of today."""
    from . import workshop
    k = an.vehicle_kpis(start, end)
    trips = sum(r["Trips"] for r in k)
    km = sum(r["Distance km"] for r in k)
    tonnes = sum(r["Tonnes"] for r in k)
    litres = sum(r["Fuel L"] for r in k)
    rev, cost = sum(r["Revenue"] for r in k), sum(r["Total cost"] for r in k)
    maint = sum(r["Maintenance"] for r in k)
    d = db.q("""SELECT status, tonnage, loaded_t, loaded_at, required_date, completed_at, requested_by
                FROM dispatches WHERE date BETWEEN ? AND ? AND status <> 'Cancelled'""", (start, end))
    loaded = [x for x in d if x["loaded_at"] and x["loaded_t"] is not None]
    dated = [x for x in d if x["status"] == "Completed" and x["required_date"] and x["completed_at"]]
    stops = db.one("""SELECT COUNT(*) AS n, SUM(CASE WHEN s.status='Delivered' THEN 1 ELSE 0 END) AS ok
                      FROM dispatch_stops s JOIN dispatches d ON d.id=s.dispatch_id
                      WHERE d.date BETWEEN ? AND ? AND s.status IN ('Delivered', 'Partial', 'Failed')""", (start, end))
    started = db.q("""SELECT d.id, (SELECT COUNT(*) FROM dispatch_checks c WHERE c.dispatch_id=d.id
                                    AND c.status IN ('Pass', 'N/A')) AS ok,
                             (SELECT COUNT(*) FROM dispatch_checks c WHERE c.dispatch_id=d.id) AS n
                      FROM dispatches d WHERE d.date BETWEEN ? AND ? AND d.status IN ('In transit', 'Completed')""",
                   (start, end))
    no_pop = db.one("""SELECT COUNT(*) AS n FROM fuel_logs f WHERE f.date BETWEEN ? AND ? AND NOT EXISTS (
                       SELECT 1 FROM documents x WHERE x.entity_type='fuel' AND x.entity_id=f.id
                       AND x.doc_type='Fuel receipt (POP)')""", (start, end))["n"]
    w = workshop.kpis(db, start, end)
    vehicles = db.q("SELECT status FROM vehicles WHERE status <> 'Retired'")
    weighted_load = sum(r["Load factor %"] * r["Trips"] for r in k)
    return {
        "dispatches": len(d), "completed": sum(x["status"] == "Completed" for x in d),
        "open_now": db.one("SELECT COUNT(*) AS n FROM dispatches WHERE status IN ('Planned', 'In transit')")["n"],
        "distance_km": km,
        "on_time_pct": div(sum(x["completed_at"][:10] <= x["required_date"] for x in dated), len(dated)) * 100,
        "in_full_pct": div(stops["ok"] or 0, stops["n"]) * 100,
        "tonnes_planned": sum(x["tonnage"] or 0 for x in d),
        "tonnes_loaded": sum(x["loaded_t"] for x in loaded),
        "load_accuracy_pct": div(sum(x["loaded_t"] for x in loaded), sum(x["tonnage"] or 0 for x in loaded)) * 100,
        "short_loads": sum(abs(div(x["loaded_t"] - (x["tonnage"] or 0), x["tonnage"] or 0) * 100) > LOAD_VARIANCE_PCT
                           for x in loaded if x["tonnage"]),
        "load_factor_pct": div(weighted_load, trips),
        "requesters": len({x["requested_by"] for x in d if x["requested_by"]}),
        "active_vehicles": sum(v["status"] == "Active" for v in vehicles),
        "utilisation_pct": div(sum(r["Utilisation %"] for r in k), len(k)),
        "availability_pct": w["Fleet availability %"],
        "kg_per_km": div(tonnes * 1000.0, km),
        "km_per_l": div(km, litres), "fuel_l": litres, "fuel_cost": sum(r["Fuel cost"] for r in k),
        "fuel_no_pop": no_pop,
        "revenue": rev, "total_cost": cost, "margin_pct": div(rev - cost, rev) * 100,
        "cost_per_km": div(cost, km), "cost_per_tonne": div(cost, tonnes),
        "wo_open": w["Open now"], "wo_overdue": w["Overdue now"], "wo_on_time_pct": w["Jobs done on time %"],
        "svc_on_time_pct": w["Services on time %"], "downtime_days": w["Downtime days"],
        "maint_per_km": div(maint, km),
        "compliance_flags": sum(r["Compliance flags"] for r in k),
        "checks_complete_pct": div(sum(1 for x in started if x["n"] and x["ok"] >= x["n"]), len(started)) * 100,
        "reminders_overdue": sum(r["Level"] == "OVERDUE" for r in an.reminders()),
    }


NOW_KPIS = {"open_now", "active_vehicles", "wo_open", "wo_overdue", "reminders_overdue"}  # no previous period


def fmt(kpi: Kpi, value: float | None) -> str:
    if value is None:
        return "-"
    if kpi.fmt == "int":
        return f"{value:,.0f}"
    if kpi.fmt == "pct":
        return f"{value:.1f}%"
    if kpi.fmt == "money":
        return f"{CURRENCY}{value:,.0f}"
    if kpi.fmt == "rate":
        return f"{CURRENCY}{value:,.{2 if abs(value) >= 1 else 3}f}"
    if kpi.fmt == "days":
        return f"{value:,.1f} d"
    return f"{value:,.2f}" if abs(value) < 100 else f"{value:,.0f}"


def change(kpi: Kpi, now: float, before: float) -> tuple[str, str]:
    """('▲ 2.1 pts' / '▼ 12%', tone) against the previous period; tone ok / bad / idle."""
    if kpi.key in NOW_KPIS:
        return "", "idle"
    diff = now - before
    if abs(diff) < 1e-9:
        return "no change", "idle"
    arrow = "▲" if diff > 0 else "▼"
    text = (f"{arrow} {abs(diff):.1f} pts" if kpi.fmt == "pct"
            else f"{arrow} {abs(div(diff, before)) * 100:.0f}%" if before else f"{arrow} {fmt(kpi, abs(diff))}")
    good = None if kpi.higher_is_better is None else (diff > 0) == kpi.higher_is_better
    return text, "idle" if good is None else "ok" if good else "bad"


def previous_period(start: str, end: str) -> tuple[str, str]:
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    days = (e - s).days + 1
    return (s - timedelta(days=days)).isoformat(), (s - timedelta(days=1)).isoformat()


def scorecard(db: Database, an: Any, start: str, end: str, keys: list[str] | None = None) -> list[Row]:
    """The chosen KPIs with this period, the previous period and the change."""
    keys = keys or selection(db)
    now = compute(db, an, start, end)
    before = compute(db, an, *previous_period(start, end))
    out = []
    for key in keys:
        kpi = BY_KEY[key]
        text, tone = change(kpi, now[key], before[key])
        out.append({"Group": kpi.group, "KPI": kpi.label, "Value": round(now[key], 3),
                    "Previous period": None if key in NOW_KPIS else round(before[key], 3),
                    "Change": text, "Trend": {"ok": "Better", "bad": "Worse"}.get(tone, "")})
    return out
