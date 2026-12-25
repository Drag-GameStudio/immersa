"""Remote server transport: SSH/SFTP-like session, upload, docker compose and Caddy sites on the ACTIVE server
(registered and set up in the Servers module, see servers.py). Per-project: files over SSH → docker compose up on the server →
HTTPS address <project>.<ip>.sslip.io through the shared Caddy (vrsb-edge). Everything is found by vrsb-* names, so reruns continue."""
from __future__ import annotations

import asyncio
import base64
import importlib
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

from shared.winpath import which
from shared.config import DATA, IS_WIN

from .hosting import NOWIN, project_name, sh

OCI_DIR = DATA / "oracle"
STATE = OCI_DIR / "state.json"
KEY = OCI_DIR / "id_ed25519"
KNOWN = OCI_DIR / "known_hosts"
SKIP_UP = {"tunnel.log", "tunnel.pid", "secrets.json", "user-secrets.json", ".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist",
           "build", ".cache", ".pytest_cache", ".mypy_cache", ".turbo", ".idea", ".vscode", "coverage", ".vrsb", "backups", ".release-copy"}



class OracleError(RuntimeError):
    pass


# ---------------- состояние ----------------
def rebase(p: str | None) -> str | None:
    """A path saved before Immersa's folder was moved or renamed: point it into the current data folder."""
    if not p or Path(p).exists():
        return p
    parts = list(Path(str(p).replace("\\", "/")).parts)
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] == "data":
            q = DATA.joinpath(*parts[i + 1:])
            return str(q) if q.exists() or q.parent.exists() else p
    return p


def state() -> dict:
    try:
        s = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for k in ("key", "known"):
        if s.get(k):
            s[k] = rebase(s[k])
    return s


def save_state(**kv) -> dict:
    OCI_DIR.mkdir(parents=True, exist_ok=True)
    s = {**state(), **kv}
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    return s


def user() -> str:
    """SSH login on the server: the deploy user of the registered server."""
    return state().get("user") or "ubuntu"


def home() -> str:
    return f"/home/{user()}"


def public_status() -> dict:
    s = state()
    return {"server": bool(s.get("hostId")), "ip": s.get("ip"), "name": s.get("shape"), "hostId": s.get("hostId")}


# ---------------- CLI и вход ----------------
HOME = Path.home()
















# ---------------- ресурсы (SDK, в отдельном потоке) ----------------








# ---------------- SSH ----------------
def ssh_base() -> list[str]:
    exe = which("ssh")
    if not exe:
        raise OracleError("ssh not found. On Windows: Settings → System → Optional features → “OpenSSH Client”.")
    s = state()
    return [exe, "-i", str(s.get("key") or KEY), "-p", str(s.get("port") or 22), "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={s.get('known') or KNOWN}",
            "-o", "ConnectTimeout=15", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]


