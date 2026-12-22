# PyInstaller recipe for the desktop app. Build from the repository root,
# after `npm run build --prefix web` and `python packaging/make_icons.py`:
#
#     pyinstaller --noconfirm packaging/researchshelf.spec
#
# The result is dist/ResearchShelf/ (and dist/ResearchShelf.app on macOS).

import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)
from uv import find_uv_bin

ROOT = Path(SPECPATH).parent
BUILD = Path(SPECPATH) / "build"
VERSION = (ROOT / "researchshelf" / "__init__.py").read_text().split('"')[1]

datas = [
    (str(ROOT / "researchshelf" / "static"), "researchshelf/static"),
    (str(ROOT / "researchshelf" / "runners"), "researchshelf/runners"),
]
binaries = [(find_uv_bin(), "bin")]
hiddenimports = collect_submodules("researchshelf") + collect_submodules("uvicorn")
# Packages that look up their own files or version at run time.
for package in ("anthropic", "email_validator", "docx"):
    extra_datas, extra_binaries, extra_imports = collect_all(package)
    datas += extra_datas
    binaries += extra_binaries
    hiddenimports += extra_imports
# pystray picks its backend when imported, which fails on a build machine
# with no display; name them instead. On Linux the menu needs GTK and the
# AppIndicator library, which PyInstaller packs with PyGObject.
hiddenimports += {
    "darwin": ["pystray._darwin"],
    "win32": ["pystray._win32"],
}.get(sys.platform, [
    "pystray._appindicator", "pystray._gtk", "pystray._xorg",
    "gi.repository.AyatanaAppIndicator3", "gi.repository.Gtk", "gi.repository.Gio",
])
hiddenimports += ["pystray._base", "pystray._util"]

# Add-ons installed later (narration, OCR) are ordinary Python packages
# loaded by this app. They may import any standard-library module and all of
# Pillow, so ship those whole rather than only the parts the server uses.
_SKIPPED = {"tkinter", "turtle", "turtledemo", "idlelib", "test", "lib2to3", "ensurepip",
            "antigravity", "this", "pydoc_data", "venv", "distutils"}
for module in sorted(sys.stdlib_module_names):
    if module.startswith("_") or module in _SKIPPED:
        continue
    try:
        if importlib.util.find_spec(module) is None:
            continue  # belongs to another operating system
    except (ImportError, ValueError):
        continue
    hiddenimports.append(module)
    try:
        hiddenimports += collect_submodules(
            module, filter=lambda name: ".test" not in name and ".idle" not in name
        )
    except Exception:
        pass
hiddenimports += collect_submodules("PIL")
if sys.platform.startswith("linux"):
    hiddenimports += collect_submodules("Xlib")
# mcp's command-line module needs packages the server doesn't use.
hiddenimports += collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli"))
datas += collect_data_files("mcp")
for package in ("mcp", "fastapi", "starlette", "pydantic", "httpx", "sqlalchemy"):
    datas += copy_metadata(package)

icon = {
    "darwin": str(BUILD / "researchshelf.icns"),
    "win32": str(BUILD / "researchshelf.ico"),
}.get(sys.platform)

analysis = Analysis(
    [str(Path(SPECPATH) / "launch.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # Of GTK's icons and themes, only what the small Linux window shows.
    hooksconfig={"gi": {
        "icons": ["Adwaita"], "themes": ["Adwaita"], "languages": ["en_US"],
        "module-versions": {"Gtk": "3.0", "AyatanaAppIndicator3": "0.1"},
    }},
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    exclude_binaries=True,
    name="ResearchShelf",
    console=False,
    icon=icon,
)
collected = COLLECT(exe, analysis.binaries, analysis.datas, name="ResearchShelf")

if sys.platform == "darwin":
    app = BUNDLE(
        collected,
        name="ResearchShelf.app",
        icon=icon,
        bundle_identifier="app.researchshelf.desktop",
        version=VERSION,
        info_plist={
            # A menu-bar app: no Dock icon, no main window.
            "LSUIElement": True,
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
        },
    )
