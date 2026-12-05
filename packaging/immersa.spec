# PyInstaller recipe for Immersa.exe (onedir). Build: pyinstaller --noconfirm --clean packaging/immersa.spec  (run from the repo root)
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = Path(SPECPATH).parent
hidden = []
for pkg in ("services", "shared", "uvicorn", "anyio", "starlette", "fastapi", "h11", "httpx", "httpcore", "cryptography", "email_validator", "multipart"):
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass
hidden += ["launcher", "sqlite3", "ssl", "asyncio", "encodings.idna"]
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

a = Analysis(
    [str(ROOT / "packaging" / "immersa_entry.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "IPython", "matplotlib", "numpy", "pandas"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Immersa", console=True,
          icon=str(ROOT / "docs" / "immersa.ico"), version=str(ROOT / "packaging" / "version_info.txt"), upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Immersa", upx=False)
