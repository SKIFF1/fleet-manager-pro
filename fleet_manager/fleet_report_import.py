"""Import a fleet asset report workbook into the fleet schema and retain its source rows for audit."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from . import assets
from .database import Database

ASSET_SHEETS = ("Trucks", "Light vehicles", "Trailers")
ASSET_HEADERS = {"Category", "GCF No", "Internal No", "Description", "Plate"}
DRIVER_HEADERS = {"Driver", "Phone", "Licence no", "Licence class", "Licence expiry", "Medical expiry"}


class FleetReportImportError(ValueError):
    """The workbook cannot be safely imported as a fleet report."""


@dataclass
class FleetReport:
    filename: str
    site: str
    report_date: str | None
    sheets: dict[str, list[list[Any]]]
    asset_rows: list[tuple[str, int, dict[str, Any]]]
    driver_rows: list[tuple[int, dict[str, Any]]]
    counts: dict[str, int]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _header(value: Any) -> str:
    return re.sub(r"\s+", " ", _text(value).rstrip("*").strip()).casefold()


def _records(rows: list[list[Any]], required: set[str]) -> list[tuple[int, dict[str, Any]]]:
    needed = {_header(h) for h in required}
    for i, row in enumerate(rows):
        names = [_header(v) for v in row]
        if needed.issubset(set(names)):
            headers = names
            out = []
            for row_no, values in enumerate(rows[i + 1:], start=i + 2):
                if not any(_text(v) for v in values):
                    continue
                data = {h: values[c] if c < len(values) else None for c, h in enumerate(headers) if h}
                if any(_text(v) for v in data.values()):
                    out.append((row_no, data))
            return out
    raise FleetReportImportError("Could not find the report's column headers.")


def _get(row: dict[str, Any], name: str) -> Any:
    return row.get(_header(name))


def _date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _norm(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", _text(value).upper())


def _asset_type(sheet: str) -> str:
    return "trailer" if sheet == "Trailers" else "vehicle"


def _row_category(row: dict[str, Any], sheet: str = "") -> str:
    raw = _text(_get(row, "Category") or _get(row, "Type") or sheet)
    lowered = raw.casefold()
    if "trailer" in lowered:
        return "trailer"
    if "light" in lowered:
        return "light_vehicle"
    if "truck" in lowered:
        return "truck"
    return ""


def _identity(category: str, row: dict[str, Any]) -> tuple[str, ...] | None:
    plate = _norm(_get(row, "Plate"))
    if plate:
        return category, "plate", plate
    internal = _norm(_get(row, "Internal No"))
    if internal:
        return category, "internal", internal
    gcf, description = _norm(_get(row, "GCF No")), _norm(_get(row, "Description"))
    if gcf and description:
        return category, "gcf-description", gcf, description
    return None


def _source_status(status: Any) -> str:
    text = _text(status).casefold()
    if text in ("not inspected", "not inspected / unaccounted", "uninspected"):
        return "Not inspected"
    if text in ("awaiting parts", "in workshop", "grounded", "down"):
        return "In workshop"
    if text in ("retired", "written off"):
        return "Retired"
    return "Active"


def _trailer_type(description: Any) -> str:
    text = _text(description).casefold()
    for needle, kind in (("lowbed", "Lowbed"), ("flatbed", "Flatbed"), ("tipper", "Tipper"),
                         ("bowser", "Tanker"), ("tanker", "Tanker"), ("cattle", "Cattle")):
        if needle in text:
            return kind
    return "Other"


def read_fleet_report(path: str | Path) -> FleetReport:
    """Read and validate the detailed register tabs without changing the database."""
    p = Path(path)
    try:
        wb = load_workbook(p, data_only=True, read_only=True, keep_links=False)
        sheets = {
            ws.title: [[_json_value(value) for value in row] for row in ws.iter_rows(values_only=True)]
            for ws in wb.worksheets
        }
    except Exception as exc:
        raise FleetReportImportError(f"Could not read the Excel workbook: {exc}") from exc
    finally:
        if "wb" in locals():
            wb.close()

    missing = [name for name in ASSET_SHEETS if name not in sheets]
    if missing:
        raise FleetReportImportError("Missing required asset register tab(s): " + ", ".join(missing))

    asset_rows: list[tuple[str, int, dict[str, Any]]] = []
    for sheet in ASSET_SHEETS:
        for row_no, row in _records(sheets[sheet], ASSET_HEADERS):
            if not _text(_get(row, "Description")) and not _text(_get(row, "Plate")):
                continue
            asset_rows.append((sheet, row_no, row))

    if not asset_rows:
        raise FleetReportImportError("The workbook has no asset register rows.")

    driver_rows: list[tuple[int, dict[str, Any]]] = []
    if "Driver compliance" in sheets:
        driver_rows = _records(sheets["Driver compliance"], DRIVER_HEADERS)
        driver_rows = [(n, row) for n, row in driver_rows if _text(_get(row, "Driver"))]

    site, report_date = "", None
    for rows in sheets.values():
        for row in rows:
            for value in row:
                match = re.search(r"Site:\s*(.*?)\s*\|\s*Date:\s*(.+)", _text(value), re.I)
                if match:
                    site = match.group(1).strip()
                    report_date = _date(match.group(2).strip())
                    break
            if site:
                break
        if site:
            break

    counts = {"assets": len(asset_rows), "vehicles": sum(s != "Trailers" for s, _, _ in asset_rows),
              "trailers": sum(s == "Trailers" for s, _, _ in asset_rows), "drivers": len(driver_rows)}
    for name in ("Document register", "Open faults"):
        if name in sheets:
            required = {"Document"} if name == "Document register" else {"Checklist item", "Fault detail"}
            counts["documents" if name == "Document register" else "faults"] = len(_records(sheets[name], required))
        else:
            counts["documents" if name == "Document register" else "faults"] = 0
    counts["sheets"] = len(sheets)
    return FleetReport(p.name, site, report_date, sheets, asset_rows, driver_rows, counts)


def _source_values(row: dict[str, Any]) -> tuple[str, str, str, str, str]:
    category = _text(_get(row, "Category") or _get(row, "Type"))
    return (category, _text(_get(row, "GCF No")), _text(_get(row, "Internal No")),
            _text(_get(row, "Plate")), _text(_get(row, "Status")))


def _fallback_plate(sheet: str, row: dict[str, Any], row_no: int) -> str:
    key = _text(_get(row, "Internal No")) or _text(_get(row, "GCF No")) or str(row_no)
    key = re.sub(r"[^A-Z0-9-]", "-", key.upper()).strip("-")
    return f"UNPLATED-{sheet[:3].upper()}-{key}"


def _notes(row: dict[str, Any], report: FleetReport) -> str:
    source = _text(_get(row, "Status"))
    audit = _text(_get(row, "Audit category"))
    parts = [f"Imported from {report.filename}"]
    if _text(_get(row, "GCF No")):
        parts.append(f"GCF: {_text(_get(row, 'GCF No'))}")
    if _text(_get(row, "Internal No")):
        parts.append(f"Internal: {_text(_get(row, 'Internal No'))}")
    if source:
        parts.append(f"Source status: {source}")
    if audit:
        parts.append(f"Audit: {audit}")
    if _text(_get(row, "Notes")):
        parts.append(_text(_get(row, "Notes")))
    return "; ".join(parts)


def _empty_target(db: Database) -> None:
    for table in ("vehicles", "trailers", "fleet_audit_imports"):
        if db.one(f"SELECT 1 AS x FROM {table} LIMIT 1"):
            raise FleetReportImportError(
                f"Import is restricted to an empty fleet register; {table} already contains data.")


def import_fleet_report(db: Database, report: FleetReport) -> dict[str, int]:
    """Import fleet entities and preserve each workbook tab/row; never overwrite existing fleet records."""
    _empty_target(db)
    seen: set[tuple[str, str]] = set()
    for sheet, row_no, row in report.asset_rows:
        asset_kind = _asset_type(sheet)
        key = _norm(_get(row, "Plate")) or _norm(_fallback_plate(sheet, row, row_no))
        identity = (asset_kind, key)
        if identity in seen:
            raise FleetReportImportError(f"Duplicate asset identity in {sheet}, row {row_no}.")
        seen.add(identity)

    imported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report_data = json.dumps(report.sheets, ensure_ascii=False, separators=(",", ":"), default=_json_value)
    counts = {"vehicles": 0, "trailers": 0, "drivers": 0, "work_orders": 0, "report_rows": 0}
    owners: dict[tuple[str, ...], tuple[str, int]] = {}
    source_links: dict[tuple[str, int], tuple[str, int, dict[str, Any]]] = {}
    row_records: dict[tuple[str, int], dict[str, Any]] = {}
    for sheet, rows in report.sheets.items():
        try:
            row_records.update({(sheet, row_no): row for row_no, row in _records(rows, {"Category"})})
        except FleetReportImportError:
            pass
    row_records.update({("Driver compliance", row_no): row for row_no, row in report.driver_rows})
    with db.transaction():
        import_id = db.x("""INSERT INTO fleet_audit_imports
                            (source_filename, site, report_date, imported_at, report_data)
                            VALUES (?,?,?,?,?)""",
                         (report.filename, report.site, report.report_date, imported_at, report_data))
        for sheet, row_no, row in report.asset_rows:
            category = _row_category(row, sheet)
            plate = _text(_get(row, "Plate")).upper()
            if not plate:
                plate = _fallback_plate(sheet, row, row_no)
            status = _source_status(_get(row, "Status"))
            model = _text(_get(row, "Description"))
            chassis = _text(_get(row, "Chassis / VIN"))
            depot = _text(_get(row, "Site")) or report.site
            cof_expiry = _date(_get(row, "CT expiry date"))
            if sheet == "Trailers":
                code = assets.next_code(db, "TRL")
                entity_id = db.x("""INSERT INTO trailers
                                    (asset_code, plate, trailer_type, chassis_no, status, home_depot, notes)
                                    VALUES (?,?,?,?,?,?,?)""",
                                 (code, plate, _trailer_type(model), chassis, status, depot, _notes(row, report)))
                entity_type = "trailer"
                counts["trailers"] += 1
            else:
                code = assets.next_code(db, "RGD")
                kind = "Light duty" if sheet == "Light vehicles" else "Heavy duty"
                entity_id = db.x("""INSERT INTO vehicles
                                    (reg, asset_code, model, vehicle_type, truck_type, chassis_no,
                                     cof_expiry, status, home_depot, notes)
                                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                 (plate, code, model, kind, "Unclassified", chassis, cof_expiry,
                                  status, depot, _notes(row, report)))
                entity_type = "vehicle"
                counts["vehicles"] += 1
            identity = _identity(category, row)
            if identity:
                owners[identity] = (entity_type, entity_id)
            source_links[(sheet, row_no)] = (entity_type, entity_id, row)

        driver_ids: dict[str, int] = {}
        for row_no, row in report.driver_rows:
            name = _text(_get(row, "Driver"))
            key = _norm(name)
            if not key:
                continue
            if key in driver_ids:
                raise FleetReportImportError(f"Duplicate driver name in Driver compliance, row {row_no}.")
            licence_expiry = _date(_get(row, "Licence expiry"))
            medical_expiry = _date(_get(row, "Medical expiry"))
            status = "Active" if _text(_get(row, "Status")).casefold() in ("verified", "active", "compliant") else "Suspended"
            existing = db.one("SELECT id FROM drivers WHERE LOWER(name)=LOWER(?)", (name,))
            driver_id = existing["id"] if existing else db.x(
                """INSERT INTO drivers (name, phone, licence_no, licence_class, licence_expiry, medical_expiry, status)
                   VALUES (?,?,?,?,?,?,?)""",
                (name, _text(_get(row, "Phone")), _text(_get(row, "Licence no")),
                 _text(_get(row, "Licence class")), licence_expiry, medical_expiry, status))
            driver_ids[key] = driver_id
            source_links[("Driver compliance", row_no)] = ("driver", driver_id, row)
            counts["drivers"] += int(not existing)

        for (sheet, row_no), fault in row_records.items():
            if sheet != "Open faults":
                continue
            category = _row_category(fault, sheet)
            identity = _identity(category, fault)
            owner = owners.get(identity) if identity else None
            if not owner or owner[0] != "vehicle":
                continue
            item, detail = _text(_get(fault, "Checklist item")), _text(_get(fault, "Fault detail"))
            db.x("""INSERT INTO work_orders
                    (ref, vehicle_id, kind, title, description, source, source_ref, priority, status,
                     opened_at, due_date, off_road, opened_by)
                    VALUES (?,?, 'Defect', ?,?, 'Fleet audit', ?, 'Normal', 'Open', ?, NULL, 0, ?)""",
                 (f"FA-{import_id}-{row_no}", owner[1], f"Audit fault: {item or 'Reported fault'}", detail,
                  f"fleet-audit:{import_id}:Open faults:{row_no}",
                  (report.report_date + " 00:00:00") if report.report_date else imported_at, "Fleet report import"))
            counts["work_orders"] += 1

        for sheet, rows in report.sheets.items():
            for row_no, values in enumerate(rows, start=1):
                if not any(_text(v) for v in values):
                    continue
                payload = json.dumps(values, ensure_ascii=False, separators=(",", ":"), default=_json_value)
                source_category = source_gcf_no = source_internal_no = source_plate = source_status = ""
                canonical_type, canonical_id = "", None
                link = source_links.get((sheet, row_no))
                if link:
                    canonical_type, canonical_id, data = link
                    (source_category, source_gcf_no, source_internal_no, source_plate, source_status) = _source_values(data)
                else:
                    data = row_records.get((sheet, row_no))
                    if data:
                        category = _row_category(data, sheet)
                        identity = _identity(category, data)
                        owner = owners.get(identity) if identity else None
                        if owner:
                            canonical_type, canonical_id = owner
                            (source_category, source_gcf_no, source_internal_no, source_plate, source_status) = \
                                _source_values(data)
                    if sheet == "Driver compliance":
                        if data:
                            canonical_type = "driver"
                            canonical_id = driver_ids.get(_norm(_get(data, "Driver")))
                            source_category = "Driver"
                db.x("""INSERT INTO fleet_audit_rows
                        (import_id, sheet_name, source_row, payload, source_category, source_gcf_no,
                         source_internal_no, source_plate, source_status, canonical_type, canonical_id)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (import_id, sheet, row_no, payload, source_category, source_gcf_no, source_internal_no,
                      source_plate, source_status, canonical_type, canonical_id))
                counts["report_rows"] += 1
    return counts
