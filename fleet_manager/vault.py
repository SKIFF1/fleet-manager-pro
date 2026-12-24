"""Compliance document vault (no Qt): versioned DRC documents for horses / trucks, trailers and drivers.

- One ACTIVE record per owner and document type. Renewing (a new version) moves the previous one to
  EXPIRED_ARCHIVED, keeping its scan, number, dates and who archived it.
- Every record keeps the scan's SHA-256, size, capture device (PC / MOBILE) and mode (SCAN / FILE_UPLOAD); the file
  itself is in the documents store (so it can be viewed, printed and synced like any other document).
- check_expiries() runs on start-up and every 6 hours: <= 30 days left is EXPIRING_SOON; an expired document puts
  its owner on hold (DOCUMENT_HOLD, or EVALUATION_OVERDUE for a lapsed 6-month driver re-evaluation). An owner on
  hold cannot be put on a dispatch or start a trip (dispatch_blockers()).
- Renewing a document that the old truck / driver record also tracks (insurance, contrôle technique, vignette,
  driving licence, medical) moves that record's expiry date too, so older screens and reminders stay right.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import documents
from .config import DOC_WARN_DAYS
from .database import Database, Row


@dataclass(frozen=True)
class DocType:
    code: str
    label: str
    owner: str  # vehicle | trailer | driver
    expires: bool = True
    required: bool = True
    record_column: str = ""  # vehicles / drivers column kept in step (older screens and reminders)
    hold: str = "DOCUMENT_HOLD"


DOC_TYPES: tuple[DocType, ...] = (
    DocType("INSURANCE_SONAS", "Insurance (SONAS)", "vehicle", record_column="insurance_expiry"),
    DocType("CONTROLE_TECHNIQUE", "Contrôle technique", "vehicle", record_column="cof_expiry"),
    DocType("PROVINCIAL_VIGNETTE", "Provincial vignette", "vehicle", record_column="licence_expiry"),
    DocType("CARTE_ROSE", "Carte rose (registration)", "vehicle", expires=False),
    DocType("TRANSPORT_PERMIT", "Transport permit", "vehicle"),
    DocType("CROSS_BORDER_PERMIT", "Cross-border permit", "vehicle", required=False),
    DocType("TRAILER_INSURANCE", "Trailer insurance", "trailer"),
    DocType("TRAILER_CONTROLE_TECHNIQUE", "Trailer contrôle technique", "trailer"),
    DocType("TRAILER_CARTE_ROSE", "Trailer carte rose", "trailer", expires=False),
    DocType("TRAILER_PERMIT", "Trailer permit", "trailer"),
    DocType("NATIONAL_DRIVING_LICENSE", "National driving licence", "driver", record_column="licence_expiry"),
    DocType("GOCONGO_INTERNAL_PERMIT", "GoCongo internal permit", "driver"),
    DocType("SIX_MONTH_REEVALUATION_CERT", "6-month re-evaluation", "driver", hold="EVALUATION_OVERDUE"),
    DocType("MEDICAL_FITNESS_CERT", "Medical fitness", "driver", record_column="medical_expiry"),
    DocType("DEFENSIVE_DRIVING_CERT", "Defensive driving", "driver"),
    DocType("NATIONAL_ID_PASSPORT", "National ID / passport", "driver"),
)
BY_CODE = {d.code: d for d in DOC_TYPES}
OWNERS = {"vehicle": ("vehicles", "Truck / horse"), "trailer": ("trailers", "Trailer"), "driver": ("drivers", "Driver")}
ACTIVE, ARCHIVED = "ACTIVE", "EXPIRED_ARCHIVED"
CHECK_EVERY_HOURS = 6


class VaultError(Exception):
    pass


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def types_for(owner_type: str) -> list[DocType]:
    return [d for d in DOC_TYPES if d.owner == owner_type]


def owner_name(db: Database, owner_type: str, owner_id: int) -> str:
    if owner_type == "vehicle":
        r = db.one("SELECT asset_code, reg FROM vehicles WHERE id=?", (owner_id,))
        return " · ".join(x for x in (r["asset_code"], r["reg"]) if x) if r else f"#{owner_id}"
    if owner_type == "trailer":
        r = db.one("SELECT asset_code, plate FROM trailers WHERE id=?", (owner_id,))
        return f"{r['asset_code']} · {r['plate']}" if r else f"#{owner_id}"
    r = db.one("SELECT name FROM drivers WHERE id=?", (owner_id,))
    return r["name"] if r else f"#{owner_id}"


def state(expiry_date: str | None, status: str = ACTIVE, today: date | None = None) -> tuple[str, int | None]:
    """(VALID | EXPIRING_SOON | EXPIRED | NO_EXPIRY | EXPIRED_ARCHIVED, days left)."""
    if status == ARCHIVED:
        return ARCHIVED, None
    if not expiry_date:
        return "NO_EXPIRY", None
    left = (date.fromisoformat(expiry_date[:10]) - (today or date.today())).days
    return ("EXPIRED" if left < 0 else "EXPIRING_SOON" if left <= DOC_WARN_DAYS else "VALID"), left


# ───────────────────────────── adding and renewing ─────────────────────────────
def add_version(db: Database, owner_type: str, owner_id: int, doc_code: str, *, document_number: str,
                expiry_date: str | None, issue_date: str | None = None, data: bytes | None = None,
                filename: str = "", capture_device: str = "PC", capture_mode: str = "FILE_UPLOAD", notes: str = "",
                when: str | None = None) -> int:
    """Store a document (first version, or a renewal). The previous ACTIVE one becomes EXPIRED_ARCHIVED."""
    dt = BY_CODE.get(doc_code)
    if not dt or dt.owner != owner_type:
        raise VaultError(f"{doc_code} is not a {OWNERS.get(owner_type, ('', owner_type))[1].lower()} document.")
    number = document_number.strip().upper()
    if not number:
        raise VaultError("Enter the document / serial number as printed on the document.")
    if dt.expires and not expiry_date:
        raise VaultError(f"{dt.label} expires: enter its expiry date.")
    if issue_date and expiry_date and expiry_date < issue_date:
        raise VaultError("The expiry date is before the issue date.")
    if capture_device not in ("PC", "MOBILE") or capture_mode not in ("SCAN", "FILE_UPLOAD"):
        raise VaultError("Unknown capture device or mode.")
    at = when or _now()
    current = active(db, owner_type, owner_id, doc_code)
    name = owner_name(db, owner_type, owner_id)
    with db.transaction():
        doc_id = None
        digest, size = "", 0
        if data is not None:
            doc_id = documents.add_bytes(db, data, filename or f"{doc_code}.pdf", dt.label, owner_type, owner_id,
                                         title=f"{dt.label} {number}", expiry_date=expiry_date,
                                         notes=f"Vault {doc_code}" + (f": {notes}" if notes else ""))
            digest, size = documents.sha256(data), len(data)
        if current:
            db.exec("UPDATE compliance_documents SET status=?, archived_by=?, archived_at=? WHERE id=?",
                    (ARCHIVED, db.actor(), at, current["id"]))
        new_id = db.x("""INSERT INTO compliance_documents (owner_type, owner_id, doc_code, document_number, issue_date,
                         expiry_date, status, version, previous_id, document_id, sha256_hash, file_size_bytes,
                         capture_device, capture_mode, notes, created_by, created_at)
                         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (owner_type, owner_id, doc_code, number, issue_date or None, expiry_date or None, ACTIVE,
                       (current["version"] + 1) if current else 1, current["id"] if current else None, doc_id, digest,
                       size, capture_device, capture_mode, notes, db.actor(), at))
        if dt.record_column and expiry_date and owner_type in ("vehicle", "driver"):
            db.exec(f"UPDATE {OWNERS[owner_type][0]} SET {dt.record_column}=? WHERE id=?", (expiry_date, owner_id))
    if owner_type == "vehicle":
        db.log_update(owner_id, "Note", f"{dt.label} {number} " + ("renewed" if current else "added")
                      + (f", expires {expiry_date}" if expiry_date else ""))
    refresh_hold(db, owner_type, owner_id)
    return new_id


