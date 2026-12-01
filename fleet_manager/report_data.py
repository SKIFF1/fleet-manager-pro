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
        out.append({"Ref": d["ref"], "Date": d["date"], "Horse / truck code": d["horse_code"] or "",
                    "Vehicle": d["reg"], "Trailer code": d["trailer_code"] or "", "Trailer plate": d["trailer_plate"] or "",
                    "Driver": d["driver"], "Co-driver": d["co_driver"] or "",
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


def r_planned_actual(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Every load line of the period: planned against actually loaded (recorded at Start trip)."""
    from .planning import variance
    out = []
    for r in a.db.q(
            """SELECT d.date, d.ref, v.reg, v.asset_code, dr.name AS driver, d.requested_by, d.order_ref, d.status,
                      d.loaded_at, t.asset_code AS trailer_code, t.plate AS trailer_plate, co.name AS co_driver,
                      l.product, l.unit, l.quantity, l.weight_t, l.loaded_qty, l.loaded_weight_t
               FROM dispatch_lines l JOIN dispatches d ON d.id=l.dispatch_id
               JOIN vehicles v ON v.id=d.vehicle_id JOIN drivers dr ON dr.id=d.driver_id
               LEFT JOIN trailers t ON t.id=d.trailer_id LEFT JOIN drivers co ON co.id=d.co_driver_id
               WHERE d.date BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id=?) AND d.status <> 'Cancelled'
               ORDER BY d.date, d.ref, l.line_no""", (s, e, vid, vid)):
        recorded = r["loaded_at"] is not None
        diff, pct, flag = variance(r["quantity"], r["loaded_qty"]) if recorded else (0.0, 0.0, "")
        out.append({"Date": r["date"], "Ref": r["ref"], "Horse / truck code": r["asset_code"] or "",
                    "Vehicle": r["reg"], "Trailer code": r["trailer_code"] or "", "Trailer plate": r["trailer_plate"] or "",
                    "Driver": r["driver"], "Co-driver": r["co_driver"] or "", "Requested by": r["requested_by"] or "", "Order ref": r["order_ref"] or "",
                    "Product": r["product"], "Unit": r["unit"], "Planned qty": r["quantity"] or 0.0,
                    "Loaded qty": (r["loaded_qty"] if r["loaded_qty"] is not None else r["quantity"] or 0.0)
                    if recorded else None,
                    "Variance qty": diff if recorded else None, "Variance %": pct if recorded else None,
                    "Planned t": r["weight_t"] or 0.0,
                    "Loaded t": (r["loaded_weight_t"] if r["loaded_weight_t"] is not None else r["weight_t"] or 0.0)
                    if recorded else None,
                    "Flag": flag if recorded else ("NOT LOADED YET" if r["status"] == "Planned" else "NOT RECORDED")})
    return out


def r_demand(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Where the demand comes from: dispatches, tonnes and delivery against the required date per requester."""
    groups: dict[tuple[str, str], Row] = {}
    for d in a.db.q(
            """SELECT demand_type, requested_by, status, tonnage, loaded_t, required_date, completed_at
               FROM dispatches WHERE date BETWEEN ? AND ? AND (? IS NULL OR vehicle_id=?) AND status <> 'Cancelled'""",
            (s, e, vid, vid)):
        key = (d["demand_type"] or "Not specified", d["requested_by"] or "Not specified")
        g = groups.setdefault(key, {"Demand type": key[0], "Requested by": key[1], "Dispatches": 0, "Open": 0,
                                    "Completed": 0, "Planned t": 0.0, "Loaded t": 0.0, "With required date": 0,
                                    "On time": 0, "Late": 0})
        g["Dispatches"] += 1
        g["Open"] += d["status"] in ("Planned", "In transit")
        g["Completed"] += d["status"] == "Completed"
        g["Planned t"] += d["tonnage"] or 0.0
        g["Loaded t"] += d["loaded_t"] if d["loaded_t"] is not None else 0.0
        if d["required_date"] and d["status"] == "Completed" and d["completed_at"]:
            g["With required date"] += 1
            on_time = d["completed_at"][:10] <= d["required_date"]
            g["On time"] += on_time
            g["Late"] += not on_time
    for g in groups.values():
        g["On time %"] = div(g["On time"], g["With required date"]) * 100
    return sorted(groups.values(), key=lambda g: (-g["Planned t"], g["Requested by"]))


def r_work_orders(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Work orders opened or closed in the period (and every job still open)."""
    from .workshop import OPEN, orders
    out = []
    for w in orders(a.db, None, vid):
        closed = (w["completed_at"] or "")[:10]
        if not (s <= w["opened_at"][:10] <= e or (closed and s <= closed <= e) or w["status"] in OPEN):
            continue
        out.append({"Ref": w["ref"], "Vehicle": w["reg"], "Type": w["kind"], "Job": w["title"],
                    "Priority": w["priority"], "Status": "OVERDUE" if w["overdue"] else w["status"],
                    "Opened": w["opened_at"][:10], "Due": w["due_date"] or "", "Completed": closed,
                    "Days open": w["days_open"], "On time": ("Yes" if closed <= (w["due_date"] or closed) else "No")
                    if closed and w["status"] == "Done" else "", "Off road": "Yes" if w["off_road"] else "",
                    "Workshop": w["workshop"] or "", "Labour": w["labour_cost"] or 0.0, "Parts": w["parts_cost"] or 0.0,
                    "Total cost": w["cost"], "Source": w["source"]})
    return out


def r_couplings(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Every trailer couple / uncouple / swap in the period (and couplings still in place)."""
    from .assets import coupling_history
    out = []
    for c in coupling_history(a.db, vehicle_id=vid):
        if not (s <= c["coupled_at"][:10] <= e or (c["uncoupled_at"] or "9999")[:10] >= s >= c["coupled_at"][:10]):
            continue
        out.append({"Trailer code": c["trailer_code"], "Trailer plate": c["trailer_plate"],
                    "Horse code": c["horse_code"], "Horse plate": c["horse_plate"], "Coupled": c["coupled_at"][:16],
                    "Uncoupled": (c["uncoupled_at"] or "")[:16] or "still coupled", "Dispatch": c["dispatch_ref"] or "",
                    "Reason": c["reason"] or "", "By": c["coupled_by"] or ""})
    return out


def _vault_rows(a: Analytics, owner_types: tuple[str, ...], status: str | None) -> list[Row]:
    from .vault import OWNERS, records
    out = []
    for r in records(a.db, status):
        if r["owner_type"] not in owner_types:
            continue
        state = {"EXPIRING_SOON": "EXPIRING SOON", "EXPIRED": "EXPIRED", "VALID": "Valid", "NO_EXPIRY": "No expiry",
                 "EXPIRED_ARCHIVED": "Archived"}.get(r["state"], r["state"])
        out.append({"Owner type": OWNERS[r["owner_type"]][1], "Owner": r["owner"], "Document": r["label"],
                    "Code": r["doc_code"], "Number": r["document_number"], "Issued": r["issue_date"] or "",
                    "Expires": r["expiry_date"] or "", "Days left": r["days_left"], "State": state,
                    "Version": r["version"], "Capture": f"{r['capture_device']} {r['capture_mode']}",
                    "Added by": r["created_by"] or "", "Added": (r["created_at"] or "")[:16],
                    "Archived": (r["archived_at"] or "")[:16], "Archived by": r["archived_by"] or "",
                    "SHA-256": r["sha256_hash"] or ""})
    return sorted(out, key=lambda r: (r["Days left"] is None, r["Days left"] or 0))


def r_asset_docs(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Active truck / horse and trailer documents with days left (whole fleet)."""
    return _vault_rows(a, ("vehicle", "trailer"), "ACTIVE")


def r_driver_docs(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    return _vault_rows(a, ("driver",), "ACTIVE")


def r_archive(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Every superseded version (EXPIRED_ARCHIVED), with who archived it."""
    return _vault_rows(a, ("vehicle", "trailer", "driver"), "EXPIRED_ARCHIVED")


def r_holds(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Owners on DOCUMENT_HOLD / EVALUATION_OVERDUE now, and missing required documents."""
    from .vault import OWNERS, missing, owner_name, owners
    out = []
    for t in OWNERS:
        for o in owners(a.db, t):
            gaps = missing(a.db, t, o["id"])
            if o["doc_hold"] or gaps:
                out.append({"Owner type": OWNERS[t][1], "Owner": owner_name(a.db, t, o["id"]),
                            "Hold": "ON HOLD" if o["doc_hold"] else "OK", "Reason": o["doc_hold"] or "",
                            "Missing required documents": ", ".join(gaps)})
    return out


def r_substitutions(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Released trips: planned against actual horse, trailer, driver and co-driver, with the reason code."""
    from .assets import unit_label
    rows = a.db.q("""SELECT d.ref, d.date, d.released_at, d.gate_pass_no, d.substitution_reason, d.substitution_note,
                            pv.asset_code AS pv_code, pv.reg AS pv_reg, av.asset_code AS av_code, av.reg AS av_reg,
                            pt.asset_code AS pt_code, pt.plate AS pt_plate, atr.asset_code AS at_code, atr.plate AS at_plate,
                            pd.name AS pd, ad.name AS ad, pc.name AS pc, ac.name AS ac
                     FROM dispatches d
                     LEFT JOIN vehicles pv ON pv.id = d.planned_vehicle_id JOIN vehicles av ON av.id = d.vehicle_id
                     LEFT JOIN trailers pt ON pt.id = d.planned_trailer_id LEFT JOIN trailers atr ON atr.id = d.trailer_id
                     LEFT JOIN drivers pd ON pd.id = d.planned_driver_id JOIN drivers ad ON ad.id = d.driver_id
                     LEFT JOIN drivers pc ON pc.id = d.planned_co_driver_id LEFT JOIN drivers ac ON ac.id = d.co_driver_id
                     WHERE d.released_at IS NOT NULL AND d.date BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id = ?)
                     ORDER BY d.date, d.ref""", (s, e, vid, vid))
    out = []
    for r in rows:
        pairs = {"Horse / truck": (unit_label(r["pv_code"], r["pv_reg"]), unit_label(r["av_code"], r["av_reg"])),
                 "Trailer": (unit_label(r["pt_code"], r["pt_plate"]), unit_label(r["at_code"], r["at_plate"])),
                 "Driver": (r["pd"] or "", r["ad"] or ""), "Co-driver": (r["pc"] or "", r["ac"] or "")}
        changed = [k for k, (p, x) in pairs.items() if p != x]
        row = {"Ref": r["ref"], "Date": r["date"], "Gate pass": r["gate_pass_no"] or "",
               "Released": (r["released_at"] or "")[:16]}
        for k, (p, x) in pairs.items():
            row[f"Planned {k.lower()}"], row[f"Actual {k.lower()}"] = p, x
        row.update({"Substituted": ", ".join(changed) or "none", "Reason code": r["substitution_reason"] or "",
                    "Note": r["substitution_note"] or "", "Flag": "SUBSTITUTION" if changed else ""})
        out.append(row)
    return out


def r_rechecks(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Every gate recheck run: the 6 checks with PASS / FAIL, who and when."""
    return [{"Ref": r["ref"], "Run": r["run_no"], "Stage": r["stage"], "When": (r["checked_at"] or "")[:16],
             "By": r["checked_by"], "#": r["check_no"], "Check": r["check_name"], "Result": r["result"],
             "Detail": r["detail"]}
            for r in a.db.q("""SELECT v.*, d.ref FROM dispatch_verifications v JOIN dispatches d ON d.id = v.dispatch_id
                               WHERE substr(v.checked_at, 1, 10) BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id = ?)
                               ORDER BY v.checked_at, d.ref, v.run_no, v.check_no""", (s, e, vid, vid))]


def r_trip_variance(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Planned vs actual per trip: departure, transit time, distance, fuel, payload, driver split, custody."""
    from .trips import variance
    out = []
    for d in a.dispatch_rows(s, e, vid):
        if d["status"] not in ("In transit", "Completed"):
            continue
        sheet = a.db.one("SELECT * FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (d["id"],))
        v = variance(d, sheet)

        def r1(x: float | None) -> float | None:
            return None if x is None else round(x, 1)

        out.append({"Ref": d["ref"], "Date": d["date"], "Horse / truck code": d["horse_code"] or "",
                    "Vehicle": d["reg"], "Trailer code": d["trailer_code"] or "", "Driver": d["driver"],
                    "Co-driver": d["co_driver"] or "", "Route": d["route_name"] or f"{d['origin']} > {d['destination']}",
                    "State": d["trip_state"] or d["status"],
                    "Departure delay min": r1(v["departure_delay_min"]),
                    "On-time departure": "" if v["on_time_departure"] is None else ("Yes" if v["on_time_departure"] else "No"),
                    "Planned transit h": r1(v["planned_transit_h"]), "Actual transit h": r1(v["actual_transit_h"]),
                    "Transit var %": r1(v["transit_var_pct"]), "Planned km": r1(v["planned_km"]),
                    "Actual km": r1(v["actual_km"]), "Distance var %": r1(v["distance_var_pct"]),
                    "Planned fuel L": r1(v["planned_fuel_l"]), "Actual fuel L": r1(v["actual_fuel_l"]),
                    "Fuel var %": r1(v["fuel_var_pct"]), "L/100km": r1(v["l_per_100km"]),
                    "Planned t": v["planned_t"], "Actual t": v["actual_t"], "Payload var %": r1(v["payload_var_pct"]),
                    "Driver km": (sheet or {}).get("primary_driver_km"), "Co-driver km": (sheet or {}).get("co_driver_km"),
                    "Keys returned": "Yes" if (sheet or {}).get("keys_returned") else "",
                    "Pouch returned": "Yes" if (sheet or {}).get("pouch_returned_to_safe") else "",
                    "Logbook verified": "Yes" if (sheet or {}).get("logbook_verified") else ""})
    return out


def r_incidents(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """Accidents (with the 24-hour report status), breakdowns, delays and GPS alerts of the period."""
    from datetime import datetime
    from .trips import gps_alerts
    out = []
    for ev in a.db.q("""SELECT e.*, d.ref, v.asset_code, v.reg, dr.name AS driver FROM trip_events e
                        JOIN dispatches d ON d.id = e.dispatch_id JOIN vehicles v ON v.id = d.vehicle_id
                        JOIN drivers dr ON dr.id = d.driver_id
                        WHERE e.event_type IN ('ACCIDENT', 'BREAKDOWN', 'DELAY', 'CHECKPOINT')
                          AND substr(e.at, 1, 10) BETWEEN ? AND ? AND (? IS NULL OR d.vehicle_id = ?)
                        ORDER BY e.at""", (s, e, vid, vid)):
        sla = ""
        if ev["event_type"] == "ACCIDENT":
            if ev["report_filed_at"]:
                sla = "Report on time" if ev["report_filed_at"] <= ev["report_due_at"] else "Report LATE"
            else:
                sla = "Report OVERDUE" if ev["report_due_at"] < datetime.now().strftime("%Y-%m-%d %H:%M:%S") else "Report due"
        out.append({"When": ev["at"][:16], "Type": ev["event_type"].replace("_", " ").title(), "Ref": ev["ref"],
                    "Horse / truck": f"{ev['asset_code'] or ''} {ev['reg']}".strip(), "Driver": ev["driver"],
                    "Where": ev["location"] or "", "Delay min": ev["delay_mins"] or None, "Details": ev["details"] or "",
                    "24 h report": sla, "Report due": (ev["report_due_at"] or "")[:16],
                    "Report filed": (ev["report_filed_at"] or "")[:16]})
    for d in a.dispatch_rows(s, e, vid):
        if d["status"] in ("In transit", "Completed"):
            for alert in gps_alerts(a.db, d):
                out.append({"When": (d["started_at"] or d["date"])[:16], "Type": "GPS alert", "Ref": d["ref"],
                            "Horse / truck": f"{d['horse_code'] or ''} {d['reg']}".strip(), "Driver": d["driver"],
                            "Where": "", "Delay min": None, "Details": alert, "24 h report": "", "Report due": "",
                            "Report filed": ""})
    return sorted(out, key=lambda r: r["When"])


def r_my_kpis(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    """The KPIs the signed-in user picked (Dashboard > Choose KPIs), against the previous period. Fleet-wide."""
    from .kpis import scorecard
    return scorecard(a.db, a, s, e)


def r_workshop_targets(a: Analytics, s: str, e: str, vid: int | None) -> list[Row]:
    from .workshop import scorecard
    return [{k: r[k] for k in ("Target", "Actual", "Target value", "Unit", "Status")} for r in scorecard(a.db, s, e)]


from .analysis import ANALYSIS_REPORTS  # noqa: E402  (analysis needs nothing from this module)

REPORTS: dict[str, ReportFn] = {
    **ANALYSIS_REPORTS,
    "KPI scorecard (my KPIs)": r_my_kpis,
    "Vehicle KPI summary": r_kpi,
    "Vehicle KPI matrix (KPI x vehicle)": r_matrix,
    "Costing per vehicle": r_costing,
    "Fuel report": r_fuel,
    "Mileage reconciliation (odometer / dispatch / GPS)": r_mileage,
    "Dispatch register (tonnage, costing, flags)": r_dispatch,
    "Planned vs actual loaded": r_planned_actual,
    "Demand by requester (where loads come from)": r_demand,
    "Trailer coupling history (swaps)": r_couplings,
    "Planned vs actual trips (variance)": r_trip_variance,
    "Incidents & violations": r_incidents,
    "Plan vs actual resources (substitutions)": r_substitutions,
    "Gate recheck results (6 checks)": r_rechecks,
    "Pre-dispatch checklist results": r_pre_dispatch,
    "Product line performance": r_product,
    "Driver performance": r_driver,
    "Compliance exceptions": r_compliance,
    "Service history": r_service,
    "Workshop work orders": r_work_orders,
    "Workshop targets scorecard": r_workshop_targets,
    "Service & document reminders": r_reminders,
    "Truck & trailer documents (vault)": r_asset_docs,
    "Driver compliance documents (vault)": r_driver_docs,
    "Expired document archive": r_archive,
    "Document holds and missing documents": r_holds,
}
