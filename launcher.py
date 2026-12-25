"""Immersa launcher: поднимает 5 сервисов, перезапускает упавшие, пишет общий лог.

    python launcher.py            — запустить всё
Окно можно закрыть или нажать Ctrl+C — все сервисы остановятся.
"""
from __future__ import annotations

import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

os.environ.setdefault("IMMERSA_INTERNAL_TOKEN", secrets.token_hex(16))
FROZEN = bool(getattr(sys, "frozen", False)) or os.environ.get("IMMERSA_FROZEN_TEST") == "1"
if FROZEN:  # Windows installer build: the code is inside Immersa.exe, data lives in %LOCALAPPDATA%\\Immersa
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from shared.config import ROOT  # noqa: E402
else:
    ROOT = Path(__file__).resolve().parent
    sys.path.insert(0, str(ROOT))
    os.environ["PYTHONPATH"] = str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")
os.chdir(ROOT)
import shared  # noqa: E402,F401  (installs the "no console window" patch for every child process)
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUNBUFFERED"] = "1"

from shared import dockerboot as DB  # noqa: E402
from shared.config import LOGS, PORTS  # noqa: E402

ORDER = ["projects", "vcs", "speech", "agent", "gateway"]
READY = threading.Event()  # every service answered its health check, Docker Desktop is up (or known to be missing): the window may open the app
DOCKER_TEXT = {"ready": "Docker Desktop (runs your apps in containers)", "missing": "Docker Desktop is not installed (only needed to run your apps here)",
               "failed": "Docker Desktop could not be started — open it by hand"}
LABELS = {"projects": "Projects and chat history", "vcs": "Version history of your projects", "speech": "Voice input",
          "agent": "AI agent: Claude, DevOps, tests, Docker", "gateway": "Web app and API (this window)", "docker": DOCKER_TEXT["ready"]}
STATUS = {n: "waiting" for n in [*ORDER, "docker"]}  # waiting | starting | ready | failed — shown on the splash of the window version
LAST: dict[str, str] = {}               # last output line of each service (what it is doing right now)
COLORS = {"docker": "34", "projects": "36", "vcs": "35", "speech": "34", "agent": "33", "gateway": "32", "launcher": "37"}


