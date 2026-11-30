"""Document store: files kept inside the database so they travel with it (local file or server)."""
import hashlib
import mimetypes
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import DOC_ENTITIES, MAX_UPLOAD_MB
from .database import Database, Row

LIST_COLUMNS = ("id, title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date, notes, "
                "uploaded_by, uploaded_at, source")


# expiry dates also kept on the truck / driver record: (owner, record column) -> document type
RECORD_DOCS = {("vehicle", "licence_expiry"): "Vehicle licence", ("vehicle", "insurance_expiry"): "Insurance",
               ("vehicle", "cof_expiry"): "Certificate of fitness",
               ("driver", "licence_expiry"): "Driver licence", ("driver", "medical_expiry"): "Medical certificate"}
# document types that normally carry an expiry date (the upload dialog ticks "Expires on" for these)
EXPIRING_TYPES = {*RECORD_DOCS.values(), "ID / passport", "Training certificate", "Credentials / permit"}


class DocumentError(Exception):
    pass


def sync_record_expiry(db: Database, doc_type: str, entity_type: str, entity_id: int | None,
                       expiry_date: str | None) -> None:
    """A renewed licence / insurance / COF uploaded with a later expiry moves the truck's or driver's date on."""
    if not expiry_date or entity_id is None:
        return
    for (kind, col), t in RECORD_DOCS.items():
        if kind == entity_type and t == doc_type:
            table = "vehicles" if kind == "vehicle" else "drivers"
            db.x(f"UPDATE {table} SET {col}=? WHERE id=? AND ({col} IS NULL OR {col}='' OR {col} < ?)",
                 (expiry_date, entity_id, expiry_date))


def expiries(db: Database, within_days: int | None = None) -> list[Row]:
    """Everything with an expiry date: uploaded documents plus the licence / insurance / COF / medical dates on
    truck and driver records. One row per owner and document type (the latest date wins, so an old scan does not
    flag a licence that was renewed). Keys: entity_type, entity_id, owner, doc_type, expiry_date, doc_id."""
    best: dict[tuple, Row] = {}

    def put(r: Row) -> None:
        if not r["expiry_date"]:
            return
        key = (r["entity_type"], r["entity_id"], r["doc_type"]) if r["entity_id"] is not None else ("doc", r["doc_id"])
        cur = best.get(key)
        if cur is None or r["expiry_date"] > cur["expiry_date"] or (
                r["expiry_date"] == cur["expiry_date"] and r["doc_id"] and not cur["doc_id"]):
            best[key] = r

    for (kind, col), t in RECORD_DOCS.items():
        sql = (f"SELECT id, reg AS n, {col} AS x FROM vehicles WHERE status != 'Retired'" if kind == "vehicle" else
               f"SELECT id, name AS n, {col} AS x FROM drivers WHERE status = 'Active'")
        for r in db.q(sql):
            put({"entity_type": kind, "entity_id": r["id"], "owner": f"{DOC_ENTITIES[kind]}: {r['n']}",
                 "doc_type": t, "expiry_date": r["x"] or None, "doc_id": None})
    for d in db.q("""SELECT d.id, d.doc_type, d.entity_type, d.entity_id, d.expiry_date,
                            COALESCE(v.reg, dr.name) AS n FROM documents d
                     LEFT JOIN vehicles v ON d.entity_type='vehicle' AND v.id=d.entity_id
                     LEFT JOIN drivers dr ON d.entity_type='driver' AND dr.id=d.entity_id
                     WHERE d.expiry_date IS NOT NULL AND d.expiry_date != ''"""):
        owner = (f"{DOC_ENTITIES[d['entity_type']]}: {d['n']}" if d["n"] else
                 owner_label(db, d["entity_type"], d["entity_id"]))
        put({"entity_type": d["entity_type"], "entity_id": d["entity_id"], "owner": owner, "doc_type": d["doc_type"],
             "expiry_date": d["expiry_date"], "doc_id": d["id"]})
    rows = sorted(best.values(), key=lambda r: r["expiry_date"])
    if within_days is not None:
        horizon = (date.today() + timedelta(days=within_days)).isoformat()
        rows = [r for r in rows if r["expiry_date"] <= horizon]
    return rows


