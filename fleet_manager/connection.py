"""Which database this computer uses: a local SQLite file or a PostgreSQL / Supabase server.

Saved per Windows user in ~/.fleet_manager/connection.json. Environment variables override it:
FLEET_PG_DSN (a PostgreSQL connection string) or FLEET_DB (a SQLite file path).
"""
import json
import os
from pathlib import Path
from typing import Any

from .config import DB_PATH
from .database import Database

CONFIG_FILE = Path.home() / ".fleet_manager" / "connection.json"
DEFAULTS = {"backend": "sqlite", "sqlite_path": str(DB_PATH), "host": "", "port": 5432, "dbname": "postgres",
            "user": "postgres", "password": "", "sslmode": "require", "schema": "fleet"}


def load() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg: dict[str, Any]) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({k: cfg.get(k, v) for k, v in DEFAULTS.items()}, indent=2), encoding="utf-8")


def dsn(cfg: dict[str, Any]) -> str:
    def q(v: Any) -> str:  # libpq keyword=value quoting
        return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"
    parts = {"host": cfg["host"], "port": cfg["port"], "dbname": cfg["dbname"], "user": cfg["user"],
             "password": cfg["password"], "sslmode": cfg["sslmode"], "application_name": "FleetManagerPro"}
    return " ".join(f"{k}={q(v)}" for k, v in parts.items() if v not in ("", None))


def parse_uri(uri: str) -> dict[str, Any]:
    """postgresql://user:password@host:port/dbname (as Supabase's 'Connect' dialog shows it) -> fields."""
    # parsed by hand: passwords may contain @ : / unescaped, and Supabase shows a "[YOUR-PASSWORD]" placeholder
    from urllib.parse import unquote
    scheme, sep, rest = uri.strip().partition("://")
    if scheme not in ("postgres", "postgresql") or not sep:
        raise ValueError("That is not a PostgreSQL connection string (it should start with postgresql://).")
    userinfo, at, hostpart = rest.rpartition("@")
    if not at:
        userinfo, hostpart = "", rest
    hostport, _, path = hostpart.partition("/")
    host, _, port = hostport.partition(":")
    user, _, password = userinfo.partition(":")
    if not host:
        raise ValueError("The connection string has no server name.")
    password = unquote(password)
    if password.startswith("[") and password.endswith("]"):  # placeholder left in: ask for the real one
        password = ""
    return {"host": host, "port": int(port) if port.isdigit() else 5432,
            "dbname": path.partition("?")[0] or "postgres", "user": unquote(user) or "postgres", "password": password}


def open_database(cfg: dict[str, Any] | None = None) -> Database:
    if cfg is None:
        if os.environ.get("FLEET_PG_DSN"):
            return Database(dsn=os.environ["FLEET_PG_DSN"], schema=os.environ.get("FLEET_PG_SCHEMA", ""))
        if os.environ.get("FLEET_DB"):
            return Database(os.environ["FLEET_DB"])
        cfg = load()
    if cfg["backend"] == "postgres":
        return Database(dsn=dsn(cfg), schema=cfg.get("schema") or "")
    return Database(cfg["sqlite_path"] or DB_PATH)


def describe(cfg: dict[str, Any] | None = None) -> str:
    if cfg is None and os.environ.get("FLEET_PG_DSN"):
        return "PostgreSQL (FLEET_PG_DSN)"
    if cfg is None and os.environ.get("FLEET_DB"):
        return f"Local file {os.environ['FLEET_DB']}"
    cfg = cfg or load()
    if cfg["backend"] == "postgres":
        return f"Server {cfg['user']}@{cfg['host']}:{cfg['port']}/{cfg['dbname']} (schema {cfg.get('schema') or 'public'})"
    return f"Local file {cfg['sqlite_path']}"
