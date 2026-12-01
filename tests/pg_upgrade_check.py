"""Upgrade check on PostgreSQL (run by .github/workflows/postgres.yml, not by pytest).

    python tests/pg_upgrade_check.py old <dsn>   with the 2.7.0 code: create schema "fleet" and load demo data
    python tests/pg_upgrade_check.py new <dsn>   with this code: open (= upgrade) that database, then use every
                                                 new feature on it, install the Supabase layer and test its rules
                                                 as an office phone user; also a fresh install in schema "fresh"

The server needs the Supabase pieces the app relies on (auth schema, anon / authenticated roles); the workflow
creates stubs for them. Any failure exits non-zero with the reason.
"""
from __future__ import annotations

import json
import sys
import traceback
from datetime import date, timedelta

STEPS: list[str] = []


def step(name: str) -> None:
    STEPS.append(name)
    print(f"--- {name}", flush=True)


def old(dsn: str) -> None:
    from fleet_manager.database import Database
    from fleet_manager.demo import seed_demo
    db = Database(dsn=dsn, schema="fleet")
    db.user = {"id": 1, "username": "admin", "full_name": "Admin", "role": "Admin"}
    seed_demo(db)
    print("2.7.0 demo loaded:", db.one("SELECT COUNT(*) AS n FROM dispatches")["n"], "dispatches")


