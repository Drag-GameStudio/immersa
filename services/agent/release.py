"""Release pipeline for the selected server: build images LOCALLY, ship only what changed over SSH, start, wait for health,
roll back automatically if the new version does not become healthy. Plus backups of the app's data.

Everything remote goes through oracle.py (the active, registered server). Docker is the only runtime.
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import subprocess
import threading
import time
import zlib

from . import hosting as H
from . import oracle as O

KEEP_BACKUPS = 7


def rdir(pid: str) -> str:
    return f"{O.home()}/apps/{pid}/.immersa_cache/deploy"


def _json_rows(out: str) -> list[dict]:
    out = out.strip()
    if out.startswith("["):
        try:
            return json.loads(out)
        except ValueError:
            pass
    rows = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


# ---------------- snapshot of the running version (for rollback) ----------------
async def snapshot(pid: str) -> str:
    """Remember the running images and the compose/.env files so that a failed update can be undone."""
    name, d = H.project_name(pid), rdir(pid)
    cmd = (f"cd {d} 2>/dev/null || exit 0; rm -f prev-images.txt; "
           f"for c in $(sudo docker ps -aq --filter label=com.docker.compose.project={name}); do "
           f"sudo docker inspect -f '{{{{.Config.Image}}}} {{{{.Image}}}}' $c >> prev-images.txt; done; "
           f"[ -s prev-images.txt ] && sort -u prev-images.txt -o prev-images.txt && "
           f"{{ [ -f docker-compose.yml ] && cp -f docker-compose.yml docker-compose.prev.yml; [ -f .env ] && cp -f .env .env.prev; echo saved; }}; "
           f"true")
    code, out = await O.ssh(None, cmd, timeout=90)
    return "saved" if "saved" in out else ""


async def rollback(pid: str, port: int, holder=None) -> tuple[bool, str]:
    """Put the previous images and files back and start them. False if there is nothing to roll back to."""
    d = rdir(pid)
    pre = (f"cd {d} && [ -s prev-images.txt ] && [ -f docker-compose.prev.yml ] && "
           f"while read n i; do sudo docker tag $i $n; done < prev-images.txt && "
           f"cp -f docker-compose.prev.yml docker-compose.yml && {{ [ -f .env.prev ] && cp -f .env.prev .env || true; }} && echo ready")
    code, out = await O.ssh(holder, pre, timeout=120)
    if "ready" not in out:
        return False, "no previous version to roll back to"
    code, out = await O.ssh(holder, O.compose_cmd(pid, port, "up", "-d", "--no-build", "--remove-orphans") + " 2>&1", timeout=600)
    return code == 0, out[-400:]


# ---------------- local build ----------------
async def docker_arch() -> str:
    code, out = await H.sh(None, [H.docker_exe() or "docker", "info", "--format", "{{.Architecture}}"], H.DATA, timeout=30)
    o = out.strip().lower()
    return "arm64" if ("aarch64" in o or "arm64" in o) else "amd64"


async def built_images(w, pid: str, env: dict) -> list[str]:
    """Image names of the services that have a `build:` section (these are shipped; the rest are pulled by the server)."""
    code, out = await H.sh(None, H.compose_args(w, pid, "config", "--format", "json"), w, env=env, timeout=120)
    try:
        cfg = json.loads(out[out.index("{"):])
    except ValueError:
        return []
    name = H.project_name(pid)
    return [(sv.get("image") or f"{name}-{n}") for n, sv in (cfg.get("services") or {}).items() if sv.get("build")]


async def local_build(w, pid: str, port: int, holder, on_line) -> tuple[int, str, list[str]]:
    arch = O.state().get("arch") or "amd64"
    env = {"VRSB_PORT": str(port), "DOCKER_DEFAULT_PLATFORM": f"linux/{arch}", "COMPOSE_PROGRESS": "plain"}
    (w / ".env").touch(exist_ok=True)
    imgs = await built_images(w, pid, env)
    if not imgs:
        return 0, "no services with a build section — nothing to build", []
    code, out = await H.sh(holder, H.compose_args(w, pid, "build"), w, env=env, timeout=2400, on_line=on_line)
    return code, out, imgs


async def _remote_ids(imgs: list[str]) -> dict[str, str]:
    if not imgs:
        return {}
    cmd = "; ".join(f"echo \"{i} $(sudo docker image inspect -f '{{{{.Id}}}}' {shlex.quote(i)} 2>/dev/null)\"" for i in imgs)
    code, out = await O.ssh(None, cmd, timeout=60)
    res = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("sha256:"):
            res[parts[0]] = parts[1]
    return res


async def _local_ids(imgs: list[str]) -> dict[str, str]:
    res = {}
    for i in imgs:
        code, out = await H.sh(None, [H.docker_exe() or "docker", "image", "inspect", "-f", "{{.Id}}", i], H.DATA, timeout=30)
        if code == 0 and out.strip().startswith("sha256:"):
            res[i] = out.strip()
    return res


def _push(imgs: list[str], holder, say_sync) -> tuple[int, str]:
    """docker save | gzip (in Python, no external gzip needed) | ssh 'docker load'."""
    save = subprocess.Popen([H.docker_exe() or "docker", "save", *imgs], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=H.NOWIN)
    ssh = subprocess.Popen([*O.ssh_base(), f"{O.user()}@{O.state()['ip']}", "gunzip | sudo docker load"], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=H.NOWIN)
    if holder is not None:
        holder.proc = ssh
    comp, sent, last = zlib.compressobj(6, zlib.DEFLATED, 31), 0, 0.0
    err: list[bytes] = []
    threading.Thread(target=lambda: err.append(save.stderr.read()), daemon=True).start()
    try:
        while True:
            chunk = save.stdout.read(1 << 20)
            if not chunk:
                break
            data = comp.compress(chunk)
            if data:
                ssh.stdin.write(data)
                sent += len(data)
            if time.time() - last > 2:
                last = time.time()
                say_sync(f"sending images to the server… {sent // (1 << 20)} MB")
        ssh.stdin.write(comp.flush())
        ssh.stdin.close()
        out, _ = ssh.communicate(timeout=1800)
        save.wait(timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        ssh.kill()
        save.kill()
        return 1, f"image transfer failed: {e}"
    finally:
        if holder is not None:
            holder.proc = None
    if save.returncode:
        return 1, "docker save failed: " + b"".join(err).decode("utf-8", "replace")[-300:]
    return ssh.returncode, (out or b"").decode("utf-8", "replace")[-400:]


async def push_changed(imgs: list[str], holder, say) -> tuple[int, str]:
    """Send only images whose id differs on the server."""
    loc, rem = await _local_ids(imgs), await _remote_ids(imgs)
    todo = [i for i in imgs if loc.get(i) and loc.get(i) != rem.get(i)]
    if not todo:
        return 0, "images on the server are already up to date"
    await say(f"sending {len(todo)} image(s) to the server: {', '.join(todo)}")
    loop = asyncio.get_running_loop()
    return await asyncio.to_thread(_push, todo, holder, lambda t: asyncio.run_coroutine_threadsafe(say(t), loop))


# ---------------- health after start ----------------
async def wait_healthy(pid: str, port: int, seconds: int = 60, on_line=None) -> tuple[bool, str]:
    """All containers running (and healthy if they have a healthcheck) within `seconds`; else (False, why)."""
    t0, why = time.time(), "no containers"
    stable = 0
    while time.time() - t0 < seconds:
        code, out = await O.ssh(None, O.compose_cmd(pid, port, "ps", "-a", "--format", "json") + " 2>/dev/null", timeout=60)
        rows = _json_rows(out)
        bad = []
        for r in rows:
            st, hl = (r.get("State") or "").lower(), (r.get("Health") or "").lower()
            if st == "exited" and (r.get("ExitCode") in (0, "0")) and r.get("Service", "").endswith(("init", "migrate", "setup")):
                continue  # one-shot helper containers
            if st != "running" or hl in ("starting", "unhealthy"):
                bad.append(f"{r.get('Service') or r.get('Name')}: {st}{('/' + hl) if hl else ''}")
        if rows and not bad:
            stable += 1
            if stable >= 2:  # two good polls in a row: not a crash loop
                return True, "all containers are running and healthy"
        else:
            stable = 0
            why = ", ".join(bad) or "no containers"
        if on_line:
            on_line(f"waiting for the containers… {why}")
        await asyncio.sleep(4)
    return False, f"not healthy after {seconds} s ({why})"


# ---------------- backups ----------------
def _bdir(pid: str) -> str:
    return f"{O.home()}/backups/{pid}"


BACKUP_SH = r"""
set -e
D="$BDIR/$STAMP"; mkdir -p "$D"
P="$PROJECT"
# 1) database dumps (consistent) for common engines
for c in $(sudo docker ps -q --filter label=com.docker.compose.project=$P); do
  img=$(sudo docker inspect -f '{{.Config.Image}}' $c); svc=$(sudo docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' $c)
  case "$img" in
    *postgres*) sudo docker exec $c sh -c 'pg_dumpall -U "${POSTGRES_USER:-postgres}"' 2>/dev/null | gzip > "$D/db-$svc.sql.gz" || rm -f "$D/db-$svc.sql.gz";;
    *mariadb*|*mysql*) sudo docker exec $c sh -c 'mysqldump --all-databases -uroot -p"${MYSQL_ROOT_PASSWORD:-$MARIADB_ROOT_PASSWORD}"' 2>/dev/null | gzip > "$D/db-$svc.sql.gz" || rm -f "$D/db-$svc.sql.gz";;
  esac
