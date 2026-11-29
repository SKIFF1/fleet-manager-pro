"""Driver app -> Supabase -> Fleet Manager import.

The Android app writes rows to the Supabase table `mobile_submissions` (schema in supabase/mobile_schema.sql)
and uploads photos to the private Storage bucket. This module signs in as an office account, pulls pending
submissions with their files, and turns them into trip sheets, fuel fills, documents and checklist results.

fetch_pending() and mark_remote() only do HTTP (run them off the UI thread); apply_submission() writes to the
database (UI thread). Every submission is imported at most once (mobile_imports + external_id).
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .android_access import login_email
from .config import APP_NAME, APP_VERSION
from .database import Database, Row
from .documents import add_bytes
from .tracking.base import local_ts

CONFIG_FILE = Path.home() / ".fleet_manager" / "mobile.json"
# "email" is the office account's username (or the email address of an older account); "service_key" is only
# used to add, reset and delete Android accounts and never leaves this computer except to Supabase Auth
DEFAULTS = {"url": "", "anon_key": "", "email": "", "password": "", "bucket": "fleet-uploads", "auto": True,
            "interval_s": 120, "service_key": ""}
KINDS = ("trip", "fuel", "document", "checklist")


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, indent=2), encoding="utf-8")


class MobileError(Exception):
    pass


@dataclass
class Submission:
    row: Row
    files: list[tuple[Row, bytes]] = field(default_factory=list)  # (attachment metadata, file bytes)
    file_errors: list[str] = field(default_factory=list)


class SupabaseClient:
    def __init__(self, cfg: dict[str, Any], timeout: float = 25) -> None:
        self.url = (cfg.get("url") or "").rstrip("/")
        self.key, self.bucket, self.timeout = cfg.get("anon_key", ""), cfg.get("bucket") or "fleet-uploads", timeout
        self.email, self.password = cfg.get("email", ""), cfg.get("password", "")
        self.token = ""
        if not (self.url and self.key and self.email and self.password):
            raise MobileError("Enter the Supabase URL, anon (publishable) key, and the office account username and "
                              "password.")

    def _req(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None,
             raw: bool = False) -> Any:
        h = {"apikey": self.key, "User-Agent": f"{APP_NAME.replace(' ', '')}/{APP_VERSION}", **(headers or {})}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if exc.code in (400, 401, 403) and "/auth/" in path:
                raise MobileError("Supabase sign-in failed: check the office account username and password.") from exc
            if exc.code in (401, 403):
                raise MobileError(f"Supabase refused access (HTTP {exc.code}). Is the office account given the "
                                  "'office' role? See supabase/mobile_schema.sql.") from exc
            raise MobileError(f"Supabase error HTTP {exc.code} on {path.split('?')[0]}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise MobileError(f"Cannot reach {self.url} ({exc.reason})") from exc
        except TimeoutError as exc:
            raise MobileError(f"No response from {self.url} within {self.timeout:.0f} s") from exc
        if raw:
            return payload
        return json.loads(payload) if payload else None

    def sign_in(self) -> None:
        res = self._req("POST", "/auth/v1/token?grant_type=password", {"email": login_email(self.email), "password": self.password})
        self.token = (res or {}).get("access_token", "")
        if not self.token:
            raise MobileError("Supabase sign-in returned no session.")

    def pending(self, limit: int = 50) -> list[Row]:
        q = urllib.parse.urlencode({"status": "eq.pending", "order": "created_at.asc", "limit": limit, "select": "*"})
        return self._req("GET", f"/rest/v1/mobile_submissions?{q}") or []

    def download(self, path: str) -> bytes:
        return self._req("GET", f"/storage/v1/object/{self.bucket}/{urllib.parse.quote(path)}", raw=True)

    def mark(self, sub_id: str, status: str, note: str) -> None:
        self._req("PATCH", f"/rest/v1/mobile_submissions?id=eq.{urllib.parse.quote(str(sub_id))}",
                  {"status": status, "import_note": note[:500],
                   "imported_at": datetime.now().astimezone().isoformat(timespec="seconds")},
                  {"Prefer": "return=minimal"})


def fetch_pending(cfg: dict[str, Any]) -> list[Submission]:
    """Worker thread: sign in, list pending submissions and download their files."""
    client = SupabaseClient(cfg)
    client.sign_in()
    out = []
    for row in client.pending():
        sub = Submission(row)
        for att in row.get("attachments") or []:
            try:
                sub.files.append((att, client.download(att["path"])))
            except (MobileError, KeyError) as exc:
                sub.file_errors.append(f"{att.get('path', '?')}: {exc}")
        out.append(sub)
    return out


def mark_remote(cfg: dict[str, Any], results: list[tuple[str, str, str]]) -> int:
    """Worker thread: write import results back so the driver app can show them."""
    client = SupabaseClient(cfg)
    client.sign_in()
    for sub_id, status, note in results:
        client.mark(sub_id, status, note)
    return len(results)


# ───────────────────────────── import (UI thread) ─────────────────────────────
def _norm(s: Any) -> str:
    return "".join(ch for ch in str(s or "").upper() if ch.isalnum())


def _num(p: Row, key: str) -> float:
    try:
        return float(p.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _date(p: Row, row: Row) -> str:
    v = p.get("date") or row.get("created_at")
    try:
        return local_ts(v)[:10] if v and "T" in str(v) else str(v)[:10]
    except ValueError:
        return datetime.now().strftime("%Y-%m-%d")


def apply_submission(db: Database, sub: Submission) -> tuple[str, str]:
    """Create local records for one submission. Returns ('imported' | 'rejected', message)."""
    row = sub.row
    ext = str(row["id"])
    done = db.one("SELECT status, message FROM mobile_imports WHERE external_id=?", (ext,))
    if done and done["status"] == "Imported":
        return "imported", done["message"] or "already imported"
    kind = row.get("kind")
    p = row.get("payload") or {}
    if isinstance(p, str):
        p = json.loads(p or "{}")
    veh = next((v for v in db.q("SELECT id, reg, odometer FROM vehicles") if _norm(v["reg"]) == _norm(row.get("vehicle_reg"))),
               None)
    drv = None
    if row.get("driver_email"):
        drv = db.one("SELECT id, name FROM drivers WHERE LOWER(email)=LOWER(?)", (row["driver_email"],))
    if not drv and row.get("driver_name"):
        drv = next((d for d in db.q("SELECT id, name FROM drivers") if _norm(d["name"]) == _norm(row["driver_name"])), None)
    driver_label = (drv or {}).get("name") or row.get("driver_name") or row.get("driver_email") or "driver"
    status, msg = "imported", ""
    try:
        if kind not in KINDS:
            raise MobileError(f"unknown submission kind '{kind}'")
        if kind in ("trip", "fuel", "checklist") and not veh:
            raise MobileError(f"unknown vehicle '{row.get('vehicle_reg')}'")
        if kind in ("trip", "fuel") and not drv:
            raise MobileError(f"unknown driver '{row.get('driver_email') or row.get('driver_name')}' - add their email "
                              "to the driver record")
        with db.transaction():
            msg = _IMPORTERS[kind](db, row, p, veh, drv, driver_label, sub, ext)
    except (MobileError, KeyError, ValueError) as exc:
        status, msg = "rejected", str(exc)
    if sub.file_errors:
        msg += " | file download problems: " + "; ".join(sub.file_errors)
    db.x("""INSERT INTO mobile_imports (external_id, kind, vehicle_reg, driver, received_at, imported_at, status, message)
            VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(external_id) DO UPDATE SET status=excluded.status,
            message=excluded.message, imported_at=excluded.imported_at""",
         (ext, kind or "", row.get("vehicle_reg") or "", driver_label, local_ts(row["created_at"]) if row.get("created_at") else "",
          datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Imported" if status == "imported" else "Rejected", msg))
    return status, msg


def _store_files(db: Database, sub: Submission, entity: str, entity_id: int, default_type: str, by: str,
                 ext: str, dispatch_id: int | None = None) -> int:
    n = 0
    for i, (att, data) in enumerate(sub.files):
        doc_type = att.get("doc_type") or default_type
        owner, oid = ("dispatch", dispatch_id) if dispatch_id and doc_type == "Delivery note / POD" else (entity, entity_id)
        add_bytes(db, data, att.get("filename") or Path(att["path"]).name, doc_type, owner, oid,
                  title=att.get("title") or doc_type, source="Mobile", external_id=f"{ext}:{i}", uploaded_by=by)
        n += 1
    return n


def _trip(db: Database, row: Row, p: Row, veh: Row, drv: Row, by: str, sub: Submission, ext: str) -> str:
    disp = db.one("SELECT id, ref, status FROM dispatches WHERE ref=?", (p["dispatch_ref"],)) if p.get("dispatch_ref") else None
    start, end = _num(p, "start_odometer"), _num(p, "end_odometer")
    if end and start and end < start:
        raise MobileError("end odometer is lower than start odometer")
    day = _date(p, row)
    tid = db.x("""INSERT INTO trip_sheets (dispatch_id, vehicle_id, driver_id, date, start_odometer, end_odometer,
                  fuel_litres, fuel_cost, stop_count, notes, status, source, external_id)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (disp and disp["id"], veh["id"], drv["id"], day, start, end, _num(p, "fuel_litres"), _num(p, "fuel_cost"),
                int(_num(p, "stops")), p.get("notes") or "", "Closed" if p.get("completed") else "Open", "Mobile", ext))
    if end:
        db.exec("UPDATE vehicles SET odometer = CASE WHEN ? > odometer THEN ? ELSE odometer END WHERE id=?",
                (end, end, veh["id"]))
    extra = ""
    if disp and p.get("completed") and disp["status"] == "In transit":
        db.exec("""UPDATE dispatches SET status='Completed', completed_at=?, completed_by=?,
                   planned_km = COALESCE(planned_km, distance_km), distance_km = CASE WHEN ? > 0 THEN ? ELSE distance_km END WHERE id=?""",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), f"{by} (mobile)", end - start, end - start, disp["id"]))
        extra = f", {disp['ref']} completed"
    elif disp and p.get("completed") and disp["status"] == "Planned":
        # the load was never released (no checklist / countersign): keep the trip sheet, flag it, do not close
        extra = f", {disp['ref']} NOT released - check before closing"
    n = _store_files(db, sub, "trip", tid, "Trip sheet", by, ext, disp and disp["id"])
    db.log_update(veh["id"], "Note", f"Trip sheet from driver app ({by}): {end - start:,.0f} km{extra}", f"{by} (mobile)")
    return f"trip sheet {day}{extra}, {n} file(s)"


