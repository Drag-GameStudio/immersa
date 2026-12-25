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

from .winpath import which

IS_WIN = sys.platform == "win32"
LAST_PROBE = [""]  # what the last check saw (shown in the start log: "why does Immersa think Docker is (not) running")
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


def _homes() -> list[Path]:
    """Folders Docker Desktop lives in: for all users (Program Files\\Docker\\Docker) or for one user (AppData\\Local\\Programs\\DockerDesktop)."""
    return [r / sub for r in _roots() for sub in (Path("Docker") / "Docker", Path("DockerDesktop"))]


def docker_exe() -> str | None:
    """docker CLI: PATH first, then the places Docker Desktop installs it to."""
    found = which("docker")
    if found:
        return found
    if IS_WIN:
        for h in _homes():
            p = h / "resources" / "bin" / "docker.exe"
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
    homes = _homes()
    cli = docker_exe()
    if cli and Path(cli).parent.name.lower() == "bin":  # another folder was chosen at the installation: ...\\resources\\bin\\docker.exe
        homes.append(Path(cli).parent.parent.parent)
    return next((h / "Docker Desktop.exe" for h in homes if (h / "Docker Desktop.exe").exists()), None)


def probe(timeout: float = 20) -> tuple[bool, str]:
    """Does the ENGINE answer (not just the CLI)? `docker info --format ...` can exit with 0 and print nothing when the engine is down, so the exit code alone
    is not trusted: the engine must also return its version. -> (ready, what was seen)."""
    exe = docker_exe()
    if not exe:
        return False, "docker.exe not found"
    try:
        r = subprocess.run([exe, "version", "--format", "{{.Server.Version}}"], capture_output=True, timeout=timeout, creationflags=NOWIN)
    except subprocess.TimeoutExpired:
        return False, "no answer from the engine (timeout)"
    except OSError as e:
        return False, f"cannot run docker: {e}"
    ver = (r.stdout or b"").decode("utf-8", "replace").strip()
    if r.returncode == 0 and ver and ver != "<no value>":
        return True, "engine " + ver
    return False, ((r.stderr or b"").decode("utf-8", "replace").strip().splitlines() or ["the engine is not running"])[-1][:160]


def engine_ready(timeout: float = 20) -> bool:
    return probe(timeout)[0]


def state() -> str:
    """ready | stopped (installed, engine not answering) | missing (not installed)."""
    if engine_ready(12):
        return "ready"
    return "stopped" if (docker_exe() or desktop_exe()) else "missing"


def boot() -> str:
    """Start Docker Desktop without waiting when the engine does not answer. -> ready | starting | missing | failed (installed but could not be started)."""
    ok, seen = probe(12)
    LAST_PROBE[0] = seen
    if ok:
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
