"""Android office app access: install the Data API layer into Supabase and manage which accounts may use it.

Works only when this app is connected to the Supabase database itself (Settings > Database, schema "fleet"):
it then has owner rights to install fleet/android_api.sql and to set roles on Supabase Auth accounts.
"""
from pathlib import Path

from .database import Database, Row

SQL_FILE = Path(__file__).resolve().parent / "android_api.sql"
MGMT_SQL_FILE = Path(__file__).resolve().parent / "android_mgmt.sql"  # reports, add trucks and drivers
# driver app inbox (public.mobile_submissions + storage bucket); bundled as supabase/ next to fleet_manager/
DRIVER_SQL_FILE = Path(__file__).resolve().parent.parent / "supabase" / "mobile_schema.sql"
# functions added in later versions: if one is missing, "Enable Android access" must be pressed again
LATEST = ("fleet.countersign(integer,boolean,text)", "fleet.report(text,text,text,integer)",
          "fleet.record_loaded(integer,jsonb,text)", "fleet.set_regular_driver(integer,integer)")
ROLES = ("office", "admin")


class AndroidAccessError(Exception):
    pass


def status(db: Database) -> tuple[bool, str]:
    """(ready, explanation) for the Settings page."""
    if db.kind != "postgres":
        return False, "Connect this app to your Supabase database first (Settings > Database)."
    if db.schema != "fleet":
        return False, "Use schema 'fleet' in Settings > Database so the Android app can find the tables."
    if not db.one("SELECT to_regclass('auth.users') IS NOT NULL AS ok")["ok"]:
        return False, "This PostgreSQL server is not a Supabase project (no Supabase Auth)."
    installed = db.one("SELECT to_regprocedure('fleet.save_dispatch(jsonb)') IS NOT NULL AS ok")["ok"]
    if not installed:
        return True, "Ready to install. Press 'Enable Android access'."
    current = all(db.one(f"SELECT to_regprocedure('{f}') IS NOT NULL AS ok")["ok"] for f in LATEST) and db.one(
        """SELECT to_regclass('public.mobile_submissions') IS NOT NULL
                  AND position('Cost/kg' in pg_get_functiondef('fleet.report(text,text,text,integer)'::regprocedure)) > 0
                  AS ok""")["ok"]
    return True, ("Android access is installed." if current else
                  "Out of date for this version: press 'Enable Android access' again to update it.")


def install(db: Database) -> None:
    ready, why = status(db)
    if not ready:
        raise AndroidAccessError(why)
    from .ui.pre_dispatch import CHECKLISTS  # the checklist wording lives with its screen
    values = ", ".join(f"('{c}', '{i.replace(chr(39), chr(39) * 2)}')" for c, items in CHECKLISTS for i in items)
    count = sum(len(items) for _, items in CHECKLISTS)
    sql = SQL_FILE.read_text(encoding="utf-8").replace("{checklist_values}", values).replace(
        "{checklist_count}", str(count))
    with db.transaction():
        db.con.execute(sql)  # one script, no parameters: sent as a single multi-statement batch
        db.con.execute(MGMT_SQL_FILE.read_text(encoding="utf-8"))
        db.con.execute(DRIVER_SQL_FILE.read_text(encoding="utf-8"))


def project_ref(url: str) -> str:
    """'https://abcd.supabase.co' -> 'abcd'."""
    host = url.strip().removeprefix("https://").removeprefix("http://").split("/")[0]
    return host.split(".")[0] if host.endswith(".supabase.co") else ""


def same_project(db: Database, url: str) -> bool:
    """Is this app's database the Supabase project the phones use? (pooler user 'postgres.<ref>' or host db.<ref>...)"""
    ref = project_ref(url)
    if db.kind != "postgres" or not ref:
        return False
    info = db.con.info
    return ref in f"{info.user} {info.host}"


def schema_exposed(url: str, anon_key: str, timeout: float = 8) -> tuple[bool, str]:
    """Network check (run off the UI thread): can the Data API see schema 'fleet'?"""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url.rstrip("/") + "/rest/v1/v_dispatches?select=id&limit=1",
                                 headers={"apikey": anon_key, "Accept-Profile": "fleet"})
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return True, "exposed"
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        if "PGRST106" in body or "schema must be one of" in body.lower():
            return False, "not exposed yet"
        if exc.code in (401, 403):  # reachable; anonymous callers are refused as intended
            return True, "exposed"
        return False, f"server answered HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError) as exc:
        return False, f"cannot reach the server ({getattr(exc, 'reason', exc)})"


def accounts(db: Database) -> list[Row]:
    return db.q("""SELECT id::text AS id, email, COALESCE(raw_app_meta_data->>'role', '') AS role,
                          COALESCE(raw_user_meta_data->>'full_name', '') AS full_name,
                          to_char(created_at, 'YYYY-MM-DD HH24:MI') AS created,
                          to_char(last_sign_in_at, 'YYYY-MM-DD HH24:MI') AS last_sign_in
                   FROM auth.users ORDER BY email""")


def set_role(db: Database, user_id: str, role: str | None) -> None:
    if role is not None and role not in ROLES:
        raise AndroidAccessError(f"Unknown role {role}")
    if role:
        db.x("""UPDATE auth.users SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb)
                || jsonb_build_object('role', ?::text) WHERE id = ?::uuid""", (role, user_id))
    else:
        db.x("UPDATE auth.users SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) - 'role' "
             "WHERE id = ?::uuid", (user_id,))
