"""Oracle Cloud Always Free: своя бесплатная ВМ, на которой поднимаются контейнеры проектов.

От пользователя — только регистрация в Oracle (её ИИ не делает) и один вход в браузере.
Дальше само: CLI → вход (session token) → сеть + ВМ (только Always Free формы) → Docker на ВМ →
для каждого проекта: файлы по SSH → docker compose up на ВМ → HTTPS-адрес <проект>.<ip>.sslip.io (Caddy, Let's Encrypt).
Повторный запуск продолжает с того места, где остановился: всё ищется по именам vrsb-*.
"""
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

from shared.config import DATA, IS_WIN

from .hosting import NOWIN, project_name, sh

OCI_DIR = DATA / "oracle"
STATE = OCI_DIR / "state.json"
KEY = OCI_DIR / "id_ed25519"
KNOWN = OCI_DIR / "known_hosts"
PROFILE = "vrsb"
REGION = os.environ.get("ORACLE_REGION", "eu-frankfurt-1")
OCI_CONFIG = Path.home() / ".oci" / "config"
SIGNUP = "https://signup.cloud.oracle.com/"
# Только Always Free: сначала Ampere A1 (ARM), если мест нет — маленькая AMD E2.1.Micro
SHAPES = [("VM.Standard.A1.Flex", 2, 12), ("VM.Standard.A1.Flex", 1, 6), ("VM.Standard.E2.1.Micro", None, None)]
SKIP_UP = {"tunnel.log", "tunnel.pid", "secrets.json", ".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist",
           "build", ".cache", ".pytest_cache", ".mypy_cache", ".turbo", ".idea", ".vscode", "coverage", ".vrsb", "backups"}

CLOUD_INIT = """#cloud-config
package_update: true
packages: [curl, ca-certificates]
runcmd:
  - [sh, -c, "curl -fsSL https://get.docker.com | sh || apt-get install -y docker.io docker-compose-v2 docker-buildx"]
  - [sh, -c, "fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab"]
  - [sh, -c, "usermod -aG docker ubuntu; systemctl enable --now docker"]
  - [sh, -c, "iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT; netfilter-persistent save || true"]
  - [sh, -c, "mkdir -p /home/ubuntu/vrsb-edge/sites /home/ubuntu/apps && printf 'import sites/*\\n' > /home/ubuntu/vrsb-edge/Caddyfile && chown -R ubuntu:ubuntu /home/ubuntu/vrsb-edge /home/ubuntu/apps"]
  - [sh, -c, "docker run -d --name vrsb-edge --restart unless-stopped --network host -v /home/ubuntu/vrsb-edge:/etc/caddy -v caddy_data:/data caddy:2-alpine"]
  - [touch, /var/lib/vrsb-ready]
"""


class OracleError(RuntimeError):
    pass


# ---------------- состояние ----------------
def state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(**kv) -> dict:
    OCI_DIR.mkdir(parents=True, exist_ok=True)
    s = {**state(), **kv}
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    return s


def public_status() -> dict:
    s = state()
    return {"vm": bool(s.get("ip")), "ip": s.get("ip"), "shape": s.get("shape"), "region": s.get("region"),
            "logged": session_ok(), "cli": bool(cli_exe())}


# ---------------- CLI и вход ----------------
HOME = Path.home()


def cli_exe() -> str | None:
    """Только oci из окружения самой программы: его же библиотеку oci использует сервис (системный может быть другой версии)."""
    venv = Path(sys.executable).parent / ("oci.exe" if IS_WIN else "oci")
    if venv.exists():
        return str(venv)
    return None if IS_WIN else shutil.which("oci")


def sdk_ok() -> bool:
    importlib.invalidate_caches()
    try:
        import oci  # noqa: F401
        return True
    except ImportError:
        return False


