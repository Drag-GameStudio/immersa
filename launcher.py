"""Лаунчер VR Stack Builder: поднимает 5 сервисов, перезапускает упавшие, пишет общий лог.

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

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
os.environ.setdefault("VRSB_INTERNAL_TOKEN", secrets.token_hex(16))
os.environ["PYTHONPATH"] = str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["PYTHONUNBUFFERED"] = "1"

from shared.config import LOGS, PORTS  # noqa: E402

ORDER = ["projects", "vcs", "speech", "agent", "gateway"]
COLORS = {"projects": "36", "vcs": "35", "speech": "34", "agent": "33", "gateway": "32", "launcher": "37"}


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


threading.Thread(target=_console_writer, daemon=True).start()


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


class Service:
    def __init__(self, name: str):
        self.name, self.proc, self.restarts = name, None, []

    def start(self) -> None:
        self.proc = subprocess.Popen([sys.executable, "-m", f"services.{self.name}"], cwd=ROOT, env=os.environ.copy(),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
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


def banner() -> None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORTS['gateway']}/api/info", timeout=5) as r:
            i = json.loads(r.read().decode("utf-8"))
    except OSError as e:
        out("launcher", f"не получил /api/info: {e}")
        return
    lines = [
        "",
        f"VR Stack Builder 4 · FastAPI · {len(ORDER)} сервисов · движок Claude Code{' (ПОЛНЫЙ ДОСТУП К ПК)' if i.get('fullAccess') else ''}",
        f"Речь: {i.get('stt') or '—'}{'' if i.get('hasKey') else '  (!) нет GEMINI_API_KEY — голос не работает'}",
        f"Git: {'есть — версии сохраняются автоматически' if i.get('git') else 'НЕ НАЙДЕН — история версий отключена'}",
        "",
        f"На ПК:    http://localhost:{i['httpPort']}/pc",
        *[f"В шлеме:  http://{ip}:{i['httpPort']}" for ip in i.get("ips", [])],
        f"PIN для шлема: {i.get('pin')}",
        f"Папка проектов: {i.get('projectsRoot')}{'' if i.get('rootChosen') else '  (не выбрана — выбери в ⚙ на ПК)'}",
        "",
    ]
    for l in lines:
        out("launcher", l)


def port_busy(port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    services = {n: Service(n) for n in ORDER}
    if services["gateway"].healthy():
        out("launcher", "VR Stack Builder УЖЕ ЗАПУЩЕН в другом окне — второй раз запускать не нужно.")
        banner()
        out("launcher", "Чтобы перезапустить — закрой то окно и запусти start.bat снова.")
        return
    busy = [f"{n}:{PORTS[n]}" for n in ORDER if port_busy(PORTS[n])]
    if busy:
        out("launcher", "ПОРТЫ ЗАНЯТЫ другой программой: " + ", ".join(busy))
        out("launcher", "Закрой старое окно сервера (или перезагрузи ПК) и запусти start.bat снова.")
        return
    out("launcher", "запускаю сервисы: " + ", ".join(f"{n}:{PORTS[n]}" for n in ORDER))
    for n in ORDER:
        services[n].start()
        for _ in range(40):  # ждём готовности, чтобы следующие сервисы могли к нему обращаться
            if services[n].proc.poll() is not None or services[n].healthy():
                break
            time.sleep(0.25)
        out("launcher", f"{n}: {'готов' if services[n].healthy() else 'НЕ ОТВЕЧАЕТ — смотри ошибки выше'}")
    banner()
    out("launcher", "перезапуск без закрытия окна: создай файл data/restart.request (внутри — имена сервисов или all)")
    req = ROOT / "data" / "restart.request"
    try:
        while True:
            time.sleep(1)
            if req.exists():
                try:
                    names = req.read_text(encoding="utf-8").split() or ["all"]
                    req.unlink()
                except OSError:
                    names = []
                targets = ORDER if "all" in names else [n for n in ORDER if n in names]
                if targets:
                    out("launcher", "перезапускаю по запросу: " + ", ".join(targets))
                    for n in reversed(targets):
                        services[n].stop()
                    for n in targets:
                        services[n].start()
                        for _ in range(40):
                            if services[n].healthy():
                                break
                            time.sleep(0.25)
                    out("launcher", "готово: " + ", ".join(f"{n} {'✓' if services[n].healthy() else '✗'}" for n in targets))
                continue
            for s in services.values():
                if s.proc.poll() is not None:
                    now = time.time()
                    s.restarts = [t for t in s.restarts if now - t < 60] + [now]
                    if len(s.restarts) > 5:
                        out("launcher", f"{s.name} падает слишком часто — жду минуту")
                        time.sleep(60)
                        s.restarts = []
                    out("launcher", f"{s.name} остановился (код {s.proc.returncode}) — перезапускаю")
                    time.sleep(1)
                    s.start()
    except KeyboardInterrupt:
        out("launcher", "останавливаю…")
    finally:
        for n in reversed(ORDER):
            services[n].stop()


if __name__ == "__main__":
    main()
