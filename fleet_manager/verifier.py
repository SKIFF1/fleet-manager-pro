"""Gate recheck and release (no Qt): the 6 document checks, substitutions, the trailer pouch and the gate pass.

Every release runs the 6 checks on the ACTUAL resources (which may differ from the plan) and stores each result
(PASS / FAIL, detail, who, when) in dispatch_verifications as one run; the first run's result is the first-time pass
rate. Any FAIL blocks the release.

1. Active status & expiry window   every required vault document of the actual truck, trailer, driver and co-driver
                                   is ACTIVE and valid until the trip's expected return
2. Serial / document number match  the numbers read from the physical documents match the ACTIVE records
                                   (EXACT, or LAST_6 characters; setting "serial_match_mode")
3. Trailer-to-document pairing     the plate on the trailer and the pouch label (asset code + plate) match the
                                   actual trailer
4. Original pouch custody          the trailer's original document pouch is in the dispatch safe (not out on a trip)
5. Driver class & eligibility      licence class fits the unit (C rigid, CE horse + trailer) for both drivers
6. Trip attachment completeness    pairing confirmation (with a trailer), waybill / loading manifest, HOD request and
                                   off-site authorization are attached and their SHA-256 matches the stored file
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta

from . import vault
from .config import TRIP_ATTACHMENTS
from .database import Database, Row

CHECKS = {1: "Active status & expiry window", 2: "Serial / document number match", 3: "Trailer-to-document pairing",
          4: "Original pouch custody", 5: "Driver class & eligibility", 6: "Trip attachment completeness"}
# licence classes accepted per unit (DRC categories, and the older class numbers already in use)
CLASS_OK = {"rigid": {"C", "CE", "E", "Class 1", "Class 2"}, "articulated": {"CE", "E", "Class 1"}}
# vault documents read at the gate for check 2 (per owner); others are covered by check 1
DRIVER_RECHECK = ("NATIONAL_DRIVING_LICENSE", "GOCONGO_INTERNAL_PERMIT")
PASS, FAIL = "PASS", "FAIL"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm(text: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def serial_matches(entered: str, expected: str, mode: str = "EXACT") -> bool:
    a, b = norm(entered), norm(expected)
    if not a or not b:
        return False
    return a[-6:] == b[-6:] if mode == "LAST_6" else a == b


def match_mode(db: Database) -> str:
    return db.setting("serial_match_mode", "EXACT") or "EXACT"


def expected_return(d: Row) -> str:
    """Date the trip should be back: planned arrival + turnaround, else the required date, else the dispatch date."""
    if d.get("planned_arrival_at"):
        back = datetime.fromisoformat(d["planned_arrival_at"][:19]) + timedelta(hours=float(d.get("planned_turnaround_h") or 0))
        return back.date().isoformat()
    return max(d.get("required_date") or "", d["date"], date.today().isoformat())


def recheck_items(db: Database, vehicle_id: int | None, trailer_id: int | None, driver_id: int | None,
                  co_driver_id: int | None) -> list[Row]:
    """The documents to read at the gate: required ACTIVE truck / trailer documents and the drivers' licence and permit.
    Keys: owner_type, owner_id, owner, doc_code, label, expected (number on the ACTIVE record)."""
    out = []
    for owner_type, oid, codes in (("vehicle", vehicle_id, None), ("trailer", trailer_id, None),
                                   ("driver", driver_id, DRIVER_RECHECK), ("driver", co_driver_id, DRIVER_RECHECK)):
        if not oid:
            continue
        for dt in vault.types_for(owner_type):
            if (codes and dt.code not in codes) or (not codes and not dt.required):
                continue
            doc = vault.active(db, owner_type, oid, dt.code)
            out.append({"owner_type": owner_type, "owner_id": oid, "owner": vault.owner_name(db, owner_type, oid),
                        "doc_code": dt.code, "label": dt.label, "expected": doc["document_number"] if doc else ""})
    return out


def _licence_ok(db: Database, driver_id: int, articulated: bool) -> tuple[bool, str]:
    dr = db.one("SELECT name, licence_class, status FROM drivers WHERE id=?", (driver_id,))
    if not dr:
        return False, "driver not found"
    allowed = CLASS_OK["articulated" if articulated else "rigid"]
    cls = (dr["licence_class"] or "").strip()
    if dr["status"] != "Active":
        return False, f"{dr['name']} is {dr['status'].lower()}"
    if cls not in allowed:
        return False, (f"{dr['name']} holds class '{cls or 'none'}'; a "
                       f"{'horse with trailer needs CE' if articulated else 'rigid truck needs C'}")
    return True, f"{dr['name']} class {cls}"


def run_checks(db: Database, dispatch_id: int, actual: dict[str, int | None], entered: dict[tuple, str],
               trailer_plate_seen: str = "", pouch_code_seen: str = "", pouch_plate_seen: str = "",
               stage: str = "RELEASE", when: str | None = None) -> list[Row]:
    """Run the 6 checks, store them as one run, and return [{check_no, check_name, result, detail}]."""
    at = when or _now()
    d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
    vid, tid = actual.get("vehicle_id"), actual.get("trailer_id")
    did, cid = actual.get("driver_id"), actual.get("co_driver_id")
    mode = match_mode(db)
    results: list[tuple[int, str, str]] = []

    # 1 active & expiry window (and required documents present)
    issues = vault.dispatch_blockers(db, vid, tid, did, cid, until=expected_return(d))
    for owner_type, oid in (("vehicle", vid), ("trailer", tid), ("driver", did), ("driver", cid)):
        if oid:
            issues += [f"{vault.owner_name(db, owner_type, oid)}: {m} not in the vault"
                       for m in vault.missing(db, owner_type, oid)]
    results.append((1, FAIL if issues else PASS, "; ".join(issues) or f"all documents valid until {expected_return(d)}"))

    # 2 serial numbers read at the gate
    bad, read = [], 0
    for item in recheck_items(db, vid, tid, did, cid):
        seen = entered.get((item["owner_type"], item["owner_id"], item["doc_code"]), "")
        if not item["expected"]:
            continue  # missing documents already fail check 1
        read += 1
        if not serial_matches(seen, item["expected"], mode):
            bad.append(f"{item['owner']} {item['label']}: read '{seen or '-'}', vault has {item['expected']}")
    results.append((2, FAIL if bad else PASS,
                    "Document mismatch: " + "; ".join(bad) if bad else f"{read} document number(s) match ({mode})"))

    # 3 trailer-to-document pairing
    if tid:
        t = db.one("SELECT asset_code, plate FROM trailers WHERE id=?", (tid,))
        wrong = [x for x, ok in (
            (f"plate on the trailer '{trailer_plate_seen or '-'}' is not {t['plate']}", norm(trailer_plate_seen) == norm(t["plate"])),
            (f"pouch label code '{pouch_code_seen or '-'}' is not {t['asset_code']}", norm(pouch_code_seen) == norm(t["asset_code"])),
            (f"pouch label plate '{pouch_plate_seen or '-'}' is not {t['plate']}", norm(pouch_plate_seen) == norm(t["plate"])),
        ) if not ok]
        results.append((3, FAIL if wrong else PASS, "; ".join(wrong) or f"trailer and pouch match {t['asset_code']} · {t['plate']}"))
    else:
        results.append((3, PASS, "no trailer on this trip"))

    # 4 original pouch custody
    if tid:
        t = db.one("SELECT asset_code, pouch_status, pouch_dispatch_id FROM trailers WHERE id=?", (tid,))
        if t["pouch_status"] == "ISSUED_TO_DRIVER" and t["pouch_dispatch_id"] != dispatch_id:
            other = db.one("SELECT ref FROM dispatches WHERE id=?", (t["pouch_dispatch_id"],))
            results.append((4, FAIL, f"original pouch of {t['asset_code']} is still out on "
                                     f"{other['ref'] if other else 'another trip'}: return it to the safe first"))
        else:
            results.append((4, PASS, f"original pouch of {t['asset_code']} is in the dispatch safe"))
    else:
        results.append((4, PASS, "no trailer pouch on this trip"))

    # 5 driver class & eligibility
    articulated = bool(tid)
    found = [_licence_ok(db, x, articulated) for x in (did, cid) if x]
    results.append((5, PASS if all(ok for ok, _ in found) and found else FAIL,
                    "; ".join(text for _, text in found) or "no driver"))

    # 6 trip attachments with a valid SHA-256
    need = [t for t in TRIP_ATTACHMENTS if tid or t != "Trailer pairing confirmation"]
    missing_att = []
    for kind in need:
        docs = db.q("SELECT id, sha256, content FROM documents WHERE entity_type='dispatch' AND entity_id=? AND doc_type=?",
                    (dispatch_id, kind))
        good = [x for x in docs if x["sha256"] and (x["content"] is None or hashlib.sha256(bytes(x["content"])).hexdigest()
                                                     == x["sha256"])]
        if not good:
            missing_att.append(kind + (" (file changed: hash mismatch)" if docs else ""))
    results.append((6, FAIL if missing_att else PASS,
                    "missing: " + ", ".join(missing_att) if missing_att else f"{len(need)} attachment(s) present, hashes valid"))

    run_no = (db.one("SELECT COALESCE(MAX(run_no), 0) AS n FROM dispatch_verifications WHERE dispatch_id=?",
                     (dispatch_id,))["n"] or 0) + 1
    import json
    checked = json.dumps({k: actual.get(k) for k in ("vehicle_id", "trailer_id", "driver_id", "co_driver_id")})
    db.many("""INSERT INTO dispatch_verifications (dispatch_id, run_no, stage, check_no, check_name, result, detail,
               checked_by, checked_at, actual_json) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [(dispatch_id, run_no, stage, n, CHECKS[n], r, detail, db.actor(), at, checked) for n, r, detail in results])
    return [{"check_no": n, "check_name": CHECKS[n], "result": r, "detail": detail} for n, r, detail in results]