async def ensure_cli(run, say) -> None:
    if cli_exe() and sdk_ok():
        return
    await say("Installing Oracle CLI (oci-cli, once, ~1–2 min)…")
    code, out = await sh(run, [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", "oci-cli"], HOME,
                         timeout=900, clean=True)
    if code != 0 or not cli_exe() or not sdk_ok():
        raise OracleError("Could not install oci-cli:\n" + out[-500:])


def _profile() -> dict:
    """Секция [vrsb] из ~/.oci/config."""
    cfg, cur = {}, None
    try:
        for line in OCI_CONFIG.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                cur = line[1:-1]
            elif cur == PROFILE and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip()
    except OSError:
        pass
    return cfg


def _token_exp() -> float:
    cfg = _profile()
    try:
        tok = Path(os.path.expanduser(cfg["security_token_file"])).read_text().strip()
        part = tok.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"])
    except (KeyError, OSError, ValueError, IndexError):
        return 0.0


def session_ok(margin: float = 300) -> bool:
    return _token_exp() - time.time() > margin


async def ensure_login(run, say, stopped, console) -> None:
    if session_ok(600):
        return
    exe = cli_exe()
    if _token_exp():  # токен был — пробуем продлить без браузера (до 24 ч)
        code, _ = await sh(run, [exe, "session", "refresh", "--profile", PROFILE], HOME, timeout=60, clean=True)
        if code == 0 and session_ok(600):
            return
    await say("Opening Oracle Cloud sign-in — sign in in the browser (you need an account: " + SIGNUP + ")")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}  # иначе oci находит нашу папку services вместо своей
    args = [exe, "session", "authenticate", "--profile-name", PROFILE, "--region", REGION]
    if IS_WIN:
        subprocess.Popen(args, cwd=str(HOME), env=env, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10))
    else:
        subprocess.Popen(args, cwd=str(HOME), env=env, start_new_session=True)
    t0 = time.time()
    while time.time() - t0 < 900:
        if stopped():
            raise OracleError("Stopped")
        await asyncio.sleep(4)
        if session_ok(600):
            await say("Signed in to Oracle ✓")
            return
    raise OracleError("Oracle sign-in did not complete within 15 minutes. Press Deploy to Oracle again.")


# ---------------- ресурсы (SDK, в отдельном потоке) ----------------
def _sdk():
    importlib.invalidate_caches()
    try:
        import oci  # ставится вместе с oci-cli
    except ImportError as e:
        raise OracleError("The oci library was not found (it should come with oci-cli)") from e
    cfg = _profile()
    tok = Path(os.path.expanduser(cfg["security_token_file"])).read_text().strip()
    key = oci.signer.load_private_key_from_file(os.path.expanduser(cfg["key_file"]))
    signer = oci.auth.signers.SecurityTokenSigner(tok, key)
    return oci, cfg, signer


def ensure_key() -> str:
    OCI_DIR.mkdir(parents=True, exist_ok=True)
    if not KEY.exists():
        exe = shutil.which("ssh-keygen")
        if not exe:
            raise OracleError("ssh-keygen not found. On Windows: Settings → System → Optional features → “OpenSSH Client”.")
        subprocess.run([exe, "-t", "ed25519", "-N", "", "-q", "-C", "vrsb", "-f", str(KEY)], check=True, creationflags=NOWIN,
                       capture_output=True)
        if IS_WIN:  # OpenSSH в Windows отказывается от ключа, если к нему есть доступ у других
            user = os.environ.get("USERNAME", "")
            subprocess.run(["icacls", str(KEY), "/inheritance:r", "/grant:r", f"{user}:F"], capture_output=True, creationflags=NOWIN)
    return Path(str(KEY) + ".pub").read_text().strip()


def _wait(get, ok_states: set, timeout: float = 600, fail_states: set = frozenset({"TERMINATED", "TERMINATING", "FAILED"})):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = get().data.lifecycle_state
        if st in ok_states:
            return
        if st in fail_states:
            raise OracleError(f"Resource is in state {st}")
        time.sleep(5)
    raise OracleError("Oracle is taking too long to create the resource")


