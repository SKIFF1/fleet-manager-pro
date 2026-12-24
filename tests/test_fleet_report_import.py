from openpyxl import Workbook
import pytest

from fleet_manager import vault
from fleet_manager.database import Database, copy_database
from fleet_manager.fleet_report_import import FleetReportImportError, import_fleet_report, read_fleet_report


def _report(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Trucks"
    ws.append(["GoCongo | Site: Malambwe | Date: 22-Dec-2026"])
    ws.append([])
    ws.append(["Category", "GCF No", "Internal No", "Description", "Plate", "Chassis / VIN", "Site",
               "Odometer / hours", "Status", "CT expiry date", "Audit category", "Notes"])
    ws.append(["Truck", "GCF 1", "TRU-01", "Howo TX", "ABC 123", "VIN-1", "Malambwe", 100, "Not inspected",
               "05-May-2027", "Unaccounted / ghost record", "Source note"])

    ws = wb.create_sheet("Light vehicles")
    ws.append(["GoCongo | Site: Malambwe | Date: 22-Dec-2026"])
    ws.append([])
    ws.append(["Category", "GCF No", "Internal No", "Description", "Plate", "Chassis / VIN", "Site",
               "Odometer / hours", "Status", "CT expiry date"])
    ws.append(["Light vehicle", "GCF 2", "LV-01", "Hilux", None, None, "Malambwe", None, "Operational", None])

    ws = wb.create_sheet("Trailers")
    ws.append(["GoCongo | Site: Malambwe | Date: 22-Dec-2026"])
    ws.append([])
    ws.append(["Category", "GCF No", "Internal No", "Description", "Plate", "Chassis / VIN", "Site",
               "Odometer / hours", "Status", "CT expiry date"])
    ws.append(["Trailer", "GCF 3", "TR-01", "Cattle trailer", "TR 999", "VIN-T", "Malambwe", None,
               "Running with defects", None])

    ws = wb.create_sheet("Document register")
    ws.append(["Title"])
    ws.append([])
    ws.append(["GCF No", "Internal No", "Plate", "Description", "Category", "Document", "Original held",
               "Copy held", "Seen on vehicle", "Expiry date", "Days left", "Status"])
    ws.append(["GCF 1", "TRU-01", "ABC 123", "Howo TX", "Truck", "Controle Technique",
               "No", "Yes", "No", "05-May-2027", 134, "Valid"])

    ws = wb.create_sheet("Open faults")
    ws.append(["Title"])
    ws.append([])
    ws.append(["Category", "GCF No", "Internal No", "Plate", "Description", "Checklist item", "Fault detail"])
    ws.append(["Truck", "GCF 1", "TRU-01", "ABC 123", "Howo TX", "Tyres", "Wheelnut missing"])

    ws = wb.create_sheet("Driver compliance")
    ws.append(["Title"])
    ws.append([])
    ws.append(["Driver", "Phone", "Licence no", "Licence class", "Licence expiry", "Medical expiry",
               "Status", "Reasons"])
    ws.append(["Angelot", None, None, None, None, None, "Unverified", "No licence on file"])
    wb.create_sheet("Weekly schedule").append(["Nothing recorded"])
    wb.save(path)


def test_fleet_report_is_imported_with_unclassified_units_and_audit_rows(tmp_path):
    path = tmp_path / "report.xlsx"
    _report(path)
    report = read_fleet_report(path)
    assert report.site == "Malambwe"
    assert report.report_date == "2026-12-22"
    assert report.counts == {"assets": 3, "vehicles": 2, "trailers": 1, "drivers": 1,
                             "documents": 1, "faults": 1, "sheets": 7}

    db = Database(tmp_path / "fleet.db")
    result = import_fleet_report(db, report)
    assert result == {"vehicles": 2, "trailers": 1, "drivers": 1, "work_orders": 1, "report_rows": 19}
    vehicles = db.q("SELECT * FROM vehicles ORDER BY reg")
    assert [(v["reg"], v["truck_type"], v["status"], v["cof_expiry"]) for v in vehicles] == [
        ("ABC 123", "Unclassified", "Not inspected", "2027-05-05"),
        ("UNPLATED-LIG-LV-01", "Unclassified", "Active", None),
    ]
    assert "has not been inspected" in vault.dispatch_blockers(db, vehicles[0]["id"], None, None, None)[0]
    assert db.one("SELECT trailer_type FROM trailers")["trailer_type"] == "Cattle"
    assert db.one("SELECT status FROM drivers WHERE name='Angelot'")["status"] == "Suspended"
    assert db.one("SELECT COUNT(*) AS n FROM work_orders WHERE status='Open'")["n"] == 1
    assert db.one("SELECT canonical_id FROM fleet_audit_rows WHERE sheet_name='Open faults' AND source_plate<>''"
                  )["canonical_id"] == vehicles[0]["id"]
    stored = db.one("SELECT report_data FROM fleet_audit_imports")["report_data"]
    assert '"Weekly schedule"' in stored and "Nothing recorded" in stored
    assert db.one("SELECT COUNT(*) AS n FROM dispatches")["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM trip_sheets")["n"] == 0
    target = Database(tmp_path / "target.db")
    copy_database(db, target)
    assert target.one("SELECT source_filename FROM fleet_audit_imports")["source_filename"] == "report.xlsx"
    assert target.one("SELECT COUNT(*) AS n FROM fleet_audit_rows")["n"] == 19
    assert target.one("SELECT COUNT(*) AS n FROM work_orders")["n"] == 1
    with pytest.raises(FleetReportImportError, match="empty fleet register"):
        import_fleet_report(db, report)


def test_fleet_report_import_rejects_duplicate_asset_identity_before_writing(tmp_path):
    path = tmp_path / "report.xlsx"
    _report(path)
    report = read_fleet_report(path)
    report.asset_rows.append(report.asset_rows[0])
    db = Database(tmp_path / "fleet.db")
    with pytest.raises(FleetReportImportError, match="Duplicate asset identity"):
        import_fleet_report(db, report)
    assert db.one("SELECT COUNT(*) AS n FROM vehicles")["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM fleet_audit_imports")["n"] == 0
