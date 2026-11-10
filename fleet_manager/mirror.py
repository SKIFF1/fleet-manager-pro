"""Local copy of the cloud database, controlled by the cloud.

When this app works on a PostgreSQL / Supabase database, a local SQLite file mirrors it: rows added or changed
in the cloud are copied in, and rows deleted in the cloud are deleted here too. The cloud always wins; the local
copy is never edited directly (offline it opens read-only), so it can never drift from the cloud.

Each sync compares an MD5 fingerprint of every cloud row with the one stored at the last sync, and transfers
only rows that are new or changed.
"""
from datetime import datetime
from pathlib import Path
from typing import Any

from .database import COPY_ORDER, Database

# primary keys that are not a single "id" column
_PK = {"app_settings": ("key",), "tracking_devices": ("provider_id", "device_key"),
       "dispatch_handover": ("dispatch_id",), "mobile_imports": ("external_id",)}
_BATCH = 400


def default_path() -> Path:
    return Path.home() / ".fleet_manager" / "local_copy.db"


def _key_expr(pk: tuple[str, ...], pg: bool) -> str:
    cast = (lambda c: f"COALESCE({c}::text, '')") if pg else (lambda c: f"COALESCE(CAST({c} AS TEXT), '')")
    return " || '|' || ".join(cast(c) for c in pk)


def _prepare(local: Database) -> None:
    local.con.execute("PRAGMA foreign_keys = OFF")  # the cloud already guarantees integrity; rows arrive in batches
    local.con.execute("CREATE TABLE IF NOT EXISTS mirror_state (tbl TEXT NOT NULL, k TEXT NOT NULL, h TEXT NOT NULL, "
                      "PRIMARY KEY (tbl, k))")
    local.con.execute("CREATE TABLE IF NOT EXISTS mirror_info (key TEXT PRIMARY KEY, value TEXT)")
    local.con.commit()


def sync(cloud: Database, local: Database) -> dict[str, Any]:
    """Make `local` an exact copy of `cloud`. Returns counts of rows copied and deleted per table."""
    if cloud.kind != "postgres":
        raise ValueError("The local copy is only kept for a cloud (PostgreSQL) database.")
    _prepare(local)
    stats: dict[str, Any] = {"copied": 0, "deleted": 0, "tables": {}}
    with local.transaction():
        for t in COPY_ORDER:
            pk = _PK.get(t, ("id",))
            cols = sorted(cloud.columns(t) & local.columns(t))
            col_list = ", ".join(cols)
            remote = {r["k"]: r["h"] for r in cloud.q(
                f"SELECT {_key_expr(pk, True)} AS k, md5(ROW({col_list})::text) AS h FROM {t}")}
            known = {r["k"]: r["h"] for r in local.q("SELECT k, h FROM mirror_state WHERE tbl=?", (t,))}
            present = {r["k"] for r in local.q(f"SELECT {_key_expr(pk, False)} AS k FROM {t}")}
            changed = [k for k, h in remote.items() if known.get(k) != h or k not in present]
            gone = [k for k in present | set(known) if k not in remote]
            if changed:
                if len(pk) == 1:
                    rows = []
                    for i in range(0, len(changed), _BATCH):
                        rows += cloud.q(f"SELECT {col_list} FROM {t} WHERE {pk[0]}::text = ANY(?)",
                                        (changed[i:i + _BATCH],))
                else:  # small tables with composite keys: read them whole
                    want = set(changed)
                    rows = [r for r in cloud.q(f"SELECT {col_list}, {_key_expr(pk, True)} AS _k FROM {t}")
                            if r.pop("_k") in want]
                local.many(f"INSERT OR REPLACE INTO {t} ({col_list}) VALUES ({', '.join('?' * len(cols))})",
                           [tuple(r[c] for c in cols) for r in rows])
                local.many("INSERT OR REPLACE INTO mirror_state (tbl, k, h) VALUES (?,?,?)",
                           [(t, k, remote[k]) for k in changed])
            if gone:
                key_sql = _key_expr(pk, False)
                local.many(f"DELETE FROM {t} WHERE {key_sql} = ?", [(k,) for k in gone])
                local.many("DELETE FROM mirror_state WHERE tbl=? AND k=?", [(t, k) for k in gone])
            stats["copied"] += len(changed)
            stats["deleted"] += len(gone)
            if changed or gone:
                stats["tables"][t] = {"copied": len(changed), "deleted": len(gone)}
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        local.many("INSERT OR REPLACE INTO mirror_info (key, value) VALUES (?,?)",
                   [("last_sync", now), ("source", cloud.label())])
    stats["at"] = now
    return stats


def info(path: Path | None = None) -> dict[str, str]:
    """Last sync time and source of a local copy ({} if there is none)."""
    p = path or default_path()
    if not p.exists():
        return {}
    try:
        db = Database(p, readonly=True)
        rows = {r["key"]: r["value"] for r in db.q("SELECT key, value FROM mirror_info")}
        db.close()
        return rows
    except Exception:  # no mirror tables yet / unreadable file
        return {}


def sync_from_config(dsn: str, schema: str, path: Path | None = None) -> dict[str, Any]:
    """Open both databases on the calling (worker) thread and sync. Connections never cross threads."""
    p = path or default_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    cloud = Database(dsn=dsn, schema=schema)
    local = Database(p)
    try:
        return sync(cloud, local)
    finally:
        cloud.close()
        local.close()
