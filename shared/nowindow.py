"""Windows: child processes must never flash a console window.
Every subprocess.Popen (also subprocess.run and asyncio subprocesses, which use it) gets CREATE_NO_WINDOW unless the caller asked for
its own console (CREATE_NEW_CONSOLE / DETACHED_PROCESS). Windows that are opened on purpose (`start "title" cmd /k ...`) still appear."""
from __future__ import annotations

import os
import subprocess


def install() -> None:
    if os.name != "nt" or getattr(subprocess.Popen, "_immersa_nowin", False):
        return
    no_window, own_console = 0x08000000, 0x00000010 | 0x00000008
    orig = subprocess.Popen.__init__

    def init(self, *args, **kw):
        flags = kw.get("creationflags", 0) or 0
        if not flags & own_console:
            kw["creationflags"] = flags | no_window
        orig(self, *args, **kw)

    subprocess.Popen.__init__ = init
    subprocess.Popen._immersa_nowin = True