class Session:
    """ОДНО постоянное SSH-подключение к серверу: внутри — сессия bash, команды идут по очереди с метками конца.
    Переподключается само, закрывается после IDLE секунд без дела. Отдельные подключения — только для заливки файлов."""
    IDLE = 600

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue()
        self.lock = asyncio.Lock()
        self.last = 0.0
        self.ip = ""
        self.watch: asyncio.Task | None = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.ip == state().get("ip")

    def close(self) -> None:
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.kill()
            except OSError:
                pass

    def _reader(self, proc: subprocess.Popen) -> None:
        for raw in iter(proc.stdout.readline, b""):
            self.q.put((proc, raw.decode("utf-8", "replace").rstrip("\r\n")))
        self.q.put((proc, None))

    async def _start(self) -> tuple[bool, str]:
        self.close()
        self.q = queue.Queue()
        self.ip = state()["ip"]
        self.proc = subprocess.Popen([*ssh_base(), "-T", f"{user()}@{self.ip}", "bash --noprofile --norc"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NOWIN)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        code, out = await self._exec("echo connected", 25, None)
        if code != 0:
            self.close()
            return False, out
        if not self.watch or self.watch.done():
            self.watch = asyncio.get_running_loop().create_task(self._idle())
        return True, ""

    async def _idle(self) -> None:
        while self.proc is not None:
            await asyncio.sleep(30)
            if not self.lock.locked() and time.time() - self.last > self.IDLE:
                self.close()

    async def _exec(self, cmd: str, timeout: float, on_line, keep: int = 400) -> tuple[int, str]:
        proc = self.proc
        mark = "__VRSB_" + os.urandom(6).hex() + "__"
        try:  # подоболочка + /dev/null: cd и чтение stdin внутри команды не ломают общую сессию
            proc.stdin.write(f"( {cmd}\n) < /dev/null 2>&1; printf '\\n{mark} %s\\n' $?\n".encode("utf-8"))
            proc.stdin.flush()
        except (OSError, AttributeError):
            return 255, "connection to the server is closed"
        lines: list[str] = []
        t0 = time.time()
        while True:
            left = timeout - (time.time() - t0)
            if left <= 0:
                self.close()  # команда зависла — рвём соединение, следующее будет новым
                return 124, "\n".join(lines[-keep:] + [f"(aborted: longer than {int(timeout)} s — the server did not answer)"])
            try:
                src, line = await asyncio.to_thread(self.q.get, True, min(left, 1.0))
            except queue.Empty:
                continue
            if src is not proc:
                continue  # хвост от старого соединения
            if line is None:
                self.close()
                return 255, "\n".join(lines[-keep:] + ["(connection to the server dropped)"])
            if line.startswith(mark):
                try:
                    code = int(line.split()[-1])
                except ValueError:
                    code = 1
                if lines and lines[-1] == "":
                    lines.pop()  # перевод строки перед меткой
                return code, "\n".join(lines[-keep:])
            lines.append(line)
            if on_line and line:
                on_line(line)

    async def run(self, holder, cmd: str, timeout: float = 300, on_line=None, keep: int = 400) -> tuple[int, str]:
        async with self.lock:
            self.last = time.time()
            if not self.alive():
                ok, err = await self._start()
                if not ok:
                    return 255, "could not connect to the server: " + err[-300:]
            if holder is not None:
                holder.proc = self.proc  # «Стоп» рвёт соединение — следующая команда переподключится
            try:
                return await self._exec(cmd, timeout, on_line, keep)
            finally:
                self.last = time.time()
                if holder is not None:
                    holder.proc = None


SESSION = Session()


async def ssh(run, cmd: str, timeout: float = 300, on_line=None, keep: int = 400) -> tuple[int, str]:
    """Команда на сервере через общее постоянное подключение."""
    return await SESSION.run(run, cmd, timeout, on_line, keep)


async def wait_ready(say, stopped) -> None:
    say_t = time.time()
    t0 = time.time()
    while time.time() - t0 < 900:
        if stopped():
            raise OracleError("Stopped")
        code, _ = await ssh(None, "test -f /var/lib/vrsb-ready && sudo docker info >/dev/null && echo ok", timeout=40)
        if code == 0:
            if await ensure_firewall() == "opened":
                await say("opened ports 80/443 in the VM firewall")
            return
        if time.time() - say_t > 60:
            await say("The VM is installing Docker (3–6 minutes the first time)…")
            say_t = time.time()
        await asyncio.sleep(10)
    raise OracleError("The server did not answer over SSH within 15 minutes")


FIREWALL = ("( ! command -v iptables >/dev/null ) || { sudo iptables -C INPUT -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT 2>/dev/null || "
            "{ sudo iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT && "
            "(sudo netfilter-persistent save || true) && sudo docker restart vrsb-edge >/dev/null && echo opened; }; }")


async def ensure_firewall() -> str:
    """В некоторых образах (Oracle, часть VPS) стоит REJECT для всего, кроме 22: открываем 80/443 ДО него (правило первым)."""
    code, out = await ssh(None, FIREWALL, timeout=90)
    if code != 0:
        raise OracleError("Could not open ports 80/443 on the server:\n" + out[-300:])
    return out.strip()


def site_host(pid: str) -> str:
    d = (state().get("domains") or {}).get(pid) or {}
    if d.get("mode") in ("sslip", "nip") and d.get("name") and state().get("ip"):  # follows the server's IP if the active server changes
        return f"{d['name']}.{state()['ip'].replace('.', '-')}.{'sslip.io' if d['mode'] == 'sslip' else 'nip.io'}"
    if d.get("host"):  # the user picked an address in DevOps → Domain
        return d["host"]
    sub = re.sub(r"[^a-z0-9-]", "", pid.lower())[:50].strip("-") or "app"
    return f"{sub}.{state()['ip'].replace('.', '-')}.sslip.io"


def app_port(pid: str) -> int:
    s = state()
    ports = s.get("ports") or {}
    if pid not in ports:
        ports[pid] = 18081 + len(ports)
        save_state(ports=ports)
    return ports[pid]


MAX_FILE = 25 * 1024 * 1024
skipped: list[str] = []


def pack(root: Path) -> bytes:
    """Весь проект (с .immersa_cache/deploy), без мусора и тяжёлых папок, которые всё равно соберутся в Docker."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def keep(ti):
            name = Path(ti.name).name
            if ti.isfile() and ti.size > MAX_FILE:  # тяжёлые файлы (модели, дампы, видео) для сборки не нужны
                skipped.append(f"{ti.name} ({ti.size // 1048576} MB)")
                return None
            if name in SKIP_UP or ti.name in ("./.immersa_cache/chat.json", "./.immersa_cache/project.json"):
                return None  # переписка и личные данные проекта на сервер не нужны
            if name.startswith(".env") and not ti.name.startswith("./.immersa_cache/deploy/"):  # личные .env проекта на сервер не уходят
                return None
            return ti
        tar.add(str(root), arcname=".", filter=keep)
    return buf.getvalue()


async def upload_dir(run, src: Path, dest: str) -> None:
    """Только одна папка (файлы запуска) — быстро, без всего проекта."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(str(src), arcname=".", filter=lambda ti: None if Path(ti.name).name in SKIP_UP else ti)
    tmp = OCI_DIR / "dir-upload.tgz"
    tmp.write_bytes(buf.getvalue())
    def go():
        with open(tmp, "rb") as f:
            r = subprocess.run([*ssh_base(), f"{user()}@{state()['ip']}", f"mkdir -p {dest} && tar xzf - -C {dest}"], stdin=f,
                               capture_output=True, timeout=300, creationflags=NOWIN)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")
    code, out = await asyncio.to_thread(go)
    tmp.unlink(missing_ok=True)
    if code != 0:
        raise OracleError("Could not upload the deploy files:\n" + out[-300:])


async def upload(run, root: Path, pid: str) -> None:
    data = await asyncio.to_thread(pack, root)
    tmp = OCI_DIR / f"{pid}.tgz"
    tmp.write_bytes(data)
    d = f"{home()}/apps/{pid}"
    code, out = await _pipe(run, tmp, d)
    tmp.unlink(missing_ok=True)
    if code != 0:
        raise OracleError("Could not upload files to the VM:\n" + out[-400:])


def replace_script(d: str) -> str:
    """Unpacks stdin next to the folder, then swaps. The version before stays in ~/apps-previous: a broken upload or an emptied project on the PC cannot destroy the last copy."""
    new, old = f"{d}.new", f"{home()}/apps-previous/{d.rsplit('/', 1)[-1]}"
    return (f"set -e; rm -rf {new}; mkdir -p {new} {home()}/apps-previous; tar xzf - -C {new}; "
            f"if [ -d {d} ]; then rm -rf {old} 2>/dev/null || sudo -n rm -rf {old}; mv {d} {old}; fi; mv {new} {d}")


async def _pipe(run, tgz: Path, d: str) -> tuple[int, str]:
    def go():
        with open(tgz, "rb") as f:
            proc = subprocess.Popen([*ssh_base(), f"{user()}@{state()['ip']}", replace_script(d)],
                                    stdin=f, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=NOWIN)
            if run is not None:
                run.proc = proc
            try:
                out, _ = proc.communicate(timeout=900)
            finally:
                if run is not None:
                    run.proc = None
            return proc.returncode, (out or b"").decode("utf-8", "replace")
    return await asyncio.to_thread(go)


def compose_cmd(pid: str, port: int, *rest: str) -> str:
    return (f"cd {home()}/apps/{pid}/.immersa_cache/deploy && touch .env && sudo VRSB_PORT={port} COMPOSE_PROGRESS=plain docker compose "
            f"-p {project_name(pid)} --env-file .env {' '.join(rest)}")


def publish_script(host: str, pid: str, port: int, site: str) -> str:
    """The server command that publishes one project's HTTPS address. The address comes from the project's NAME but the file from its ID, so after a
    rename / re-import an older file of the same project still defines the same address and Caddy refuses both ("ambiguous site definition").
    Any OTHER file that defines this address is moved to vrsb-edge/sites-old/ first (nothing is deleted)."""
    e = home() + "/vrsb-edge"
    pat = re.escape(host).replace("\\-", "-")  # dots escaped, hyphens as they are
    return (f"cd {e} && mkdir -p sites sites-old && for f in sites/*.caddy; do [ -f \"$f\" ] || continue; [ \"$f\" = sites/{pid}.caddy ] && continue; "
            f"if grep -qE '^{pat}[[:space:]]*[{{,]' \"$f\"; then mv \"$f\" \"sites-old/$(basename $f).$(date +%s)\"; fi; done; "
            f"printf '{site}' > sites/{pid}.caddy && "
            "sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile")


async def publish_site(run, pid: str, port: int) -> str:
    host = site_host(pid)
    site = f"{host} {{\\n\\treverse_proxy 127.0.0.1:{port}\\n}}\\n"
    code, out = await ssh(run, publish_script(host, pid, port, site), timeout=90)
    if code != 0:
        raise OracleError("Could not configure HTTPS (Caddy):\n" + out[-400:])
    return "https://" + host


async def take_down(pid: str) -> str:
    """Stop the app and switch its HTTPS address off. Files, images and data stay (Start brings it back)."""
    s = state()
    if not s.get("ip") or pid not in (s.get("ports") or {}):
        return "this project is not running on the server"
    from .hosting import project_name
    sel = f"--filter label=com.docker.compose.project={project_name(pid)}"
    # the exit code is the one of "down", not of the Caddy reload (a failed reload must not hide a successful stop)
    code, out = await ssh(None, f"( {compose_cmd(pid, s['ports'][pid], 'down')} ) 2>&1 ; "
                                f"ids=$(sudo docker ps -aq {sel}); [ -z \"$ids\" ] || sudo docker stop $ids >/dev/null 2>&1 ; "
                                f"rm -f {home()}/vrsb-edge/sites/{pid}.caddy ; {_RELOAD} >/dev/null 2>&1 ; "
                                f"echo __LEFT__ $(sudo docker ps -q {sel} | wc -l)", timeout=180)
    m = re.search(r"__LEFT__ (\d+)", out)
    if m and int(m.group(1)) == 0:
        return "stopped on the server"
    return "could not stop everything:\n" + out[-300:]


_RELOAD = "sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"


async def cleanup(pid: str, mode: str) -> str:
    """Free space on the VM. "free": containers + images go, data volumes and uploaded files stay.
    "delete": the project is removed from the VM completely (containers, images, volumes, networks, files, HTTPS site).
    The result is CHECKED on the server: if something is still there, an error says what (it never reports a success that did not happen)."""
    from .hosting import _reclaimed, project_name
    s = state()
    if not s.get("ip"):
        raise OracleError("No server is selected: add one in the Servers menu")
    port = (s.get("ports") or {}).get(pid, 0)
    d = f"{home()}/apps/{pid}"
    sel = f"--filter label=com.docker.compose.project={project_name(pid)}"
    delete = mode == "delete"
    down = compose_cmd(pid, port, "down", "--remove-orphans", "--rmi", "all", *(["-v"] if delete else []))
    steps = [
        # 1) the normal way (compose knows its file)
        f"( [ -f {d}/.immersa_cache/deploy/docker-compose.yml ] && {down} ) 2>&1",
        # 2) fallback by label: works when the deploy files are already gone or compose failed
        f"ids=$(sudo docker ps -aq {sel}); [ -z \"$ids\" ] || sudo docker rm -f $ids 2>&1",
    ]
    if delete:
        steps += [f"vols=$(sudo docker volume ls -q {sel}); [ -z \"$vols\" ] || sudo docker volume rm -f $vols 2>&1",
                  f"nets=$(sudo docker network ls -q {sel}); [ -z \"$nets\" ] || sudo docker network rm $nets 2>&1"]
    steps += [f"rm -f {home()}/vrsb-edge/sites/{pid}.caddy", f"{_RELOAD} >/dev/null 2>&1"]
    if delete:
        steps.append(f"sudo rm -rf {d} {home()}/apps-previous/{pid} 2>&1")
    steps += ["sudo docker image prune -f 2>&1", "sudo docker builder prune -f 2>&1", "df -h / | tail -1",
              f"echo __LEFT__ c=$(sudo docker ps -aq {sel} | wc -l) v=$(sudo docker volume ls -q {sel} | wc -l) "
              f"d=$([ -d {d} ] && echo 1 || echo 0)"]
    code, out = await ssh(None, " ; ".join(steps), timeout=600, keep=2000)
    m = re.search(r"__LEFT__ c=(\d+) v=(\d+) d=(\d)", out)
    if not m:
        raise OracleError("The server did not confirm the removal (no answer or the connection dropped):\n" + out[-300:])
    c, v, dr = int(m.group(1)), int(m.group(2)), int(m.group(3))
    left = [x for x in (f"{c} container(s) still exist" if c else "", f"{v} data volume(s) still exist" if delete and v else "",
                        "the app folder is still there" if delete and dr else "") if x]
    if left:
        raise OracleError("Could not remove everything from the server: " + "; ".join(left) + ".\n" + "\n".join(out.splitlines()[-6:]))
    if delete:
        ports = dict(s.get("ports") or {})
        ports.pop(pid, None)
        save_state(ports=ports)
    body = [l for l in out.splitlines() if not l.startswith("__LEFT__")]
    disk = body[-1].split() if body else []
    free = f" · disk {disk[2]} used of {disk[1]}" if len(disk) >= 4 else ""
    what = "containers and images removed, data kept" if mode == "free" else "everything removed from the server (containers, images, data, files, HTTPS address)"
    return f"{what} · freed {_reclaimed(out)}{free}"


async def prune_all() -> str:
    """Server-wide: remove stopped containers, unused images and build cache. Running projects are untouched."""
    from .hosting import _reclaimed
    if not state().get("ip"):
        raise OracleError("No server is selected: add one in the Servers menu")
    code, out = await ssh(None, "sudo docker container prune -f 2>&1 ; sudo docker image prune -af 2>&1 ; "
                                "sudo docker builder prune -af 2>&1 ; df -h / | tail -1", timeout=600, keep=2000)
    disk = out.strip().splitlines()[-1].split() if out.strip() else []
    return f"freed {_reclaimed(out)}" + (f" · disk {disk[2]} used of {disk[1]}" if len(disk) >= 4 else "")




# ---------------- диагностика (только чтение) ----------------
DIAG_REQ = OCI_DIR / "diag.request"
REPAIR_REQ = OCI_DIR / "repair.request"


async def diagnose() -> str:
    """Собирает состояние ВМ: контейнеры, логи, HTTPS, порты, память. Ничего не меняет."""
    import httpx
    s = state()
    if not s.get("ip"):
        return "The VM has not been created yet"
    out = [f"VM {s.get('shape')} {s['ip']} · {time.strftime('%Y-%m-%d %H:%M:%S')}"]
    for pid, port in (s.get("ports") or {}).items():
        host = site_host(pid)
        d = f"{home()}/apps/{pid}/.immersa_cache/deploy"
        cmds = {
            "memory and load": "free -m; uptime",
            "containers": "sudo docker ps -a --format '{{.Names}}\\t{{.Status}}\\t{{.Ports}}'",
            "edge caddy (HTTPS)": "sudo docker logs --tail 40 vrsb-edge 2>&1",
            "site on the edge": f"ls {home()}/vrsb-edge {home()}/vrsb-edge/sites; cat {home()}/vrsb-edge/Caddyfile {home()}/vrsb-edge/sites/*.caddy",
            "project from inside the VM": f"curl -s -m 15 -o /dev/null -w 'http {port}: %{{http_code}}\\n' http://127.0.0.1:{port}/; "
                                 f"curl -sk -m 20 -o /dev/null -w 'https edge: %{{http_code}}\\n' --resolve {host}:443:127.0.0.1 https://{host}/; "
                                 f"curl -s -m 15 -o /dev/null -w 'http edge: %{{http_code}}\\n' -H 'Host: {host}' http://127.0.0.1/",
            "compose ps": f"cd {d} && sudo docker compose -p {project_name(pid)} --env-file .env ps -a",
            "compose logs": f"cd {d} && sudo docker compose -p {project_name(pid)} --env-file .env logs --tail 25 2>&1",
            "ports (iptables, listening)": "sudo iptables -L INPUT -n --line-numbers | head -15; sudo ss -ltnp | head -20",
            "cloud-init": "sudo tail -15 /var/log/cloud-init-output.log",
        }
        for title, cmd in cmds.items():
            code, o = await ssh(None, cmd + " 2>&1", timeout=90)
            out.append(f"\n===== {title} (exit {code})\n{o[-3000:]}")
        async with httpx.AsyncClient(timeout=20, verify=False, follow_redirects=False) as c:
            for url in (f"http://{s['ip']}/", f"https://{host}/"):
                try:
                    r = await c.get(url)
                    out.append(f"\n===== from PC: {url} → {r.status_code}")
                except Exception as e:
                    out.append(f"\n===== from PC: {url} → error {e.__class__.__name__}: {e}")
    return "\n".join(out)


async def diag_watch(logs_dir: Path) -> None:
    """Если появился data/oracle/diag.request — собрать диагностику в logs/oracle-diag.txt."""
    while True:
        await asyncio.sleep(3)
        repair = REPAIR_REQ.exists()
        if DIAG_REQ.exists() or repair:
            try:
                DIAG_REQ.unlink(missing_ok=True)
                REPAIR_REQ.unlink(missing_ok=True)
                text = ""
                if repair:  # починка файрвола на уже созданной ВМ, потом диагностика
                    text = "repair: " + (await ensure_firewall() or "rule already present") + "\n"
                    await asyncio.sleep(45)  # Caddy после перезапуска сразу пробует получить сертификат
                text += await diagnose()
            except Exception as e:  # диагностика не должна ронять сервис
                text = f"diagnostics error: {e.__class__.__name__}: {e}"
            (logs_dir / "oracle-diag.txt").write_text(text, encoding="utf-8")
