"""Build the Windows app and installer, then smoke-test the packaged exe.

    python packaging/build_windows.py

Produces dist/FleetManagerPro/FleetManagerPro.exe and dist/FleetManagerPro-<version>-Setup.exe.
Needs: pip install pyinstaller, and Inno Setup 6 (https://jrsoftware.org/isinfo.php) for the installer.
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISCC = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe"


def run(cmd: list[str], **kw) -> None:
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def main() -> None:
    version = re.search(r'APP_VERSION = "([\d.]+)"', (ROOT / "fleet_manager" / "config.py").read_text()).group(1)
    fonts = str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts")  # offscreen Qt needs the font folder for "FMP"
    run([sys.executable, str(ROOT / "packaging" / "make_icon.py")],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR=fonts))
    run([sys.executable, "-m", "PyInstaller", "packaging/FleetManagerPro.spec", "--noconfirm", "--clean",
         "--distpath", "dist", "--workpath", "build"])
    exe = ROOT / "dist" / "FleetManagerPro" / "FleetManagerPro.exe"
    report = Path(tempfile.mkdtemp()) / "smoke.txt"
    subprocess.run([str(exe), "--smoke-test", str(report)], env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                   timeout=300)
    result = report.read_text(encoding="utf-8") if report.exists() else "no report written"
    if "SMOKE OK" not in result:
        sys.exit("Packaged app failed its smoke test:\n" + result)
    print(f"smoke test passed ({result.count('page ok')} pages)")
    if ISCC.exists():
        run([str(ISCC), f"/DAppVersion={version}", "packaging/installer.iss"])
        print("installer:", ROOT / "dist" / f"FleetManagerPro-{version}-Setup.exe")
    else:
        print("Inno Setup not found: skipped the installer (the dist/FleetManagerPro folder runs as is).")


if __name__ == "__main__":
    main()
