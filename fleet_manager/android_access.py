"""Android office app access: install the Data API layer into Supabase and manage which accounts may use it.

Works only when this app is connected to the Supabase database itself (Settings > Database, schema "fleet"):
it then has owner rights to install fleet/android_api.sql and to set roles on Supabase Auth accounts.

Android accounts are created here by an administrator (username + password); phones only sign in. Creating,
resetting and deleting accounts uses the Supabase Auth admin API with the project's service role key.
"""
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from .database import Database, Row

# Phones sign in with a username. Supabase Auth needs an email address, so each username maps to one on a
# reserved domain that can never receive mail (RFC 2606 ".invalid"). Nobody types or sees it.
USERNAME_DOMAIN = "users.fleet.invalid"
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{1,31}")


def login_email(login: str) -> str:
    """'tendai' -> 'tendai@users.fleet.invalid'; a full email address (older accounts) is used as it is."""
    login = login.strip().lower()
    return login if "@" in login else f"{login}@{USERNAME_DOMAIN}"


def username_of(email: str | None) -> str:
    return (email or "").removesuffix("@" + USERNAME_DOMAIN)


def username_problem(username: str) -> str | None:
    if not _USERNAME.fullmatch(username):
        return ("Use 2 to 32 characters: lowercase letters, digits, dot, dash or underscore, starting with a "
                "letter or digit.")
    return None

SQL_FILE = Path(__file__).resolve().parent / "android_api.sql"
MGMT_SQL_FILE = Path(__file__).resolve().parent / "android_mgmt.sql"  # reports, add trucks and drivers
GATE_SQL_FILE = Path(__file__).resolve().parent / "android_gate.sql"  # vault and gate recheck on the phone
# driver app inbox (public.mobile_submissions + storage bucket); bundled as supabase/ next to fleet_manager/
DRIVER_SQL_FILE = Path(__file__).resolve().parent.parent / "supabase" / "mobile_schema.sql"
# functions added in later versions: if one is missing, "Enable Android access" must be pressed again
LATEST = ("fleet.countersign(integer,boolean,text)", "fleet.report(text,text,text,integer)", "fleet.dispatch_gate()",
          "fleet.record_loaded(integer,jsonb,text)", "fleet.set_regular_driver(integer,integer)",
          "fleet.next_asset_code(text)", "fleet.hold_reason(integer,integer,integer,integer)",
          "fleet.log_trip_event(integer,text,text,text,text,double precision)",
          "fleet.release_dispatch(integer,jsonb,text,text,text)")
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
                  AND position('app_metadata' in pg_get_functiondef('fleet.actor()'::regprocedure)) > 0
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
    from .config import TRIP_ATTACHMENTS
    from .verifier import CLASS_OK, DRIVER_RECHECK
    from .vault import DOC_TYPES

    def q(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    places = {"{checklist_values}": values, "{checklist_count}": str(count),
              "{vault_types_values}": ", ".join(
                  f"({q(t.code)}, {q(t.owner)}, {q(t.label)}, {str(t.expires).lower()}, {str(t.required).lower()}, "
                  f"{q(t.record_column)}, {q(t.hold)})" for t in DOC_TYPES),
              "{driver_recheck}": ", ".join(map(q, DRIVER_RECHECK)),
              "{class_rigid}": ", ".join(map(q, sorted(CLASS_OK["rigid"]))),
              "{class_artic}": ", ".join(map(q, sorted(CLASS_OK["articulated"]))),
              "{trip_attachments}": ", ".join(map(q, TRIP_ATTACHMENTS))}

    def fill(path: Path) -> str:
        text = path.read_text(encoding="utf-8")
        for key, value in places.items():
            text = text.replace(key, value)
        return text
    with db.transaction():
        db.con.execute(fill(SQL_FILE))  # one script, no parameters: sent as a single multi-statement batch
        db.con.execute(fill(MGMT_SQL_FILE))
        db.con.execute(fill(GATE_SQL_FILE))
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
    rows = db.q("""SELECT id::text AS id, email, COALESCE(raw_app_meta_data->>'role', '') AS role,
                          COALESCE(NULLIF(raw_app_meta_data->>'full_name', ''), raw_user_meta_data->>'full_name', '')
                            AS full_name,
                          to_char(created_at, 'YYYY-MM-DD HH24:MI') AS created,
                          to_char(last_sign_in_at, 'YYYY-MM-DD HH24:MI') AS last_sign_in
                   FROM auth.users ORDER BY email""")
    for r in rows:
        r["username"] = username_of(r["email"])
    return rows


def set_role(db: Database, user_id: str, role: str | None) -> None:
    if role is not None and role not in ROLES:
        raise AndroidAccessError(f"Unknown role {role}")
    if role:
        db.x("""UPDATE auth.users SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb)
                || jsonb_build_object('role', ?::text) WHERE id = ?::uuid""", (role, user_id))
    else:
        db.x("UPDATE auth.users SET raw_app_meta_data = COALESCE(raw_app_meta_data, '{}'::jsonb) - 'role' "
             "WHERE id = ?::uuid", (user_id,))


# ── accounts through the Supabase Auth admin API (run these off the UI thread) ──
def _admin(url: str, service_key: str, method: str, path: str = "", body: dict | None = None,
           timeout: float = 20) -> dict:
    url, service_key = url.strip().rstrip("/"), service_key.strip()
    if not (url and service_key):
        raise AndroidAccessError("Enter the Supabase project URL and the service role key above, then press Save.")
    headers = {"apikey": service_key, "Content-Type": "application/json"}
    if service_key.startswith("eyJ"):  # legacy service_role JWT; the newer sb_secret_ keys go in apikey alone
        headers["Authorization"] = f"Bearer {service_key}"
    req = urllib.request.Request(f"{url}/auth/v1/admin/users{path}", method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as exc:
        try:
            info = json.loads(exc.read().decode("utf-8", "replace"))
            detail = info.get("msg") or info.get("message") or info.get("error_description") or info.get("error") or ""
        except ValueError:
            detail = ""
        if exc.code in (401, 403):
            raise AndroidAccessError("Supabase refused the service role key. Copy it again from Supabase > Project "
                                     "Settings > API keys (service_role / secret key).") from exc
        if exc.code == 422 and ("already" in detail.lower() or "exists" in detail.lower()):
            raise AndroidAccessError("That username is already taken.") from exc
        raise AndroidAccessError(f"Supabase: {detail or f'HTTP {exc.code}'}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise AndroidAccessError(f"Cannot reach {url} ({getattr(exc, 'reason', exc)})") from exc
    return json.loads(payload) if payload else {}


def create_account(url: str, service_key: str, username: str, full_name: str, password: str, role: str) -> None:
    """A ready-to-use phone account: confirmed, with its access role and name set by the administrator."""
    username = username.strip().lower()
    if problem := username_problem(username):
        raise AndroidAccessError(problem)
    if role not in ROLES:
        raise AndroidAccessError(f"Unknown role {role}")
    # the name also goes in app_metadata, which only administrators can change: it is what checks and logs record
    _admin(url, service_key, "POST", body={
        "email": login_email(username), "password": password, "email_confirm": True,
        "user_metadata": {"full_name": full_name.strip(), "username": username},
        "app_metadata": {"role": role, "full_name": full_name.strip()}})


def reset_password(url: str, service_key: str, user_id: str, password: str) -> None:
    _admin(url, service_key, "PUT", f"/{user_id}", {"password": password})


def delete_account(url: str, service_key: str, user_id: str) -> None:
    _admin(url, service_key, "DELETE", f"/{user_id}")
