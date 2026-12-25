"""Servers: add any VPS (IP + login + password or key) → Check (read-only) → Set up → Ready → deploy.

The password is used once, only in the environment of one ssh process (SSH_ASKPASS), and is never written to disk,
logs or the registry. After the first login the app uses its own ed25519 key. Registry: data/servers/servers.json.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from shared.winpath import which
from shared.config import DATA, IS_WIN, RES

from . import oracle as O

DIR = DATA / "servers"
REG = DIR / "servers.json"
SCRIPTS = RES / "services" / "agent" / "scripts"
_tasks: dict[str, asyncio.Task] = {}
_lock = asyncio.Lock()


class ServerError(RuntimeError):
    pass


# ---------------- registry ----------------
def _all() -> dict:
    try:
        return json.loads(REG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    REG.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def get(sid: str) -> dict:
    s = _all().get(sid)
    if not s:
        raise ServerError("Server not found")
    return s


def update(sid: str, **kv) -> dict:
    d = _all()
    if sid not in d:
        raise ServerError("Server not found")
    d[sid].update(kv)
    _save(d)
    return d[sid]


def public(s: dict) -> dict:
    keep = ("id", "name", "host", "port", "user", "status", "fingerprint", "trusted", "report", "progress", "log", "hardened",
            "deployUser", "platform", "checkedAt", "error", "authMode", "active")
    return {k: s.get(k) for k in keep}


def listing() -> list[dict]:
    act = O.state().get("hostId")
    for sid, s in list(_all().items()):  # setup interrupted by an app restart
        if s.get("status") == "setting_up" and not (_tasks.get(sid) and not _tasks[sid].done()):
            update(sid, status="error", error="Setup was interrupted (the app was restarted). Press Set up again — it is safe to repeat.")
    return [public({**s, "active": s["id"] == act}) for s in _all().values()]


# ---------------- ssh plumbing ----------------
def _exe(name: str) -> str:
    p = which(name)
    if not p:
        raise ServerError(f"'{name}' not found. Windows: Settings → System → Optional features → “OpenSSH Client”.")
    return p


def _sdir(sid: str) -> Path:
    return DIR / sid


def _key(s: dict) -> Path:
    return Path(O.rebase(s.get("keyPath")) or _sdir(s["id"]) / "id_ed25519")


def _opts(s: dict, key: bool = True, strict: bool = True) -> list[str]:
    o = ["-p", str(s["port"]), "-o", f"UserKnownHostsFile={_sdir(s['id']) / 'known_hosts'}",
         "-o", f"StrictHostKeyChecking={'yes' if strict else 'no'}", "-o", "ConnectTimeout=15",
         "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", "-o", "LogLevel=ERROR"]
    if key:
        o = ["-i", str(_key(s)), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", *o]
    else:
        o += ["-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no",
              "-o", "NumberOfPasswordPrompts=1"]
    return o


def _askpass() -> Path:
    DIR.mkdir(parents=True, exist_ok=True)
    if IS_WIN:
        p = DIR / "askpass.cmd"
        body = '@powershell -NoProfile -NonInteractive -Command "[Console]::Out.WriteLine($env:IMMERSA_PW)"\r\n'
    else:
        p = DIR / "askpass.sh"
        body = '#!/bin/sh\nprintf "%s\\n" "$IMMERSA_PW"\n'
    if not p.exists() or p.read_text() != body:
        p.write_text(body)
        p.chmod(0o700)
    return p


def _run_sync(argv: list[str], inp: str | None = None, timeout: float = 120, env: dict | None = None) -> tuple[int, str]:
    # Bytes in, bytes out: in text mode Windows turns "\n" into "\r\n" in the input, and bash then fails on remote scripts.
    data = inp.replace("\r\n", "\n").encode("utf-8") if inp is not None else None
    try:
        r = subprocess.run(argv, input=data, capture_output=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    dec = lambda b: (b or b"").decode("utf-8", errors="replace").replace("\r\n", "\n")
    return r.returncode, dec(r.stdout) + dec(r.stderr)


async def run(s: dict, cmd: str, inp: str | None = None, timeout: float = 120, user: str | None = None) -> tuple[int, str]:
    """Command on the server via the app's key. user= overrides the login (e.g. the deploy user)."""
    t = {**s, "user": user or s["user"]}
    return await asyncio.to_thread(_run_sync, [_exe("ssh"), *_opts(t), f"{t['user']}@{s['host']}", cmd], inp, timeout)


