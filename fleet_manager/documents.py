"""Document store: files kept inside the database so they travel with it (local file or server)."""
import mimetypes
from datetime import datetime
from pathlib import Path

from .config import DOC_ENTITIES, MAX_UPLOAD_MB
from .database import Database, Row

LIST_COLUMNS = ("id, title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date, notes, "
                "uploaded_by, uploaded_at, source")


class DocumentError(Exception):
    pass


def add_bytes(db: Database, data: bytes, filename: str, doc_type: str, entity_type: str = "general",
              entity_id: int | None = None, title: str = "", expiry_date: str | None = None, notes: str = "",
              source: str = "Office", external_id: str | None = None, uploaded_by: str | None = None) -> int:
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise DocumentError(f"{filename} is larger than {MAX_UPLOAD_MB} MB.")
    if entity_type not in DOC_ENTITIES:
        raise DocumentError(f"Unknown document owner '{entity_type}'.")
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return db.x(
        """INSERT INTO documents (title, doc_type, entity_type, entity_id, filename, mime, size_bytes, expiry_date,
                                  notes, uploaded_by, uploaded_at, source, external_id, content)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (title or Path(filename).stem, doc_type, entity_type, entity_id, filename, mime, len(data), expiry_date or None,
         notes, uploaded_by or db.actor(), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), source, external_id, data))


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
           "vehicle": "SELECT reg AS n FROM vehicles WHERE id=?",
           "dispatch": "SELECT ref AS n FROM dispatches WHERE id=?",
           "fuel": "SELECT v.reg || ' ' || f.date AS n FROM fuel_logs f JOIN vehicles v ON v.id=f.vehicle_id WHERE f.id=?",
           "trip": "SELECT v.reg || ' ' || t.date AS n FROM trip_sheets t JOIN vehicles v ON v.id=t.vehicle_id WHERE t.id=?",
           }.get(entity_type)
    r = db.one(sql, (entity_id,)) if sql else None
    return f"{DOC_ENTITIES.get(entity_type, entity_type)}: {r['n'] if r else f'#{entity_id} (deleted)'}"


def human_size(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(n, 1) / 1024:.0f} KB"
