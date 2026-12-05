"""Release pipeline for the selected server: build images LOCALLY, ship only what changed over SSH, start, wait for health,
roll back automatically if the new version does not become healthy. Plus backups of the app's data.

Everything remote goes through oracle.py (the active, registered server). Docker is the only runtime.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
import zlib

from pathlib import Path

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


# ---------------- what changed since the last release → the update plan ----------------
IGN_DIRS = {".immersa", ".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".cache", ".pytest_cache", ".mypy_cache",
            ".turbo", ".idea", ".vscode", "coverage", ".vrsb", "backups", ".immersa_cache", "target", ".gradle", "bin", "obj"}
DEPLOY_SKIP = {"devops.json", "tests.json", "checks.json", "DEVOPS.md", ".gitignore", "secrets.json", "user-secrets.json", "tunnel.log", "tunnel.pid"}
MAX_HASH = 25 * 1024 * 1024


def _sha(path: Path) -> str:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _walk(root: Path, skip_dirs=IGN_DIRS):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip_dirs]
        for fn in fns:
            fp = Path(dp) / fn
            try:
                if fp.stat().st_size <= MAX_HASH:
                    yield fp
            except OSError:
                continue


def compose_services(w: Path) -> list[str]:
    """Top-level service names of docker-compose.yml (no docker or PyYAML needed)."""
    for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        f = w / name
        if f.exists():
            break
    else:
        return []
    names, inside, indent = [], False, None
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not inside:
            inside = line.rstrip() == "services:"
            continue
        if not line.startswith(" "):
            break  # next top-level key
        cur = len(line) - len(line.lstrip())
        indent = cur if indent is None else indent
        m = re.match(r"^\s+([A-Za-z0-9_.-]+):\s*(#.*)?$", line)
        if m and cur == indent:
            names.append(m.group(1))
    return names


def manifest(p: dict, w: Path, mark: bool = False) -> dict:
    """Fingerprint of what was released: code files, env files, deploy files (compose/Dockerfiles), services, architecture cards.
    mark=True (after a real release): also keep a copy of the released version, so "what changed" can show line diffs later."""
    root = Path(p["workDir"])
    code, env, deploy = {}, {}, {}
    for fp in _walk(root):
        rel = fp.relative_to(root).as_posix()
        (env if fp.name.startswith(".env") else code)[rel] = _sha(fp)
    for fp in _walk(w, skip_dirs=(IGN_DIRS - {".immersa_cache"}) | {".release-copy"}):
        rel = fp.relative_to(w).as_posix()
        if fp.name == ".env":
            env["deploy/.env"] = _sha(fp)
        elif fp.name not in DEPLOY_SKIP and not fp.name.endswith((".log", ".pid")):
            deploy[rel] = _sha(fp)
    cards = sorted(c.get("id") for c in ((p.get("board") or {}).get("cards") or []) if c.get("id"))
    out = {"code": code, "env": env, "deploy": deploy, "services": compose_services(w), "cards": cards, "at": int(time.time() * 1000)}
    if mark:
        out.update(_mark(root, w, deploy))
    return out


# ---------------- copy of the released version (for "what changed") ----------------
SNAP = ".release-copy"   # deploy files as released (inside the deploy folder; never uploaded, see DEPLOY_SKIP)
REF = "refs/immersa/released"
MAX_DIFF_LINES = 400


def _git(root: Path, *args: str, inp: str | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, input=inp.encode() if inp else None, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def _env_keys(path: Path) -> dict[str, str]:
    """KEY -> hash of its value. Values themselves are never stored or shown."""
    keys = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
            if m:
                keys[m.group(1)] = hashlib.sha1(m.group(2).strip().encode()).hexdigest()[:12]
    except OSError:
        pass
    return keys


def _mark(root: Path, w: Path, deploy: dict) -> dict:
    """Remember the released code (a git commit of the working tree, kept alive by a ref) and copies of the deploy files."""
    res: dict = {}
    if (root / ".git").exists():
        code, sha = _git(root, "stash", "create")          # working tree incl. uncommitted changes, without touching anything
        sha = sha.strip()
        if not sha:
            code, sha = _git(root, "rev-parse", "HEAD")
            sha = sha.strip()
        if sha:
            _git(root, "update-ref", REF, sha)              # so git never garbage-collects it
            res["commit"] = sha
    snap = w / SNAP
    shutil.rmtree(snap, ignore_errors=True)
    gi = w.parent / ".gitignore"  # keep the copy out of the project's git history
    try:
        if gi.exists() and f"deploy/{SNAP}/" not in gi.read_text(encoding="utf-8"):
            with gi.open("a", encoding="utf-8") as fh:
                fh.write(f"deploy/{SNAP}/\n")
    except OSError:
        pass
    for rel in deploy:
        src = w / rel
        if src.name.startswith(".env") or not src.is_file() or src.stat().st_size > 256 * 1024:
            continue
        dst = snap / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    envs = {}
    for f in [*root.glob(".env*"), w / ".env"]:
        if f.is_file() and not f.name.endswith(".example"):
            envs[("deploy/" if f.parent == w else "") + f.name] = _env_keys(f)
    res["envKeys"] = envs
    return res


def _text(path: Path) -> list[str] | None:
    try:
        b = path.read_bytes()
    except OSError:
        return []
    if b"\0" in b[:8000] or len(b) > 2 * 1024 * 1024:
        return None
    return b.decode("utf-8", "replace").splitlines()


def _udiff(old: list[str] | None, new: list[str] | None, name: str) -> tuple[str, int, int]:
    if old is None or new is None:
        return "(binary file)", 0, 0
    import difflib
    lines = list(difflib.unified_diff(old, new, "released/" + name, "now/" + name, n=3, lineterm=""))
    add = sum(1 for x in lines if x.startswith("+") and not x.startswith("+++"))
    rem = sum(1 for x in lines if x.startswith("-") and not x.startswith("---"))
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"… {len(lines) - MAX_DIFF_LINES} more lines"]
    return "\n".join(lines[2:] if len(lines) > 2 else lines), add, rem


def changes(p: dict, w: Path, prev: dict | None) -> dict:
    """Line-by-line view of what changed since the last release: code, deploy files, settings (key names only)."""
    root = Path(p["workDir"])
    if not prev or not (prev.get("code") or prev.get("deploy")):
        return {"files": [], "env": [], "note": "No earlier release to compare with."}
    now = manifest(p, w)
    commit = prev.get("commit")
    files = []
    for kind, old, new, base in (("code", _own(prev.get("code")), now["code"], root), ("deploy", prev.get("deploy") or {}, now["deploy"], w)):
        a, r, c = _diff(old, new)
        for status, names in (("added", a), ("removed", r), ("changed", c)):
            for rel in names:
                k = "build" if kind == "deploy" and re.search(r"(^|/)(Dockerfile[^/]*|\.dockerignore)$", rel) else ("compose" if kind == "deploy" else "code")
                before: list[str] | None = []
                if status != "added":
                    if kind == "code" and commit:
                        code, out = _git(root, "show", f"{commit}:{rel}")
                        before = out.splitlines() if code == 0 else None
                    elif kind == "deploy":
                        before = _text(w / SNAP / rel) if (w / SNAP / rel).exists() else None
                    else:
                        before = None
                after = [] if status == "removed" else _text(base / rel)
                if before is None and status == "changed":
                    diff, add, rem = "(no copy of the released version to compare — it was released before this view existed)", 0, 0
                else:
                    diff, add, rem = _udiff(before or [], after, rel)
                files.append({"path": rel, "kind": k, "status": status, "diff": diff, "add": add, "rem": rem})
    env = []
    old_env = prev.get("envKeys")
    for name in sorted(set(now["env"]) | set((prev.get("env") or {}))):
        if (prev.get("env") or {}).get(name) == now["env"].get(name):
            continue
        cur = _env_keys((w / ".env") if name == "deploy/.env" else (root / name))
        was = (old_env or {}).get(name)
        if was is None:
            env.append({"file": name, "key": "", "status": "changed" if name in (prev.get("env") or {}) and name in now["env"] else ("added" if name in now["env"] else "removed")})
            continue
        for k in sorted(set(cur) | set(was)):
            if k not in was:
                env.append({"file": name, "key": k, "status": "added"})
            elif k not in cur:
                env.append({"file": name, "key": k, "status": "removed"})
            elif cur[k] != was[k]:
                env.append({"file": name, "key": k, "status": "changed"})
    order = {"compose": 0, "build": 1, "code": 2}
    files.sort(key=lambda x: (order[x["kind"]], x["path"]))
    return {"files": files, "env": env, "releasedAt": prev.get("at"), "exact": bool(commit)}


def _own(code: dict | None) -> dict:
    """Older snapshots also listed Immersa's own memory file (.immersa/) — it is not the app's code."""
    return {k: v for k, v in (code or {}).items() if not k.startswith(".immersa/")}


def _diff(old: dict, new: dict) -> tuple[list[str], list[str], list[str]]:
    added = sorted(k for k in new if k not in old)
    removed = sorted(k for k in old if k not in new)
    changed = sorted(k for k in new if k in old and new[k] != old[k])
    return added, removed, changed


def plan(p: dict, w: Path, prev: dict | None, deployed: bool) -> dict:
    """Classify the update: 'first' | 'none' | 'config' | 'rebuild' | 'services'. Only 'first' and 'services' need the AI."""
    now = manifest(p, w)
    has_prev = bool(prev and (prev.get("code") or prev.get("deploy")))
    if deployed and not has_prev and now["services"] and any((w / n).exists() for n in ("docker-compose.yml", "docker-compose.yaml", "compose.yml")):
        # Released before update plans existed: the Docker setup is already there, so no AI — rebuild everything with a script
        return {"kind": "rebuild", "label": "2", "ai": False, "title": "Rebuild and restart (script, no AI) — no earlier snapshot of this app",
                "steps": ["The existing Dockerfiles and docker-compose.yml are reused", "Images are rebuilt on this PC and only changed images are sent",
                          "Containers are restarted, 60 s health check, automatic rollback"],
                "changes": {"code": ["all (no earlier snapshot)"]}, "services": now["services"]}
    if not deployed or not has_prev:
        return {"kind": "first", "label": "", "ai": True, "title": "First release",
                "steps": ["Claude writes the Dockerfiles and docker-compose.yml", "Images are built on this PC and sent to the server",
                          "Start, 60 s health check, automatic rollback"], "changes": {}, "services": now["services"]}
    ca, cr, cc = _diff(_own(prev.get("code")), now["code"])
    ea, er, ec = _diff(prev.get("env") or {}, now["env"])
    da, dr, dc = _diff(prev.get("deploy") or {}, now["deploy"])
    old_s, new_s = prev.get("services") or [], now["services"]
    s_add, s_rem = sorted(set(new_s) - set(old_s)), sorted(set(old_s) - set(new_s))
    c_add, c_rem = sorted(set(now["cards"]) - set(prev.get("cards") or [])), sorted(set(prev.get("cards") or []) - set(now["cards"]))
    build_files = [f for f in da + dr + dc if re.search(r"(^|/)(Dockerfile[^/]*|\.dockerignore)$", f)]
    compose_files = [f for f in da + dr + dc if f not in build_files]
    changes = {"config": sorted(ea + er + ec), "code": (ca + cr + cc), "build": build_files, "compose": compose_files,
               "servicesAdded": s_add, "servicesRemoved": s_rem, "cardsAdded": c_add, "cardsRemoved": c_rem}
    if s_add or s_rem or c_add or c_rem:
        parts = ([f"new services: {', '.join(s_add)}"] if s_add else []) + ([f"removed services: {', '.join(s_rem)}"] if s_rem else []) + \
                ([f"new in the architecture: {', '.join(c_add)}"] if c_add else []) + ([f"removed from the architecture: {', '.join(c_rem)}"] if c_rem else [])
        return {"kind": "services", "label": "3", "ai": True, "title": "Services added or removed — the AI updates the Docker setup",
                "steps": ["Claude updates the Dockerfiles and docker-compose.yml for " + "; ".join(parts), "Images are built on this PC and sent to the server",
                          "Start, 60 s health check, automatic rollback"], "changes": changes, "services": new_s}
    if cc or ca or cr or build_files:
        return {"kind": "rebuild", "label": "2", "ai": False, "title": "Code changed — rebuild and restart (script, no AI)",
                "steps": [f"{len(ca + cr + cc)} code file(s) changed" + (f", {len(build_files)} Dockerfile(s)" if build_files else ""),
                          "Images are rebuilt on this PC (unchanged layers come from cache) and only changed images are sent",
                          "Containers are restarted, 60 s health check, automatic rollback"], "changes": changes, "services": new_s}
    if ea or er or ec or compose_files:
        return {"kind": "config", "label": "1", "ai": False, "title": "Settings changed — no rebuild (script, no AI)",
                "steps": ["Only configuration changed: " + ", ".join((ea + er + ec + compose_files)[:6]),
                          "New settings are uploaded, affected containers are recreated from the existing images",
                          "60 s health check, automatic rollback"], "changes": changes, "services": new_s}
    return {"kind": "none", "label": "", "ai": False, "title": "Nothing changed since the last release",
            "steps": ["The same version will be started again (script, no AI)"], "changes": changes, "services": new_s}