def _mask(text: str, secrets: list[str]) -> str:
    for x in secrets:
        if x:
            text = text.replace(x, "***")
    return text


def _human(out: str) -> str:
    o = out.strip().splitlines()[-1] if out.strip() else "no output"
    if "Permission denied" in out:
        return "The server refused the login or password. Check the login and password, and that password login is allowed on that server."
    if "REMOTE HOST IDENTIFICATION HAS CHANGED" in out or "Host key verification failed" in out:
        return "The server's SSH fingerprint changed since you confirmed it. Stop: this can be an attack or a reinstalled server. Remove the server and add it again only if you expected the change."
    if "timed out" in out or "timeout" in out or "No route" in out or "Connection refused" in out:
        return "Cannot reach the server on that IP and port. Check the IP, the SSH port and that the server is on."
    return o[-300:]


# ---------------- add / fingerprint ----------------
async def add(name: str, host: str, port: int = 22, user: str = "root", key_path: str = "") -> dict:
    host, user, name = host.strip(), user.strip(), name.strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,253}", host):
        raise ServerError("The IP or host name looks wrong")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user):
        raise ServerError("The login looks wrong (letters, digits, - and _)")
    if not (1 <= int(port) <= 65535):
        raise ServerError("SSH port must be 1–65535")
    if key_path and not Path(key_path).expanduser().is_file():
        raise ServerError("The SSH key file was not found")
    sid = uuid.uuid4().hex[:8]
    s = {"id": sid, "name": name or host, "host": host, "port": int(port), "user": user, "status": "new", "trusted": False,
         "authMode": "key" if key_path else "password", "keyPath": str(Path(key_path).expanduser()) if key_path else "",
         "created": time.time(), "log": [], "progress": None, "report": None}
    _sdir(sid).mkdir(parents=True, exist_ok=True)
    try:
        scan = await fingerprint(s)
    except ServerError:
        shutil.rmtree(_sdir(sid), ignore_errors=True)
        raise
    s.update(scan)
    d = _all()
    d[sid] = s
    _save(d)
    return public(s)


async def fingerprint(s: dict) -> dict:
    host, port = s["host"], int(s["port"])
    try:  # fast, explicit reachability check first: a clear reason instead of a long silent wait
        _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 8)
        w.close()
    except asyncio.TimeoutError:
        raise ServerError(f"No answer from {host}:{port} within 8 s. Possible reasons: wrong IP, the server is still starting, "
                          "port 22 is closed in the provider's firewall, or this network/VPN blocks outgoing SSH.")
    except ConnectionRefusedError:
        raise ServerError(f"{host}:{port} refused the connection: nothing listens for SSH on this port. Check the SSH port.")
    except OSError as e:
        raise ServerError(f"Cannot connect to {host}:{port} from this PC: {e.strerror or e}")
    out, lines = "", []
    try:
        code, out = await asyncio.to_thread(_run_sync, [_exe("ssh-keyscan"), "-p", str(port), "-T", "8", host], None, 40)
        lines = [l for l in out.splitlines() if l.strip() and not l.startswith("#") and (" ssh-" in l or " ecdsa-" in l)]
    except ServerError:
        pass
    if not lines:  # fallback: a plain ssh connection records the host key (works wherever ssh itself works)
        kh = _sdir(s["id"]) / "scan_known_hosts"
        kh.parent.mkdir(parents=True, exist_ok=True)
        if kh.exists():
            kh.unlink()
        code2, out2 = await asyncio.to_thread(_run_sync, [_exe("ssh"), "-p", str(port), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
                                                       "-o", f"UserKnownHostsFile={kh}", "-o", "HashKnownHosts=no", "-o", "ConnectTimeout=8",
                                                       "-o", "PreferredAuthentications=none", f"{s.get('user') or 'root'}@{host}", "exit"], None, 30)
        if kh.exists():
            lines = [l.strip() for l in kh.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip() and not l.startswith("#")]
        out = (out + "\n" + out2).strip()
    pref = next((l for l in lines if " ssh-ed25519 " in l), lines[0])
    code, fp = await asyncio.to_thread(_run_sync, [_exe("ssh-keygen"), "-lf", "-"], pref + "\n", 15)
    fp = fp.strip()
    if code != 0 or not fp:
        raise ServerError("Cannot read the SSH fingerprint of the server: " + fp[-200:])
    return {"fingerprint": fp, "_scan": pref}


