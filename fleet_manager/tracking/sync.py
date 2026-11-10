from dataclasses import dataclass, field
from datetime import datetime

from ..database import Database, Row
from .base import Device, Provider
from .providers import PROVIDERS, SimulatorProvider


@dataclass
class SyncResult:
    devices: int = 0
    with_position: int = 0
    matched: int = 0
    new_points: int = 0
    unmatched: list[str] = field(default_factory=list)

    def summary(self) -> str:
        text = f"{self.devices} devices, {self.matched} linked, {self.new_points} new positions"
        return text + (f", {len(self.unmatched)} unlinked" if self.unmatched else "")


def _norm(s: str | None) -> str:
    return "".join(ch for ch in (s or "").upper() if ch.isalnum())


def make_provider(db: Database, row: Row) -> Provider:
    """Build the service client on the UI thread (it may need DB context); devices() then runs on a worker."""
    cls = PROVIDERS[row["kind"]]
    extra = {}
    if cls is SimulatorProvider:
        extra["vehicles"] = [(v["reg"], v["lat"], v["lon"]) for v in db.q(
            """SELECT v.reg, g.lat, g.lon FROM vehicles v
               LEFT JOIN gps_points g ON g.id = (SELECT id FROM gps_points WHERE vehicle_id=v.id ORDER BY ts DESC LIMIT 1)
               WHERE v.status='Active' AND v.tracking_enabled=1""")]
    return cls(row["base_url"], row["token"], row["username"], row["password"], **extra)


def apply_devices(db: Database, provider: Row, devices: list[Device]) -> SyncResult:
    """Match service devices to vehicles and store new positions. Runs on the UI thread (owns the connection)."""
    pid = provider["id"]
    # a vehicle pinned to a service only takes that service's positions; an unpinned vehicle takes any
    # service's, except when the primary service already reports it (primary wins, no duplicate tracks)
    primary = db.one("SELECT id FROM tracking_providers WHERE is_primary=1 AND enabled=1")
    taken: set[int] = set()
    if primary and primary["id"] != pid:
        taken = {r["vehicle_id"] for r in db.q(
            "SELECT vehicle_id FROM tracking_devices WHERE provider_id=? AND vehicle_id IS NOT NULL", (primary["id"],))}
    vehicles = [v for v in db.q("SELECT id, reg, tracker_id, tracking_enabled, provider_id FROM vehicles")
                if v["provider_id"] == pid or (v["provider_id"] is None and v["id"] not in taken)]
    by_tracker = {_norm(v["tracker_id"]): v for v in vehicles if _norm(v["tracker_id"])}
    by_reg = {_norm(v["reg"]): v for v in vehicles}
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    res = SyncResult(devices=len(devices))
    with db.transaction():
        for d in devices:
            v = next((by_tracker[k] for k in (_norm(d.unique_id), _norm(d.key), _norm(d.name))
                      if k and k in by_tracker), None)
            if v is None:
                name = _norm(d.name)
                v = by_reg.get(name) or next((x for r, x in by_reg.items() if len(r) >= 4 and r in name), None)
            f = d.fix
            res.with_position += f is not None
            db.exec(
                """INSERT INTO tracking_devices (provider_id, device_key, name, unique_id, vehicle_id, last_fix,
                                                 lat, lon, speed, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(provider_id, device_key) DO UPDATE SET name=excluded.name, unique_id=excluded.unique_id,
                     vehicle_id=excluded.vehicle_id, last_fix=excluded.last_fix, lat=excluded.lat, lon=excluded.lon,
                     speed=excluded.speed, seen_at=excluded.seen_at""",
                (pid, d.key, d.name, d.unique_id, v and v["id"], f and f.ts, f and f.lat, f and f.lon,
                 f.speed if f else 0, now))
            if v is None:
                res.unmatched.append(d.name or d.key)
                continue
            res.matched += 1
            if f and v["tracking_enabled"]:
                cur = db.exec(
                    """INSERT INTO gps_points (vehicle_id, ts, lat, lon, speed, source) SELECT ?,?,?,?,?,?
                       WHERE NOT EXISTS (SELECT 1 FROM gps_points WHERE vehicle_id=? AND ts=?)""",
                    (v["id"], f.ts, f.lat, f.lon, f.speed, provider["name"], v["id"], f.ts))
                res.new_points += cur.rowcount
        db.exec("UPDATE tracking_providers SET last_sync=?, last_status=? WHERE id=?",
                       (now, "OK: " + res.summary(), pid))
    return res


def record_error(db: Database, provider: Row, message: str) -> None:
    db.x("UPDATE tracking_providers SET last_sync=?, last_status=? WHERE id=?",
         (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Error: " + message, provider["id"]))