done
# 2) every named volume of the project (tar, read-only mount)
for v in $(sudo docker volume ls -q --filter label=com.docker.compose.project=$P); do
  sudo docker run --rm -v "$v":/v:ro -v "$D":/b alpine:3.20 tar czf "/b/vol-$v.tgz" -C /v . 2>/dev/null || echo "volume $v skipped"
done
# 3) deploy files (compose, .env)
tar czf "$D/files.tgz" -C "$DDIR" docker-compose.yml .env 2>/dev/null || true
sudo chown -R "$(id -u):$(id -g)" "$D" 2>/dev/null || true
echo "size $(du -sk "$D" | cut -f1)"
# keep only the newest N
ls -1dt "$BDIR"/*/ 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -rf
echo done
"""


async def backup(pid: str, label: str = "manual", holder=None) -> tuple[bool, str]:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + re.sub(r"[^a-z]", "", label.lower())[:10]
    env = (f"BDIR={shlex.quote(_bdir(pid))} STAMP={stamp} PROJECT={H.project_name(pid)} DDIR={shlex.quote(rdir(pid))} KEEP={KEEP_BACKUPS}")
    code, out = await O.ssh(holder, f"{env} bash -s <<'IMMERSA_EOF'\n{BACKUP_SH}\nIMMERSA_EOF", timeout=1800, keep=60)
    m = re.search(r"size (\d+)", out)
    if code != 0 or "done" not in out:
        return False, "backup failed: " + out[-300:]
    return True, f"backup {stamp} saved on the server ({(int(m.group(1)) // 1024) if m else '?'} MB), the newest {KEEP_BACKUPS} are kept"


async def backups(pid: str) -> list[dict]:
    code, out = await O.ssh(None, f"cd {shlex.quote(_bdir(pid))} 2>/dev/null && for d in $(ls -1t); do echo \"$d $(du -sk $d | cut -f1)\"; done", timeout=60)
    res = []
    for line in out.splitlines():
        m = re.match(r"^(\d{8}-\d{6})-(\w*) (\d+)$", line.strip())
        if m:
            res.append({"id": f"{m.group(1)}-{m.group(2)}", "at": m.group(1), "label": m.group(2), "kb": int(m.group(3))})
    return res
