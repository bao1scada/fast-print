# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = [
    "pypdf",
    "PIL",
    "PIL.Image",
    "PIL.ImageOps",
    "PIL.ImageSequence",
    "PIL.ImageDraw",
    "PIL.ImageWin",
    "win32print",
    "win32ui",
    "win32gui",
    "win32con",
    "win32process",
    "win32service",
    "win32com",
    "win32com.client",
    "pythoncom",
    "pywintypes",
    "fastprint.pdf_fast",
    "fastprint.cover_pages",
]

# Collect WebView2 + pythonnet + pystray + PDFium binaries/data
for pkg in ("webview", "pythonnet", "clr_loader", "pystray", "pypdfium2", "pypdfium2_raw"):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

if os.path.isdir(os.path.join("fastprint", "web")):
    datas.append((os.path.join("fastprint", "web"), os.path.join("fastprint", "web")))

if os.path.isfile("HUONG_DAN_SU_DUNG.txt"):
    datas.append(("HUONG_DAN_SU_DUNG.txt", "."))

if os.path.isdir("assets"):
    datas.append(("assets", "assets"))

if os.path.isfile(os.path.join("bin", "SumatraPDF.exe")):
    binaries.append((os.path.join("bin", "SumatraPDF.exe"), "bin"))

icon_file = os.path.join("assets", "app_icon.ico")
icon_opt = icon_file if os.path.isfile(icon_file) else None

excludes = [
    "PySide6",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "pytest",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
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
    name="FastPrint",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon_opt,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="FastPrint",
)
