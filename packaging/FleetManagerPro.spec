# PyInstaller build for the Windows desktop app.
#   pyinstaller packaging/FleetManagerPro.spec --noconfirm
# Output: dist/FleetManagerPro/FleetManagerPro.exe (folder build: fast start, no unpacking to temp)
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).parent
version = re.search(r'APP_VERSION = "([\d.]+)"', (ROOT / "fleet_manager" / "config.py").read_text()).group(1)
nums = tuple(int(x) for x in (version.split(".") + ["0", "0", "0"])[:4])

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=nums, prodvers=nums),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Regards Pvt Ltd"),
            StringStruct("LegalCopyright", "© Regards Pvt Ltd. Developer: Stanley Mutocho"),
            StringStruct("FileDescription", "Fleet Manager Pro"),
            StringStruct("FileVersion", version),
            StringStruct("InternalName", "FleetManagerPro"),
            StringStruct("OriginalFilename", "FleetManagerPro.exe"),
            StringStruct("ProductName", "Fleet Manager Pro"),
            StringStruct("ProductVersion", version),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=[
        (str(ROOT / "fleet_manager" / "assets"), "fleet_manager/assets"),
        (str(ROOT / "fleet_manager" / "android_api.sql"), "fleet_manager"),
        (str(ROOT / "fleet_manager" / "android_mgmt.sql"), "fleet_manager"),
        (str(ROOT / "fleet_manager" / "android_gate.sql"), "fleet_manager"),
        (str(ROOT / "docs"), "docs"),
        (str(ROOT / "CHANGELOG.md"), "."),
        (str(ROOT / "supabase"), "supabase"),
    ],
    # numpy (scan clean-up), QtMultimedia (webcam) and the Windows OCR bindings (winrt) are used by scanning
    hiddenimports=["psycopg_binary", "PySide6.QtPrintSupport", "PySide6.QtPdf", "PySide6.QtMultimedia",
                   "PySide6.QtMultimediaWidgets", "numpy", *collect_submodules("winrt")],
    excludes=["tkinter", "yaml", "IPython", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtCharts",
              "PySide6.QtDataVisualization", "PySide6.QtBluetooth", "PySide6.QtSensors", "PySide6.QtSerialPort"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="FleetManagerPro",
    icon=str(ROOT / "fleet_manager" / "assets" / "icon.ico"),
    version=version_info,
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="FleetManagerPro")