def add_bytes(db: Database, data: bytes, filename: str, doc_type: str, entity_type: str = "general",
              entity_id: int | None = None, title: str = "", expiry_date: str | None = None, notes: str = "",
              source: str = "Office", external_id: str | None = None, uploaded_by: str | None = None) -> int:
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise DocumentError(f"{filename} is larger than {MAX_UPLOAD_MB} MB.")
    if entity_type not in DOC_ENTITIES:
        raise DocumentError(f"Unknown document owner '{entity_type}'.")
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    sync_record_expiry(db, doc_type, entity_type, entity_id, expiry_date)
    return db.x(
        """INSERT INTO documents (title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date,
                                  notes, uploaded_by, uploaded_at, source, external_id, content, sha256)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (title or Path(filename).stem, doc_type, entity_type, entity_id, filename, mime, len(data), expiry_date or None,
         notes, uploaded_by or db.actor(), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), source, external_id, data,
         sha256(data)))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def add_file(db: Database, path: str | Path, doc_type: str, entity_type: str = "general",
             entity_id: int | None = None, **kw) -> int:
    p = Path(path)
    if p.stat().st_size > MAX_UPLOAD_MB * 1024 * 1024:
        raise DocumentError(f"{p.name} is larger than {MAX_UPLOAD_MB} MB.")
    return add_bytes(db, p.read_bytes(), p.name, doc_type, entity_type, entity_id, **kw)


def content(db: Database, doc_id: int) -> tuple[str, bytes]:
    r = db.one("SELECT filename, content, storage_path FROM documents WHERE id=?", (doc_id,))
    if not r:
        raise DocumentError("Document not found.")
    if r["content"] is None and r["storage_path"]:  # uploaded from the Android app into Supabase Storage
        from .mobile import MobileError, SupabaseClient, load_config
        try:
            client = SupabaseClient(load_config())
            client.sign_in()
            return r["filename"], client.download(r["storage_path"])
        except MobileError as exc:
            raise DocumentError(f"This file is in Supabase Storage. {exc} (Settings > Mobile app)") from exc
    return r["filename"], bytes(r["content"] or b"")


def for_entity(db: Database, entity_type: str, entity_id: int) -> list[Row]:
    return db.q(f"SELECT {LIST_COLUMNS} FROM documents WHERE entity_type=? AND entity_id=? ORDER BY uploaded_at DESC",
                (entity_type, entity_id))


def has_doc(db: Database, entity_type: str, entity_id: int, doc_type: str) -> bool:
    return bool(db.one("SELECT 1 AS x FROM documents WHERE entity_type=? AND entity_id=? AND doc_type=? LIMIT 1",
                       (entity_type, entity_id, doc_type)))


def owner_label(db: Database, entity_type: str, entity_id: int | None) -> str:
    """Human-readable 'Driver: Tendai Moyo', 'Dispatch: DSP-0012', ..."""
    if entity_id is None:
        return DOC_ENTITIES.get(entity_type, "Company")
    sql = {"driver": "SELECT name AS n FROM drivers WHERE id=?",
           "vehicle": "SELECT CASE WHEN COALESCE(asset_code, '') = '' THEN reg ELSE asset_code || ' · ' || reg END AS n "
                      "FROM vehicles WHERE id=?",
           "trailer": "SELECT asset_code || ' · ' || plate AS n FROM trailers WHERE id=?",
           "dispatch": "SELECT ref AS n FROM dispatches WHERE id=?",
           "fuel": "SELECT v.reg || ' ' || f.date AS n FROM fuel_logs f JOIN vehicles v ON v.id=f.vehicle_id WHERE f.id=?",
           "trip": "SELECT v.reg || ' ' || t.date AS n FROM trip_sheets t JOIN vehicles v ON v.id=t.vehicle_id WHERE t.id=?",
           }.get(entity_type)
    r = db.one(sql, (entity_id,)) if sql else None
    return f"{DOC_ENTITIES.get(entity_type, entity_type)}: {r['n'] if r else f'#{entity_id} (deleted)'}"


def human_size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(n, 1) / 1024:.0f} KB"


def trip_documents(db: Database, dispatch_id: int) -> list[Row]:
    """Every document that belongs with one trip, in one list, plus the ones that should be there and are not.

    Groups: Trip (the dispatch's own files: waybill, POD, permits...), Trip sheet, Fuel (fills of the truck from
    departure to completion), Truck and Driver (licence, insurance, COF, medical: as on the trip date).
    Keys: group, id (None when missing), doc_type, title, detail, expiry_date, uploaded_by, uploaded_at, missing.
    """
    d = db.one("SELECT * FROM dispatches WHERE id=?", (dispatch_id,))
    if not d:
        return []
    start = d["date"]
    end = (d["completed_at"] or "")[:10] or (date.today().isoformat() if d["status"] == "In transit" else start)
    end = max(end, start)
    sheets = [r["id"] for r in db.q("SELECT id FROM trip_sheets WHERE dispatch_id=?", (dispatch_id,))]
    fills = db.q("SELECT id, date, litres, station FROM fuel_logs WHERE vehicle_id=? AND date BETWEEN ? AND ? "
                 "ORDER BY date, id", (d["vehicle_id"], start, end))
    fill_by_id = {f["id"]: f for f in fills}

    def ids(xs: list[int]) -> str:
        return ",".join(str(int(i)) for i in xs) or "NULL"

    docs = db.q(
        f"""SELECT id, title, doc_type, entity_type, entity_id, filename, size_bytes, expiry_date, uploaded_by,
                   uploaded_at FROM documents
            WHERE (entity_type='dispatch' AND entity_id=?)
               OR (entity_type='trip' AND entity_id IN ({ids(sheets)}))
               OR (entity_type='fuel' AND entity_id IN ({ids(list(fill_by_id))}))
               OR (entity_type='vehicle' AND entity_id=?) OR (entity_type='driver' AND entity_id=?)
            ORDER BY uploaded_at, id""",
        (dispatch_id, d["vehicle_id"], d["driver_id"]))
    group = {"dispatch": "Trip", "trip": "Trip sheet", "fuel": "Fuel", "vehicle": "Truck", "driver": "Driver"}
    out: list[Row] = []
    for x in docs:
        detail = ""
        if x["entity_type"] == "fuel":
            f = fill_by_id[x["entity_id"]]
            detail = f"{f['date']} · {f['litres']:,.0f} L" + (f" · {f['station']}" if f["station"] else "")
        if x["expiry_date"] and x["entity_type"] in ("vehicle", "driver"):
            detail = "expired before the trip" if x["expiry_date"] < start else "valid on the trip date"
        out.append({"group": group[x["entity_type"]], "id": x["id"], "doc_type": x["doc_type"], "title": x["title"],
                    "detail": detail, "expiry_date": x["expiry_date"], "uploaded_by": x["uploaded_by"],
                    "uploaded_at": x["uploaded_at"], "missing": False})

    def missing(grp: str, doc_type: str, detail: str) -> None:
        out.append({"group": grp, "id": None, "doc_type": doc_type, "title": "(missing)", "detail": detail,
                    "expiry_date": None, "uploaded_by": "", "uploaded_at": "", "missing": True})

    have = {(r["group"], r["doc_type"]) for r in out}
    if d["status"] == "Completed" and ("Trip", "Delivery note / POD") not in have:
        missing("Trip", "Delivery note / POD", "trip completed without a signed delivery note")
    with_pop = {x["entity_id"] for x in docs if x["entity_type"] == "fuel" and x["doc_type"] == "Fuel receipt (POP)"}
    for f in fills:
        if f["id"] not in with_pop:
            missing("Fuel", "Fuel receipt (POP)", f"{f['date']} · {f['litres']:,.0f} L: no receipt")
    records = {"vehicle": db.one("SELECT * FROM vehicles WHERE id=?", (d["vehicle_id"],)) or {},
               "driver": db.one("SELECT * FROM drivers WHERE id=?", (d["driver_id"],)) or {}}
    for (kind, col), t in RECORD_DOCS.items():
        if (group[kind], t) not in have:
            exp = records[kind].get(col)
            missing(group[kind], t, (f"no file; record expiry {exp}" + (" (expired before the trip)" if exp < start
                                                                        else "")) if exp else "no file, no expiry date")
    order = {"Trip": 0, "Trip sheet": 1, "Fuel": 2, "Truck": 3, "Driver": 4}
    out.sort(key=lambda r: (order[r["group"]], r["missing"]))
    return out
