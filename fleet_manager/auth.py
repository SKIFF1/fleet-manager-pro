"""User accounts: salted PBKDF2 password hashes, roles and sign-in checks (no Qt)."""
import hashlib
import hmac
import secrets
from datetime import datetime

from .database import Database, Row

ROLES = ("Admin", "Controller")
ROLE_HELP = {"Admin": "Everything, including users, company profile and tracking services",
             "Controller": "Day-to-day operations: dispatch, vehicles, drivers, checks and reports"}
MIN_PASSWORD = 8
_ITERATIONS = 240_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _ITERATIONS).hex()
    return f"pbkdf2_sha256${_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt, digest = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    test = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters)).hex()
    return hmac.compare_digest(test, digest)


def password_problem(password: str, confirm: str | None = None) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if password.isalpha() or password.isdigit():
        return "Use a mix of letters and numbers (or symbols)."
    if confirm is not None and password != confirm:
        return "The two passwords do not match."
    return None


def has_users(db: Database) -> bool:
    return bool(db.one("SELECT 1 AS x FROM users LIMIT 1"))


def create_user(db: Database, username: str, full_name: str, password: str, role: str = "Controller") -> int:
    return db.x("INSERT INTO users (username, full_name, role, pw_hash, active, created_at) VALUES (?,?,?,?,1,?)",
                (username.strip().lower(), full_name.strip(), role, hash_password(password),
                 datetime.now().strftime("%Y-%m-%d %H:%M:%S")))


def set_password(db: Database, user_id: int, password: str) -> None:
    db.x("UPDATE users SET pw_hash=? WHERE id=?", (hash_password(password), user_id))


def authenticate(db: Database, username: str, password: str) -> Row | None:
    """Return the active user for these credentials, else None. Always hashes to keep timing uniform."""
    user = db.one("SELECT * FROM users WHERE LOWER(username)=LOWER(?)", (username.strip(),))
    ok = verify_password(password, user["pw_hash"] if user else hash_password("timing-dummy"))
    if not (user and ok and user["active"]):
        return None
    if not db.readonly:  # offline copy: sign-in works, nothing is recorded
        db.x("UPDATE users SET last_login=? WHERE id=?", (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), user["id"]))
    return user


def admin_count(db: Database, excluding: int | None = None) -> int:
    return db.one("SELECT COUNT(*) n FROM users WHERE role='Admin' AND active=1 AND (? IS NULL OR id <> ?)",
                  (excluding, excluding))["n"]
