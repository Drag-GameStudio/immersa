"""Entry point of Immersa.exe (the Windows installer build). One program, several roles:

  Immersa.exe                      the app in its own window, no console (Immersa-cli.exe: the same with a console, like start.bat)
  Immersa.exe --service <name>     one service (the launcher starts each of them this way)
  Immersa.exe <script.py> [args]   runs a Python script (Claude's `immersa-devops` command uses this, there is no separate Python)
  Immersa.exe --selftest           loads every module of every service and exits: proves the build is complete
  Immersa.exe --version
  Immersa.exe --reset-update       forget a downloaded update and use the version built into the program
"""
from __future__ import annotations

import multiprocessing
import os
import runpy
import sys

SERVICES = ("projects", "vcs", "speech", "agent", "gateway")

# ---- updates without an installer: a downloaded copy of the program files (see shared/hotupdate.py) is loaded in front of the built-in ones ----
# This part is deliberately small and stable: it is the one piece of code an update cannot replace.
OVERLAY_TOP = ("services", "shared", "launcher")


def _home():
    from pathlib import Path
    if os.environ.get("IMMERSA_HOME"):
        return Path(os.environ["IMMERSA_HOME"])
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Immersa"


def overlay_dir(home=None):
    """The folder of the active update (None = use the files built into the exe)."""
    import json
    from pathlib import Path
    forced = os.environ.get("IMMERSA_OVERLAY_TRY")  # a new payload being checked before it is switched on
    if forced:
        return Path(forced) if Path(forced).is_dir() else None
    if not getattr(sys, "frozen", False) or os.environ.get("IMMERSA_NO_OVERLAY") == "1":  # a source copy is updated through Git
        return None
    base = Path(home) if home else _home()
    try:
        d = base / "app" / str(json.loads((base / "app" / "current.json").read_text(encoding="utf-8"))["dir"])
    except (OSError, ValueError, KeyError):
        return None
    return d if (d / "shared" / "config.py").is_file() and (d / "VERSION").is_file() else None


class _OverlayFinder:
    """Finds services / shared / launcher in the update folder first; anything it does not have still comes from the exe."""

    def __init__(self, root: str):
        self.root = root

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] not in OVERLAY_TOP:
            return None
        import importlib.machinery
        return importlib.machinery.PathFinder.find_spec(name, [self.root] if path is None else path, target)


def use_overlay(home=None):
    """Called first thing in every process of the program (each service is a separate process, so each one picks the active update itself)."""
    d = overlay_dir(home)
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _OverlayFinder)]
    if d is None:
        os.environ.pop("IMMERSA_OVERLAY", None)
        return None
    sys.meta_path.insert(0, _OverlayFinder(str(d)))
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))
    os.environ["IMMERSA_OVERLAY"] = str(d)
    return d


def run_service(name: str) -> None:
    if name == "gateway":
        import asyncio

        from services.gateway.__main__ import main
        asyncio.run(main())
    elif name in SERVICES:
        from shared.app import run
        run(f"services.{name}.app:app", name)
    else:
        raise SystemExit(f"unknown service: {name}")


def _gui() -> bool:
    """Immersa.exe (windowed) opens a window; Immersa-cli.exe (same files, with a console) runs the server in the console."""
    if os.environ.get("IMMERSA_GUI") == "1":
        return True
    return bool(getattr(sys, "frozen", False)) and not os.path.basename(sys.executable).lower().startswith("immersa-cli")


def selftest() -> int:
    """Imports everything the services import (also what is only loaded by name). Any missing module fails the build."""
    import importlib

    from shared.config import FROZEN, ROOT, RES, WEB, VERSION
    mods = ["launcher", "shared.app", "shared.updates"] + [f"services.{n}.app" for n in SERVICES]
    for m in mods:
        importlib.import_module(m)
    import uvicorn  # noqa: F401
    import cryptography  # noqa: F401
    import httpx  # noqa: F401
    import pefile  # noqa: F401
    import elftools.elf.elffile  # noqa: F401
    if getattr(sys, "frozen", False):
        import immersa_gui  # noqa: F401
        import webview  # noqa: F401  (the window: must be inside the build)
    need = [WEB / "index.html", RES / "tools" / "immersa_devops.py", RES / "tools" / "immersa_re.py", RES / "services" / "agent" / "rev" / "helpers" / "NetPatch.cs", RES / "services" / "agent" / "scripts" / "setup.sh"]
    missing = [str(p) for p in need if not p.exists()]
    print(f"Immersa {VERSION} selftest: frozen={FROZEN} home={ROOT} files={RES}")
    if missing:
        print("MISSING FILES:\n  " + "\n  ".join(missing))
        return 1
    print("selftest ok: " + ", ".join(m.split(".")[-2] if m.endswith(".app") else m for m in mods))
    return 0


def main() -> None:
    multiprocessing.freeze_support()
    a = sys.argv[1:]
    if a[:1] == ["--reset-update"]:  # back to the files built into the exe (if an update ever misbehaves)
        import shutil
        shutil.rmtree(_home() / "app", ignore_errors=True)
        print("Update files removed: Immersa now uses the version built into the program.")
        raise SystemExit(0)
    use_overlay()
    if a[:1] == ["--service"] and len(a) >= 2:
        run_service(a[1])
    elif a[:1] == ["--selftest"]:
        raise SystemExit(selftest())
    elif a[:1] == ["--version"]:
        from shared.config import VERSION
        print(VERSION)
    elif a and a[0].lower().endswith(".py"):
        sys.argv = a
        sys.path.insert(0, os.path.dirname(os.path.abspath(a[0])))
        runpy.run_path(a[0], run_name="__main__")
    elif _gui():
        import immersa_gui
        immersa_gui.main()
    else:
        import launcher
        try:
            launcher.main()
        finally:
            launcher.drain()
            sys.stdout.flush()
            os._exit(0)


if __name__ == "__main__":
    main()