def active(db: Database, owner_type: str, owner_id: int, doc_code: str) -> Row | None:
    return db.one("""SELECT * FROM compliance_documents WHERE owner_type=? AND owner_id=? AND doc_code=? AND status=?
                     ORDER BY version DESC, id DESC LIMIT 1""", (owner_type, owner_id, doc_code, ACTIVE))


def history(db: Database, owner_type: str, owner_id: int, doc_code: str | None = None) -> list[Row]:
    return db.q("""SELECT * FROM compliance_documents WHERE owner_type=? AND owner_id=? AND (? IS NULL OR doc_code=?)
                   ORDER BY doc_code, version DESC""", (owner_type, owner_id, doc_code, doc_code))


def records(db: Database, status: str | None = ACTIVE, owner_type: str | None = None) -> list[Row]:
    """Vault records with owner name, label and current state (days left)."""
    rows = db.q("""SELECT * FROM compliance_documents WHERE (? IS NULL OR status=?) AND (? IS NULL OR owner_type=?)
                   ORDER BY owner_type, owner_id, doc_code, version DESC""",
                (status, status, owner_type, owner_type))
    names: dict[tuple[str, int], str] = {}
    for r in rows:
        key = (r["owner_type"], r["owner_id"])
        if key not in names:
            names[key] = owner_name(db, *key)
        r["owner"] = names[key]
        r["label"] = BY_CODE[r["doc_code"]].label if r["doc_code"] in BY_CODE else r["doc_code"]
        r["state"], r["days_left"] = state(r["expiry_date"], r["status"])
    return rows


