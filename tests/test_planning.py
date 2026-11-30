"""Planning logic on a fresh local database: regular drivers, actual loaded, variance."""

import pytest

from fleet_manager import planning
from fleet_manager.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "fleet.db")
    d.x("INSERT INTO vehicles (reg, capacity_t) VALUES ('AAA 111', 30)")
    d.x("INSERT INTO vehicles (reg, capacity_t) VALUES ('BBB 222', 30)")
    d.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    d.x("INSERT INTO drivers (name) VALUES ('Farai Ncube')")
    return d


def test_regular_driver_history_and_one_truck_per_driver(db):
    planning.set_regular_driver(db, 1, 1, "2026-01-01")
    assert planning.regular_driver(db, 1) == 1
    notes = planning.set_regular_driver(db, 2, 1, "2026-02-01")  # Tendai moves to BBB 222
    assert notes == ["moved from AAA 111"]
    assert planning.regular_driver(db, 1) is None and planning.regular_driver(db, 2) == 1
    planning.set_regular_driver(db, 2, 2, "2026-03-01")
    h = planning.assignment_history(db, vehicle_id=2)
    assert [(r["driver"], r["from_date"], r["to_date"]) for r in h] == [
        ("Farai Ncube", "2026-03-01", None), ("Tendai Moyo", "2026-02-01", "2026-03-01")]
    assert planning.assignment_history(db, vehicle_id=1)[0]["to_date"] == "2026-02-01"
    assert planning.set_regular_driver(db, 2, 2) == []  # no change, no new history row
    assert len(planning.assignment_history(db, vehicle_id=2)) == 2


def test_record_loaded_and_variance(db):
    did = db.x("INSERT INTO dispatches (ref, date, vehicle_id, driver_id, tonnage) VALUES ('D1', '2026-01-05', 1, 1, 30)")
    l1 = db.x("INSERT INTO dispatch_lines (dispatch_id, line_no, product, unit, quantity, weight_t) "
              "VALUES (?, 1, 'Maize', 't', 20, 20)", (did,))
    db.x("INSERT INTO dispatch_lines (dispatch_id, line_no, product, unit, quantity, weight_t) "
         "VALUES (?, 2, 'Rice', 'bags', 200, 10)", (did,))
    total = planning.record_loaded(db, did, [(l1, 19.5, 19.5)], "2026-01-05 08:00:00")
    assert total == pytest.approx(29.5)  # the line not recorded counts as loaded as planned
    d = db.one("SELECT loaded_t, loaded_at, loaded_by FROM dispatches WHERE id=?", (did,))
    assert (d["loaded_t"], d["loaded_at"], d["loaded_by"]) == (29.5, "2026-01-05 08:00:00", "System")
    assert planning.variance(20, 19.5) == (-0.5, -2.5, "SHORT")
    assert planning.variance(20, 20.2)[2] == ""
    assert planning.variance(10, None) == (0.0, 0.0, "")


def test_weight_for():
    assert planning.weight_for("t", 5) == 5
    assert planning.weight_for("kg", 2500) == 2.5
    assert planning.weight_for("bags", 100, 4.0) == 4.0


def test_requesters_and_contact(db):
    db.x("INSERT INTO customers (name, contact, phone) VALUES ('OK Mart', 'Rudo', '0772 000 111')")
    db.x("INSERT INTO dispatches (ref, date, vehicle_id, driver_id, requested_by, requester_contact) "
         "VALUES ('D2', '2026-01-06', 1, 1, 'Bulawayo branch', 'Sipho 0712')")
    assert planning.requesters(db) == ["OK Mart", "Bulawayo branch"]
    assert planning.requester_contact(db, "ok mart") == "Rudo 0772 000 111"
    assert planning.requester_contact(db, "Bulawayo branch") == "Sipho 0712"
