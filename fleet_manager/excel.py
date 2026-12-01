"""Excel export: one workbook, one tab per report, a Summary tab first, charts on the trend sheets."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Sequence

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import APP_DEVELOPER, APP_NAME, APP_VERSION
from .database import Row

HEAD_FILL = PatternFill("solid", fgColor="E6EDF3")
TITLE_FONT = Font(size=14, bold=True, color="0F2A3D")
HEAD_FONT = Font(bold=True, color="1D3447")
MUTED = Font(size=9, color="5B6B7B")
THIN = Border(bottom=Side(style="thin", color="B8C4CF"))
TONES = {"Good": "15803D", "Delivered": "15803D", "Watch": "B45309", "DUE SOON": "B45309", "Partial": "B45309",
         "Poor": "B91C1C", "OVERDUE": "B91C1C", "Failed": "B91C1C", "CHECK": "B91C1C",
         "Better": "15803D", "Met": "15803D", "Worse": "B91C1C", "Missed": "B91C1C", "SHORT": "B45309",
         "Report LATE": "B91C1C", "Report OVERDUE": "B91C1C", "Report on time": "15803D",
         "PASS": "15803D", "FAIL": "B91C1C", "SUBSTITUTION": "B45309",
         "EXPIRED": "B91C1C", "ON HOLD": "B91C1C", "EXPIRING SOON": "B45309", "Valid": "15803D",
         "OVER": "B45309"}
MONEY_WORDS = ("revenue", "cost", "margin", "expenses", "maintenance", "tolls", "toll", "other", "fuel (est)",
               "maint", "price", "cost/km", "cost/tonne", "revenue/km")
# short tab names for the long report titles (Excel allows 31 characters)
TAB_NAMES = {
    "Truck analysis (loads, expenses, fuel, vs fleet)": "Truck analysis",
    "Vehicle KPI matrix (KPI x vehicle)": "KPI matrix",
    "Mileage reconciliation (odometer / dispatch / GPS)": "Mileage reconciliation",
    "Dispatch register (tonnage, costing, flags)": "Dispatch register",
    "Service & document reminders": "Reminders",
    "Demand by requester (where loads come from)": "Demand by requester",
    "KPI scorecard (my KPIs)": "My KPIs",
    "Trailer coupling history (swaps)": "Trailer couplings",
    "Plan vs actual resources (substitutions)": "Substitutions",
    "Planned vs actual trips (variance)": "Planned vs Actual Trips",
    "Incidents & violations": "Incidents & Violations",
    "Gate recheck results (6 checks)": "Gate rechecks",
    "Truck & trailer documents (vault)": "Truck & Trailer Docs",
    "Driver compliance documents (vault)": "Driver Compliance",
    "Document holds and missing documents": "Document holds",
}


def tab_name(title: str, used: set[str]) -> str:
    name = TAB_NAMES.get(title, title)
    name = re.sub(r"[\[\]:*?/\\]", "-", name)[:31].strip() or "Sheet"
    base, n = name, 2
    while name.lower() in used:
        name = f"{base[:28]} {n}"
        n += 1
    used.add(name.lower())
    return name


def _format(header: str, value: object) -> str | None:
    h = header.lower()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if "%" in h:
        return "0.0"
    if isinstance(value, int):
        return "#,##0"
    if h.endswith("/kg"):
        return "#,##0.0000"
    if any(w in h for w in MONEY_WORDS):
        return "#,##0.00"
    if h in ("km/l", "l/100km") or "per 100" in h:
        return "0.00"
    return "#,##0.##" if abs(value) < 1000 else "#,##0"


def _sheet(ws, title: str, rows: list[Row], company: str, period: str) -> None:
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"{company} · {period}"
    ws["A2"].font = MUTED
    if not rows:
        ws["A4"] = "No data for this period."
        ws["A4"].font = MUTED
        return
    headers = list(rows[0])
    for c, h in enumerate(headers, start=1):
        cell = ws.cell(row=4, column=c, value=h)
        cell.font, cell.fill, cell.border = HEAD_FONT, HEAD_FILL, THIN
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    widths = [len(str(h)) for h in headers]
    for r, row in enumerate(rows, start=5):
        for c, h in enumerate(headers, start=1):
            v = row.get(h)
            if isinstance(v, float) and v != v:  # NaN
                v = None
            cell = ws.cell(row=r, column=c, value=v)
            fmt = _format(h, v)
            if fmt:
                cell.number_format = fmt
            if isinstance(v, str) and v in TONES:
                cell.font = Font(bold=True, color=TONES[v])
            widths[c - 1] = max(widths[c - 1], min(len(f"{v:,.2f}" if isinstance(v, float) else str(v or "")), 60))
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = max(8, min(w + 2, 62))
    ws.row_dimensions[4].height = 30
    ws.freeze_panes = "B5" if len(headers) > 6 else "A5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(headers))}{len(rows) + 4}"


def _col(headers: Sequence[str], name: str) -> int | None:
    return headers.index(name) + 1 if name in headers else None


def _charts(ws, title: str, rows: list[Row]) -> None:
    """Line/bar charts next to the trend and comparison tables."""
    if not rows:
        return
    headers = list(rows[0])
    last = len(rows) + 4
    anchor = f"{get_column_letter(len(headers) + 2)}4"
    if title == "Monthly summary":
        cats = Reference(ws, min_col=1, min_row=5, max_row=last)
        money = LineChart()
        money.title, money.y_axis.title, money.height, money.width = "Revenue, expenses and margin", "Amount", 8, 18
        for name in ("Revenue", "Total expenses", "Margin"):
            c = _col(headers, name)
            if c:
                money.add_data(Reference(ws, min_col=c, min_row=4, max_row=last), titles_from_data=True)
        money.set_categories(cats)
        ws.add_chart(money, anchor)
        fuel = LineChart()
        fuel.title, fuel.y_axis.title, fuel.height, fuel.width = "Fuel economy (km/L)", "km/L", 7, 18
        c = _col(headers, "km/L")
        if c:
            fuel.add_data(Reference(ws, min_col=c, min_row=4, max_row=last), titles_from_data=True)
            fuel.set_categories(cats)
            ws.add_chart(fuel, f"{get_column_letter(len(headers) + 2)}22")
    elif title.startswith("Truck analysis"):
        cats = Reference(ws, min_col=1, min_row=5, max_row=last)
        for i, (name, ytitle) in enumerate((("Cost/km", "Cost per km"), ("km/L", "km per litre"))):
            c = _col(headers, name)
            if not c:
                continue
            bar = BarChart()
            bar.title, bar.y_axis.title, bar.height, bar.width = f"{ytitle} by truck", ytitle, 7, 16
            bar.add_data(Reference(ws, min_col=c, min_row=4, max_row=last), titles_from_data=True)
            bar.set_categories(cats)
            bar.legend = None
            ws.add_chart(bar, f"{get_column_letter(len(headers) + 2)}{4 + i * 16}")
    elif title == "Driver behaviour per month":
        c = _col(headers, "Avg score")
        if c:
            bar = BarChart()
            bar.title, bar.height, bar.width = "Average driver score (0-100)", 8, 18
            bar.add_data(Reference(ws, min_col=c, min_row=4, max_row=last), titles_from_data=True)
            bar.set_categories(Reference(ws, min_col=2, min_row=5, max_row=last))
            bar.legend = None
            ws.add_chart(bar, anchor)


def write_workbook(path: str, sheets: Sequence[tuple[str, list[Row]]], company: str, period: str, scope: str,
                   author: str) -> str:
    """Save a workbook: a Summary tab with headline figures and links, then one tab per report."""
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    used = {"summary"}
    names = [tab_name(t, used) for t, _ in sheets]
    for (title, rows), name in zip(sheets, names):
        ws = wb.create_sheet(name)
        _sheet(ws, title, rows, company, period)
        _charts(ws, title, rows)

    summary["A1"] = company
    summary["A1"].font = Font(size=16, bold=True, color="0F2A3D")
    summary["A2"] = "Management report"
    summary["A2"].font = TITLE_FONT
    meta = [("Period", period), ("Vehicles", scope), ("Generated by", author),
            ("Generated on", datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("Software", f"{APP_NAME} {APP_VERSION} by {APP_DEVELOPER}")]
    for i, (k, v) in enumerate(meta, start=4):
        summary.cell(row=i, column=1, value=k).font = Font(bold=True)
        summary.cell(row=i, column=2, value=v)
    r = len(meta) + 5
    trucks = next((rows for t, rows in sheets if t.startswith("Truck analysis")), None)
    if trucks:
        summary.cell(row=r, column=1, value="Headline figures").font = Font(bold=True, size=12)
        r += 1
        tot = {k: sum(float(x.get(k) or 0) for x in trucks) for k in
               ("Trips", "Distance km", "Loads (t)", "Fuel L", "Total expenses", "Revenue", "Margin")}
        figures = [("Trips", tot["Trips"], "#,##0"), ("Distance (km)", tot["Distance km"], "#,##0"),
                   ("Loads (t)", tot["Loads (t)"], "#,##0.0"), ("Fuel (L)", tot["Fuel L"], "#,##0"),
                   ("Fuel economy (km/L)", tot["Distance km"] / tot["Fuel L"] if tot["Fuel L"] else 0, "0.00"),
                   ("Revenue", tot["Revenue"], "#,##0.00"), ("Expenses", tot["Total expenses"], "#,##0.00"),
                   ("Margin", tot["Margin"], "#,##0.00"),
                   ("Margin %", tot["Margin"] / tot["Revenue"] * 100 if tot["Revenue"] else 0, "0.0")]
        for k, v, fmt in figures:
            summary.cell(row=r, column=1, value=k)
            c = summary.cell(row=r, column=2, value=v)
            c.number_format = fmt
            r += 1
        r += 1
    summary.cell(row=r, column=1, value="Tabs in this workbook").font = Font(bold=True, size=12)
    r += 1
    for c, h in enumerate(("Tab", "Report", "Rows"), start=1):
        cell = summary.cell(row=r, column=c, value=h)
        cell.font, cell.fill = HEAD_FONT, HEAD_FILL
    for (title, rows), name in zip(sheets, names):
        r += 1
        link = summary.cell(row=r, column=1, value=name)
        link.hyperlink = f"#'{name}'!A1"
        link.font = Font(color="0563C1", underline="single")
        summary.cell(row=r, column=2, value=title)
        summary.cell(row=r, column=3, value=len(rows))
    summary.column_dimensions["A"].width = 26
    summary.column_dimensions["B"].width = 58
    summary.column_dimensions["C"].width = 8
    wb.properties.creator = author
    wb.properties.company = company
    wb.properties.title = f"{company} management report {period}"
    wb.save(path)
    return path
