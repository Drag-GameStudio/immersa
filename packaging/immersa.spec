# PyInstaller recipe for Immersa.exe (onedir). Build: pyinstaller --noconfirm --clean packaging/immersa.spec  (run from the repo root)
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files

ROOT = Path(SPECPATH).parent
hidden = []
for pkg in ("services", "shared", "uvicorn", "anyio", "starlette", "fastapi", "h11", "httpx", "httpcore", "cryptography", "email_validator", "multipart"):
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass
hidden += ["launcher", "immersa_gui", "webview", "proxy_tools", "bottle", "sqlite3", "ssl", "asyncio", "encodings.idna"]
datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "tools"), "tools"),
    (str(ROOT / "services" / "agent" / "scripts"), "services/agent/scripts"),
]
for pkg in ("certifi",):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass

bins = []
for pkg in ("webview", "pythonnet", "clr_loader"):  # the window (pywebview + WebView2 through .NET)
    try:
        d, b, h = collect_all(pkg)
        datas += d
        bins += b
        hidden += h
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "packaging" / "immersa_entry.py")],
    pathex=[str(ROOT), str(ROOT / "packaging")],
    binaries=bins,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "IPython", "matplotlib", "numpy", "pandas"],
)
pyz = PYZ(a.pure)
# Two programs from the same files: Immersa.exe (a window, no console) and Immersa-cli.exe (server in a console, like start.bat).
_ver = str(ROOT / "packaging" / "version_info.txt")
_ico = str(ROOT / "docs" / "immersa.ico")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Immersa", console=False, icon=_ico, version=_ver, upx=False)
exe_cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Immersa-cli", console=True, icon=_ico, version=_ver, upx=False)
coll = COLLECT(exe, exe_cli, a.binaries, a.datas, name="Immersa", upx=False)