def trust(sid: str) -> dict:
    """The user confirmed the fingerprint: pin it. A different key later = hard stop."""
    s = get(sid)
    if not s.get("_scan"):
        raise ServerError("No fingerprint to confirm — add the server again")
    (_sdir(sid) / "known_hosts").write_text(s["_scan"] + "\n", encoding="utf-8")
    return public(update(sid, trusted=True, _scan=""))


# ---------------- first login: install the app's own key ----------------
async def _install_key(s: dict, password: str) -> None:
    sd = _sdir(s["id"])
    key = sd / "id_ed25519"
    if not key.exists():
        code, out = await asyncio.to_thread(_run_sync, [_exe("ssh-keygen"), "-t", "ed25519", "-N", "", "-C", f"immersa-{s['id']}", "-f", str(key)], None, 30)
        if code:
            raise ServerError("Cannot create the SSH key: " + out[-200:])
        if IS_WIN:
            await asyncio.to_thread(_run_sync, ["icacls", str(key), "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME', '')}:F"], None, 15)
        else:
            key.chmod(0o600)
    pub = (sd / "id_ed25519.pub").read_text().strip()
    cmd = ("umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; "
           f"grep -qF '{pub}' ~/.ssh/authorized_keys || echo '{pub}' >> ~/.ssh/authorized_keys; echo KEY_OK")
    env = {**os.environ, "SSH_ASKPASS": str(_askpass()), "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": os.environ.get("DISPLAY", ":0"), "IMMERSA_PW": password}
    code, out = await asyncio.to_thread(_run_sync, [_exe("ssh"), *_opts(s, key=False), f"{s['user']}@{s['host']}", cmd], None, 60, env)
    password = ""  # noqa: F841  — never kept
    env.pop("IMMERSA_PW", None)
    if "KEY_OK" not in out:
        raise ServerError(_human(out))
    code, out = await run(s, "echo KEY_LOGIN_OK", timeout=30)
    if "KEY_LOGIN_OK" not in out:
        raise ServerError("The key was installed but key login does not work: " + _human(out))
    update(s["id"], keyReady=True)


# ---------------- check (read-only) ----------------
def _lvl(i, title, level, detail, fix=""):
    return {"id": i, "title": title, "level": level, "detail": detail, "fix": fix}