def substitutions(d: Row, actual: dict[str, int | None]) -> list[str]:
    """Which resources differ from the plan (the plan is the dispatch's planned_* or, before release, its own)."""
    out = []
    for key, label in (("vehicle_id", "truck"), ("trailer_id", "trailer"), ("driver_id", "driver"),
                       ("co_driver_id", "co-driver")):
        planned = d.get(f"planned_{key}") if d.get(f"planned_{key}") is not None or d.get("released_at") else d.get(key)
        if (planned or None) != (actual.get(key) or None):
            out.append(label)
    return out


def next_gate_pass(db: Database, day: str) -> str:
    stem = f"GP-{day[2:4]}{day[5:7]}{day[8:10]}"
    n = db.one("SELECT COUNT(*) AS n FROM dispatches WHERE gate_pass_no LIKE ?", (f"{stem}-%",))["n"] + 1
    while db.one("SELECT 1 AS x FROM dispatches WHERE gate_pass_no=?", (f"{stem}-{n:02d}",)):
        n += 1
    return f"{stem}-{n:02d}"


def release(db: Database, dispatch_id: int, actual: dict[str, int | None], reason: str = "", note: str = "",
            when: str | None = None) -> str:
    """Record the release: plan snapshot, actual resources, substitution reason, gate pass, pouch issued to the
    driver. The status change to In transit is done by the caller (after the checklist and actual loaded)."""
    at = when or _now()
    d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
    subs = substitutions(d, actual)
    if subs and not reason:
        raise ValueError("Give a substitution reason: the " + ", ".join(subs) + " differ(s) from the plan.")
    gate = next_gate_pass(db, at[:10])
    with db.transaction():
        db.exec("""UPDATE dispatches SET planned_vehicle_id=COALESCE(planned_vehicle_id, vehicle_id),
                   planned_trailer_id=CASE WHEN planned_vehicle_id IS NULL THEN trailer_id ELSE planned_trailer_id END,
                   planned_driver_id=COALESCE(planned_driver_id, driver_id),
                   planned_co_driver_id=CASE WHEN planned_driver_id IS NULL THEN co_driver_id ELSE planned_co_driver_id END
                   WHERE id=?""", (dispatch_id,))
        db.exec("""UPDATE dispatches SET vehicle_id=?, trailer_id=?, driver_id=?, co_driver_id=?, substitution_reason=?,
                   substitution_note=?, released_at=?, released_by=?, gate_pass_no=? WHERE id=?""",
                (actual["vehicle_id"], actual.get("trailer_id"), actual["driver_id"], actual.get("co_driver_id"),
                 reason if subs else "", note if subs else "", at, db.actor(), gate, dispatch_id))
        if actual.get("trailer_id"):
            issue_pouch(db, actual["trailer_id"], dispatch_id, actual["driver_id"], at)
    return gate


