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
# 1.1 reads test reports (xml) and test files (ast). Naming them here also changes the engine id: a 1.0 exe may lack them, so it is offered the full installer and not a files-only update.
hidden += ["ast", "xml.etree.ElementTree"]
# 1.2 takes compiled programs apart (services/agent/rev)
hidden += ["pefile", "ordlookup", "elftools", "elftools.elf.elffile"]
datas = [
    (str(ROOT / "services" / "agent" / "rev" / "helpers"), "services/agent/rev/helpers"),  # sources of the helpers that put changes into programs
    (str(ROOT / "VERSION"), "."),  # the one place the version number lives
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
_parts = ((ROOT / "VERSION").read_text(encoding="utf-8").strip().split(".") + ["0"] * 4)[:4]  # the exe's file properties come from VERSION too
_gen = ROOT / "build" / "version_info.generated.txt"
_gen.parent.mkdir(exist_ok=True)
_gen.write_text((ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8").replace("@V_TUPLE@", ", ".join(_parts)).replace("@V_DOT@", ".".join(_parts)), encoding="utf-8")
_ver = str(_gen)
_ico = str(ROOT / "docs" / "immersa.ico")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Immersa", console=False, icon=_ico, version=_ver, upx=False)
exe_cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Immersa-cli", console=True, icon=_ico, version=_ver, upx=False)
coll = COLLECT(exe, exe_cli, a.binaries, a.datas, name="Immersa", upx=False)