def evaluate(d: dict) -> list[dict]:
    r = []
    ok_os = (d["os_id"], d["os_version"].split(".")[0]) in {("ubuntu", "22"), ("ubuntu", "24"), ("debian", "12"), ("debian", "13")}
    r.append(_lvl("os", "Operating system", "ok" if ok_os else "bad", f"{d['os_name']} ({d['arch']})",
                  "" if ok_os else "Reinstall the server with Ubuntu 22.04/24.04 or Debian 12/13."))
    v = d["virt"]
    bad_virt = v in ("openvz", "lxc", "lxc-libvirt", "systemd-nspawn", "container-other", "wsl")
    r.append(_lvl("virt", "Virtualization", "bad" if bad_virt else ("warn" if v in ("docker", "unknown") else "ok"),
                  f"{v}", "Docker often does not work inside OpenVZ/LXC. Ask the provider for a KVM server." if bad_virt else
                  ("Could not tell the virtualization type; Docker will be tested during setup." if v in ("docker", "unknown") else "")))
    r.append(_lvl("arch", "CPU architecture", "ok" if d["arch"] in ("x86_64", "aarch64", "arm64") else "bad", d["arch"], ""))
    r.append(_lvl("cpu", "CPU cores", "ok" if d["cpus"] >= 2 else "warn", f"{d['cpus']} vCPU", "" if d["cpus"] >= 2 else "1 core works for small apps; builds happen on your PC, so this is fine."))
    ram = d["ram_mb"]
    r.append(_lvl("ram", "Memory (RAM)", "ok" if ram >= 3500 else ("warn" if ram >= 900 else "bad"), f"{ram} MB total, {d['ram_avail_mb']} MB free, swap {d['swap_mb']} MB",
                  "" if ram >= 3500 else ("Small server: 1–3 light apps. The platform keeps itself lean (Caddy only)." if ram >= 900 else "Under 1 GB is too small for Docker apps.")))
    r.append(_lvl("disk", "Disk", "ok" if d["disk_free_gb"] >= 20 else ("warn" if d["disk_free_gb"] >= 8 else "bad"), f"{d['disk_free_gb']} GB free of {d['disk_total_gb']} GB, inodes free {d['inode_free_pct']}%",
                  "" if d["disk_free_gb"] >= 20 else "Free space is low; images and logs need room."))
    sm = d["sudo"]
    r.append(_lvl("sudo", "Admin rights", "ok" if sm in ("root", "nopasswd") else "bad",
                  {"root": "logged in as root", "nopasswd": f"{d['user']} has sudo without a password", "password": f"{d['user']} needs a password for sudo", "none": "no sudo"}[sm],
                  "" if sm in ("root", "nopasswd") else "Log in as root, or as a user with passwordless sudo."))
    busy = [(p, d[f"p{p}_owner"] or "another program") for p in (80, 443) if d[f"p{p}_busy"]]
    ours = all((o in ("caddy", "docker-proxy") for _, o in busy)) and bool(d["docker_ok"])
    r.append(_lvl("ports", "Ports 80 and 443", "ok" if not busy else ("warn" if ours else "bad"),
                  "free" if not busy else ", ".join(f"{p}: {o}" for p, o in busy),
                  "" if not busy else ("Looks like Caddy/Docker is already here; setup will reuse it only if it is ours." if ours else
                                        "Another web server uses these ports (apache/nginx/panel). Stop and disable it, then check again.")))
    r.append(_lvl("docker", "Docker", "ok" if d["docker_ok"] else "warn", d["docker"] or "not installed", "" if d["docker_ok"] else "Will be installed during setup."))
    r.append(_lvl("platform", "Our platform", "ok" if d["platform"] else "warn", f"version {d['platform']}" if d["platform"] else "not installed", "" if d["platform"] else "Will be installed during setup."))
    net_ok = d["net_dockerhub"] and d["net_github"] and d["net_letsencrypt"] and d["dns"]
    net_bad = not (d["net_github"] or d["net_dockerhub"] or d["dns"])
    r.append(_lvl("net", "Internet from the server", "ok" if net_ok else ("bad" if net_bad else "warn"),
                  f"DNS {'ok' if d['dns'] else 'FAIL'}, Docker Hub {'ok' if d['net_dockerhub'] else 'FAIL'}, GitHub {'ok' if d['net_github'] else 'FAIL'}, Let's Encrypt {'ok' if d['net_letsencrypt'] else 'FAIL'}",
                  "" if net_ok else ("The server has no outgoing internet; setup cannot install anything." if net_bad else "Some sites are unreachable; setup may fail or HTTPS may not issue.")))
    r.append(_lvl("time", "Clock", "ok" if d["ntp"] in ("yes", "unknown") else "warn", f"NTP synchronized: {d['ntp']}", "" if d["ntp"] in ("yes", "unknown") else "Time sync will be turned on."))
    r.append(_lvl("entropy", "Randomness", "ok" if d["entropy"] >= 200 else "warn", f"{d['entropy']}", ""))
    fw = d["firewall"]
    fwl = "ok" if fw == "none" else ("warn" if fw in ("ufw", "iptables-reject", "nftables") else "ok")
    fwd = {"none": "no firewall", "ufw": "ufw is active", "iptables-reject": "iptables rules reject unlisted ports" + (" (80/443 are blocked)" if d["fw_blocks_web"] else ""), "nftables": "nftables rules present"}.get(fw, fw)
    fwf = ""
    if d["cloud"] == "oracle" or fw == "iptables-reject":
        fwf = "Some images block 80/443 in iptables: setup opens them. Also open TCP 80 and 443 in your provider's firewall / security group if it has one."
    elif fw != "none":
        fwf = "Setup will open 22, 80, 443 (tcp) and 443 (udp). A cloud firewall in your provider's panel must allow them too."
    r.append(_lvl("firewall", "Firewall", fwl, fwd, fwf))
    return r


