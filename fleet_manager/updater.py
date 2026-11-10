"""Automatic updates for the Windows app.

Releases are published to the public repo SKIFF1/fleet-manager-pro-releases (the source repo is private). Each
release carries `latest.json`:

    {"version": "2.1.3", "notes": "...",
     "windows": {"file": "FleetManagerPro-2.1.3-Setup.exe", "url": "...", "sha256": "...", "size": 123},
     "android": {"file": "FleetManagerOffice-2.1.3.apk", "url": "...", "sha256": "...", "size": 123,
                 "versionCode": 20103}}

The app checks it, downloads the installer in the background, verifies its SHA-256 and runs it silently
(per-user install, no administrator rights), either when the user presses "Restart and update" or on exit.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from .config import APP_VERSION

RELEASES_REPO = "SKIFF1/fleet-manager-pro-releases"
MANIFEST_URL = os.environ.get(
    "FLEET_UPDATE_URL", f"https://github.com/{RELEASES_REPO}/releases/latest/download/latest.json")
UPDATES_DIR = Path.home() / ".fleet_manager" / "updates"
USER_AGENT = f"FleetManagerPro/{APP_VERSION}"


def parse_version(text: str) -> tuple[int, ...]:
    return tuple(int(p) for p in str(text).strip().lstrip("v").split(".") if p.isdigit())


def is_newer(remote: str, local: str = APP_VERSION) -> bool:
    return parse_version(remote) > parse_version(local)


def can_self_update() -> bool:
    """Only the installed exe updates itself; running from source uses git."""
    return bool(getattr(sys, "frozen", False)) and sys.platform == "win32"


def _get(url: str, timeout: float = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def check(url: str = MANIFEST_URL) -> dict | None:
    """The release manifest when it offers a newer Windows version, else None."""
    info = json.loads(_get(url).decode("utf-8"))
    if is_newer(info.get("version", "0")) and info.get("windows", {}).get("url"):
        return info
    return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(info: dict, folder: Path = UPDATES_DIR) -> Path:
    """Download (or reuse) the installer named in `info` and check its SHA-256. Returns its path."""
    win = info["windows"]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / Path(win.get("file") or f"FleetManagerPro-{info['version']}-Setup.exe").name
    want = str(win.get("sha256", "")).lower()
    if target.exists() and want and _sha256(target) == want:
        return target
    for old in folder.glob("*.exe"):  # keep only the one being downloaded
        if old != target:
            old.unlink(missing_ok=True)
    part = target.with_suffix(".part")
    req = urllib.request.Request(win["url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, part.open("wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    got = _sha256(part)
    if want and got != want:
        part.unlink(missing_ok=True)
        raise ValueError("The downloaded update is damaged (checksum mismatch); it will be tried again later.")
    part.replace(target)
    return target


def pending(folder: Path = UPDATES_DIR) -> Path | None:
    """A downloaded installer newer than this app, if any (left over from an earlier session)."""
    best = None
    for p in folder.glob("FleetManagerPro-*-Setup.exe"):
        v = p.name[len("FleetManagerPro-"):-len("-Setup.exe")]
        if is_newer(v) and (best is None or parse_version(v) > parse_version(best[0])):
            best = (v, p)
    return best[1] if best else None


def install(installer: Path, relaunch: bool = True) -> None:
    """Start the installer silently and detached; the caller should then quit the app."""
    args = [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/SP-"]
    if relaunch:
        args.append("/RELAUNCH=1")
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, creationflags=flags, close_fds=True)


def cleanup(folder: Path = UPDATES_DIR) -> None:
    """Remove installers that are not newer than this app (already installed)."""
    for p in list(folder.glob("FleetManagerPro-*-Setup.exe")) + list(folder.glob("*.part")):
        v = p.name[len("FleetManagerPro-"):-len("-Setup.exe")] if p.suffix == ".exe" else ""
        if not v or not is_newer(v):
            p.unlink(missing_ok=True)
