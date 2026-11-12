"""Build and publish a release that installed apps pick up as an automatic update.

    python packaging/release.py              # build Windows + Android, then publish
    python packaging/release.py --no-build   # publish what is already in dist/
    python packaging/release.py --notes "What changed"   (default: this version's CHANGELOG.md section)

Publishes v<APP_VERSION> to the public repo SKIFF1/fleet-manager-pro-releases (installer, APK, latest.json:
this is what the apps download) and to the private source repo. Needs the GitHub CLI (gh), signed in.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
PUBLIC = "SKIFF1/fleet-manager-pro-releases"
SOURCE = "SKIFF1/fleet-manager-pro"


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print(">", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def version_code(v: str) -> int:
    p = [int(x) for x in v.split(".")] + [0, 0, 0]
    return p[0] * 10000 + p[1] * 100 + p[2]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--notes", default="")
    args = ap.parse_args()
    version = re.search(r'APP_VERSION = "([\d.]+)"', (ROOT / "fleet_manager" / "config.py").read_text()).group(1)
    tag = f"v{version}"
    exe = DIST / f"FleetManagerPro-{version}-Setup.exe"
    apk = DIST / f"FleetManagerOffice-{version}.apk"
    built_apk = ROOT / "android" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"

    if not args.no_build:
        run([sys.executable, str(ROOT / "packaging" / "build_windows.py")])
        gradle = ROOT / "android" / ("gradlew.bat" if os.name == "nt" else "gradlew")
        subprocess.run([str(gradle), "assembleRelease", "--console=plain"], check=True, cwd=ROOT / "android")
    if built_apk.exists() and (not apk.exists() or built_apk.stat().st_mtime > apk.stat().st_mtime):
        shutil.copy2(built_apk, apk)
    for f in (exe, apk):
        if not f.exists():
            sys.exit(f"missing {f}: build it first (or drop --no-build)")

    base = f"https://github.com/{PUBLIC}/releases/download/{tag}"
    sys.path.insert(0, str(ROOT))
    from fleet_manager.ui.whatsnew import release_notes  # the CHANGELOG.md section of this version
    notes = args.notes or release_notes(version) or f"Fleet Manager Pro {version}"
    manifest = {
        "version": version,
        "notes": notes,
        "windows": {"file": exe.name, "url": f"{base}/{exe.name}", "sha256": sha256(exe), "size": exe.stat().st_size},
        "android": {"file": apk.name, "url": f"{base}/{apk.name}", "sha256": sha256(apk), "size": apk.stat().st_size,
                    "versionCode": version_code(version)},
    }
    latest = DIST / "latest.json"
    latest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(latest.read_text())

    exists = subprocess.run(["gh", "repo", "view", PUBLIC], capture_output=True).returncode == 0
    if not exists:
        run(["gh", "repo", "create", PUBLIC, "--public", "--add-readme",
             "--description", "Fleet Manager Pro installers and automatic updates"])
    for repo, files in ((PUBLIC, [exe, apk, latest]), (SOURCE, [exe, apk])):
        have = subprocess.run(["gh", "release", "view", tag, "--repo", repo], capture_output=True).returncode == 0
        if have:
            run(["gh", "release", "upload", tag, *map(str, files), "--repo", repo, "--clobber"])
        else:
            run(["gh", "release", "create", tag, *map(str, files), "--repo", repo, "--title",
                 f"Fleet Manager Pro {version}", "--notes", notes, "--latest"])
    print(f"published {tag}: installed apps will update within 6 hours (or on Help › Check for updates)")


if __name__ == "__main__":
    main()