def overall(report: list[dict]) -> str:
    return "bad" if any(x["level"] == "bad" for x in report) else ("warn" if any(x["level"] == "warn" for x in report) else "ok")


async def check(sid: str, password: str = "") -> dict:
    s = get(sid)
    if not s.get("trusted"):
        raise ServerError("Confirm the server's SSH fingerprint first")
    async with _lock:
        update(sid, status="checking", error="")
        try:
            if not s.get("keyReady"):
                if s.get("authMode") == "key":
                    code, out = await run(s, "echo KEY_LOGIN_OK", timeout=30)
                    if "KEY_LOGIN_OK" not in out:
                        raise ServerError(_human(out))
                    s = update(sid, keyReady=True)
                else:
                    if not password:
                        raise ServerError("Enter the password for the first login (it is used once and never saved)")
                    await _install_key(s, password)
                    s = get(sid)
            code, out = await run(s, "bash -s", inp=(SCRIPTS / "check.sh").read_text(encoding="utf-8"), timeout=120, user=s.get("deployUser") or s["user"])
            m = re.search(r"\{.*\}", out, re.S)
            if not m:
                raise ServerError("The check script gave no result: " + _human(out))
            rep = evaluate(json.loads(m.group(0)))
            raw = json.loads(m.group(0))
            ready = bool(raw.get("platform")) and s.get("status") == "ready"
            return public(update(sid, report=rep, status="ready" if ready and overall(rep) != "bad" else "checked", checkedAt=time.time(),
                                 platform=raw.get("platform") or "", arch=raw["arch"], ram=raw["ram_mb"], error=""))
        except ServerError as e:
            update(sid, status="error" if s.get("status") != "ready" else "ready", error=str(e))
            raise
        except Exception as e:  # noqa: BLE001
            update(sid, status="error", error=f"{e.__class__.__name__}: {e}")
            raise ServerError(f"Check failed: {e}")


# ---------------- setup ----------------
async def start_setup(sid: str) -> dict:
    s = get(sid)
    if s.get("status") == "setting_up":
        return public(s)
    rep = s.get("report")
    if not rep or overall(rep) == "bad":
        raise ServerError("Run Check first — Set up is available only when there is no red item")
    t = _tasks.get(sid)
    if t and not t.done():
        return public(s)
    update(sid, status="setting_up", progress={"step": 0, "total": 6, "msg": "Starting…"}, log=[], error="")
    _tasks[sid] = asyncio.create_task(_setup(sid))
    return public(get(sid))


def _logline(sid: str, line: str) -> None:
    s = _all().get(sid) or {}
    lg = (s.get("log") or [])[-300:]
    lg.append(line)
    update(sid, log=lg)