def _fuel(db: Database, row: Row, p: Row, veh: Row, drv: Row, by: str, sub: Submission, ext: str) -> str:
    litres, odo = _num(p, "litres"), _num(p, "odometer")
    if litres <= 0:
        raise MobileError("fuel litres must be greater than zero")
    day = _date(p, row)
    fid = db.x("""INSERT INTO fuel_logs (vehicle_id, date, litres, cost, odometer, station, driver_id, source, external_id)
                  VALUES (?,?,?,?,?,?,?,?,?)""",
               (veh["id"], day, litres, _num(p, "cost"), odo, p.get("station") or "", drv["id"], "Mobile", ext))
    if odo:
        db.exec("UPDATE vehicles SET odometer = CASE WHEN ? > odometer THEN ? ELSE odometer END WHERE id=?",
                (odo, odo, veh["id"]))
    n = _store_files(db, sub, "fuel", fid, "Fuel receipt (POP)", by, ext)
    db.log_update(veh["id"], "Fuel", f"{litres:,.1f} L at {p.get('station') or 'unknown station'} ({day}) via driver app",
                  f"{by} (mobile)")
    return f"fuel {litres:,.1f} L" + (", POP attached" if n else ", POP MISSING")


def _document(db: Database, row: Row, p: Row, veh: Row | None, drv: Row | None, by: str, sub: Submission,
              ext: str) -> str:
    entity = p.get("entity") or ("vehicle" if veh and not drv else "driver")
    owner = veh if entity == "vehicle" else drv
    if not owner:
        raise MobileError(f"cannot match the {entity} for this document")
    if not sub.files:
        raise MobileError("no file attached")
    n = 0
    for i, (att, data) in enumerate(sub.files):
        add_bytes(db, data, att.get("filename") or Path(att["path"]).name, att.get("doc_type") or p.get("doc_type") or "Other",
                  entity, owner["id"], title=p.get("title") or att.get("title") or "", expiry_date=p.get("expiry_date"),
                  source="Mobile", external_id=f"{ext}:{i}", uploaded_by=by)
        n += 1
    return f"{n} document(s) for {entity}"


