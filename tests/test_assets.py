"""Asset codes, trailers, coupling history and trailer / co-driver on dispatches."""
import pytest
from openpyxl import load_workbook

from fleet_manager import assets, plan_import
from fleet_manager.analytics import Analytics
from fleet_manager.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "fleet.db")
    d.x("INSERT INTO vehicles (reg, capacity_t, truck_type, asset_code) VALUES ('ABC 1234', 0, 'Tractor_Horse', 'HRS-001')")
    d.x("INSERT INTO vehicles (reg, capacity_t, truck_type, asset_code) VALUES ('ADH 5678', 0, 'Tractor_Horse', 'HRS-002')")
    d.x("INSERT INTO vehicles (reg, capacity_t, truck_type, asset_code) VALUES ('AGK 3456', 8, 'Rigid_Truck', 'RGD-001')")
    for code, plate, cap in (("TRL-001", "TR 1", 30), ("TRL-002", "TR 2", 34)):
        d.x("INSERT INTO trailers (asset_code, plate, capacity_t) VALUES (?,?,?)", (code, plate, cap))
    d.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    d.x("INSERT INTO drivers (name) VALUES ('Farai Ncube')")
    return d


def test_codes_and_backfill(db, tmp_path):
    assert assets.next_code(db, "HRS") == "HRS-003" and assets.next_code(db, "TRL") == "TRL-003"
    assert assets.code_problem(db, "hrs-001", "vehicles") == "Asset code HRS-001 is already used."
    assert assets.code_problem(db, "HRS-001", "vehicles", own_id=1) is None
    assert "e.g. HRS-001" in assets.code_problem(db, "horse1", "vehicles")
    db.x("INSERT INTO vehicles (reg, truck_type) VALUES ('NEW 1', 'Tractor_Horse')")  # no code yet
    db.x("INSERT INTO vehicles (reg) VALUES ('NEW 2')")
    db.con.close()
    again = Database(tmp_path / "fleet.db")  # opening the database fills in the codes
    assert [r["asset_code"] for r in again.q("SELECT asset_code FROM vehicles WHERE reg LIKE 'NEW%' ORDER BY reg")] == [
        "HRS-003", "RGD-002"]
    assert assets.unit_label("HRS-001", "ABC 1234") == "HRS-001 · ABC 1234"
    assert assets.find_unit(again, "abc1234")["asset_code"] == "HRS-001"
    assert assets.find_unit(again, "trl-002", "trailers")["plate"] == "TR 2"


def test_couple_swap_and_history(db):
    assets.couple(db, 1, 1, reason="first", when="2026-01-01 08:00:00")
    assert assets.coupled_trailer(db, 1)["asset_code"] == "TRL-001"
    notes = assets.couple(db, 2, 1, reason="swap", when="2026-01-05 08:00:00")  # TRL-002 replaces TRL-001
    assert notes == ["TRL-001 · TR 1 uncoupled"]
    notes = assets.couple(db, 2, 2, when="2026-01-06 08:00:00")  # moved to the other horse
    assert notes == ["taken from HRS-001 · ABC 1234"] and assets.coupled_trailer(db, 1) is None
    h = assets.coupling_history(db, trailer_id=2)
    assert [(r["horse_code"], r["coupled_at"][:10], (r["uncoupled_at"] or "")[:10]) for r in h] == [
        ("HRS-002", "2026-01-06", ""), ("HRS-001", "2026-01-05", "2026-01-06")]
    with pytest.raises(ValueError, match="rigid truck"):
        assets.couple(db, 1, 3)
    assets.uncouple(db, 2)
    assert assets.coupled_trailer(db, 2) is None


def test_capacity_uses_the_trailer(db):
    assert assets.capacity(db, 1, 2) == 34 and assets.capacity(db, 3, None) == 8
    did = db.x("INSERT INTO dispatches (ref, date, vehicle_id, driver_id, trailer_id, tonnage) "
               "VALUES ('D1', '2026-01-02', 1, 1, 1, 33)")
    issues = Analytics(db).issues(db.one("SELECT * FROM dispatches WHERE id=?", (did,)))
    assert "Overload: 33.0 t on 30.0 t capacity" in issues


def test_plan_import_trailer_and_co_driver(db, tmp_path):
    assets.couple(db, 1, 1)
    path = plan_import.write_template(db, tmp_path / "plan.xlsx")
    wb = load_workbook(path)
    ws = wb[plan_import.SHEET]
    ws.delete_rows(2, ws.max_row)
    keys = [c[1] for c in plan_import.COLUMNS]
    rows = [
        {"date": "2026-02-01", "truck": "HRS-001", "driver": "Tendai Moyo", "co_driver": "Farai Ncube",
         "product": "Copper", "unit": "t", "quantity": 28},  # trailer from the horse: TRL-001
        {"date": "2026-02-01", "truck": "ADH 5678", "trailer": "TRL-002", "driver": "Farai Ncube",
         "product": "Copper", "unit": "t", "quantity": 34},
        {"date": "2026-02-01", "truck": "RGD-001", "trailer": "TR 2", "driver": "Farai Ncube", "product": "Maize",
         "unit": "t", "quantity": 4},  # rigid with a trailer
        {"date": "2026-02-01", "truck": "HRS-002", "driver": "Tendai Moyo", "co_driver": "Tendai Moyo",
         "product": "Maize", "unit": "t", "quantity": 4},  # same person twice
    ]
    for r, row in enumerate(rows, start=2):
        for k, v in row.items():
            ws.cell(row=r, column=keys.index(k) + 1, value=v)
    wb.save(path)
    plan, problems = plan_import.read_plan(db, path)
    assert [n for n, _ in problems] == [4, 5]
    assert "rigid truck" in problems[0][1] and "different person" in problems[1][1]
    assert [(d.reg, d.trailer, d.co_driver) for d in plan] == [
        ("HRS-001 · ABC 1234", "TRL-001 · TR 1", "Farai Ncube"), ("HRS-002 · ADH 5678", "TRL-002 · TR 2", "")]
    assert plan[0].ref == "DSP-260201-HRS-001"
    ids = plan_import.import_plan(db, plan)
    d = db.one("SELECT trailer_id, co_driver_id FROM dispatches WHERE id=?", (ids[0],))
    assert (d["trailer_id"], d["co_driver_id"]) == (1, 2)
