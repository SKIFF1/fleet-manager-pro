"""Android office app access: install the Data API layer into Supabase and manage which accounts may use it.

Works only when this app is connected to the Supabase database itself (Settings > Database, schema "fleet"):
it then has owner rights to install fleet/android_api.sql and to set roles on Supabase Auth accounts.
"""
from pathlib import Path

from .database import Database, Row

SQL_FILE = Path(__file__).resolve().parent / "android_api.sql"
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
    return True, ("Android access is installed." if installed else
                  "Ready to install. Press 'Enable Android access'.")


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