def _checklist(db: Database, row: Row, p: Row, veh: Row, drv: Row | None, by: str, sub: Submission, ext: str) -> str:
    disp = db.one("SELECT id, ref FROM dispatches WHERE ref=?", (p.get("dispatch_ref"),))
    if not disp:
        raise MobileError(f"unknown dispatch '{p.get('dispatch_ref')}'")
    from .ui.pre_dispatch import CHECKLISTS  # the checklist wording lives with its screen
    for category, items in CHECKLISTS:
        db.many("INSERT OR IGNORE INTO dispatch_checks (dispatch_id, category, item) VALUES (?,?,?)",
                [(disp["id"], category, item) for item in items])
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for it in p.get("items") or []:
        st = {"ok": "Pass", "pass": "Pass", "defect": "Fail", "fail": "Fail", "na": "N/A", "n/a": "N/A"}.get(
            str(it.get("status", "")).lower(), "Not checked")
        cur = db.exec("""UPDATE dispatch_checks SET status=?, notes=?, checked_by=?, checked_at=?
                         WHERE dispatch_id=? AND item=?""", (st, it.get("note") or "", f"{by} (mobile)", now,
                                                              disp["id"], it.get("item")))
        n += cur.rowcount or 0
    _store_files(db, sub, "dispatch", disp["id"], "Pre-dispatch checklist", by, ext)
    return f"{n} checklist item(s) on {disp['ref']}"


_IMPORTERS = {"trip": _trip, "fuel": _fuel, "document": _document, "checklist": _checklist}
