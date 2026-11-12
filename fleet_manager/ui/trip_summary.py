"""One-page trip summary (PDF): trip details, KPIs, deliveries per customer, costing, checks and documents."""
from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any

from PySide6.QtCore import QSizeF
from PySide6.QtGui import QTextDocument

from ..analytics import Analytics
from ..config import CURRENCY
from ..database import Database, Row
from .printing import build_document

TOTAL_CHECKS_SQL = ("SELECT COUNT(*) AS n, SUM(CASE WHEN status='Fail' THEN 1 ELSE 0 END) AS fails, "
                    "SUM(CASE WHEN status != 'Not checked' THEN 1 ELSE 0 END) AS done FROM dispatch_checks "
                    "WHERE dispatch_id=?")
PAGE = QSizeF(703, 1032)  # A4 minus 12 mm margins, at 96 dpi (the layout unit of QTextDocument)


def _div(a: float, b: float) -> float:
    return a / b if b else 0.0


def _hours(start: str | None, end: str | None) -> float:
    try:
        return (datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start))).total_seconds() / 3600
    except (TypeError, ValueError):
        return 0.0


def trip_data(db: Database, an: Analytics, did: int) -> Row:
    """Everything the summary shows, as plain values (also used by tests)."""
    from .dispatch import TOTAL_CHECKS  # noqa: PLC0415 - avoid a circular import at module load
    d = db.one("""SELECT d.*, v.reg, v.model, v.capacity_t, dr.name AS driver, dr.phone AS driver_phone,
                         dr.licence_no FROM dispatches d JOIN vehicles v ON v.id=d.vehicle_id
                  JOIN drivers dr ON dr.id=d.driver_id WHERE d.id=?""", (did,))
    if d is None:
        raise ValueError(f"Dispatch {did} not found")
    lines = db.q("SELECT * FROM dispatch_lines WHERE dispatch_id=? ORDER BY stop_no, line_no, id", (did,))
    if not lines and d["tonnage"]:
        lines = [{"stop_no": 1, "product": d["product_line"], "description": "", "unit": "t",
                  "quantity": d["tonnage"], "weight_t": d["tonnage"], "delivered_qty": None}]
    stops = db.q("SELECT * FROM dispatch_stops WHERE dispatch_id=? ORDER BY stop_no", (did,))
    if not stops:  # dispatches from before delivery stops existed: one stop at the destination
        stops = [{"stop_no": 1, "customer": d["customer"] or "", "location": d["destination"],
                  "status": "Delivered" if d["status"] == "Completed" else "Pending", "received_by": "",
                  "arrived_at": None, "notes": ""}]
    sheet = db.one("SELECT * FROM trip_sheets WHERE dispatch_id=? ORDER BY id DESC LIMIT 1", (did,))
    checks = db.one(TOTAL_CHECKS_SQL, (did,)) or {}
    defects = db.q("SELECT item, notes FROM dispatch_checks WHERE dispatch_id=? AND status='Fail' ORDER BY id", (did,))
    docs = db.q("SELECT title, doc_type FROM documents WHERE entity_type='dispatch' AND entity_id=? ORDER BY id", (did,))
    an.reset()
    cost = an.costing(d)
    issues = an.issues(d, costing=False)

    km = float((sheet["end_odometer"] - sheet["start_odometer"]) if sheet and sheet["end_odometer"] else 0) \
        or float(d["distance_km"] or 0)
    gps_km = float(sheet["gps_km"] or 0) if sheet else 0.0
    fuel_l = float(sheet["fuel_litres"] or 0) if sheet else 0.0
    fuel_cost = float(sheet["fuel_cost"] or 0) if sheet else 0.0
    fuel_actual = fuel_cost > 0
    fuel = fuel_cost if fuel_actual else cost["fuel"]
    total = fuel + cost["maint"] + float(d["driver_cost"] or 0) + float(d["toll_cost"] or 0) + float(d["other_cost"] or 0)
    revenue = float(d["revenue"] or 0)
    tonnes = float(d["tonnage"] or 0)
    cap = float(d["capacity_t"] or 0)
    delivered = sum(1 for s in stops if s["status"] == "Delivered")
    partial = sum(1 for s in stops if s["status"] == "Partial")
    failed = sum(1 for s in stops if s["status"] == "Failed")
    hours = _hours(d["started_at"], d["completed_at"])
    hours = hours if hours >= 0.25 else 0.0  # started and closed in the office straight away: no real duration
    return {
        "d": d, "lines": lines, "stops": stops, "sheet": sheet, "docs": docs, "defects": defects, "issues": issues,
        "kpi": {
            "km": km, "planned_km": float(d["planned_km"] or d["distance_km"] or 0), "gps_km": gps_km,
            "variance_pct": float(sheet["variance_pct"] or 0) if sheet else 0.0,
            "hours": hours, "avg_kmh": _div(km, hours), "tonnes": tonnes, "load_factor": _div(tonnes, cap) * 100,
            "tonne_km": tonnes * km, "stops": len(stops), "delivered": delivered, "partial": partial,
            "failed": failed, "fuel_l": fuel_l, "kmpl": _div(km, fuel_l), "l_100km": _div(fuel_l, km) * 100,
            "revenue": revenue, "fuel": fuel, "fuel_actual": fuel_actual, "maint": cost["maint"],
            "driver_cost": float(d["driver_cost"] or 0), "tolls": float(d["toll_cost"] or 0),
            "other": float(d["other_cost"] or 0), "total_cost": total, "margin": revenue - total,
            "margin_pct": _div(revenue - total, revenue) * 100, "cost_km": _div(total, km),
            "rev_t": _div(revenue, tonnes), "cost_t": _div(total, tonnes),
            "checks_done": int(checks.get("done") or 0), "checks_total": TOTAL_CHECKS,
            "defects": int(checks.get("fails") or 0), "documents": len(docs),
            "pod": any(x["doc_type"] == "Delivery note / POD" for x in docs),
        },
    }


