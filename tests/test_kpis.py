"""KPI catalogue: per-user choice, figures, comparison with the previous period."""
from datetime import date, timedelta

import pytest

from fleet_manager import kpis
from fleet_manager.analytics import Analytics
from fleet_manager.database import Database


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "fleet.db")
    d.user = {"id": 1, "username": "anna", "full_name": "Anna", "role": "Admin"}
    d.x("INSERT INTO vehicles (reg, capacity_t, odometer) VALUES ('ABC 1234', 10, 1000)")
    d.x("INSERT INTO drivers (name) VALUES ('Tendai Moyo')")
    today = date.today()
    rows = [  # (days ago, status, tonnes, loaded t, required in days, completed days after, requested by)
        (2, "Completed", 10, 9.5, 1, 1, "OK Mart"), (3, "Completed", 8, 8, 0, 1, "Bulawayo branch"),
        (4, "In transit", 6, 6, 2, None, "OK Mart"), (5, "Planned", 5, None, 3, None, ""),
        (40, "Completed", 10, 10, 1, 0, "OK Mart"),  # previous period
    ]
    for i, (ago, status, t, lt, req, done, who) in enumerate(rows):
        day = today - timedelta(days=ago)
        d.x("""INSERT INTO dispatches (ref, date, vehicle_id, driver_id, status, tonnage, loaded_t, loaded_at,
               required_date, completed_at, requested_by, distance_km, revenue)
               VALUES (?,?,1,1,?,?,?,?,?,?,?,100,500)""",
            (f"D{i}", day.isoformat(), status, t, lt, day.isoformat() if lt is not None else None,
             (day + timedelta(days=req)).isoformat(),
             (day + timedelta(days=done)).isoformat() + " 15:00:00" if done is not None else None, who))
    return d


def test_selection_is_per_user_with_defaults(db):
    assert kpis.selection(db) == list(kpis.DEFAULT)
    kpis.set_selection(db, ["margin_pct", "nonsense", "dispatches"])
    assert kpis.selection(db) == ["margin_pct", "dispatches"]
    assert kpis.selection(db, "someone_else") == list(kpis.DEFAULT)


def test_compute_covers_the_catalogue_and_figures(db):
    today = date.today()
    v = kpis.compute(db, Analytics(db), (today - timedelta(days=29)).isoformat(), today.isoformat())
    assert set(v) == set(kpis.BY_KEY)
    assert (v["dispatches"], v["completed"], v["open_now"]) == (4, 2, 2)
    assert v["on_time_pct"] == 50  # D0 one day early... D0 on its required day, D1 a day late
    assert v["tonnes_planned"] == 29 and v["tonnes_loaded"] == 23.5
    assert v["load_accuracy_pct"] == pytest.approx(23.5 / 24 * 100)
    assert v["short_loads"] == 1 and v["requesters"] == 2


def test_change_and_scorecard(db):
    k = kpis.BY_KEY
    assert kpis.change(k["margin_pct"], 12.0, 10.0) == ("▲ 2.0 pts", "ok")
    assert kpis.change(k["cost_per_km"], 1.2, 1.0) == ("▲ 20%", "bad")
    assert kpis.change(k["dispatches"], 5, 4)[1] == "idle"
    assert kpis.change(k["open_now"], 5, 4) == ("", "idle")
    assert kpis.fmt(k["on_time_pct"], 50) == "50.0%"
    today = date.today()
    rows = kpis.scorecard(db, Analytics(db), (today - timedelta(days=29)).isoformat(), today.isoformat(),
                          ["dispatches", "on_time_pct", "open_now"])
    assert [r["KPI"] for r in rows] == ["Dispatches", "Delivered on time %", "Open dispatches now"]
    assert rows[0]["Previous period"] == 1 and rows[1]["Trend"] == "Worse"
    assert rows[2]["Previous period"] is None