# ───────────────────────────── holds ─────────────────────────────
def owners(db: Database, owner_type: str) -> list[Row]:
    table = OWNERS[owner_type][0]
    where = "status = 'Active'" if owner_type == "driver" else "status <> 'Retired'"
    return db.q(f"SELECT * FROM {table} WHERE {where}")


def problems(db: Database, owner_type: str, owner_id: int, until: str | None = None) -> list[tuple[str, str]]:
    """(hold kind, reason) for an owner: an ACTIVE document expired (or expiring before `until`)."""
    horizon = until or date.today().isoformat()
    out = []
    for dt in types_for(owner_type):
        doc = active(db, owner_type, owner_id, dt.code)
        if doc and dt.expires and doc["expiry_date"] and doc["expiry_date"][:10] < horizon:
            out.append((dt.hold, f"{dt.label} {doc['document_number']} expired {doc['expiry_date'][:10]}"
                        if doc["expiry_date"][:10] < date.today().isoformat()
                        else f"{dt.label} {doc['document_number']} expires {doc['expiry_date'][:10]} before the trip ends"))
    return out


def missing(db: Database, owner_type: str, owner_id: int) -> list[str]:
    return [dt.label for dt in types_for(owner_type) if dt.required and not active(db, owner_type, owner_id, dt.code)]


def refresh_hold(db: Database, owner_type: str, owner_id: int) -> str:
    """Set or clear the owner's hold from its documents; returns the hold text ('' = none)."""
    found = problems(db, owner_type, owner_id)
    kinds = sorted({k for k, _ in found}, key=lambda k: k != "EVALUATION_OVERDUE")
    text = (" / ".join(kinds) + ": " + "; ".join(r for _, r in found)) if found else ""
    table = OWNERS[owner_type][0]
    row = db.one(f"SELECT doc_hold FROM {table} WHERE id=?", (owner_id,))
    if row is not None and (row["doc_hold"] or "") != text:
        db.x(f"UPDATE {table} SET doc_hold=? WHERE id=?", (text, owner_id))
        if owner_type == "vehicle":
            db.log_update(owner_id, "Status", f"Document hold: {text}" if text else "Document hold lifted")
    return text


def check_expiries(db: Database) -> dict[str, int]:
    """Start-up / 6-hourly check: refresh every hold. Returns counts for the status bar."""
    counts = {"held": 0, "expiring": 0, "expired": 0}
    for owner_type in OWNERS:
        for o in owners(db, owner_type):
            counts["held"] += bool(refresh_hold(db, owner_type, o["id"]))
    for r in records(db):
        counts["expiring"] += r["state"] == "EXPIRING_SOON"
        counts["expired"] += r["state"] == "EXPIRED"
    db.set_setting("vault_last_check", _now())
    return counts


def dispatch_blockers(db: Database, vehicle_id: int | None, trailer_id: int | None, driver_id: int | None,
                      co_driver_id: int | None, until: str | None = None) -> list[str]:
    """Why these resources may not go on a dispatch: holds, and documents expiring before `until` (trip end)."""
    out = []
    for owner_type, oid, role in (("vehicle", vehicle_id, "Truck"), ("trailer", trailer_id, "Trailer"),
                                  ("driver", driver_id, "Driver"), ("driver", co_driver_id, "Co-driver")):
        if not oid:
            continue
        name = owner_name(db, owner_type, oid)
        if owner_type in ("vehicle", "trailer"):
            table = "vehicles" if owner_type == "vehicle" else "trailers"
            status = db.one(f"SELECT status FROM {table} WHERE id=?", (oid,))
            if status and status["status"] == "Not inspected":
                out.append(f"{role} {name} has not been inspected")
                continue
        hold = refresh_hold(db, owner_type, oid)
        if hold:
            out.append(f"{role} {name} is on {hold}")
        elif until:
            out += [f"{role} {name}: {r}" for _, r in problems(db, owner_type, oid, until)]
    return out


def summary(db: Database) -> dict[str, int]:
    rows = records(db)
    return {"active": len(rows), "expiring": sum(r["state"] == "EXPIRING_SOON" for r in rows),
            "expired": sum(r["state"] == "EXPIRED" for r in rows),
            "held": sum(1 for t in OWNERS for o in owners(db, t) if o["doc_hold"]),
            "missing": sum(len(missing(db, t, o["id"])) for t in OWNERS for o in owners(db, t)),
            "archived": db.one("SELECT COUNT(*) AS n FROM compliance_documents WHERE status=?", (ARCHIVED,))["n"]}


def next_check_due(db: Database) -> bool:
    last = db.setting("vault_last_check", "")
    return not last or datetime.fromisoformat(last) < datetime.now() - timedelta(hours=CHECK_EVERY_HOURS)