def provision(say) -> dict:
    """Сеть + ВМ. Синхронно (вызывать через to_thread). say — потокобезопасная функция сообщений."""
    oci, cfg, signer = _sdk()
    M = oci.core.models
    tenancy = cfg["tenancy"]
    idc = oci.identity.IdentityClient({"region": cfg.get("region", REGION)}, signer=signer)
    home = next((r.region_name for r in idc.list_region_subscriptions(tenancy).data if r.is_home_region), cfg.get("region", REGION))
    conf = {"region": home}
    idc = oci.identity.IdentityClient(conf, signer=signer)
    net = oci.core.VirtualNetworkClient(conf, signer=signer)
    comp = oci.core.ComputeClient(conf, signer=signer)
    save_state(region=home, tenancy=tenancy)

    def alive(items):
        return [x for x in items if getattr(x, "lifecycle_state", "") not in ("TERMINATED", "TERMINATING", "DELETED")]

    # сеть
    say(f"Region {home}. Preparing the network…")
    vcn = next(iter(alive(net.list_vcns(tenancy, display_name="vrsb-vcn").data)), None)
    if not vcn:
        vcn = net.create_vcn(M.CreateVcnDetails(cidr_blocks=["10.0.0.0/16"], compartment_id=tenancy, display_name="vrsb-vcn",
                                                dns_label="vrsb")).data
        _wait(lambda: net.get_vcn(vcn.id), {"AVAILABLE"})
    igw = next(iter(alive(net.list_internet_gateways(tenancy, vcn_id=vcn.id).data)), None)
    if not igw:
        igw = net.create_internet_gateway(M.CreateInternetGatewayDetails(compartment_id=tenancy, vcn_id=vcn.id, is_enabled=True,
                                                                         display_name="vrsb-igw")).data
        _wait(lambda: net.get_internet_gateway(igw.id), {"AVAILABLE"})
    rt = net.get_route_table(vcn.default_route_table_id).data
    if not any(r.destination == "0.0.0.0/0" for r in rt.route_rules or []):
        rules = list(rt.route_rules or []) + [M.RouteRule(destination="0.0.0.0/0", destination_type="CIDR_BLOCK", network_entity_id=igw.id)]
        net.update_route_table(rt.id, M.UpdateRouteTableDetails(route_rules=rules))
    sl = net.get_security_list(vcn.default_security_list_id).data
    ingress = list(sl.ingress_security_rules or [])
    have = {(r.tcp_options.destination_port_range.min if r.tcp_options and r.tcp_options.destination_port_range else None) for r in ingress}
    add = [p for p in (22, 80, 443) if p not in have]
    if add:
        ingress += [M.IngressSecurityRule(protocol="6", source="0.0.0.0/0", source_type="CIDR_BLOCK",
                                          tcp_options=M.TcpOptions(destination_port_range=M.PortRange(min=p, max=p))) for p in add]
        net.update_security_list(sl.id, M.UpdateSecurityListDetails(ingress_security_rules=ingress,
                                                                     egress_security_rules=sl.egress_security_rules))
    sub = next(iter(alive(net.list_subnets(tenancy, vcn_id=vcn.id).data)), None)
    if not sub:
        sub = net.create_subnet(M.CreateSubnetDetails(compartment_id=tenancy, vcn_id=vcn.id, cidr_block="10.0.0.0/24",
                                                      display_name="vrsb-subnet", dns_label="pub")).data
        _wait(lambda: net.get_subnet(sub.id), {"AVAILABLE"})

    # ВМ
    inst = next(iter(alive(comp.list_instances(tenancy, display_name="vrsb-vm").data)), None)
    if inst and inst.lifecycle_state == "STOPPED":
        comp.instance_action(inst.id, "START")
    if not inst:
        pub = ensure_key()
        ads = [a.name for a in idc.list_availability_domains(tenancy).data]
        user_data = base64.b64encode(CLOUD_INIT.encode()).decode()
        last = ""
        for shape, ocpus, mem in SHAPES:
            imgs = comp.list_images(tenancy, operating_system="Canonical Ubuntu", operating_system_version="24.04", shape=shape,
                                    sort_by="TIMECREATED", sort_order="DESC").data
            imgs = [i for i in imgs if "minimal" not in (i.display_name or "").lower()] or imgs
            if not imgs:
                continue
            for ad in ads:
                say(f"Creating VM {shape}{f' ({ocpus} CPU, {mem} GB)' if ocpus else ''} in {ad.split(':')[-1]}…")
                det = M.LaunchInstanceDetails(
                    availability_domain=ad, compartment_id=tenancy, display_name="vrsb-vm", shape=shape,
                    shape_config=M.LaunchInstanceShapeConfigDetails(ocpus=ocpus, memory_in_gbs=mem) if ocpus else None,
                    source_details=M.InstanceSourceViaImageDetails(image_id=imgs[0].id, boot_volume_size_in_gbs=50),
                    create_vnic_details=M.CreateVnicDetails(subnet_id=sub.id, assign_public_ip=True),
                    metadata={"ssh_authorized_keys": pub, "user_data": user_data})
                try:
                    inst = comp.launch_instance(det).data
                    save_state(shape=shape, ocpus=ocpus, memory=mem)
                    break
                except oci.exceptions.ServiceError as e:
                    last = f"{e.code}: {e.message}"
                    if e.status in (400, 404) and "capacity" not in (e.message or "").lower() and "limit" not in (e.code or "").lower():
                        raise OracleError("Oracle refused: " + last)
                    continue  # нет мест / лимит — следующая зона или форма
            if inst:
                break
        if not inst:
            raise OracleError("Oracle has no free machines available in your region right now (" + last + "). "
                              "This happens — try again in an hour; the next run continues from here.")
    say("Waiting for the VM to start…")
    _wait(lambda: comp.get_instance(inst.id), {"RUNNING"}, timeout=900)
    ip = None
    for _ in range(30):
        for va in comp.list_vnic_attachments(tenancy, instance_id=inst.id).data:
            if va.lifecycle_state == "ATTACHED":
                ip = net.get_vnic(va.vnic_id).data.public_ip or ip
        if ip:
            break
        time.sleep(5)
    if not ip:
        raise OracleError("The VM has no public IP")
    shape = comp.get_instance(inst.id).data.shape
    return save_state(instance=inst.id, ip=ip, shape=shape, arch="arm64" if "A1" in shape else "amd64")


