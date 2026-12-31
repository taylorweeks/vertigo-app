# PyInstaller:  pyinstaller vertigo.spec --noconfirm   ("Vertigo Strategies": a folder on Windows, a .app on the Mac)
import json
import pkgutil
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
MAC = sys.platform == "darwin"
sys.path.insert(0, str(ROOT))
from common import NAME, VERSION  # noqa: E402

# The app's package runs in here but can't be read when building, so Python's whole standard library goes in.
SKIP = {"test", "idlelib", "tkinter", "turtledemo", "turtle", "lib2to3", "ensurepip", "antigravity", "this", "venv",
        "pydoc_data", "msilib", "distutils", "_pyrepl", "nt", "posix"}
stdlib = []
for name in sorted(sys.stdlib_module_names - SKIP):
    if name.startswith("_"):
        continue
    try:
        module = __import__(name)
    except ImportError:          # (another system's)
        continue
    stdlib.append(name)
    if hasattr(module, "__path__"):
        stdlib += [m for m in collect_submodules(name, on_error="ignore") if ".test" not in m and "__main__" not in m]
usable = []
for name in stdlib:
    try:
        __import__(name)
        usable.append(name)
    except Exception:
        pass
(ROOT / "modules.json").write_text(json.dumps(usable))

datas = [(str(ROOT / n), ".") for n in ("launcher.html", "icon.png", "modules.json", "build.json", "owner.txt") if (ROOT / n).exists()]
binaries, hidden = [], list(usable)
for pkg in ("webview", "tzdata", "certifi", "segno"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h

a = Analysis([str(ROOT / "vertigo_app.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "numpy", "pandas", "scipy", "PIL", "pytest", "vertigo"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, icon=str(ROOT / ("icon.icns" if MAC else "icon.ico")),
          console=False, argv_emulation=False, version=None if MAC else str(ROOT / "version_info.txt"))
coll = COLLECT(exe, a.binaries, a.datas, name=NAME)
if MAC:
    app = BUNDLE(coll, name=f"{NAME}.app", icon=str(ROOT / "icon.icns"), bundle_identifier="com.vertigostrategies.app",
                 info_plist={"CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleShortVersionString": VERSION,
                             "CFBundleVersion": VERSION, "NSHighResolutionCapable": True,
                             "LSMinimumSystemVersion": "12.0",
                             "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True}})
