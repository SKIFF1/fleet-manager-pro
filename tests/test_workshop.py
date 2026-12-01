"""Work orders: defects, service due, truck status, completion into the service history, KPIs and targets."""
from datetime import date, datetime, time, timedelta

import pytest

from fleet_manager import workshop
from fleet_manager.analytics import Analytics
from fleet_manager.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "fleet.db")
    old = (date.today() - timedelta(days=200)).isoformat()
    d.x("""INSERT INTO vehicles (reg, odometer, service_interval_km, service_interval_days, last_service_km,
           last_service_date) VALUES ('ABC 1234', 25000, 10000, 180, 10000, ?)""", (old,))  # overdue
    d.x("""INSERT INTO vehicles (reg, odometer, service_interval_km, service_interval_days, last_service_km,
           last_service_date) VALUES ('ADH 5678', 12000, 10000, 180, 10000, ?)""", (date.today().isoformat(),))
    d.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    d.x("INSERT INTO dispatches (ref, date, vehicle_id, driver_id) VALUES ('D1', ?, 1, 1)", (date.today().isoformat(),))
    return d


def test_defect_opens_one_order_and_updates_it(db):
    a = workshop.defect_from_check(db, 1, "Brakes work", "Pulls to the left")
    b = workshop.defect_from_check(db, 1, "Brakes work", "Pulls to the left, grinding noise")
    assert a == b
    w = db.one("SELECT * FROM work_orders WHERE id=?", (a,))
    assert (w["kind"], w["priority"], w["source"], w["off_road"], w["status"]) == ("Defect", "High", "Checklist", 1, "Open")
    assert "grinding" in w["description"] and "D1" in w["description"]
    assert w["due_date"] == (date.today() + timedelta(days=2)).isoformat()


def test_service_due_only_for_trucks_that_need_it_and_only_once(db):
    an = Analytics(db)
    ids = workshop.service_due_orders(db, an)
    assert len(ids) == 1
    w = db.one("SELECT * FROM work_orders WHERE id=?", (ids[0],))
    assert (w["vehicle_id"], w["kind"], w["priority"], w["due_km"]) == (1, "Service", "High", 20000)
    assert workshop.service_due_orders(db, an) == []  # already has an open service job


def test_off_road_job_puts_truck_in_workshop_and_back(db):
    wid = workshop.open_order(db, 1, "Service", "Service", off_road=True)
    other = workshop.open_order(db, 1, "Tyres", "Two front tyres", off_road=True)
    workshop.set_status(db, wid, "In progress")
    workshop.set_status(db, other, "Waiting parts")
    assert db.one("SELECT status FROM vehicles WHERE id=1")["status"] == "In workshop"
    workshop.complete(db, wid, "Oil, filters", 25100, 120.0, 80.0)
    assert db.one("SELECT status FROM vehicles WHERE id=1")["status"] == "In workshop"  # tyres still waiting
    workshop.set_status(db, other, "Cancelled")
    v = db.one("SELECT status, last_service_km, last_service_date, odometer FROM vehicles WHERE id=1")
    assert (v["status"], v["last_service_km"], v["last_service_date"], v["odometer"]) == (
        "Active", 25100, date.today().isoformat(), 25100)
    log = db.one("SELECT * FROM service_logs WHERE vehicle_id=1")
    assert log["cost"] == 200.0 and "Oil, filters" in log["description"]
    with pytest.raises(ValueError):
        workshop.set_status(db, wid, "Done")


def test_kpis_and_scorecard(db):
    today = date.today()
    t = lambda days: (today - timedelta(days=days)).isoformat() + " 08:00:00"  # noqa: E731
    on_time = workshop.open_order(db, 1, "Repair", "Lights", due_date=today.isoformat(), when=t(5))
    late = workshop.open_order(db, 2, "Service", "Service", due_date=(today - timedelta(days=3)).isoformat(),
                               off_road=True, when=t(6))
    workshop.set_status(db, late, "In progress", when=t(5))
    workshop.complete(db, late, "", None, 300, 0, when=t(1))  # 4 days off the road
    workshop.complete(db, on_time, "", None, 50, 0, when=t(2))
    workshop.open_order(db, 1, "Repair", "Mirror", due_date=(today - timedelta(days=1)).isoformat())
    k = workshop.kpis(db, (today - timedelta(days=9)).isoformat(), today.isoformat())
    assert (k["Jobs opened"], k["Jobs done"], k["Open now"], k["Overdue now"]) == (3, 2, 1, 1)
    assert k["Jobs done on time %"] == 50 and k["Services on time %"] == 0
    assert k["Longest off-road days"] == 4.0 and k["Downtime days"] == 4.0
    # 2 trucks, 96 off-road hours; the period runs from 9 days ago to now (today counts only up to now)
    hours = (datetime.now() - datetime.combine(today - timedelta(days=9), time())).total_seconds() / 3600
    assert k["Fleet availability %"] == pytest.approx((1 - 96 / (2 * hours)) * 100, abs=0.2)
    assert k["Workshop cost"] == 350
    workshop.set_targets(db, {"wo_target_max_days": 5})
    card = {r["KPI"]: r["Status"] for r in workshop.scorecard(db, (today - timedelta(days=9)).isoformat(),
                                                              today.isoformat())}
    assert card["Longest off-road days"] == "Met" and card["Jobs done on time %"] == "Missed"
    assert [w["ref"] for w in workshop.orders(db, "Open")] == [db.one(
        "SELECT ref FROM work_orders WHERE title='Mirror'")["ref"]]