def issue_pouch(db: Database, trailer_id: int, dispatch_id: int, driver_id: int | None, at: str) -> None:
    db.exec("UPDATE trailers SET pouch_status='ISSUED_TO_DRIVER', pouch_dispatch_id=? WHERE id=?", (dispatch_id, trailer_id))
    db.exec("INSERT INTO pouch_custody (trailer_id, dispatch_id, status, at, by_user, driver_id) VALUES (?,?,?,?,?,?)",
            (trailer_id, dispatch_id, "ISSUED_TO_DRIVER", at, db.actor(), driver_id))


def return_pouch(db: Database, trailer_id: int, notes: str = "", when: str | None = None) -> None:
    """Original trailer pouch back in the dispatch safe."""
    at = when or _now()
    t = db.one("SELECT pouch_dispatch_id FROM trailers WHERE id=?", (trailer_id,))
    with db.transaction():
        db.exec("UPDATE trailers SET pouch_status='DISPATCH_SAFE', pouch_dispatch_id=NULL WHERE id=?", (trailer_id,))
        db.exec("INSERT INTO pouch_custody (trailer_id, dispatch_id, status, at, by_user, notes) VALUES (?,?,?,?,?,?)",
                (trailer_id, t["pouch_dispatch_id"] if t else None, "DISPATCH_SAFE", at, db.actor(), notes))


def runs(db: Database, dispatch_id: int) -> list[Row]:
    return db.q("SELECT * FROM dispatch_verifications WHERE dispatch_id=? ORDER BY run_no DESC, check_no",
                (dispatch_id,))
