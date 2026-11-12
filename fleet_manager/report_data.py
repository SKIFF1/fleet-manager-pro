from typing import Callable, Sequence

from .analytics import Analytics
from .config import FUEL_DEVIATION_PCT, MILEAGE_VARIANCE_PCT
from .database import Row, div

# ───────────────────────────── reports ─────────────────────────────
ReportFn = Callable[[Analytics, str, str, "int | None"], list[Row]]


def _pick(rows: list[Row], keys: Sequence[str]) -> list[Row]:
    return [{k: r[k] for k in keys} for r in rows]


def r_kpi(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return _pick(a.vehicle_kpis(s, e, vid), (
        "Vehicle", "Trips", "Distance km", "GPS km", "Tonnes", "Kg delivered / km", "Load factor %", "Utilisation %",
        "Fuel L", "km/L", "L/100km", "km/L vs fleet %", "Total cost", "Revenue", "Margin", "Margin %",
        "Cost/km", "Cost/tonne", "Cost/kg", "Revenue/km", "Compliance flags"))


def r_matrix(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    k = a.vehicle_kpis(s, e, vid)
    return [{"KPI": key, **{r["Vehicle"]: r[key] for r in k}} for key in k[0] if key != "Vehicle"] if k else []


def r_costing(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return _pick(a.vehicle_kpis(s, e, vid), (
        "Vehicle", "Fuel cost", "Maintenance", "Driver cost", "Toll", "Other", "Total cost", "Distance km",
        "Cost/km", "Cost/tonne-km", "Cost/kg", "Revenue", "Margin", "Margin %"))


def r_fuel(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    rows = a.db.q(
        """SELECT * FROM (
             SELECT f.date AS date, v.reg AS reg, f.vehicle_id AS vid, f.station AS station, f.litres AS litres,
                    f.cost AS cost, f.odometer AS odo,
                    f.odometer - LAG(f.odometer) OVER (PARTITION BY f.vehicle_id ORDER BY f.odometer) AS km
             FROM fuel_logs f JOIN vehicles v ON v.id = f.vehicle_id)
           AS fills WHERE date BETWEEN ? AND ? AND (? IS NULL OR vid = ?) ORDER BY date, reg""", (s, e, vid, vid))
    return [{"Date": r["date"], "Vehicle": r["reg"], "Station": r["station"], "Litres": r["litres"], "Cost": r["cost"],
             "Price/L": div(r["cost"], r["litres"]), "Odometer": r["odo"], "km since last fill": r["km"] or 0.0,
             "km/L": div(r["km"] or 0.0, r["litres"])} for r in rows]


def r_mileage(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    out = []
    for k in a.vehicle_kpis(s, e, vid):
        odo = a.db.q("SELECT odometer FROM vehicles WHERE reg=?", (k["Vehicle"],))[0]["odometer"]
        var = k["GPS km"] - k["Distance km"]
        pct = div(var, k["Distance km"]) * 100
        out.append({"Vehicle": k["Vehicle"], "Odometer": odo, "Dispatch km": k["Distance km"], "GPS km": k["GPS km"],
                    "Variance km": var, "Variance %": pct,
                    "Flag": "CHECK" if k["GPS km"] > 0 and abs(pct) > MILEAGE_VARIANCE_PCT else ""})
    return out


def r_dispatch(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    out = []
    for d in a.dispatch_rows(s, e, vid):
        c = a.costing(d)
        out.append({"Ref": d["ref"], "Date": d["date"], "Vehicle": d["reg"], "Driver": d["driver"],
                    "Route": f"{d['origin']} > {d['destination']}", "Product line": d["product_line"],
                    "Tonnes": d["tonnage"], "km": d["distance_km"], "Revenue": d["revenue"],
                    "Fuel (est)": c["fuel"], "Driver cost": d["driver_cost"], "Toll": d["toll_cost"],
                    "Other": d["other_cost"], "Maint (alloc)": c["maint"], "Total cost": c["total"],
                    "Margin": c["margin"], "Margin %": c["margin_pct"], "Cost/km": c["cost_km"],
                    "Status": d["status"], "Flags": "; ".join(a.issues(d))})
    return out


def r_pre_dispatch(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return a.db.q(
        """SELECT d.ref AS "Dispatch ref", d.date AS Date, v.reg AS Vehicle, dr.name AS Driver,
                  c.category AS Category, c.item AS "Check item", c.status AS Result, c.checked_by AS "Checked by",
                  c.checked_at AS "Updated", c.notes AS Notes
           FROM dispatch_checks c
           JOIN dispatches d ON d.id=c.dispatch_id
           JOIN vehicles v ON v.id=d.vehicle_id
           JOIN drivers dr ON dr.id=d.driver_id
           WHERE d.date BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id=?)
           ORDER BY d.date DESC, d.ref, c.id""",
        (s, e, vid, vid),
    )


def _group(a: Analytics, s: str, e: str, vid: int | None, label: str, keyfn: Callable[[Row], str]) -> list[Row]:
    groups: dict[str, Row] = {}
    for d in a.dispatch_rows(s, e, vid):
        if d["status"] == "Cancelled":
            continue
        c = a.costing(d)
        g = groups.setdefault(keyfn(d), {label: keyfn(d), "Trips": 0, "Tonnes": 0.0, "Distance km": 0.0,
                                         "Revenue": 0.0, "Total cost": 0.0, "Flags": 0})
        g["Trips"] += 1
        g["Tonnes"] += d["tonnage"]
        g["Distance km"] += d["distance_km"]
        g["Revenue"] += d["revenue"]
        g["Total cost"] += c["total"]
        g["Flags"] += len(a.issues(d))
    for g in groups.values():
        g["Margin"] = g["Revenue"] - g["Total cost"]
        g["Margin %"] = div(g["Margin"], g["Revenue"]) * 100
        g["Cost/tonne"] = div(g["Total cost"], g["Tonnes"])
        g["Cost/kg"] = div(g["Total cost"], g["Tonnes"] * 1000.0)
        g["Revenue/tonne"] = div(g["Revenue"], g["Tonnes"])
    return sorted(groups.values(), key=lambda g: g[label])


def r_product(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return _group(a, s, e, vid, "Product line", lambda d: d["product_line"] or "Unspecified")


def r_driver(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return _group(a, s, e, vid, "Driver", lambda d: d["driver"])


def r_compliance(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    out: list[Row] = []
    for d in a.dispatch_rows(s, e, vid):
        for msg in a.issues(d):
            out.append({"Type": "Dispatch", "Reference": d["ref"], "Date": d["date"], "Vehicle": d["reg"],
                        "Driver": d["driver"], "Issue": msg})
    for k in a.vehicle_kpis(s, e, vid):
        if k["km/L vs fleet %"] < -FUEL_DEVIATION_PCT:
            out.append({"Type": "Fuel", "Reference": k["Vehicle"], "Date": e, "Vehicle": k["Vehicle"], "Driver": "",
                        "Issue": f"Fuel economy {abs(k['km/L vs fleet %']):.0f}% worse than fleet average"})
        pct = div(k["GPS km"] - k["Distance km"], k["Distance km"]) * 100
        if k["GPS km"] > 0 and abs(pct) > MILEAGE_VARIANCE_PCT:
            out.append({"Type": "Mileage", "Reference": k["Vehicle"], "Date": e, "Vehicle": k["Vehicle"], "Driver": "",
                        "Issue": f"GPS km differs from dispatch km by {pct:+.0f}%"})
    reg = a.db.one("SELECT reg FROM vehicles WHERE id=?", (vid,)) if vid else None
    for r in a.reminders():
        if r["Level"] == "OVERDUE" and (reg is None or r["Subject"] == reg["reg"]):
            out.append({"Type": "Reminder", "Reference": r["Subject"], "Date": r["Due"], "Vehicle": r["Subject"],
                        "Driver": "", "Issue": f"{r['Reminder']} overdue"})
    return out


def r_service(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return [{"Date": r["date"], "Vehicle": r["reg"], "Odometer": r["odometer"], "Description": r["description"],
             "Cost": r["cost"]} for r in a.db.q(
        """SELECT s.*, v.reg AS reg FROM service_logs s JOIN vehicles v ON v.id = s.vehicle_id
           WHERE s.date BETWEEN ? AND ? AND (? IS NULL OR s.vehicle_id = ?) ORDER BY s.date""", (s, e, vid, vid))]


def r_reminders(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return a.reminders()


from .analysis import ANALYSIS_REPORTS  # noqa: E402  (analysis needs nothing from this module)

REPORTS: dict[str, ReportFn] = {
    **ANALYSIS_REPORTS,
    "Vehicle KPI summary": r_kpi,
    "Vehicle KPI matrix (KPI x vehicle)": r_matrix,
    "Costing per vehicle": r_costing,
    "Fuel report": r_fuel,
    "Mileage reconciliation (odometer / dispatch / GPS)": r_mileage,
    "Dispatch register (tonnage, costing, flags)": r_dispatch,
    "Pre-dispatch checklist results": r_pre_dispatch,
    "Product line performance": r_product,
    "Driver performance": r_driver,
    "Compliance exceptions": r_compliance,
    "Service history": r_service,
    "Service & document reminders": r_reminders,
}