def _money(v: float) -> str:
    sign = "-" if v < 0 else ""
    return f"{sign}{CURRENCY}{abs(v):,.2f}" if len(CURRENCY) <= 2 else f"{sign}{CURRENCY} {abs(v):,.2f}"


def _tile(label: str, value: str, hint: str = "", tone: str = "", size: float = 13) -> str:
    colour = {"ok": "#15803d", "warn": "#b45309", "bad": "#b91c1c"}.get(tone, "#0f2a3d")
    return (f"<td width='25%' style='border:1px solid #c9d2da; padding:5px 7px;'>"
            f"<div class='muted'>{escape(label)}</div>"
            f"<div style='font-size:{size}pt; font-weight:700; color:{colour}'>{escape(value)}</div>"
            + (f"<div class='muted'>{escape(hint)}</div>" if hint else "") + "</td>")


def _info(rows: list[tuple[str, Any, str, Any]]) -> str:
    return "<table class='data' cellspacing='0'>" + "".join(
        f"<tr><th width='15%'>{a}</th><td width='35%'>{escape(str(b or '-'))}</td>"
        f"<th width='15%'>{c}</th><td width='35%'>{escape(str(e or '-'))}</td></tr>" for a, b, c, e in rows) + "</table>"


def _body(t: Row, max_rows: int, compact: bool = False, font: float = 8.5) -> str:
    d, k = t["d"], t["kpi"]
    names = list(dict.fromkeys(s["customer"] for s in t["stops"] if s["customer"]))
    customers = (", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")) if names         else d["customer"]
    sheet = t["sheet"]
    info = _info([
        ("Truck", f"{d['reg']} {d['model']}", "Driver",
         f"{d['driver']}" + (f" ({d['licence_no']})" if d["licence_no"] else "")),
        ("Route", f"{d['origin']} to {d['destination']}", "Customers", customers),
        ("Started", d["started_at"], "Completed", d["completed_at"]),
        ("Trip sheet", f"#{sheet['id']} ({sheet['status']}, {sheet['source']})" if sheet else "Not yet",
         "Completed by", d["completed_by"]),
    ])
    stop_tone = "ok" if k["delivered"] == k["stops"] else "bad" if k["failed"] else "warn"
    var_tone = "bad" if abs(k["variance_pct"]) > 10 else "warn" if abs(k["variance_pct"]) > 5 else "ok"
    tiles = [
        _tile("Distance", f"{k['km']:,.0f} km", f"planned {k['planned_km']:,.0f} km"),
        _tile("GPS distance", f"{k['gps_km']:,.0f} km" if k["gps_km"] else "-",
              f"variance {k['variance_pct']:+.1f}%" if k["gps_km"] else "no GPS track", var_tone if k["gps_km"] else ""),
        _tile("Duration", f"{k['hours']:,.1f} h" if k["hours"] else "-",
              f"avg {k['avg_kmh']:,.0f} km/h" if k["hours"] else
              "under 15 min" if d["started_at"] and d["completed_at"] else "not started/completed"),
        _tile("Deliveries", f"{k['delivered']} / {k['stops']}",
              ", ".join(x for x in (f"{k['partial']} partial" if k["partial"] else "",
                                    f"{k['failed']} failed" if k["failed"] else "") if x) or "stops delivered",
              stop_tone if d["status"] == "Completed" else ""),
        _tile("Load", f"{k['tonnes']:,.2f} t", f"load factor {k['load_factor']:.0f}%",
              "bad" if k["load_factor"] > 100 else "warn" if 0 < k["load_factor"] < 50 else ""),
        _tile("Fuel", f"{k['fuel_l']:,.0f} L" if k["fuel_l"] else "-",
              f"{k['kmpl']:.2f} km/L · {k['l_100km']:.1f} L/100km" if k["fuel_l"] else "not recorded"),
        _tile("Revenue", _money(k["revenue"]), f"{_money(k['rev_t'])} per t"),
        _tile("Margin", f"{k['margin_pct']:.1f}%", _money(k["margin"]),
              "bad" if k["margin"] < 0 else "ok" if k["revenue"] else ""),
        _tile("Total cost", _money(k["total_cost"]), f"{_money(k['cost_km'])} per km"),
        _tile("Tonne-km", f"{k['tonne_km']:,.0f}", f"{_money(k['cost_t'])} cost per t"),
        _tile("Checklist", f"{k['checks_done']} / {k['checks_total']}", f"{k['defects']} defect(s)",
              "bad" if k["defects"] else "ok" if k["checks_done"] >= k["checks_total"] else "warn"),
        _tile("Documents", str(k["documents"]), "POD attached" if k["pod"] else "no POD attached",
              "ok" if k["pod"] else "warn" if d["status"] == "Completed" else ""),
    ]
    per_row = 4
    if compact:  # six smaller tiles per row: two rows instead of three
        tiles = [x.replace("font-size:13pt", "font-size:10pt").replace("width='25%'", "width='16%'") for x in tiles]
        per_row = 6
    grid = "<table width='100%' cellspacing='4' cellpadding='0'>" + "".join(
        "<tr>" + "".join(tiles[i:i + per_row]) + "</tr>" for i in range(0, len(tiles), per_row)) + "</table>"

    by_stop: dict[int, list[Row]] = {}
    for ln in t["lines"]:
        by_stop.setdefault(int(ln.get("stop_no") or 1), []).append(ln)
    rows = []
    for s in t["stops"]:
        load = ("; " if compact else "<br>").join(
            escape(f"{x['product']}" + (f" ({x['description']})" if x.get("description") else "")
                   + f": {float(x['quantity'] or 0):,.2f} {x['unit']}"
                   + (f" = {float(x['weight_t'] or 0):,.2f} t" if x["unit"] not in ("t",) else "")
                   + (f", delivered {float(x['delivered_qty']):,.2f}" if x.get("delivered_qty") is not None else ""))
            for x in by_stop.get(int(s["stop_no"]), [])) or "-"
        colour = {"Delivered": "#15803d", "Partial": "#b45309", "Failed": "#b91c1c"}.get(s["status"], "#5b6b7b")
        if compact:  # one tight line per stop
            pad = f" style='padding:1px 4px; font-size:{font}pt'"
            rows.append(f"<tr><td class='num'{pad}>{s['stop_no']}</td><td{pad}>{escape(s['customer'] or '-')}</td>"
                        f"<td{pad}>{escape(s['location'] or '-')}</td><td{pad}>{load}</td>"
                        f"<td style='padding:1px 4px; font-size:{font}pt; color:{colour}; font-weight:600'>"
                        f"{escape(s['status'] or '')}</td>"
                        f"<td{pad}>{escape(' · '.join(x for x in (s['received_by'] or '', s.get('notes') or '') if x))}"
                        "</td></tr>")
            continue
        rows.append(f"<tr><td class='num'>{s['stop_no']}</td><td>{escape(s['customer'] or '-')}</td>"
                    f"<td>{escape(s['location'] or '-')}</td><td>{load}</td>"
                    f"<td style='color:{colour}; font-weight:600'>{escape(s['status'] or '')}</td>"
                    f"<td>{escape(s['received_by'] or '')}"
                    + (f"<br><span class='muted'>{escape(str(s['arrived_at']))}</span>" if s.get("arrived_at") else "")
                    + (f"<br><span class='muted'>{escape(s['notes'])}</span>" if s.get("notes") else "") + "</td></tr>")
    extra = len(rows) - max_rows
    rows = rows[:max_rows] + ([f"<tr><td colspan='6' class='muted'>+ {extra} more stop(s)</td></tr>"] if extra > 0 else [])
    deliveries = ("<h2>Deliveries</h2><table class='data' width='100%' cellspacing='0'><thead><tr><th>#</th><th>Customer</th>"
                  "<th>Location</th><th>Load</th><th>Status</th><th>Received by</th></tr></thead><tbody>"
                  + "".join(rows) + "</tbody></table>")

    est = "" if k["fuel_actual"] else " (est.)"
    costing = (f"<p>Revenue {_money(k['revenue'])} · Fuel{est} {_money(k['fuel'])} · Driver {_money(k['driver_cost'])}"
               f" · Maintenance (est.) {_money(k['maint'])} · Tolls {_money(k['tolls'])} · Other {_money(k['other'])}"
               f" · <b>Total {_money(k['total_cost'])}</b> · <b>Margin {_money(k['margin'])} "
               f"({k['margin_pct']:.1f}%)</b></p>") if compact else _info([("Revenue", _money(k["revenue"]), f"Fuel{est}", _money(k["fuel"])),
                     ("Driver", _money(k["driver_cost"]), "Maintenance (est.)", _money(k["maint"])),
                     ("Tolls & fees", _money(k["tolls"]), "Other", _money(k["other"])),
                     ("Total cost", _money(k["total_cost"]), "Margin", f"{_money(k['margin'])} ({k['margin_pct']:.1f}%)")])
    notes = []
    for x in t["defects"][:4]:
        notes.append(f"Defect: {x['item']}" + (f" ({x['notes']})" if x["notes"] else ""))
    notes += [f"Compliance: {i}" for i in t["issues"][:4]]
    checks = ("<ul style='margin:2px 0 6px 14px'>" + "".join(f"<li>{escape(n)}</li>" for n in notes) + "</ul>"
              if notes else "<p>No defects or compliance issues recorded.</p>")
    docs = ", ".join(escape(x["title"]) for x in t["docs"][:10]) + (
        f" and {len(t['docs']) - 10} more" if len(t["docs"]) > 10 else "") if t["docs"] else "None attached."
    return (info + "<h2>Key figures</h2>" + grid + deliveries + "<h2>Costing</h2>" + costing
            + "<h2>Checks &amp; compliance</h2>" + checks + f"<h2>Documents</h2><p>{docs}</p>"
            + (f"<p><b>Notes:</b> {escape(d['notes'])}</p>" if d["notes"] else ""))


def trip_summary(db: Database, an: Analytics, did: int) -> tuple[QTextDocument, str]:
    """The summary as a document that fits on one A4 page (smaller type and fewer rows if needed)."""
    t = trip_data(db, an, did)
    d = t["d"]
    doc = None
    # larger type first; long multi-drop trips switch to compact tiles and smaller type to keep every stop listed
    for font, max_rows, compact in ((8.5, 14, False), (8, 18, False), (7.5, 24, True), (7, 32, True),
                                    (6.5, 40, True), (6.5, 20, True), (6.5, 10, True)):
        doc = build_document(db, "Trip summary", _body(t, max_rows, compact, font),
                             f"{d['ref']} · {d['date']} · {d['status']}",
                             font)
        doc.setPageSize(PAGE)
        if doc.pageCount() <= 1:
            break
    return doc, f"{d['ref']}_trip_summary.pdf"
