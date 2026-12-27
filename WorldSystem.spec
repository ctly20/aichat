# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-folder build for the Windows desktop application."""
from PyInstaller.utils.hooks import collect_all

pyside_datas, pyside_binaries, pyside_hidden = collect_all("PySide6")
keyring_datas, keyring_binaries, keyring_hidden = collect_all("keyring")

analysis = Analysis(
    ["main.py"],
    pathex=[],
    binaries=pyside_binaries + keyring_binaries,
    datas=pyside_datas + keyring_datas,
    hiddenimports=(
        pyside_hidden
        + keyring_hidden
        + ["keyring.backends.Windows.WinVaultKeyring"]
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=1,
)

pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="WorldSystem",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="WorldSystem",
)
