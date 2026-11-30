"""Gate recheck: the 6 checks, substitutions with reason codes, gate pass and trailer pouch custody."""
from datetime import date, timedelta

import pytest

from fleet_manager import documents, vault, verifier
from fleet_manager.database import Database

TODAY = date.today()


def d(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.fixture
def db(tmp_path):
    x = Database(tmp_path / "fleet.db")
    x.user = {"id": 1, "username": "gate", "full_name": "Gate Officer", "role": "Admin"}
    x.x("INSERT INTO vehicles (reg, asset_code, truck_type) VALUES ('ABC 1234', 'HRS-001', 'Tractor_Horse')")
    x.x("INSERT INTO vehicles (reg, asset_code, truck_type) VALUES ('ADH 5678', 'HRS-002', 'Tractor_Horse')")
    x.x("INSERT INTO trailers (asset_code, plate) VALUES ('TRL-001', 'TR 7781')")
    x.x("INSERT INTO drivers (name, licence_class) VALUES ('Tendai Moyo', 'CE')")
    x.x("INSERT INTO drivers (name, licence_class) VALUES ('Farai Ncube', 'C')")
    for owner_type, oid in (("vehicle", 1), ("vehicle", 2), ("trailer", 1), ("driver", 1), ("driver", 2)):
        for dt in vault.types_for(owner_type):
            if dt.required:
                vault.add_version(x, owner_type, oid, dt.code, document_number=f"{dt.code[:4]}-{owner_type[0]}{oid}-123456",
                                  expiry_date=d(200) if dt.expires else None)
    x.x("""INSERT INTO dispatches (ref, date, vehicle_id, trailer_id, driver_id, status, required_date)
           VALUES ('D1', ?, 1, 1, 1, 'Planned', ?)""", (d(0), d(3)))
    return x


def attach_all(db, did=1):
    for kind in ("Trailer pairing confirmation", "Waybill / loading manifest", "HOD request", "Off-site authorization"):
        documents.add_bytes(db, f"{kind} scan".encode(), f"{kind}.pdf", kind, "dispatch", did)


def read_all(db, actual):
    return {(i["owner_type"], i["owner_id"], i["doc_code"]): i["expected"]
            for i in verifier.recheck_items(db, actual["vehicle_id"], actual.get("trailer_id"), actual["driver_id"],
                                            actual.get("co_driver_id"))}


ACTUAL = {"vehicle_id": 1, "trailer_id": 1, "driver_id": 1, "co_driver_id": None}


def test_all_six_pass_and_are_stored(db):
    attach_all(db)
    res = verifier.run_checks(db, 1, ACTUAL, read_all(db, ACTUAL), "TR 7781", "trl-001", "TR7781")
    assert [r["result"] for r in res] == ["PASS"] * 6
    assert len(verifier.runs(db, 1)) == 6 and verifier.runs(db, 1)[0]["checked_by"] == "Gate Officer"


def test_failures(db):
    db.x("UPDATE drivers SET licence_class='C' WHERE id=1")  # C is not enough for horse + trailer
    entered = read_all(db, ACTUAL)
    key = ("vehicle", 1, "INSURANCE_SONAS")
    entered[key] = "SOMETHING-ELSE"
    res = {r["check_no"]: r for r in verifier.run_checks(db, 1, ACTUAL, entered, "TR 7781", "TRL-002", "TR 7781")}
    assert res[1]["result"] == "PASS"
    assert res[2]["result"] == "FAIL" and "Document mismatch" in res[2]["detail"]
    assert res[3]["result"] == "FAIL" and "TRL-002" in res[3]["detail"]
    assert res[5]["result"] == "FAIL" and "needs CE" in res[5]["detail"]
    assert res[6]["result"] == "FAIL" and "Waybill / loading manifest" in res[6]["detail"]
    assert {r["run_no"] for r in verifier.runs(db, 1)} == {1}


def test_last6_mode_and_expiry_window(db):
    assert verifier.serial_matches("xx 123456", "INSU-v1-123456", "LAST_6")
    assert not verifier.serial_matches("xx 123456", "INSU-v1-123456", "EXACT")
    assert verifier.serial_matches("insu v1 123456", "INSU-v1-123456", "EXACT")  # spacing and case ignored
    vault.add_version(db, "vehicle", 1, "TRANSPORT_PERMIT", document_number="TRAN-v1-999999", expiry_date=d(1))
    attach_all(db)
    res = verifier.run_checks(db, 1, ACTUAL, read_all(db, ACTUAL), "TR 7781", "TRL-001", "TR 7781")
    assert res[0]["result"] == "FAIL" and "before the trip ends" in res[0]["detail"]  # expires before required date


def test_release_substitution_gate_pass_and_pouch(db):
    actual = {"vehicle_id": 2, "trailer_id": 1, "driver_id": 1, "co_driver_id": 2}
    with pytest.raises(ValueError, match="truck, co-driver"):
        verifier.release(db, 1, actual)
    gate = verifier.release(db, 1, actual, "BREAKDOWN", "HRS-001 gearbox", when=f"{d(0)} 06:00:00")
    assert gate == f"GP-{d(0)[2:4]}{d(0)[5:7]}{d(0)[8:10]}-01"
    r = db.one("SELECT * FROM dispatches WHERE id=1")
    assert (r["planned_vehicle_id"], r["vehicle_id"], r["planned_co_driver_id"], r["co_driver_id"]) == (1, 2, None, 2)
    assert (r["substitution_reason"], r["released_by"]) == ("BREAKDOWN", "Gate Officer")
    t = db.one("SELECT pouch_status, pouch_dispatch_id FROM trailers WHERE id=1")
    assert (t["pouch_status"], t["pouch_dispatch_id"]) == ("ISSUED_TO_DRIVER", 1)
    # another trip cannot take the trailer while its pouch is out
    db.x("INSERT INTO dispatches (ref, date, vehicle_id, trailer_id, driver_id, status) VALUES ('D2', ?, 1, 1, 1, 'Planned')",
         (d(1),))
    res = verifier.run_checks(db, 2, ACTUAL, {}, "TR 7781", "TRL-001", "TR 7781")
    assert res[3]["result"] == "FAIL" and "D1" in res[3]["detail"]
    verifier.return_pouch(db, 1, "back at base")
    assert db.one("SELECT pouch_status FROM trailers WHERE id=1")["pouch_status"] == "DISPATCH_SAFE"
    assert [c["status"] for c in db.q("SELECT status FROM pouch_custody ORDER BY id")] == ["ISSUED_TO_DRIVER", "DISPATCH_SAFE"]
