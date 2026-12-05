# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
SRC = ROOT / "src" / "muse-studio"
ICO = str(ROOT / "installer" / "muse_suite.ico")

a_studio = Analysis(
    [str(SRC / "muse_ui.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[(str(SRC / "web"), "web")],
    hiddenimports=["muse_tool", "mail_otp", "winreg"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

a_tool = Analysis(
    [str(SRC / "muse_tool.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=[],
    hiddenimports=["mail_otp", "winreg"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

MERGE((a_studio, "muse_ui", "MuseStudio"), (a_tool, "muse_tool", "MuseTool"))

pyz_studio = PYZ(a_studio.pure)
exe_studio = EXE(
    pyz_studio,
    a_studio.scripts,
    [],
    exclude_binaries=True,
    name="MuseStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=ICO,
)

pyz_tool = PYZ(a_tool.pure)
exe_tool = EXE(
    pyz_tool,
    a_tool.scripts,
    [],
    exclude_binaries=True,
    name="MuseTool",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=ICO,
)

coll = COLLECT(
    exe_studio,
    a_studio.binaries,
    a_studio.datas,
    exe_tool,
    a_tool.binaries,
    a_tool.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="muse-studio",
)
