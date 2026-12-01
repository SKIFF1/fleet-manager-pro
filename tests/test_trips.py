"""Live trip monitor: states, events, the 24-hour accident clock, handover, GPS alerts, post-trip sheet, variance."""
from datetime import datetime, timedelta

import pytest

from fleet_manager import trips
from fleet_manager.database import Database

NOW = datetime(2026, 12, 1, 12, 0, 0)


def ts(hours: float) -> str:
    return (NOW + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def db(tmp_path):
    x = Database(tmp_path / "fleet.db")
    x.user = {"id": 1, "username": "ops", "full_name": "Ops Desk", "role": "Admin"}
    x.x("INSERT INTO vehicles (reg, asset_code, truck_type, speed_limit_kmh) VALUES ('ABC 1234', 'HRS-001', 'Tractor_Horse', 80)")
    x.x("INSERT INTO trailers (asset_code, plate, pouch_status, pouch_dispatch_id) VALUES ('TRL-001', 'TR 1', 'ISSUED_TO_DRIVER', 1)")
    x.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    x.x("INSERT INTO drivers (name) VALUES ('Farai Ncube')")
    x.x("""INSERT INTO dispatches (ref, date, vehicle_id, trailer_id, driver_id, co_driver_id, status, started_at,
           planned_departure_at, planned_arrival_at, distance_km, tonnage, loaded_t, planned_fuel_l)
           VALUES ('D1', '2026-12-01', 1, 1, 1, 2, 'In transit', ?, ?, ?, 500, 30, 29, 180)""",
        (ts(0.5), ts(0), ts(10)))
    trips.log(x, 1, "DEPARTED", when=ts(0.5))
    return x


def state(db):
    return db.one("SELECT trip_state FROM dispatches WHERE id=1")["trip_state"]


def test_states_follow_events(db):
    assert state(db) == trips.EN_ROUTE
    trips.log(db, 1, "CHECKPOINT", location="Kasumbalesa", delay_mins=95, when=ts(3))
    assert state(db) == trips.DELAYED
    trips.log(db, 1, "RESUMED", when=ts(4.6))
    trips.log(db, 1, "BREAKDOWN", location="Km 140", delay_mins=120, details="tyre", when=ts(6))
    assert state(db) == trips.BREAKDOWN
    trips.log(db, 1, "BREAKDOWN_CLEARED", when=ts(8))
    assert state(db) == trips.EN_ROUTE
    with pytest.raises(ValueError):
        trips.log(db, 1, "TELEPORTED")
    assert [e["event_type"] for e in trips.events(db, 1)][:3] == ["DEPARTED", "CHECKPOINT", "RESUMED"]


def test_accident_clock_and_report(db):
    trips.log(db, 1, "ACCIDENT", location="Likasi", details="minor collision", when=ts(5))
    assert state(db) == trips.ACCIDENT
    text, left = trips.accident_clock(db, 1, NOW + timedelta(hours=10))
    assert text == "19:00 left" and left == pytest.approx(19)
    text, left = trips.accident_clock(db, 1, NOW + timedelta(hours=31))
    assert text == "OVERDUE 2:00" and left < 0
    trips.log(db, 1, "ACCIDENT_REPORT_FILED", when=ts(20))
    assert trips.accident_clock(db, 1) == ("", None) and state(db) == trips.EN_ROUTE
    acc = db.one("SELECT report_filed_at FROM trip_events WHERE event_type='ACCIDENT'")
    assert acc["report_filed_at"] == ts(20)


def test_driver_handover_swaps_primary_and_co(db):
    trips.log(db, 1, "DRIVER_HANDOVER", from_driver_id=1, to_driver_id=2, location="Kolwezi", when=ts(5))
    d = db.one("SELECT driver_id, co_driver_id FROM dispatches WHERE id=1")
    assert (d["driver_id"], d["co_driver_id"]) == (2, 1)


def test_gps_alerts(db):
    for h, speed in ((1, 70), (2, 96), (2.5, 88)):
        db.x("INSERT INTO gps_points (vehicle_id, ts, lat, lon, speed) VALUES (1, ?, -11.6, 27.4, ?)", (ts(h), speed))
    d = db.one("SELECT * FROM dispatches WHERE id=1")
    alerts = trips.gps_alerts(db, d, NOW + timedelta(hours=7))
    assert alerts[0] == "Speeding: 2 fix(es) over 80 km/h, top 96 km/h"
    assert "GPS silent for 4 h" in alerts[1]


def test_board_and_close_with_custody_locks(db):
    trips.log(db, 1, "ARRIVED_DESTINATION", when=ts(9))
    b = trips.board(db, NOW + timedelta(hours=11))
    assert len(b) == 1 and b[0]["late"] is True and b[0]["last_event"].startswith("ARRIVED_DESTINATION")
    db.x("""INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer, end_odometer, fuel_litres)
            VALUES (1, 1, 1, '2026-12-01', 1000, 1540, 200)""")
    db.x("UPDATE dispatches SET status='Completed', trip_state=? WHERE id=1", (trips.RETURNED,))
    assert trips.board(db)[0]["trip_state"] == trips.RETURNED  # waiting for the trip sheet
    v = {**trips.sheet_defaults(db, 1), "keys_returned": 1, "logbook_verified": 1, "actual_fuel_issued_l": 180,
         "post_trip_refuel_l": 20, "primary_driver_km": 300, "co_driver_km": 240}
    with pytest.raises(ValueError, match="pouch"):
        trips.close_sheet(db, 1, v)
    trips.close_sheet(db, 1, {**v, "pouch_returned_to_safe": 1}, when=ts(30))
    assert state(db) == trips.CLOSED and trips.board(db) == []
    assert db.one("SELECT pouch_status FROM trailers WHERE id=1")["pouch_status"] == "DISPATCH_SAFE"
    sheet = db.one("SELECT * FROM trip_sheets WHERE dispatch_id=1")
    assert (sheet["status"], sheet["closed_by"], sheet["co_driver_km"]) == ("Verified", "Ops Desk", 240)
    var = trips.variance(db.one("SELECT * FROM dispatches WHERE id=1"), sheet)
    assert var["departure_delay_min"] == 30 and var["on_time_departure"] is False
    assert var["actual_transit_h"] == pytest.approx(8.5) and var["transit_var_pct"] == pytest.approx(-15)
    assert var["actual_km"] == 540 and var["distance_var_pct"] == pytest.approx(8)
    assert var["actual_fuel_l"] == 200 and var["fuel_var_pct"] == pytest.approx(11.11, abs=0.01)
    assert var["l_per_100km"] == pytest.approx(37.04, abs=0.01)


def test_open_accident_blocks_closing(db):
    trips.log(db, 1, "ACCIDENT", when=ts(2))
    db.x("INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date) VALUES (1, 1, 1, '2026-12-01')")
    with pytest.raises(ValueError, match="accident"):
        trips.close_sheet(db, 1, {"keys_returned": 1, "logbook_verified": 1, "pouch_returned_to_safe": 1})
