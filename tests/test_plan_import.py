"""Excel plan template and import."""
from datetime import date

import pytest
from openpyxl import load_workbook

from fleet_manager import plan_import, planning
from fleet_manager.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "fleet.db")
    d.x("INSERT INTO vehicles (reg, capacity_t) VALUES ('ABC 1234', 8)")
    d.x("INSERT INTO vehicles (reg, capacity_t) VALUES ('ADH 5678', 30)")
    d.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    d.x("INSERT INTO drivers (name) VALUES ('Farai Ncube')")
    d.x("INSERT INTO customers (name) VALUES ('Fresh Mart Wholesale')")
    planning.set_regular_driver(d, 1, 1)
    return d


def _fill(path, rows):
    """Replace the template's example rows with `rows` (dicts by column key)."""
    wb = load_workbook(path)
    ws = wb[plan_import.SHEET]
    ws.delete_rows(2, ws.max_row)
    keys = [c[1] for c in plan_import.COLUMNS]
    for r, row in enumerate(rows, start=2):
        for k, v in row.items():
            ws.cell(row=r, column=keys.index(k) + 1, value=v)
    wb.save(path)


def test_template_reads_back_as_one_dispatch_with_two_stops(db, tmp_path):
    path = plan_import.write_template(db, tmp_path / "plan.xlsx")
    wb = load_workbook(path)
    assert wb.sheetnames == ["Plan", "Lists", "How to"]
    assert wb["Lists"]["A2"].value == "ABC 1234"
    plan, problems = plan_import.read_plan(db, path)
    assert problems == []
    assert len(plan) == 1  # both example rows: same date and truck
    d = plan[0]
    assert (d.reg, d.driver, len(d.stops), len(d.lines)) == ("ABC 1234", "Tendai Moyo", 2, 2)
    assert d.lines[1]["stop_no"] == 2 and d.lines[1]["weight_t"] == 2.4
    assert d.tonnes == 8.4 and d.warnings == ["8.4 t is over the 8 t capacity"]


def test_import_saves_planned_dispatches_lines_stops_and_demand(db, tmp_path):
    path = plan_import.write_template(db, tmp_path / "plan.xlsx")
    _fill(path, [
        {"date": "2026-12-01", "ref": "P-1", "truck": "ADH 5678", "driver": "Farai Ncube", "origin": "Harare",
         "customer": "New Retailer", "location": "Gweru", "product": "Maize", "unit": "kg", "quantity": 12000,
         "demand_type": "Customer order", "requested_by": "New Retailer", "order_ref": "PO-9", "required_date": "02/12/2026",
         "distance_km": 275, "revenue": 900},
        {"date": "2026-12-01", "ref": "P-1", "truck": "ADH 5678", "customer": "New Retailer", "location": "Gweru",
         "product": "Rice", "unit": "bags", "quantity": 100, "weight_t": 5, "revenue": 100},
        {"date": date(2026, 12, 1), "truck": "abc1234", "product": "Bananas", "unit": "t", "quantity": 6},
    ])
    plan, problems = plan_import.read_plan(db, path)
    assert problems == []
    assert [(d.ref, d.tonnes) for d in plan] == [("P-1", 17.0), ("DSP-261201-ABC1234", 6.0)]
    ids = plan_import.import_plan(db, plan)
    d = db.one("SELECT * FROM dispatches WHERE id=?", (ids[0],))
    assert (d["status"], d["requested_by"], d["order_ref"], d["required_date"], d["revenue"], d["product_line"]) == (
        "Planned", "New Retailer", "PO-9", "2026-12-02", 1000.0, "Mixed")
    assert d["destination"] == "Gweru" and d["customer"] == "New Retailer"
    assert db.one("SELECT COUNT(*) AS n FROM dispatch_lines WHERE dispatch_id=?", (ids[0],))["n"] == 2
    assert db.one("SELECT COUNT(*) AS n FROM dispatch_stops WHERE dispatch_id=?", (ids[0],))["n"] == 1
    assert db.one("SELECT id FROM customers WHERE name='New Retailer'")  # new customer added
    assert db.one("SELECT driver_id FROM dispatches WHERE id=?", (ids[1],))["driver_id"] == 1  # regular driver


def test_problems_are_reported_by_row_and_nothing_is_built(db, tmp_path):
    path = plan_import.write_template(db, tmp_path / "plan.xlsx")
    db.x("INSERT INTO dispatches (ref, date, vehicle_id, driver_id) VALUES ('TAKEN', '2026-01-01', 1, 1)")
    _fill(path, [
        {"date": "tomorrow", "truck": "ABC 1234", "product": "Maize", "unit": "t", "quantity": 1},
        {"date": "2026-12-01", "truck": "XYZ 999", "product": "Maize", "unit": "t", "quantity": 1},
        {"date": "2026-12-01", "truck": "ADH 5678", "product": "Maize", "unit": "t", "quantity": 1},  # no driver
        {"date": "2026-12-01", "truck": "ABC 1234", "product": "", "unit": "boxes", "quantity": 0},
        {"date": "2026-12-01", "truck": "ABC 1234", "product": "Rice", "unit": "bags", "quantity": 5},
        {"date": "2026-12-01", "ref": "TAKEN", "truck": "ABC 1234", "product": "Rice", "unit": "t", "quantity": 5},
    ])
    plan, problems = plan_import.read_plan(db, path)
    rows = {}
    for n, msg in problems:
        rows.setdefault(n, []).append(msg)
    assert "not a date" in rows[2][0]
    assert "not in the fleet" in rows[3][0]
    assert "no regular driver" in rows[4][0]
    assert len(rows[5]) == 3  # empty product, unknown unit, zero quantity
    assert "Weight (t) is needed" in rows[6][0]
    assert "already exists" in rows[7][0]


def test_missing_columns(db, tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["Date", "Truck"])
    wb.save(tmp_path / "x.xlsx")
    plan, problems = plan_import.read_plan(db, tmp_path / "x.xlsx")
    assert plan == [] and "Missing column(s): Product, Unit, Quantity" in problems[0][1]


def test_not_inspected_truck_is_not_available_for_import(db, tmp_path):
    db.x("UPDATE vehicles SET status='Not inspected' WHERE id=1")
    path = plan_import.write_template(db, tmp_path / "plan.xlsx")
    _fill(path, [{"date": "2026-12-01", "truck": "ABC 1234", "driver": "Tendai Moyo",
                  "product": "Maize", "unit": "t", "quantity": 1}])
    plan, problems = plan_import.read_plan(db, path)
    assert plan == []
    assert any("has not been inspected" in message for _, message in problems)
