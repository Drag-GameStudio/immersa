"""Entry point of Immersa.exe (the Windows installer build). One program, several roles:

  Immersa.exe                      the app in its own window, no console (Immersa-cli.exe: the same with a console, like start.bat)
  Immersa.exe --service <name>     one service (the launcher starts each of them this way)
  Immersa.exe <script.py> [args]   runs a Python script (Claude's `immersa-devops` command uses this, there is no separate Python)
  Immersa.exe --selftest           loads every module of every service and exits: proves the build is complete
  Immersa.exe --version
"""
from __future__ import annotations

import multiprocessing
import os
import runpy
import sys

SERVICES = ("projects", "vcs", "speech", "agent", "gateway")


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
    if getattr(sys, "frozen", False):
        import immersa_gui  # noqa: F401
        import webview  # noqa: F401  (the window: must be inside the build)
    need = [WEB / "index.html", RES / "tools" / "immersa_devops.py", RES / "services" / "agent" / "scripts" / "setup.sh"]
    missing = [str(p) for p in need if not p.exists()]
    print(f"Immersa {VERSION} selftest: frozen={FROZEN} home={ROOT}")
    if missing:
        print("MISSING FILES:\n  " + "\n  ".join(missing))
        return 1
    print("selftest ok: " + ", ".join(m.split(".")[-2] if m.endswith(".app") else m for m in mods))
    return 0


def main() -> None:
    multiprocessing.freeze_support()
    a = sys.argv[1:]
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