def console_setup() -> None:
    """Windows: ANSI-цвета и ВЫКЛЮЧЕННОЕ «быстрое выделение». Иначе случайный клик в окне сервера ставит вывод
    на паузу — сервисы упираются в запись в консоль и всё приложение зависает."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)  # -QUICK_EDIT, +EXTENDED_FLAGS
        ho = k.GetStdHandle(-11)
        if k.GetConsoleMode(ho, ctypes.byref(mode)):
            k.SetConsoleMode(ho, mode.value | 0x0004)  # ANSI
    except Exception:
        os.system("")


console_setup()
log_file = open(LOGS / "services.log", "a", encoding="utf-8", buffering=1)
log_lock = threading.Lock()
console_q: queue.Queue = queue.Queue(maxsize=2000)


def _console_writer() -> None:
    # Вывод в окно — в отдельном потоке: даже если окно «заморожено», сервисы продолжают работать.
    while True:
        s = console_q.get()
        try:
            print(s, flush=True)
        except Exception:
            pass
        finally:
            console_q.task_done()


threading.Thread(target=_console_writer, daemon=True).start()


def drain(timeout: float = 3.0) -> None:
    """Wait until everything is printed. Without this, ending the program while the writer thread is printing
    crashes Python ("Fatal Python error: _enter_buffered_busy") - seen when Immersa was already running."""
    end = time.time() + timeout
    while console_q.unfinished_tasks and time.time() < end:
        time.sleep(0.02)


def out(name: str, line: str) -> None:
    ts = time.strftime("%H:%M:%S")
    if len(line) > 600:
        line = line[:600] + " …"
    with log_lock:
        log_file.write(f"{ts} {name:>8} │ {line}\n")
    try:
        console_q.put_nowait(f"\033[{COLORS.get(name, '37')}m{name:>8}\033[0m │ {line}")
    except queue.Full:
        pass  # окно не успевает — строка всё равно есть в logs/services.log


def service_cmd(name: str) -> list[str]:
    """How to start one service. From source: python -m services.<name>. Installer build: the same Immersa.exe with --service <name>
    (IMMERSA_ENTRY lets the tests do the same with a plain Python and the entry script)."""
    if FROZEN:
        return [sys.executable, *([os.environ["IMMERSA_ENTRY"]] if os.environ.get("IMMERSA_ENTRY") else []), "--service", name]
    return [sys.executable, "-m", f"services.{name}"]


class Service:
    def __init__(self, name: str):
        self.name, self.proc, self.restarts = name, None, []

    def start(self) -> None:
        self.proc = subprocess.Popen(service_cmd(self.name), cwd=ROOT, env=os.environ.copy(),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                LAST[self.name] = line[:110]
                out(self.name, line)

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORTS[self.name]}/health", timeout=1.5) as r:
                return r.status == 200
        except OSError:
            return False

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def snapshot() -> dict:
    """What the splash shows while Immersa starts: every service, its plain-language name, its state and its last log line."""
    items = [{"name": n, "label": LABELS.get(n, n), "state": STATUS.get(n, "waiting"), "last": LAST.get(n, "") if STATUS.get(n) == "starting" else ""} for n in [*ORDER, "docker"]]
    done = sum(1 for i in items if i["state"] == "ready")
    return {"items": items, "done": done, "total": len(items)}


def docker_boot() -> None:
    """Wake Docker Desktop up and wait until its engine answers (in a thread: the services do not wait for it). Shown on the splash like a service."""
    STATUS["docker"], LAST["docker"] = "starting", "checking…"
    try:
        s = DB.boot()
        out("docker", f"check: {DB.LAST_PROBE[0] or '—'} (docker: {DB.docker_exe() or 'not found'}, Desktop: {DB.desktop_exe() or 'not found'})")
        if s == "ready":
            STATUS["docker"], LAST["docker"] = "ready", ""
            out("docker", "engine is running")
            return
        if s in ("missing", "failed"):
            LABELS["docker"] = DOCKER_TEXT[s]
            STATUS["docker"] = "ready" if s == "missing" else "failed"  # not installed is fine: Immersa works, only running apps on this PC does not
            out("docker", DOCKER_TEXT[s])
            return
        out("docker", "starting Docker Desktop…")
        ok = DB.wait_ready(240, on_tick=lambda t: LAST.__setitem__("docker", f"starting the engine… {t} s"), stop=STOP.is_set)
        STATUS["docker"], LAST["docker"] = ("ready", "") if ok else ("failed", "")
        out("docker", "engine is running" if ok else "Docker Desktop did not start within 4 minutes — open it by hand")
        if not ok:
            LABELS["docker"] = DOCKER_TEXT["failed"]
    except Exception as e:  # noqa: BLE001 — Docker is optional, it must never stop Immersa from starting
        STATUS["docker"], LAST["docker"] = "failed", ""
        out("docker", f"check failed: {e}")


def verify(services: dict, seconds: int = 60) -> bool:
    """After everything is started: check EVERY service again (a service may answer once and die, or answer late). A silent one is restarted once."""
    deadline = time.time() + seconds
    restarted: set[str] = set()
    while True:
        bad = [n for n in ORDER if not (services[n].proc.poll() is None and services[n].healthy())]
        for n in ORDER:
            if n not in bad and STATUS.get(n) != "ready":
                STATUS[n] = "ready"
        if not bad:
            return True
        for n in bad:
            if services[n].proc.poll() is not None and n not in restarted:  # died: one restart
                restarted.add(n)
                out("launcher", f"{n} is not running (exit {services[n].proc.returncode}) — restarting once")
                STATUS[n] = "starting"
                services[n].start()
        if time.time() > deadline:
            for n in bad:
                STATUS[n] = "failed"
            out("launcher", "NOT RESPONDING after the check: " + ", ".join(bad) + " — see the lines above and logs/services.log")
            return False
        time.sleep(1)


def banner() -> None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORTS['gateway']}/api/info", timeout=5) as r:
            i = json.loads(r.read().decode("utf-8"))
    except OSError as e:
        out("launcher", f"could not get /api/info: {e}")
        return
    lines = [
        "",
        f"Immersa · FastAPI · {len(ORDER)} services · Claude Code engine{' (FULL PC ACCESS)' if i.get('fullAccess') else ''}",
        f"Speech: {i.get('stt') or '—'}{'' if i.get('hasKey') else '  (!) no GEMINI_API_KEY — voice is off'}",
        f"Git: {'found — versions are saved automatically' if i.get('git') else 'NOT FOUND — version history is off'}",
        "",
        f"On PC:     http://localhost:{i['httpPort']}/pc",
        *[f"Headset:   https://{ip}:{i.get('httpsPort', 8443)}  (accept the certificate warning once)" for ip in i.get("ips", [])],
        f"Headset PIN: {i.get('pin')}",
        f"Projects:  {i.get('projectsRoot')}{'' if i.get('rootChosen') else '  (!) not on this PC — choose the folder in ⚙' if i.get('rootMissing') else '  (not chosen — pick it in ⚙ on the PC)'}",
        "",
    ]
    for l in lines:
        out("launcher", l)


def port_busy(port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


STOP = threading.Event()  # set by the window version (Immersa.exe) when its window is closed


def hold() -> None:
    """Double-clicked Immersa.exe: keep the window open so the message can be read."""
    drain()
    if FROZEN and sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close this window...")
        except Exception:
            pass


def main() -> None:
    missing = [] if FROZEN else [n for n in ORDER if not (ROOT / "services" / n / "__main__.py").exists()]
    if missing:
        out("launcher", "THIS COPY OF IMMERSA IS INCOMPLETE — missing: " + ", ".join(f"services/{n}" for n in missing))
        out("launcher", "Update it (open a terminal in this folder and run: git pull) or run the setup again, then start.bat.")
        return
    services = {n: Service(n) for n in ORDER}
    if services["gateway"].healthy():
        out("launcher", "Immersa is ALREADY RUNNING in another window — no need to start it twice.")
        banner()
        out("launcher", "To restart, close that window and run start.bat again.")
        hold()
        return
    busy = [f"{n}:{PORTS[n]}" for n in ORDER if port_busy(PORTS[n])]
    if busy:
        out("launcher", "PORTS ARE BUSY (another program): " + ", ".join(busy))
        out("launcher", "Close the old server window (or restart the PC) and run start.bat again.")
        hold()
        return
    out("launcher", "starting services: " + ", ".join(f"{n}:{PORTS[n]}" for n in ORDER))
    dt = threading.Thread(target=docker_boot, name="docker-boot", daemon=True)
    dt.start()
    for n in ORDER:
        STATUS[n] = "starting"
        services[n].start()
        for _ in range(40):  # ждём готовности, чтобы следующие сервисы могли к нему обращаться
            if services[n].proc.poll() is not None or services[n].healthy():
                break
            time.sleep(0.25)
        STATUS[n] = "ready" if services[n].healthy() else "failed"
        out("launcher", f"{n}: {'ready' if services[n].healthy() else 'NOT RESPONDING — see errors above'}")
    out("launcher", "checking every service once more…")
    all_ok = verify(services)
    if dt.is_alive():
        out("launcher", "waiting for Docker Desktop (up to 4 minutes)…")
        dt.join(250)
    out("launcher", "all services answer ✓" + ("" if STATUS.get("docker") == "ready" else f" · Docker: {STATUS.get('docker')}") if all_ok else "SOME SERVICES ARE NOT WORKING — see above")
    READY.set()
    banner()

    def _update_hint() -> None:  # compare with GitHub in the background; never delays or breaks the start
        try:
            from shared import updates
            i = updates.check(force=True)
            if i.get("canUpdate"):
                out("launcher", f"UPDATE AVAILABLE: {i['behind']} new change(s) on GitHub. Open Immersa and press 'Update' (your data stays untouched).")
            elif i.get("behind") and i.get("reason"):
                out("launcher", "A newer version is on GitHub, but it is not applied automatically: " + i["reason"])
        except Exception:  # noqa: BLE001 — offline, no git, anything: just no hint
            pass
    threading.Thread(target=_update_hint, daemon=True).start()
    out("launcher", "restart without closing this window: create data/restart.request (service names or all)")
    req = ROOT / "data" / "restart.request"
    try:
        while not STOP.is_set():
            time.sleep(1)
            if req.exists():
                try:
                    names = req.read_text(encoding="utf-8").split() or ["all"]
                    req.unlink()
                except OSError:
                    names = []
                targets = ORDER if "all" in names else [n for n in ORDER if n in names]
                if targets:
                    out("launcher", "restarting on request: " + ", ".join(targets))
                    for n in reversed(targets):
                        services[n].stop()
                    for n in targets:
                        services[n].start()
                        for _ in range(40):
                            if services[n].healthy():
                                break
                            time.sleep(0.25)
                    out("launcher", "done: " + ", ".join(f"{n} {'✓' if services[n].healthy() else '✗'}" for n in targets))
                continue
            for s in services.values():
                if s.proc.poll() is not None:
                    now = time.time()
                    s.restarts = [t for t in s.restarts if now - t < 60] + [now]
                    if len(s.restarts) > 5:
                        out("launcher", f"{s.name} crashes too often — waiting a minute")
                        time.sleep(60)
                        s.restarts = []
                    out("launcher", f"{s.name} stopped (exit {s.proc.returncode}) — restarting")
                    time.sleep(1)
                    s.start()
    except KeyboardInterrupt:
        out("launcher", "stopping…")
    finally:
        for n in reversed(ORDER):
            services[n].stop()


if __name__ == "__main__":
    try:
        main()
    finally:
        drain()
        sys.stdout.flush()
        os._exit(0)
