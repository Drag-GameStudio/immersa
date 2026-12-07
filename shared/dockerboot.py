"""Docker on this PC: find it, wake Docker Desktop up and tell whether the engine answers. Light on purpose (no third-party imports):
the launcher uses it before any service exists, the agent uses it before a deploy.

Why not just `shutil.which("docker")`: a program started from the Start menu / by the installer does not always get the PATH of a terminal,
and then docker.exe is "missing" even though Docker Desktop is installed (start.bat from a terminal worked, the installed Immersa.exe did not)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

IS_WIN = sys.platform == "win32"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _roots() -> list[Path]:
    out: list[Path] = []
    for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        v = os.environ.get(k)
        if v and Path(v) not in out:
            out.append(Path(v))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "Programs")
    return out or [Path(r"C:\Program Files")]


def docker_exe() -> str | None:
    """docker CLI: PATH first, then the places Docker Desktop installs it to."""
    found = shutil.which("docker")
    if found:
        return found
    if IS_WIN:
        for r in _roots():
            p = r / "Docker" / "Docker" / "resources" / "bin" / "docker.exe"
            if p.exists():
                return str(p)
    for p in ("/usr/bin/docker", "/usr/local/bin/docker", "/opt/homebrew/bin/docker"):
        if Path(p).exists():
            return p
    return None


def desktop_exe() -> Path | None:
    """Docker Desktop itself (Windows only)."""
    if not IS_WIN:
        return None
    return next((r / "Docker" / "Docker" / "Docker Desktop.exe" for r in _roots() if (r / "Docker" / "Docker" / "Docker Desktop.exe").exists()), None)


def engine_ready(timeout: float = 20) -> bool:
    exe = docker_exe()
    if not exe:
        return False
    try:
        return subprocess.run([exe, "info", "--format", "{{.ServerVersion}}"], capture_output=True, timeout=timeout, creationflags=NOWIN).returncode == 0
    except (OSError, subprocess.SubprocessError):  # includes a timeout: a half-started engine does not answer
        return False


def state() -> str:
    """ready | stopped (installed, engine not answering) | missing (not installed)."""
    if engine_ready(12):
        return "ready"
    return "stopped" if (docker_exe() or desktop_exe()) else "missing"


def boot() -> str:
    """Start Docker Desktop without waiting when the engine does not answer. -> ready | starting | missing | failed (installed but could not be started)."""
    if engine_ready(12):
        return "ready"
    app = desktop_exe()
    if not app:
        return "starting" if (docker_exe() and not IS_WIN) else "missing"
    try:
        subprocess.Popen([str(app)], creationflags=NOWIN)
        return "starting"
    except OSError:
        return "failed"


def wait_ready(timeout: float = 240, step: float = 4, on_tick=None, stop=lambda: False) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout and not stop():
        if engine_ready(10):
            return True
        if on_tick:
            on_tick(int(time.time() - t0))
        time.sleep(step)
    return False
