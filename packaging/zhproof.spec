# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir spec for zhproof-desktop.

Invoked by ``packaging/build-installer.ps1`` after it has staged the WPS
add-in and generated ``assets/zhproof.ico`` / ``build/version_info.txt``.

All paths are derived from ``SPECPATH`` (the directory containing this file),
so the spec works regardless of the current working directory::

    python -X utf8 -m PyInstaller --noconfirm --clean packaging/zhproof.spec

The project is intentionally frozen as ``onedir`` (``dist/zhproof-desktop/``):
start-up is faster than onefile, the WPS add-in data can be read straight from
``_internal/zhproof/wps-addin`` and the folder can be replaced by an upgrade.
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parent

APP_NAME = "zhproof-desktop"

# ---------------------------------------------------------------------------
# Data files bundled with the application
# ---------------------------------------------------------------------------
datas = []
binaries = []

# 1) Built-in dictionaries / rule data.
data_dir = REPO_ROOT / "zhproof" / "data"
if not data_dir.is_dir():
    raise SystemExit(f"[zhproof.spec] Missing package data directory: {data_dir}")
datas.append((str(data_dir), "zhproof/data"))

# 2) Provider example config (optional; copied next to the executable data).
providers_example = REPO_ROOT / "config" / "providers.example.json"
if providers_example.is_file():
    datas.append((str(providers_example), "config"))
else:
    print(f"[zhproof.spec] WARNING: optional config not found: {providers_example}")

# 3) Embedded WPS add-in, staged by build-installer.ps1 from wps-addin/dist
#    plus the WPS JS RPC SDK (build/wps-addin-stage/.debugTemp/wpsjsrpcsdk.js).
wps_stage = REPO_ROOT / "build" / "wps-addin-stage"
allow_missing_addin = os.environ.get("ZHPROOF_ALLOW_MISSING_ADDIN", "").strip().lower() in (
    "1",
    "true",
    "yes",
)
if wps_stage.is_dir() and any(wps_stage.iterdir()):
    datas.append((str(wps_stage), "wps-addin"))
    sdk_staged = wps_stage / ".debugTemp" / "wpsjsrpcsdk.js"
    if not sdk_staged.is_file():
        print(
            "[zhproof.spec] WARNING: WPS JS RPC SDK is missing from the staged add-in: "
            f"{sdk_staged}; the task pane may fail to load."
        )
elif allow_missing_addin:
    print(
        "[zhproof.spec] WARNING: WPS add-in stage is missing or empty: "
        f"{wps_stage}; building WITHOUT the embedded add-in "
        "(ZHPROOF_ALLOW_MISSING_ADDIN is set)."
    )
else:
    raise SystemExit(
        "[zhproof.spec] WPS add-in stage is missing or empty: " + str(wps_stage) + "\n"
        "Run packaging\\build-installer.ps1 (it builds wps-addin and stages the "
        "output there), or stage it manually: run `npm.cmd run build` in wps-addin, "
        "copy wps-addin\\dist\\* to build\\wps-addin-stage, then copy "
        "wps-addin\\node_modules\\wpsjs-rpc-sdk-new\\wpsjsrpcsdk.js to "
        "build\\wps-addin-stage\\.debugTemp\\wpsjsrpcsdk.js.\n"
        "For UI-only debugging set ZHPROOF_ALLOW_MISSING_ADDIN=1 to skip this check."
    )

# 4) python-docx ships 24 template/style files. Without them docx.Document()
#    works in a source checkout but fails in the frozen application.
docx_datas = collect_data_files("docx")
if not any(str(dest).replace("\\", "/").startswith("docx/templates") for _, dest in docx_datas):
    raise SystemExit(
        "[zhproof.spec] python-docx data files were not collected. "
        "Install python-docx>=1.1 in the same Python environment and rebuild."
    )
datas += docx_datas

# ---------------------------------------------------------------------------
# Hidden imports
# ---------------------------------------------------------------------------
# Only the modules that are imported lazily / dynamically are listed here.
# Explicitly avoid collect_submodules("scipy"): it would drag in almost the
# whole SciPy test suite. The PyInstaller hooks for numpy/scipy pull in the
# remaining compiled machinery needed by the listed modules.
hiddenimports = [
    # zhproof core (docx / text I/O)
    "zhproof.docx_accepted",
    "zhproof.docx_comments",
    "zhproof.textio",
    # zhproof.review
    "zhproof.review",
    "zhproof.review.common",
    "zhproof.review.custom_rules",
    "zhproof.review.profiles",
    "zhproof.review.general_agent",
    "zhproof.review.stats_verifier",
    # zhproof.rag
    "zhproof.rag",
    "zhproof.rag.store",
    "zhproof.rag.ingest",
    # zhproof.ai
    "zhproof.ai",
    "zhproof.ai.config",
    "zhproof.ai.presets",
    "zhproof.ai.pipeline",
    "zhproof.ai.prompt_store",
    "zhproof.ai.providers",
    "zhproof.ai.types",
    "zhproof.ai.diffing",
    "zhproof.ai._dmp",
    # zhproof.rules (user dictionary rules)
    "zhproof.rules.user_dict",
    # zhproof.desktop
    "zhproof.desktop",
    "zhproof.desktop.paths",
    "zhproof.desktop.icon",
    "zhproof.desktop.wps_addin",
    "zhproof.desktop.win_utils",
    "zhproof.desktop.service",
    "zhproof.desktop.tray",
    # Tray / image stack
    "pystray._win32",
    "PIL.Image",
    "PIL.ImageDraw",
    # Document formats
    "docx",
    "lxml.etree",
    "lxml._elementpath",
    "pypdf",
    # Scientific computing used by zhproof.review.stats_verifier
    "numpy",
    "scipy.stats",
    "scipy.special",
    "scipy.linalg",
]

# ---------------------------------------------------------------------------
# Excludes: unrelated heavy packages that should never be pulled in
# ---------------------------------------------------------------------------
excludes = [
    "tkinter",
    "matplotlib",
    "PyQt5",
    "PyQt6",
    "PySide6",
    "IPython",
    "jupyter",
    "pytest",
    "pandas",
    "torch",
    "cv2",
    "sympy",
    "sklearn",
]

# ---------------------------------------------------------------------------
# Optional icon / Windows version resource (generated by build-installer.ps1)
# ---------------------------------------------------------------------------
icon_path = REPO_ROOT / "assets" / "zhproof.ico"
version_path = REPO_ROOT / "build" / "version_info.txt"
icon_arg = str(icon_path) if icon_path.is_file() else None
version_arg = str(version_path) if version_path.is_file() else None
if icon_arg is None:
    print(f"[zhproof.spec] WARNING: icon not found, using PyInstaller default: {icon_path}")
if version_arg is None:
    print(f"[zhproof.spec] WARNING: version resource not found: {version_path}")

# ---------------------------------------------------------------------------
# Analysis / build (onedir)
# ---------------------------------------------------------------------------
a = Analysis(
    [str(SPEC_DIR / "zhproof_desktop_entry.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_arg,
    version=version_arg,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)
