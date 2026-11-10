import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..config import APP_NAME, APP_VERSION, TRACK_HTTP_TIMEOUT


@dataclass
class Fix:
    ts: str            # local time, "YYYY-MM-DD HH:MM:SS" (same format as gps_points.ts)
    lat: float
    lon: float
    speed: float = 0.0  # km/h
    address: str = ""


@dataclass
class Device:
    key: str            # the service's own device / unit id
    name: str
    unique_id: str = ""  # IMEI / hardware id where the service exposes it
    fix: Fix | None = None


class ProviderError(Exception):
    """Readable error shown to the user (bad credentials, unreachable server, ...)."""


def local_ts(value: Any) -> str:
    """Unix seconds or ISO-8601 (with or without zone) -> local naive timestamp string."""
    if isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(value)
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo:
            dt = dt.astimezone().replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


class Provider:
    """One live-tracking service. Subclasses implement devices(); runs off the UI thread, so no DB access."""

    kind = ""
    label = ""
    default_url = ""
    fields: tuple[str, ...] = ("url", "token")  # which connection fields the service uses
    help = ""

    def __init__(self, url: str = "", token: str = "", username: str = "", password: str = "",
                 timeout: float = TRACK_HTTP_TIMEOUT) -> None:
        self.url = (url or self.default_url).rstrip("/")
        self.token, self.username, self.password = token.strip(), username.strip(), password
        self.timeout = timeout

    def devices(self) -> list[Device]:
        raise NotImplementedError

    # ── HTTP helpers ──
    def _basic(self) -> dict[str, str]:
        raw = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        return {"Authorization": f"Basic {raw}"}

    def _get(self, path: str, headers: dict[str, str] | None = None) -> Any:
        req = urllib.request.Request(self.url + path, headers={
            "Accept": "application/json", "User-Agent": f"{APP_NAME.replace(' ', '')}/{APP_VERSION}", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ProviderError(f"{self.label}: sign-in rejected (HTTP {exc.code}). Check the token or "
                                    "username / password.") from exc
            raise ProviderError(f"{self.label}: server returned HTTP {exc.code} for {path.split('?')[0]}") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"{self.label}: cannot reach {self.url} ({exc.reason})") from exc
        except TimeoutError as exc:
            raise ProviderError(f"{self.label}: no response from {self.url} within {self.timeout:.0f} s") from exc
        try:
            return json.loads(body) if body else None
        except json.JSONDecodeError as exc:
            raise ProviderError(f"{self.label}: unexpected (non-JSON) response - is the server URL correct?") from exc
