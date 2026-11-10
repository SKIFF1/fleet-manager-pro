import json
import math
import random
from datetime import datetime
from urllib.parse import quote, urlencode

from .base import Device, Fix, Provider, ProviderError, local_ts

KNOT_KMH = 1.852
MPH_KMH = 1.609344


class WialonProvider(Provider):
    """Gurtam Wialon Hosting / Wialon Local via the Remote API (token login)."""

    kind = "wialon"
    label = "Wialon (Gurtam)"
    default_url = "https://hst-api.wialon.com"
    fields = ("url", "token")
    help = ("Wialon Hosting or Wialon Local. Create an access token in Wialon (User settings > Tokens, or the "
            "token login page). Wialon Local users enter their own server address.")
    ERRORS = {1: "invalid session", 4: "invalid input", 5: "error performing request", 6: "unknown error",
              7: "access denied", 8: "invalid token or credentials", 1011: "session expired"}

    def _call(self, svc: str, params: dict, sid: str = "") -> dict:
        q = {"svc": svc, "params": json.dumps(params)}
        if sid:
            q["sid"] = sid
        res = self._get("/wialon/ajax.html?" + urlencode(q))
        if isinstance(res, dict) and "error" in res and res["error"]:
            code = res["error"]
            raise ProviderError(f"{self.label}: {self.ERRORS.get(code, 'error')} (code {code})")
        return res or {}

    def devices(self) -> list[Device]:
        if not self.token:
            raise ProviderError(f"{self.label}: an access token is required")
        sid = self._call("token/login", {"token": self.token})["eid"]
        try:
            # flags: 1 base (name/id) | 256 advanced (uid = IMEI) | 1024 last message & position
            res = self._call("core/search_items", {
                "spec": {"itemsType": "avl_unit", "propName": "sys_name", "propValueMask": "*",
                         "sortType": "sys_name"},
                "force": 1, "flags": 1 | 256 | 1024, "from": 0, "to": 0}, sid)
        finally:
            try:
                self._call("core/logout", {}, sid)
            except ProviderError:
                pass
        out = []
        for u in res.get("items", []):
            p = u.get("pos")
            fix = Fix(local_ts(p["t"]), float(p["y"]), float(p["x"]), float(p.get("s") or 0)) if p else None
            out.append(Device(str(u["id"]), u.get("nm", ""), str(u.get("uid") or ""), fix))
        return out


class TraccarProvider(Provider):
    """Traccar server (self-hosted or Traccar cloud) via its REST API."""

    kind = "traccar"
    label = "Traccar"
    default_url = "https://demo.traccar.org"
    fields = ("url", "token", "username", "password")
    help = ("Open-source Traccar, self-hosted or cloud. Use an API token (Settings > Preferences > Token) or the "
            "username and password of an account that can see the vehicles.")

    def devices(self) -> list[Device]:
        if self.token:
            auth = {"Authorization": f"Bearer {self.token}"}
        elif self.username:
            auth = self._basic()
        else:
            raise ProviderError(f"{self.label}: enter an API token or a username and password")
        devs = self._get("/api/devices", auth) or []
        positions = {p["deviceId"]: p for p in self._get("/api/positions", auth) or []}
        out = []
        for d in devs:
            p = positions.get(d["id"])
            fix = (Fix(local_ts(p["fixTime"]), float(p["latitude"]), float(p["longitude"]),
                       float(p.get("speed") or 0) * KNOT_KMH, p.get("address") or "") if p else None)
            out.append(Device(str(d["id"]), d.get("name", ""), d.get("uniqueId", ""), fix))
        return out


class SamsaraProvider(Provider):
    """Samsara fleet API (vehicle locations snapshot)."""

    kind = "samsara"
    label = "Samsara"
    default_url = "https://api.samsara.com"
    fields = ("url", "token")
    help = ("Samsara API token with read access to vehicles (Settings > API Tokens). EU accounts use "
            "https://api.eu.samsara.com.")

    def devices(self) -> list[Device]:
        if not self.token:
            raise ProviderError(f"{self.label}: an API token is required")
        auth = {"Authorization": f"Bearer {self.token}"}
        out: list[Device] = []
        after = ""
        for _ in range(100):  # pagination guard
            res = self._get("/fleet/vehicles/locations" + (f"?after={quote(after)}" if after else ""), auth) or {}
            for v in res.get("data", []):
                loc = v.get("location")
                fix = (Fix(local_ts(loc["time"]), float(loc["latitude"]), float(loc["longitude"]),
                           float(loc.get("speed") or 0) * MPH_KMH,
                           (loc.get("reverseGeo") or {}).get("formattedLocation", "")) if loc else None)
                out.append(Device(str(v["id"]), v.get("name", ""), "", fix))
            page = res.get("pagination") or {}
            if not page.get("hasNextPage"):
                break
            after = page.get("endCursor") or ""
        return out


class SimulatorProvider(Provider):
    """Moves every active vehicle a little on each sync - for trying the app without a tracking account."""

    kind = "simulator"
    label = "Demo simulator"
    fields = ()
    help = "Generates moving positions for active vehicles so live tracking can be tried without a device."
    _state: dict[str, tuple[float, float, float]] = {}  # reg -> lat, lon, heading (kept between syncs)

    def __init__(self, *args, vehicles: list[tuple[str, float | None, float | None]] = (), **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.vehicles = list(vehicles)

    def devices(self) -> list[Device]:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        out = []
        for reg, lat, lon in self.vehicles:
            la, lo, hdg = self._state.get(reg, (lat if lat is not None else -17.8292,
                                                lon if lon is not None else 31.0522, random.uniform(0, 2 * math.pi)))
            hdg += random.uniform(-0.35, 0.35)
            speed = random.choice([0.0, random.uniform(20, 95), random.uniform(40, 85)])
            step = speed / 60  # ~1 minute of travel per sync
            la += step * math.cos(hdg) / 111.0
            lo += step * math.sin(hdg) / (111.0 * math.cos(math.radians(la)))
            self._state[reg] = (la, lo, hdg)
            out.append(Device(f"SIM-{reg}", reg, f"SIM-{reg}", Fix(now, la, lo, speed)))
        return out


PROVIDERS: dict[str, type[Provider]] = {
    p.kind: p for p in (WialonProvider, TraccarProvider, SamsaraProvider, SimulatorProvider)}