# ---------------- SSH ----------------
def ssh_base() -> list[str]:
    exe = shutil.which("ssh")
    if not exe:
        raise OracleError("ssh not found. On Windows: Settings → System → Optional features → “OpenSSH Client”.")
    return [exe, "-i", str(KEY), "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN}",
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
        self.proc = subprocess.Popen([*ssh_base(), "-T", f"ubuntu@{self.ip}", "bash --noprofile --norc"], stdin=subprocess.PIPE,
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
    raise OracleError("The VM did not answer over SSH within 15 minutes")


FIREWALL = ("sudo iptables -C INPUT -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT 2>/dev/null || "
            "{ sudo iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT && "
            "(sudo netfilter-persistent save || true) && sudo docker restart vrsb-edge >/dev/null && echo opened; }")


async def ensure_firewall() -> str:
    """В образе Ubuntu от Oracle стоит REJECT для всего, кроме 22: открываем 80/443 ДО него (правило первым)."""
    code, out = await ssh(None, FIREWALL, timeout=90)
    if code != 0:
        raise OracleError("Could not open ports 80/443 on the VM:\n" + out[-300:])
    return out.strip()


def site_host(pid: str) -> str:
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
            r = subprocess.run([*ssh_base(), f"ubuntu@{state()['ip']}", f"mkdir -p {dest} && tar xzf - -C {dest}"], stdin=f,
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
    d = f"/home/ubuntu/apps/{pid}"
    code, out = await _pipe(run, tmp, d)
    tmp.unlink(missing_ok=True)
    if code != 0:
        raise OracleError("Could not upload files to the VM:\n" + out[-400:])


async def _pipe(run, tgz: Path, d: str) -> tuple[int, str]:
    def go():
        with open(tgz, "rb") as f:
            proc = subprocess.Popen([*ssh_base(), f"ubuntu@{state()['ip']}", f"rm -rf {d} && mkdir -p {d} && tar xzf - -C {d}"],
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
    return (f"cd /home/ubuntu/apps/{pid}/.immersa_cache/deploy && touch .env && sudo VRSB_PORT={port} COMPOSE_PROGRESS=plain docker compose "
            f"-p {project_name(pid)} --env-file .env {' '.join(rest)}")


async def publish_site(run, pid: str, port: int) -> str:
    host = site_host(pid)
    site = f"{host} {{\\n\\treverse_proxy 127.0.0.1:{port}\\n}}\\n"
    code, out = await ssh(run, f"printf '{site}' > /home/ubuntu/vrsb-edge/sites/{pid}.caddy && "
                               "sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile", timeout=90)
    if code != 0:
        raise OracleError("Could not configure HTTPS (Caddy):\n" + out[-400:])
    return "https://" + host


async def take_down(pid: str) -> str:
    s = state()
    if not s.get("ip") or pid not in (s.get("ports") or {}):
        return "this project is not running on Oracle"
    code, out = await ssh(None, compose_cmd(pid, s["ports"][pid], "down") +
                          f" ; rm -f /home/ubuntu/vrsb-edge/sites/{pid}.caddy ; sudo docker exec vrsb-edge caddy reload "
                          "--config /etc/caddy/Caddyfile --adapter caddyfile", timeout=180)
    return "stopped on Oracle" if code == 0 else out[-300:]


_RELOAD = "sudo docker exec vrsb-edge caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"


async def cleanup(pid: str, mode: str) -> str:
    """Free space on the VM. "free": containers + images go, data volumes and uploaded files stay.
    "delete": the project is removed from the VM completely (containers, images, volumes, files, HTTPS site)."""
    from .hosting import _reclaimed
    s = state()
    if not s.get("ip"):
        raise OracleError("There is no Oracle server yet")
    port = (s.get("ports") or {}).get(pid, 0)
    rmi = "all"
    cmd = (f"( {compose_cmd(pid, port, 'down', '--remove-orphans', '--rmi', rmi, *(['-v'] if mode == 'delete' else []))} ) 2>&1 ; "
           f"rm -f /home/ubuntu/vrsb-edge/sites/{pid}.caddy ; {_RELOAD} >/dev/null 2>&1 ; ")
    if mode == "delete":
        cmd += f"sudo rm -rf /home/ubuntu/apps/{pid} ; "
    cmd += "sudo docker image prune -f 2>&1 ; sudo docker builder prune -f 2>&1 ; df -h / | tail -1"
    code, out = await ssh(None, cmd, timeout=600, keep=2000)
    if mode == "delete":
        ports = dict(s.get("ports") or {})
        ports.pop(pid, None)
        save_state(ports=ports)
    disk = out.strip().splitlines()[-1].split() if out.strip() else []
    free = f" · disk {disk[2]} used of {disk[1]}" if len(disk) >= 4 else ""
    what = "containers and images removed, data kept" if mode == "free" else "project removed from the server"
    return f"{what} · freed {_reclaimed(out)}{free}"


async def prune_all() -> str:
    """Server-wide: remove stopped containers, unused images and build cache. Running projects are untouched."""
    from .hosting import _reclaimed
    if not state().get("ip"):
        raise OracleError("There is no Oracle server yet")
    code, out = await ssh(None, "sudo docker container prune -f 2>&1 ; sudo docker image prune -af 2>&1 ; "
                                "sudo docker builder prune -af 2>&1 ; df -h / | tail -1", timeout=600, keep=2000)
    disk = out.strip().splitlines()[-1].split() if out.strip() else []
    return f"freed {_reclaimed(out)}" + (f" · disk {disk[2]} used of {disk[1]}" if len(disk) >= 4 else "")


def delete_vm(say=lambda m: None) -> str:
    """Terminate the VM (and its boot disk) — frees the Always Free quota. The network is kept (it is free)."""
    s = state()
    if not s.get("instance"):
        raise OracleError("There is no Oracle server to delete")
    oci, cfg, signer = _sdk()
    conf = {"region": s.get("region") or REGION, "tenancy": cfg.get("tenancy")}
    comp = oci.core.ComputeClient(conf, signer=signer)
    comp.terminate_instance(s["instance"], preserve_boot_volume=False)
    try:
        _wait(lambda: comp.get_instance(s["instance"]), {"TERMINATED"}, timeout=600, fail_states=frozenset())
    except OracleError:
        pass  # termination continues in Oracle even if we stop waiting
    SESSION.close()
    for k in ("instance", "ip", "shape", "ocpus", "memory", "arch", "ports", "edge"):
        s.pop(k, None)
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    return "server deleted — Always Free quota is free again"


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
        d = f"/home/ubuntu/apps/{pid}/.immersa_cache/deploy"
        cmds = {
            "memory and load": "free -m; uptime",
            "containers": "sudo docker ps -a --format '{{.Names}}\\t{{.Status}}\\t{{.Ports}}'",
            "edge caddy (HTTPS)": "sudo docker logs --tail 40 vrsb-edge 2>&1",
            "site on the edge": "ls /home/ubuntu/vrsb-edge /home/ubuntu/vrsb-edge/sites; cat /home/ubuntu/vrsb-edge/Caddyfile /home/ubuntu/vrsb-edge/sites/*.caddy",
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