async def _setup(sid: str) -> None:
    s = get(sid)
    pub = (_sdir(sid) / "id_ed25519.pub").read_text().strip() if (_sdir(sid) / "id_ed25519.pub").exists() else ""
    env = " ".join([f"DEPLOY_USER=deploy", f"PUBKEY='{pub}'", f"SSH_PORT={s['port']}"] +
                   [f"{k}={v}" for k, v in (l.split("=", 1) for l in (SCRIPTS / "versions.env").read_text().splitlines() if "=" in l and not l.startswith("#"))])
    pre = "" if s["user"] == "root" else "sudo -n "
    cmd = f"{pre}env {env} bash -s"
    argv = [_exe("ssh"), *_opts(s), f"{s['user']}@{s['host']}", cmd]
    err = ""

    def work():
        nonlocal err
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # bytes: no \r\n on Windows
        p.stdin.write((SCRIPTS / "setup.sh").read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8"))
        p.stdin.close()
        for raw in p.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                m = json.loads(line)
                prog = {"step": m["step"], "total": m["total"], "msg": m["msg"], "state": m["status"]}
                update(sid, progress=prog)
                _logline(sid, f"[{m['step']}/{m['total']}] {m['msg']}")
                if m["status"] == "error":
                    err = m["msg"]
            except (ValueError, KeyError):
                _logline(sid, line[:300])
        return p.wait()

    try:
        code = await asyncio.to_thread(work)
        if code != 0 or err:
            update(sid, status="error", error=err or f"Setup stopped (exit {code}). Details are in the log; fix the cause and press Set up again — it is safe to repeat.")
            return
        s = update(sid, deployUser="deploy")
        code, out = await run(s, "echo KEY_LOGIN_OK", timeout=30, user="deploy")
        if "KEY_LOGIN_OK" not in out:
            update(sid, status="error", error="Setup finished but login as the 'deploy' user does not work: " + _human(out))
            return
        await check(sid)  # final read-only check; sets platform version
        update(sid, status="ready", progress={"step": 6, "total": 6, "msg": "Server is ready", "state": "ok"}, error="")
        activate(sid)
    except Exception as e:  # noqa: BLE001
        update(sid, status="error", error=f"{e.__class__.__name__}: {e}")


# ---------------- harden (after confirmation) ----------------
async def harden(sid: str) -> dict:
    s = get(sid)
    if s.get("status") != "ready" or not s.get("deployUser"):
        raise ServerError("Set the server up first")
    code, out = await run(s, "echo KEY_LOGIN_OK", timeout=30, user=s["deployUser"])
    if "KEY_LOGIN_OK" not in out:
        raise ServerError("Key login as 'deploy' does not work, so turning passwords off would lock you out. Nothing was changed.")
    code, out = await run(s, "sudo -n bash -s", inp=(SCRIPTS / "harden.sh").read_text(encoding="utf-8"), timeout=60, user=s["deployUser"])
    if "Password and root login are off" not in out:
        raise ServerError("Hardening failed, nothing was locked: " + _human(out))
    code, out = await run(s, "echo KEY_LOGIN_OK", timeout=30, user=s["deployUser"])
    if "KEY_LOGIN_OK" not in out:
        raise ServerError("Key login stopped working after hardening — check the server console.")
    return public(update(sid, hardened=True))


# ---------------- use it for deploys ----------------
def activate(sid: str) -> dict:
    """Make this server the target of Go live (the deploy flow runs against it)."""
    s = get(sid)
    if s.get("status") != "ready":
        raise ServerError("Deploy is allowed only on a server in the Ready state")
    sd = _sdir(sid)
    O.save_state(ip=s["host"], hostId=sid, user=s.get("deployUser") or s["user"], port=s["port"], key=str(_key(s)),
                 known=str(sd / "known_hosts"), arch="arm64" if s.get("arch") in ("aarch64", "arm64") else "amd64",
                 shape=f"{s['name']}", ssh_ready=True)
    O.SESSION.close()
    return public(s)


async def remove(sid: str) -> None:
    """Remove from the app only. The server itself is not touched (our key stays in its authorized_keys)."""
    s = get(sid)
    if O.state().get("hostId") == sid:
        O.save_state(ip="", hostId="", ports={})
        O.SESSION.close()
    d = _all()
    d.pop(sid, None)
    _save(d)
    shutil.rmtree(_sdir(sid), ignore_errors=True)