def new(dsn: str) -> None:
    from fleet_manager import android_access, assets, documents, kpis, plan_import, planning, vault, verifier, workshop
    from fleet_manager.analytics import Analytics
    from fleet_manager.database import Database
    from fleet_manager.report_data import REPORTS

    step("open the 2.7.0 database with 2.8.0 (schema upgrade)")
    db = Database(dsn=dsn, schema="fleet")
    db.user = {"id": 1, "username": "admin", "full_name": "Admin", "role": "Admin"}
    for table, cols in (("vehicles", {"asset_code", "truck_type", "doc_hold", "assigned_driver_id"}),
                        ("dispatches", {"trailer_id", "co_driver_id", "demand_type", "loaded_t", "gate_pass_no",
                                        "planned_vehicle_id", "released_at"}),
                        ("trailers", {"pouch_status"}), ("documents", {"sha256"}),
                        ("compliance_documents", {"status", "sha256_hash"}), ("work_orders", {"ref"}),
                        ("dispatch_verifications", {"result"}), ("pouch_custody", {"status"})):
        missing = cols - db.columns(table)
        assert not missing, f"{table} lacks {missing}"
    codes = [r["asset_code"] for r in db.q("SELECT asset_code FROM vehicles")]
    assert codes and all(codes) and len(set(codes)) == len(codes), f"asset codes not backfilled: {codes}"
    db.con.close()
    db = Database(dsn=dsn, schema="fleet")  # second start: upgrade must be repeatable
    db.user = {"id": 1, "username": "admin", "full_name": "Admin", "role": "Admin"}

    step("every report, KPIs, vault check, workshop KPIs")
    a = Analytics(db)
    s, e = (date.today() - timedelta(days=60)).isoformat(), date.today().isoformat()
    for name, fn in REPORTS.items():
        fn(a, s, e, None)
    assert set(kpis.compute(db, a, s, e)) == set(kpis.BY_KEY)
    vault.check_expiries(db)
    workshop.kpis(db, s, e)

    step("trailers, coupling, regular driver")
    horse = db.one("SELECT id FROM vehicles ORDER BY id LIMIT 1")["id"]
    db.x("UPDATE vehicles SET truck_type='Tractor_Horse' WHERE id=?", (horse,))
    tid = db.x("INSERT INTO trailers (asset_code, plate, capacity_t) VALUES (?,?,?)", ("TRL-901", "PG 901", 30))
    assets.couple(db, tid, horse, reason="pg check")
    driver = db.one("SELECT id FROM drivers ORDER BY id LIMIT 1")["id"]
    planning.set_regular_driver(db, horse, driver)

    step("compliance vault: versions, holds")
    db.x("UPDATE drivers SET licence_class='CE' WHERE id=?", (driver,))
    for owner_type, oid in (("vehicle", horse), ("trailer", tid), ("driver", driver)):
        for dt in vault.types_for(owner_type):
            if dt.required:
                vault.add_version(db, owner_type, oid, dt.code, document_number=f"{dt.code[:4]}-{oid}-123456",
                                  expiry_date=(date.today() + timedelta(days=300)).isoformat() if dt.expires else None,
                                  data=b"scan", filename="scan.pdf")
    archived_before = db.one("SELECT COUNT(*) AS n FROM compliance_documents WHERE status='EXPIRED_ARCHIVED'")["n"]
    vault.add_version(db, "vehicle", horse, "INSURANCE_SONAS", document_number="SON-RENEW-1",
                      expiry_date=(date.today() + timedelta(days=500)).isoformat(), data=b"scan2", filename="r.pdf")
    archived = db.one("SELECT COUNT(*) AS n FROM compliance_documents WHERE status='EXPIRED_ARCHIVED'")["n"]
    assert archived == archived_before + 1, (archived_before, archived)

    step("workshop job and plan import")
    wid = workshop.open_order(db, horse, "Repair", "pg check", off_road=True)
    workshop.set_status(db, wid, "In progress")
    workshop.complete(db, wid, "done", None, 10, 5)
    import tempfile
    from pathlib import Path
    tpl = plan_import.write_template(db, Path(tempfile.mkdtemp()) / "plan.xlsx")
    plan, problems = plan_import.read_plan(db, tpl)
    assert not problems, problems
    plan_import.import_plan(db, plan)

    step("release at the gate with the 6 checks")
    did = db.x("""INSERT INTO dispatches (ref, date, vehicle_id, trailer_id, driver_id, status, tonnage)
                  VALUES ('PG-REL-1', ?, ?, ?, ?, 'Planned', 20)""", (date.today().isoformat(), horse, tid, driver))
    for kind in ("Trailer pairing confirmation", "Waybill / loading manifest", "HOD request", "Off-site authorization"):
        documents.add_bytes(db, kind.encode(), f"{kind}.pdf", kind, "dispatch", did)
    actual = {"vehicle_id": horse, "trailer_id": tid, "driver_id": driver, "co_driver_id": None}
    entered = {(i["owner_type"], i["owner_id"], i["doc_code"]): i["expected"]
               for i in verifier.recheck_items(db, horse, tid, driver, None)}
    res = verifier.run_checks(db, did, actual, entered, "PG 901", "TRL-901", "PG 901")
    assert all(r["result"] == "PASS" for r in res), res
    gate = verifier.release(db, did, actual)
    assert gate.startswith("GP-")

    step("Enable Android access (Supabase layer) and its status")
    android_access.install(db)
    ready, why = android_access.status(db)
    assert ready and why == "Android access is installed.", why

    step("rules as an office phone user (role authenticated)")
    claims = json.dumps({"sub": "00000000-0000-0000-0000-000000000001", "email": "tendai@users.fleet.invalid",
                         "app_metadata": {"role": "office", "full_name": "Tendai (phone)"}})
    cur = db.con

    def as_phone(sql: str, params: tuple = ()) -> list:
        with cur.transaction():
            cur.execute("SET LOCAL ROLE authenticated")
            cur.execute("SELECT set_config('request.jwt.claims', %s, true)", (claims,))
            cur.execute("SET LOCAL search_path TO fleet, public")
            return cur.execute(sql, params).fetchall()

    def refused(sql: str, params: tuple, words: str) -> None:
        try:
            as_phone(sql, params)
        except Exception as exc:  # noqa: BLE001
            assert words.lower() in str(exc).lower(), f"wrong error: {exc}"
            return
        raise AssertionError(f"not refused: {sql}")

    rows = as_phone("SELECT count(*) AS n FROM fleet.v_dispatches")
    assert rows[0]["n"] > 0
    payload = {"ref": "PG-PHONE-1", "date": date.today().isoformat(), "vehicle_id": horse, "driver_id": driver,
               "trailer_id": tid, "demand_type": "Customer order", "requested_by": "PG",
               "lines": [{"product": "Copper", "unit": "t", "quantity": 20, "weight_t": 20}]}
    new_id = as_phone("SELECT fleet.save_dispatch(%s::jsonb) AS id", (json.dumps(payload),))[0]["id"]
    assert as_phone("SELECT status, trailer_id FROM fleet.dispatches WHERE id=%s", (new_id,))[0]["status"] == "Planned"
    refused("SELECT fleet.start_trip(%s, %s)", (new_id, f"{date.today()} 07:00:00"), "checklist")
    refused("UPDATE fleet.dispatches SET status='In transit' WHERE id=%s", (new_id,), "checklist")
    as_phone("SELECT fleet.record_loaded(%s, %s::jsonb, %s)",
             (new_id, json.dumps([{"line_no": 1, "loaded_qty": 19.5, "loaded_weight_t": 19.5}]), f"{date.today()} 06:50"))
    assert as_phone("SELECT next_asset_code AS c FROM fleet.next_asset_code('HRS')")[0]["c"].startswith("HRS-")
    as_phone("SELECT fleet.set_regular_driver(%s, %s)", (horse, driver))
    # an expired document puts the trailer on hold: the phone can no longer plan with it
    db.x("UPDATE trailers SET doc_hold='DOCUMENT_HOLD: test' WHERE id=?", (tid,))
    payload["ref"] = "PG-PHONE-2"
    refused("SELECT fleet.save_dispatch(%s::jsonb)", (json.dumps(payload),), "document hold")
    db.x("UPDATE trailers SET doc_hold='' WHERE id=?", (tid,))
    # live trip events from the phone on the released trip
    with db.transaction():
        db.allow_history_load()
        db.exec("UPDATE dispatches SET status='In transit', started_at=? WHERE id=?", (f"{date.today()} 06:00:00", did))
    as_phone("SELECT fleet.log_trip_event(%s, 'CHECKPOINT', %s, 'Kasumbalesa', '', 90)", (did, f"{date.today()} 09:00:00"))
    as_phone("SELECT fleet.log_trip_event(%s, 'ACCIDENT', %s, 'Likasi', 'minor collision', 0)",
             (did, f"{date.today()} 11:00:00"))
    st = db.one("SELECT trip_state FROM dispatches WHERE id=?", (did,))["trip_state"]
    assert st == "ACCIDENT_ALERT", st
    due = db.one("SELECT report_due_at FROM trip_events WHERE dispatch_id=? AND event_type='ACCIDENT'", (did,))
    assert due["report_due_at"] == f"{date.today() + timedelta(days=1)} 11:00:00", due
    refused("SELECT fleet.log_trip_event(%s, 'ACCIDENT', %s, '', '', 0)", (did, f"{date.today()} 12:00:00"), "describe")
    # anonymous callers see nothing
    try:
        with cur.transaction():
            cur.execute("SET LOCAL ROLE anon")
            cur.execute("SELECT count(*) FROM fleet.dispatches")
        raise AssertionError("anon could read dispatches")
    except AssertionError:
        raise
    except Exception:  # noqa: BLE001  permission denied, as intended
        pass

    step("phone gate recheck and release (server-side 6 checks)")
    pid = db.x("""INSERT INTO dispatches (ref, date, vehicle_id, trailer_id, driver_id, status, tonnage)
                  VALUES ('PG-GATE-1', ?, ?, ?, ?, 'Planned', 18)""", (date.today().isoformat(), horse, tid, driver))
    db.x("UPDATE trailers SET pouch_status='DISPATCH_SAFE', pouch_dispatch_id=NULL WHERE id=?", (tid,))
    for kind in ("Trailer pairing confirmation", "Waybill / loading manifest", "HOD request", "Off-site authorization"):
        documents.add_bytes(db, (kind + " 2").encode(), f"{kind}.pdf", kind, "dispatch", pid)
    items = as_phone("SELECT fleet.recheck_items(%s, %s, %s, NULL) AS j", (horse, tid, driver))[0]["j"]
    assert items and all("expected" not in i and "document_number" not in i for i in items), items
    numbers = {i["key"]: db.one("SELECT document_number FROM compliance_documents WHERE owner_type=? AND owner_id=? "
                                "AND doc_code=? AND status='ACTIVE'", (i["owner_type"], i["owner_id"], i["doc_code"]))
               ["document_number"] for i in items}
    first_key = items[0]["key"]
    scanned = as_phone("SELECT fleet.match_scan(%s::jsonb, %s) AS j",
                       (json.dumps(items), "POLICE " + numbers[first_key].replace("0", "O")))[0]["j"]
    assert scanned == {first_key: numbers[first_key]}, scanned
    actual = {"vehicle_id": horse, "trailer_id": tid, "driver_id": driver, "co_driver_id": None}
    at = f"{date.today()} 05:30:00"
    wrong = {**numbers, first_key: "WRONG-1"}
    res = as_phone("SELECT fleet.run_gate_checks(%s, %s::jsonb, %s::jsonb, %s, %s, %s, %s) AS j",
                   (pid, json.dumps(actual), json.dumps(wrong), "PG 901", "TRL-901", "PG 901", at))[0]["j"]
    assert [r["result"] for r in res] == ["PASS", "FAIL", "PASS", "PASS", "PASS", "PASS"], res
    refused("SELECT fleet.release_dispatch(%s, %s::jsonb, '', '', %s)", (pid, json.dumps(actual), at), "recheck")
    res = as_phone("SELECT fleet.run_gate_checks(%s, %s::jsonb, %s::jsonb, %s, %s, %s, %s) AS j",
                   (pid, json.dumps(actual), json.dumps(numbers), "PG 901", "TRL-901", "PG 901", at))[0]["j"]
    assert all(r["result"] == "PASS" for r in res), res
    refused("SELECT fleet.release_dispatch(%s, %s::jsonb, 'BREAKDOWN', '', %s)",
            (pid, json.dumps({**actual, "co_driver_id": driver}), at), "changed after the recheck")
    refused("SELECT fleet.release_dispatch(%s, %s::jsonb, '', '', %s)", (pid, json.dumps(actual), at), "checklist")
    from fleet_manager.ui.pre_dispatch import CHECKLISTS
    for cat, its in CHECKLISTS:
        for it in its:
            db.x("INSERT INTO dispatch_checks (dispatch_id, category, item, status) VALUES (?,?,?,'Pass')", (pid, cat, it))
    db.x("INSERT INTO dispatch_handover (dispatch_id, acknowledged) VALUES (?, 1)", (pid,))
    gate = as_phone("SELECT fleet.release_dispatch(%s, %s::jsonb, '', '', %s) AS g", (pid, json.dumps(actual), at))[0]["g"]
    row = db.one("SELECT status, trip_state, gate_pass_no FROM dispatches WHERE id=?", (pid,))
    assert (row["status"], row["trip_state"], row["gate_pass_no"]) == ("In transit", "DISPATCHED_EN_ROUTE", gate), row
    assert db.one("SELECT pouch_status FROM trailers WHERE id=?", (tid,))["pouch_status"] == "ISSUED_TO_DRIVER"

    step("phone vault: add a version, hold follows")
    vid = as_phone("SELECT fleet.add_vault_version(%s::jsonb) AS id", (json.dumps({
        "owner_type": "trailer", "owner_id": tid, "doc_code": "TRAILER_INSURANCE", "document_number": "ti-phone-1",
        "expiry_date": (date.today() - timedelta(days=2)).isoformat(), "storage_path": "office/x/scan.jpg",
        "filename": "scan.jpg", "sha256": "ab" * 32, "size_bytes": 1234, "at": f"{date.today()} 08:00:00"}),))[0]["id"]
    new_doc = db.one("SELECT * FROM compliance_documents WHERE id=?", (vid,))
    assert (new_doc["status"], new_doc["capture_device"], new_doc["document_number"]) == ("ACTIVE", "MOBILE", "TI-PHONE-1")
    hold = db.one("SELECT doc_hold FROM trailers WHERE id=?", (tid,))["doc_hold"]
    assert hold.startswith("DOCUMENT_HOLD: Trailer insurance TI-PHONE-1 expired"), hold
    listing = as_phone("SELECT fleet.vault_list('trailer', %s) AS j", (tid,))[0]["j"]
    assert any(x["doc_code"] == "TRAILER_INSURANCE" and x["days_left"] == -2 for x in listing), listing

    step("fresh 2.8.0 install with demo data (schema fresh)")
    from fleet_manager.demo import seed_demo
    fresh = Database(dsn=dsn, schema="fresh")
    fresh.user = db.user
    seed_demo(fresh)
    a2 = Analytics(fresh)
    for name, fn in REPORTS.items():
        fn(a2, s, e, None)
    print(f"ALL {len(STEPS)} STEPS PASSED")


if __name__ == "__main__":
    try:
        {"old": old, "new": new}[sys.argv[1]](sys.argv[2])
    except Exception:
        traceback.print_exc()
        print(f"FAILED during: {STEPS[-1] if STEPS else sys.argv[1]}")
        sys.exit(1)
