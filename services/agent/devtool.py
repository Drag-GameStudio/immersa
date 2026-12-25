"""DevOps-инструмент: одни и те же операции для «этого ПК» и выбранного сервера (модуль Servers).

Им пользуются и само приложение, и модель (Claude) — через команду `immersa-devops` (tools/vrsb-devops),
которая ходит в агент по HTTP. Модель не получает доступа к shell: только эти операции, только с этим проектом.
Состояние — в папке проекта: .immersa_cache/deploy/devops.json (ведёт приложение), .immersa_cache/deploy/DEVOPS.md (описание и тонкости),
.immersa_cache/deploy/checks.json (какие адреса проверять — пишет модель).
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import sys
import time
from pathlib import Path

import httpx

from shared.config import RES, ROOT

from . import hosting as H
from . import oracle as O
from . import quality as Q
from . import release as R

TOOLS_DIR = RES / "tools"
# Plain "Bash", not prefix rules: Claude Code checks every part of `a && b`, `cd x; ls` or `python -c ...` separately, and anything outside the list stopped the chat with
# "This command requires approval" - nobody is there to approve in a background chat. The chat runs in the deploy folder of the user's own project and may only work there.
CLAUDE_TOOLS = [*H.WRITE_TOOLS, "Bash", "WebFetch", "WebSearch"]

ERR_RE = re.compile(r"Traceback|\bFATAL\b|panic:|OOMKilled|out of memory|Killed process|ECONNREFUSED|EADDRINUSE|"
                    r"\bERROR\b|Error:|exited with code [1-9]|unhealthy|permission denied", re.I)
NOISE_RE = re.compile(r"healthcheck|GET /health|level=warning|DeprecationWarning|\"level\":\"(warn|info|debug)\"", re.I)
TITLES = {"local": "This PC", "oracle": "Your server"}  # internal target key "oracle" = the active registered server


class Holder:
    """Куда класть текущий процесс, чтобы «Стоп» мог его убить."""
    proc = None


# ---------------- состояние в проекте ----------------
def state_file(w: Path) -> Path:
    return w / "devops.json"


def load(w: Path) -> dict:
    try:
        return json.loads(state_file(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(w: Path, **kv) -> dict:
    s = {**load(w), **kv}
    state_file(w).write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    return s


def save_target(w: Path, target: str, **kv) -> dict:
    s = load(w)
    t = {**(s.get("targets") or {}).get(target, {}), **kv}
    return save(w, targets={**(s.get("targets") or {}), target: t})


def checks_cfg(w: Path) -> dict:
    try:
        c = json.loads((w / "checks.json").read_text(encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


# ---------------- цели ----------------
class Target:
    name = ""

    def __init__(self, p: dict):
        self.p, self.pid = p, p["id"]
        self.w = H.deploy_dir(p)

    @property
    def port(self) -> int:
        raise NotImplementedError

    def describe(self) -> str:
        raise NotImplementedError

    async def compose(self, holder, *args: str, timeout: float = 600, on_line=None, keep: int = 400) -> tuple[int, str]:
        raise NotImplementedError

    async def http(self, port: int, path: str) -> tuple[int | None, float, str]:
        raise NotImplementedError

    async def stats(self) -> str:
        return ""

    async def http_many(self, port: int, reqs: list[tuple[str, str]]) -> list[tuple[int | None, float]]:
        out = []
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as c:
            for method, path in reqs:
                t0 = time.time()
                try:
                    r = await c.request(method, f"http://127.0.0.1:{port}{path}", json={} if method != "GET" else None)
                    out.append((r.status_code, (time.time() - t0) * 1000))
                except httpx.HTTPError:
                    out.append((None, (time.time() - t0) * 1000))
        return out

    async def sync(self, holder) -> None:
        pass

    def public_url(self) -> str:
        return ((load(self.w).get("targets") or {}).get(self.name) or {}).get("url", "")


class Local(Target):
    name = "local"

    @property
    def port(self) -> int:
        t = (load(self.w).get("targets") or {}).get("local") or {}
        if not t.get("port"):
            t = save_target(self.w, "local", port=H.free_port())["targets"]["local"]
        return int(t["port"])

    def describe(self) -> str:
        return "this PC: Windows + Docker Desktop, linux/amd64; public link via Cloudflare Quick Tunnel to the entry port"

    async def compose(self, holder, *args, timeout=600, on_line=None, keep=400):
        (self.w / ".env").touch(exist_ok=True)
        return await H.sh(holder, H.compose_args(self.w, self.pid, *args), self.w, env={"VRSB_PORT": str(self.port)},
                          timeout=timeout, on_line=on_line, keep=keep)

    async def http(self, port, path):
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as c:
                r = await c.get(f"http://127.0.0.1:{port}{path}")
            return r.status_code, (time.time() - t0) * 1000, r.text[:400]
        except httpx.HTTPError as e:
            return None, (time.time() - t0) * 1000, f"{e.__class__.__name__}: {e}"

    async def stats(self):
        code, out = await H.sh(None, [H.docker_exe() or "docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}"], self.w,
                               timeout=60)
        return "\n".join(l for l in out.splitlines() if H.project_name(self.pid) in l)


_REMOTE_OK: set[str] = set()


class Oracle(Target):
    name = "oracle"

    def public_url(self) -> str:
        u = super().public_url()
        if not u and self.pid in (O.state().get("ports") or {}):
            u = "https://" + O.site_host(self.pid)  # развёрнут старой версией — адрес известен по схеме
        return u

    @property
    def port(self) -> int:
        return O.app_port(self.pid)

    def describe(self) -> str:
        s = O.state()
        extra = ""
        try:
            from . import servers as S
            sh = S.get(s.get("hostId") or "").get("shared") or {}
            if sh.get("pg"):
                extra += (" This server runs a SHARED PostgreSQL: do NOT add a postgres service to docker-compose.yml — run `immersa-devops shared-db create` "
                          "(own database + SHARED_DB_* variables), join the external Docker network vrsb-shared and use ${SHARED_DB_URL}.")
            if sh.get("redisOn"):
                extra += " A SHARED Redis runs too: use `immersa-devops shared-redis` and ${SHARED_REDIS_URL} instead of your own Redis."
        except Exception:
            pass
        return (f"Remote server \"{s.get('shape')}\" ({s.get('arch', 'amd64')}), IP {s.get('ip')}, Docker + swap installed by Immersa, "
                f"memory is limited — keep containers lean. Outside HTTPS is handled by the shared Caddy on the server (vrsb-edge) → the project entry port." + extra)

    async def compose(self, holder, *args, timeout=600, on_line=None, keep=400):
        if self.pid not in _REMOTE_OK:  # после переезда в .immersa_cache на сервере может быть старая раскладка
            code, out = await O.ssh(None, f"test -f {O.home()}/apps/{self.pid}/.immersa_cache/deploy/docker-compose.yml && echo ok", timeout=40)
            if "ok" not in out:  # старая раскладка: переносим папку на сервере и докладываем только файлы запуска
                base = f"{O.home()}/apps/{self.pid}"
                await O.ssh(None, f"mkdir -p {base}/.immersa_cache && if [ -d {base}/deploy ] && [ ! -d {base}/.immersa_cache/deploy ]; "
                                  f"then mv {base}/deploy {base}/.immersa_cache/deploy; fi", timeout=60)
                await O.upload_dir(holder, self.w, f"{base}/.immersa_cache/deploy")
            _REMOTE_OK.add(self.pid)
        cmd = O.compose_cmd(self.pid, self.port, *(shlex.quote(a) for a in args))
        if "E2.1.Micro" in (O.state().get("shape") or ""):
            cmd = cmd.replace("COMPOSE_PROGRESS=plain", "COMPOSE_PROGRESS=plain COMPOSE_PARALLEL_LIMIT=1")
        return await O.ssh(holder, cmd + " 2>&1", timeout=timeout, on_line=on_line, keep=keep)

    async def sync(self, holder):
        """The whole project replaces its copy on the server. That copy can be the last one there is (a new PC, a lost folder), so an empty project never replaces it."""
        from services.projects.codemap import count_code
        if not await asyncio.to_thread(count_code, self.p["workDir"]):
            raise O.OracleError(f"The project folder has no code in it: {self.p['workDir']}. Nothing was sent, so the copy on the server stays as it is. Bring the code back first.")
        H.fill_secrets(self.w)
        await O.upload(holder, Path(self.p["workDir"]), self.pid)

    async def http(self, port, path):
        code, out = await O.ssh(None, f"curl -s -m 20 -o /tmp/vrsb-body -w '%{{http_code}} %{{time_total}}' "
                                      f"{shlex.quote(f'http://127.0.0.1:{port}{path}')}; echo; head -c 400 /tmp/vrsb-body", timeout=40)
        first, _, body = out.partition("\n")
        m = re.match(r"(\d{3}) ([\d.]+)", first.strip())
        if not m or m.group(1) == "000":
            return None, 0.0, out[-300:]
        return int(m.group(1)), float(m.group(2)) * 1000, body

    async def http_many(self, port, reqs):
        """Все запросы одним SSH-вызовом (по одному — слишком медленно)."""
        lines = []
        for method, path in reqs:
            body = "" if method == "GET" else " -H 'content-type: application/json' -d '{}'"
            lines.append(f"curl -s -m 15 -o /dev/null -w '%{{http_code}} %{{time_total}}\\n' -X {method}{body} "
                         + shlex.quote(f"http://127.0.0.1:{port}{path}") + " || echo '000 0'")
        code, out = await O.ssh(None, "; ".join(lines), timeout=60 + 16 * len(reqs), keep=2000)
        res = []
        for m in re.finditer(r"^(\d{3}) ([\d.]+)$", out, re.M):
            st = int(m.group(1))
            res.append((st or None, float(m.group(2)) * 1000))
        return (res + [(None, 0.0)] * len(reqs))[:len(reqs)]

    async def stats(self):
        code, out = await O.ssh(None, "free -m | head -3; sudo docker stats --no-stream --format '{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'",
                                timeout=60)
        return "\n".join(l for l in out.splitlines() if H.project_name(self.pid) in l or l.startswith(("Mem", "Swap", " ")))


def target_of(p: dict, name: str) -> Target:
    return Oracle(p) if name == "oracle" else Local(p)


# ---------------- разбор docker ----------------
def parse_json_lines(out: str) -> list[dict]:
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


def published_ports(rows: list[dict]) -> list[int]:
    ports = []
    for r in rows:
        for pub in r.get("Publishers") or []:
            if pub.get("PublishedPort"):
                ports.append(int(pub["PublishedPort"]))
    return sorted(set(ports))


# ---------------- тесты ----------------
PARAM_RE = re.compile(r"\{[^}]+\}|:[A-Za-z_]\w*|<[^>]+>|\[[^\]]+\]")


async def endpoint_checks(t: Target, port: int, endpoints: list[dict]) -> list[dict]:
    """Эндпоинты из архитектуры. Безопасно: GET — все; закрытые (auth) — проверка, что без входа 401/403;
    открытые POST/PUT/PATCH/DELETE не трогаем — могут изменить данные."""
    plan, out = [], []
    for e in endpoints[:60]:
        method = str(e.get("method") or "GET").upper()
        path = "/" + str(e.get("path") or "").strip().lstrip("/")
        if not path or path == "/" and method != "GET":
            continue
        auth, has_param = bool(e.get("auth")), bool(PARAM_RE.search(path))
        name = f"{method} {path}"
        if method != "GET" and not auth:
            continue  # an open write request would change real data: the saved scenarios check it (they clean up), this quick check does not claim anything about it
        plan.append((method, PARAM_RE.sub("1", path), auth, name, has_param))
    if not plan:
        return out
    results = await t.http_many(port, [(m, pth) for m, pth, *_ in plan])
    for (method, _, auth, name, has_param), (st, ms) in zip(plan, results):
        tm = f" in {ms:.0f} ms" if st else ""
        if st is None:
            ok, lvl, det = False, "fail", "no response"
        elif auth:
            if st in (401, 403):
                ok, lvl, det = True, "ok", f"{st}{tm} — protected, refuses without sign-in"
            elif st < 300:
                ok, lvl, det = False, "fail", f"{st}{tm} — RESPONDS WITHOUT SIGN-IN, but should require auth"
            elif st in (404, 405):
                ok, lvl, det = False, "fail", f"{st} — route does not exist on the server"
            elif st == 422:
                ok, lvl, det = False, "warn", f"422{tm} — validation runs before auth (not a bug, but odd)"
            else:
                ok, lvl, det = st < 500, ("warn" if st < 500 else "fail"), f"{st}{tm}"
        else:
            if st < 400:
                ok, lvl, det = True, "ok", f"{st}{tm}"
            elif has_param and st in (400, 404, 422):
                ok, lvl, det = True, "ok", f"{st}{tm} — answers cleanly to an id that may not exist"
            elif st in (401, 403):
                ok, lvl, det = False, "warn", f"{st}{tm} — requires sign-in, but is public in the architecture"
            elif st == 422:
                ok, lvl, det = False, "warn", f"422{tm} — needs query parameters"
            else:
                ok, lvl, det = False, "fail", f"{st}{tm}" + (" — route missing" if st in (404, 405) else "")
        out.append({"name": f"endpoint {name}", "ok": ok, "detail": det, "level": lvl, "ms": round(ms) if st else None})
    times = [c["ms"] for c in out if c.get("ms")]
    if times:
        slow = max(times)
        out.append({"name": "API speed", "ok": slow < 2000, "level": "ok" if slow < 2000 else "warn",
                    "detail": f"average {sum(times) / len(times):.0f} ms, slowest {slow} ms ({len(times)} requests)"})
    return out

async def test(t: Target, public: bool = True, endpoints: list[dict] | None = None, progress=None, scenarios: bool | None = None) -> dict:
    """Полная проверка: контейнеры, порт, HTTP-проверки, ошибки в логах, память, публичный адрес.
    progress(kind, data) — живой прогресс: ("phase", {"text", "total"?}) и ("check", {"i", "check"})."""
    checks: list[dict] = []
    say = progress or (lambda kind, data: None)
    run_scn = public if scenarios is None else scenarios  # the saved scenarios run ONCE per deploy (in the final test), not in every intermediate health check

    def push(c: dict) -> None:
        checks.append(c)
        say("check", {"i": len(checks) - 1, "check": c})

    def add(name, ok, detail="", level="fail"):
        push({"name": name, "ok": bool(ok), "detail": detail, "level": "ok" if ok else level})

    say("phase", {"text": "checking containers…"})
    code, out = await t.compose(None, "ps", "-a", "--format", "json", timeout=90)
    rows = parse_json_lines(out) if code == 0 else []
    if not rows:
        add("containers", False, "not running" + (f": {out[-300:]}" if code else ""))
        return finish(t, checks)
    for r in rows:
        svc, st, health, exit_code = r.get("Service") or r.get("Name"), r.get("State"), r.get("Health") or "", r.get("ExitCode", 0)
        if st == "running" and health in ("", "healthy"):
            add(f"service {svc}", True, "running" + (" · healthy" if health else ""))
        elif st == "running" and health == "starting":
            add(f"service {svc}", False, "still starting (health: starting)", "warn")
        elif st == "exited" and exit_code == 0:
            add(f"service {svc}", True, "one-off job, finished successfully")
        else:
            add(f"service {svc}", False, f"{st}{' · ' + health if health else ''}{f' · exit {exit_code}' if st == 'exited' else ''} — {r.get('Status', '')}")
    ports = published_ports(rows)
    port = t.port if t.port in ports else (ports[0] if ports else None)
    suite = suite_cfg(t.w)
    cfg0 = checks_cfg(t.w)
    total = (len(rows) + 2 + len([c for c in (cfg0.get("checks") or [])[:12] if isinstance(c, dict) and c.get("path")])
             + ((len((endpoints or [])[:60]) + 1) if endpoints else 0) + len((suite.get("tests") or [])[:MAX_TESTS]) + 2
             + (1 if public and t.public_url() else 0))
    say("phase", {"text": "checking the entry port and home page…", "total": total})
    if not ports:
        add("entry port", False, "no port is published — the entry service needs ports: [\"${VRSB_PORT:-18080}:<port>\"]")
    else:
        add("entry port", len(ports) == 1, f"{port}" + ("" if len(ports) == 1 else f" — several are open: {ports}, exactly one is needed"),
            "warn")
    cfg = checks_cfg(t.w)
    paths = [{"name": "home", "path": "/" + str(cfg.get("health") or "/").lstrip("/")}]
    for c in (cfg.get("checks") or [])[:12]:
        if isinstance(c, dict) and c.get("path"):
            paths.append({"name": str(c.get("name") or c["path"]), "path": "/" + str(c["path"]).lstrip("/"), "expect": c.get("expect")})
    if port:
        for c in paths:
            st, ms, body = await t.http(port, c["path"])
            exp = c.get("expect")
            ok = st is not None and (st == exp if isinstance(exp, int) else st < 400)
            add(f"HTTP {c['name']} {c['path']}", ok, f"{st} in {ms:.0f} ms" if st else f"no response: {body[:200]}")
    if port and endpoints:
        say("phase", {"text": f"checking architecture endpoints ({len(endpoints[:60])})…"})
        for c in await endpoint_checks(t, port, endpoints):
            push(c)
    if suite and port and run_scn:
        base = suite_base(t, port)
        if base:
            n = len(tests_for(suite, "public" if t.name == "oracle" else "local"))
            say("phase", {"text": f"scenarios from tests.json: 0/{n}…"})
            done = [0]

            def one(row):
                done[0] += 1
                push(row)
                if done[0] < n:
                    say("phase", {"text": f"scenarios from tests.json: {done[0]}/{n}…"})
            mode = "public" if t.name == "oracle" else "local"
            await run_suite(base, suite, one, mode=mode, settings=test_settings(t.w)[mode], exec_fn=exec_in(t), headers=test_headers(t.w))
        else:
            add("scenarios", False, "no public address for scenario tests", "warn")
    say("phase", {"text": "reading logs…"})
    code, logs = await t.compose(None, "logs", "--no-color", "--tail", "150", timeout=90)
    bad = [l for l in logs.splitlines() if ERR_RE.search(l) and not NOISE_RE.search(l)]
    oom = any(re.search(r"OOMKilled|out of memory|Killed process", l, re.I) for l in bad)
    add("errors in logs", not bad, (f"{len(bad)} lines, e.g.:\n  " + "\n  ".join(b[:220] for b in bad[-4:])) if bad else "clean",
        "fail" if oom else "warn")
    say("phase", {"text": "checking memory…"})
    st = await t.stats()
    if st:
        m = re.search(r"Mem:\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+(\d+)", st)
        low = m and int(m.group(4)) < 80
        add("memory", not low, st.strip()[:600], "warn")
    url = t.public_url()
    if public and url:
        say("phase", {"text": "checking the public address and HTTPS…"})
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
                r = await c.get(url)
            add("public address", r.status_code < 500, f"{url} → {r.status_code} in {(time.time() - t0) * 1000:.0f} ms, HTTPS certificate OK")
        except httpx.ConnectError as e:
            add("public address", False, f"{url} — no connection or no certificate yet: {e}")
        except httpx.HTTPError as e:
            add("public address", False, f"{url} — {e.__class__.__name__}: {e}")
    return finish(t, checks, port)


def finish(t: Target, checks: list[dict], port: int | None = None) -> dict:
    rep = {"ok": all(c["ok"] or c["level"] in ("warn", "skip") for c in checks), "checks": checks, "at": int(time.time() * 1000),
           "port": port, "counts": {k: sum(1 for c in checks if c["level"] == k) for k in ("ok", "warn", "fail", "skip")}}
    save_target(t.w, t.name, lastTest=rep)
    return rep


def report_text(rep: dict) -> str:
    icon = {"ok": "✓", "warn": "⚠", "fail": "✗", "skip": "·"}
    lines = [f"{icon[c['level']]} {c['name']}: {c['detail']}" for c in rep["checks"]]
    n = rep.get("counts") or {}
    head = ("TEST PASSED" if rep["ok"] else "TEST FAILED") + (
        f" · ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · ✗ {n.get('fail', 0)}" + (f" · skipped {n['skip']}" if n.get("skip") else "") if n else "")
    return head + "\n" + "\n".join(lines)


# ---------------- схема сервисов ----------------
async def graph(t: Target) -> dict:
    """Узлы и связи из docker compose config: depends_on, адреса в переменных, reverse_proxy в Caddyfile/nginx."""
    code, out = await t.compose(None, "config", "--format", "json", timeout=90, keep=20000)
    cfg = {}
    if code == 0:  # перед JSON могут быть предупреждения compose — ищем строку, с которой начинается объект
        for m in re.finditer(r"(^|\n)\{", out):
            try:
                cfg = json.loads(out[m.start():].strip())
                break
            except ValueError:
                continue
    if not cfg:
        save(t.w, graphError=out[-500:])
    svcs = cfg.get("services") or {}
    names = list(svcs)
    nodes, edges = [], []
    proxy_text = ""
    for f in list(t.w.glob("Caddyfile*")) + list(t.w.glob("*.conf")) + list(t.w.glob("nginx*")):
        try:
            proxy_text += f.read_text(encoding="utf-8", errors="replace") + "\n"
        except OSError:
            pass
    for n, s in svcs.items():
        ports = [p.get("published") for p in s.get("ports") or [] if isinstance(p, dict) and p.get("published")]
        img = s.get("image") or ("build: " + str((s.get("build") or {}).get("dockerfile", "Dockerfile")).split("/")[-1] if s.get("build") else "")
        nodes.append({"id": n, "image": img, "public": bool(ports), "ports": ports,
                      "volumes": [v.get("source") for v in s.get("volumes") or [] if isinstance(v, dict) and v.get("type") == "volume"]})
        dep = s.get("depends_on") or {}
        for d in (dep if isinstance(dep, (dict, list)) else []):
            edges.append({"from": n, "to": d, "kind": "depends"})
        env = s.get("environment") or {}
        text = " ".join(f"{v}" for v in (env.values() if isinstance(env, dict) else env))
        for other in names:
            if other != n and re.search(rf"(//|@|^|\s|=){re.escape(other)}(:\d+|/|\s|$)", text) and \
                    not any(e["from"] == n and e["to"] == other for e in edges):
                edges.append({"from": n, "to": other, "kind": "env"})
    entry = next((x["id"] for x in nodes if x["public"]), names[0] if names else None)
    for other in names:
        if entry and other != entry and re.search(rf"reverse_proxy[^\n]*\b{re.escape(other)}:\d+|proxy_pass\s+https?://{re.escape(other)}\b", proxy_text):
            edges.append({"from": entry, "to": other, "kind": "proxy"})
    seen, uniq = set(), []
    for e in edges:
        k = (e["from"], e["to"])
        if k not in seen and e["to"] in names:
            seen.add(k)
            uniq.append(e)
    g = {"nodes": nodes, "edges": uniq, "entry": entry}
    save(t.w, graph=g)
    return g


# ---------------- операции для модели ----------------
HELP = """immersa-devops — manage this project's deployment (one command per call).
  Put --local or --server first to pick the machine (this PC / the server), e.g. `immersa-devops --local exec db psql -U app -c "select 1"`.
  Without it the default machine is used; on this PC every command (logs, exec, ps, http, volumes…) runs without asking the user.
  info                 where it deploys, port, architecture, memory, address
  config               validate docker-compose.yml (syntax and variables)
  up [service…]        build and start. On the server: build on this PC → ship images → start → 60 s health check → automatic rollback
  ps                   container status
  logs [service] [--tail N]   logs (120 lines by default)
  restart <service>    restart a service
  exec <service> <command…>   run a command inside a container (e.g. exec api env)
  http <path>          request the site through the entry port (e.g. http /api/health)
  test                 full check: containers, health, endpoints, tests.json scenarios, logs, memory, HTTPS
  suite                only the scenario tests from .immersa_cache/deploy/tests.json
  graph                service map and connections
  search <words…>      find the passages of the project's code/docs that matter (BM25 index, offline) — use it BEFORE reading files one by one
  sweep                delete leftover test data (rows with the tests' unique markers, e.g. "Immersa B <hex>") from the stack's Postgres; runs automatically after every test run
  volumes              data volumes (database, files) of this machine: owner, size, who uses them; shows old data that may belong to this project
  server <command>     FULL ACCESS to the server: runs any shell command there as the deploy user (sudo works), e.g. `immersa-devops server "sudo docker ps"`. Pass the whole command
                       as ONE quoted argument. Every command is written to .immersa_cache/deploy/server-audit.log. The server is shared with other projects: look first (read-only),
                       copy a file before changing it, validate before reloading, never remove what belongs to other projects. HTTPS: the shared Caddy `vrsb-edge` keeps
                       ~/vrsb-edge/Caddyfile and ~/vrsb-edge/sites/<project>.caddy (one file per project); "ambiguous site definition" = two files define the same address
                       (`grep -rn <address> ~/vrsb-edge`), fix = back up, remove the stale file, `sudo docker exec vrsb-edge caddy validate --config /etc/caddy/Caddyfile`, then reload.
  down                 stop and remove containers (data volumes are kept)
  shared-db create     (server only) own database + login for this app in the server's shared Postgres; saves SHARED_DB_* secrets
  shared-db import <old-postgres-service> [db] [user]   copy the app's current Postgres data into that shared database
  shared-redis         (server only) own Redis database number in the shared Redis; saves SHARED_REDIS_* secrets"""


async def oracle_up(p: dict, t: "Target", rest: list[str], holder, on_line, build: bool = True) -> tuple[int, str]:
    """Release on the selected server: snapshot of the running version → upload files → BUILD ON THIS PC → ship changed images
    over SSH → start without building → wait up to 60 s for health → on failure roll back to the previous version."""
    pid = t.pid
    say = lambda m: on_line(m) if on_line else None

    async def asay(m: str) -> None:
        say(m)
    snap = await R.snapshot(pid)
    await t.sync(holder)
    await O.ensure_firewall()
    up = ["up", "-d", "--no-build", "--remove-orphans", *rest]
    if not build:
        say("settings only: no rebuild, containers are recreated from the existing images")
    elif await H.docker_ready():
        say("building the images on this PC…")
        code, out, imgs = await R.local_build(t.w, pid, t.port, holder, on_line)
        if code != 0:
            return code, "✗ local build failed (the running version is untouched)\n" + "\n".join(out.splitlines()[-60:])
        code, out = await R.push_changed(imgs, holder, asay)
        if code != 0:
            return code, "✗ could not deliver the images to the server (the running version is untouched)\n" + out
    else:
        say("Docker Desktop is not running on this PC — building on the server instead (slower)")
        up = ["up", "-d", "--build", "--remove-orphans", *rest]
    code, out = await t.compose(holder, *up, timeout=1500, on_line=on_line)
    why, tail = "", "\n".join(out.splitlines()[-40:])
    if code != 0:
        why = "docker compose failed to start the containers"
    else:
        say("waiting for the containers to become healthy (up to 60 s)…")
        ok, why = await R.wait_healthy(pid, t.port, 60, on_line)
        if ok:
            return 0, "✓ started, all containers are healthy\n" + tail
        tail = (await t.compose(holder, "logs", "--no-color", "--tail", "40", timeout=120))[1][-3000:]
    if snap:
        say("the new version is not healthy — rolling back to the previous one…")
        ok, msg = await R.rollback(pid, t.port, holder)
        return 1, f"✗ {why}\nROLLED BACK to the previous version: {'yes, it is running again' if ok else 'failed: ' + msg}\n\nLogs of the new version:\n{tail}"
    return 1, f"✗ {why}\n(first release: nothing to roll back to)\n\n{tail}"


async def server_shell(w: Path, rest: list[str], holder=None, on_line=None) -> tuple[int, str]:
    """`immersa-devops server <command>`: any command on the registered server. Written to an audit log next to the deploy files."""
    import shlex
    if not rest:
        return 1, "usage: immersa-devops server \"<shell command>\"  (the whole command as ONE quoted argument)"
    if not O.state().get("hostId"):
        return 1, "no server is registered yet: add one in DevOps -> Servers first"
    command = rest[0] if len(rest) == 1 else shlex.join(rest)
    log = Path(w) / "server-audit.log"

    def audit(line: str) -> None:
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
        except OSError:
            pass
    audit("RUN  " + command.replace("\n", " ⏎ ")[:2000])
    code, out = await O.ssh(holder, command, timeout=600, on_line=on_line)
    audit(f"EXIT {code}")
    return code, (out[-12000:] if out.strip() else f"(no output, exit code {code})")


async def op(p: dict, target: str, args: list[str], holder=None, on_line=None) -> tuple[int, str]:
    t = target_of(p, target)
    cmd, rest = (args[0] if args else "help"), args[1:]
    if cmd in ("help", "-h", "--help"):
        return 0, HELP
    if cmd == "server":  # full access to the user's own server, through Immersa's own SSH connection (the one deploys use)
        return await server_shell(t.w, rest, holder, on_line)
    if cmd == "info":
        s = load(t.w)
        return 0, (f"target: {TITLES[t.name]} — {t.describe()}\nentry port on the host: {t.port} (VRSB_PORT)\n"
                   f"folder: {t.w}\nproject code: {Path(p['workDir'])}\npublic address: {t.public_url() or 'not yet'}\n"
                   f"last test: {'passed' if ((s.get('targets') or {}).get(t.name) or {}).get('lastTest', {}).get('ok') else 'none/failed'}")
    if cmd == "config":
        H.fill_secrets(t.w)
        if not (t.w / "docker-compose.yml").is_file():
            return 1, f"there is no docker-compose.yml in {t.w}"
        if t.name == "oracle":  # a check must not replace the project on the server: only the deploy files go there
            await O.upload_dir(holder, t.w, f"{O.home()}/apps/{t.pid}/.immersa_cache/deploy")
        code, out = await t.compose(holder, "config", "--quiet", timeout=120)
        return code, "docker-compose.yml is valid" if code == 0 else out
    if cmd == "up":
        H.fill_secrets(t.w)
        if t.name == "oracle":
            return await oracle_up(p, t, rest, holder, on_line)
        code, out = await t.compose(holder, "up", "-d", "--build", "--remove-orphans", *rest, timeout=2400, on_line=on_line)
        return code, ("✓ started\n" if code == 0 else "✗ failed to start\n") + "\n".join(out.splitlines()[-80:])
    if cmd == "volumes":
        from . import volumes as V
        from shared.client import call
        lst = await call("projects", "GET", "/projects")
        rows = lst.get("projects", lst) if isinstance(lst, dict) else lst
        return 0, V.table(await V.listing(p, t.name, rows))
    if cmd == "search" and rest:  # retrieval over the project's code and docs: better than opening files one by one
        from . import rag as RAG
        res = await asyncio.to_thread(RAG.snippets, p.get("workDir"), " ".join(rest), 6, 7000)
        return 0, res or "nothing relevant found — try other words (names of functions, files, routes, fields)"
    if cmd == "sweep":  # remove leftover test data (rows that carry the tests' own {{rand}} markers) from the Postgres of this stack
        from . import testdata as TD
        ex = exec_in(t)
        sw = await TD.sweep(ex, await ex.services(), suite_cfg(t.w))
        return 0, (f"removed {sw['removed']} row(s) from: {', '.join(sw['tables'])}" if sw["removed"] else "no leftover test data found") + (f"\n{sw['note']}" if sw["note"] else "")
    if cmd == "ps":
        return await t.compose(holder, "ps", "-a", timeout=90)
    if cmd == "logs":
        tail = "120"
        if "--tail" in rest:
            i = rest.index("--tail")
            tail = rest[i + 1] if i + 1 < len(rest) and rest[i + 1].isdigit() else tail
            rest = rest[:i] + rest[i + 2:]
        code, out = await t.compose(holder, "logs", "--no-color", "--tail", tail, *rest[:1], timeout=120)
        return code, out[-12000:]
    if cmd == "restart" and rest:
        return await t.compose(holder, "restart", rest[0], timeout=300)
    if cmd == "exec" and len(rest) >= 2:
        code, out = await t.compose(holder, "exec", "-T", rest[0], "sh", "-c", " ".join(rest[1:]), timeout=300)
        return code, out[-8000:]
    if cmd == "http" and rest:
        rows = parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
        ports = published_ports(rows)
        port = t.port if t.port in ports else (ports[0] if ports else t.port)
        st, ms, body = await t.http(port, "/" + rest[0].lstrip("/"))
        return (0 if st and st < 500 else 1), (f"{st} in {ms:.0f} ms\n{body}" if st else f"no response: {body}")
    if cmd == "test":
        rep = await test(t, endpoints=(p.get("board") or {}).get("endpoints") or [])
        return (0 if rep["ok"] else 1), report_text(rep)
    if cmd == "suite":
        suite = suite_cfg(t.w)
        if not suite:
            return 1, ".immersa_cache/deploy/tests.json is missing or malformed.\n" + TESTS_HELP
        rows = parse_json_lines((await t.compose(None, "ps", "-a", "--format", "json", timeout=90))[1])
        ports = published_ports(rows)
        base = suite_base(t, t.port if t.port in ports else (ports[0] if ports else None))
        if not base:
            return 1, "the site is not running or has no public address"
        mode = "public" if t.name == "oracle" else "local"
        full = "--all" in rest
        only = rest[rest.index("--only") + 1].lower() if "--only" in rest and rest.index("--only") + 1 < len(rest) else ""
        if only:  # re-run just the tests whose name contains the text (the shared setup still runs)
            suite = {**suite, "tests": [x for x in suite["tests"] if only in str(x.get("name", "")).lower()]}
        res = await run_suite(base, suite, mode=mode, settings=test_settings(t.w)[mode], exec_fn=exec_in(t), headers=test_headers(t.w))
        ran = [r for r in res if not r.get("skipped") and not r.get("na")]
        good = sum(1 for r in ran if r["ok"])
        g = Q.gate(suite_cfg(t.w), known_endpoints(t.w, (p.get("board") or {}).get("endpoints")), t.w)
        cv = g["coverage"]
        head = (f"scenarios: {good}/{len(ran)} passed (mode {mode}, base {base})\nfunctional coverage: {cv['pct']}% ({cv['covered']}/{cv['total']} endpoints with a successful request; "
                f"minimum {cv['target']}%), findings: {g['bad']} serious, {g['weak']} weak")
        if full:
            body = "\n".join(("– " if r.get("skipped") or r.get("na") else "✓ " if r["ok"] else "✗ ") + r["name"][10:] + ": " + r["detail"] for r in res)
        else:  # short by default: only what needs attention (every extra line is paid for again on each following step)
            body = "\n".join(("– " if r.get("skipped") else "✗ ") + r["name"][10:] + ": " + "\n    ".join(r["detail"].splitlines()[:3])
                             for r in res if r.get("skipped") or not r["ok"])
            todo_ = Q.todo_text(g) if not only else ""
            body += ("\n" + todo_ if todo_ else "") + "\n(passed tests are not listed; --all lists everything, --only <text> re-runs tests whose name contains the text)"
        return (0 if good == len(ran) else 1), head + "\n" + body
    if cmd == "graph":
        g = await graph(t)
        if not g["nodes"]:
            return 1, "could not read the service map from docker compose config:\n" + (load(t.w).get("graphError") or "")
        return 0, "\n".join([f"entry: {g['entry']}"] + [f"{n['id']}: {n['image']}{' · published ' + str(n['ports']) if n['ports'] else ''}" for n in g["nodes"]]
                            + [f"{e['from']} → {e['to']} ({e['kind']})" for e in g["edges"]])
    if cmd == "down":
        return await t.compose(holder, "down", timeout=300)
    if cmd in ("shared-db", "shared-redis"):
        return await shared_op(p, t, cmd, rest)
    return 2, "Unknown command.\n" + HELP


async def shared_op(p: dict, t: Target, cmd: str, rest: list[str]) -> tuple[int, str]:
    """Shared Postgres / Redis of the server (see optimize.py). Only on the server target; values go to the secret store, never to the output."""
    from . import optimize as OP
    from . import servers as S
    if t.name != "oracle" or not O.state().get("hostId"):
        return 1, "shared services exist only on the server target"
    try:
        s = S.get(O.state()["hostId"])
        wd = p["workDir"]
        if cmd == "shared-redis":
            await OP.ensure_redis(s)
            r = await OP.redis_assign(s, p["id"], t.w, wd)
            return 0, f"Redis database {r['db']} on the shared Redis. Variables saved (values hidden): {', '.join(r['names'])}"
        if rest[:1] == ["create"]:
            await OP.ensure_pg(s)
            r = await OP.db_create(s, p["id"], t.w, wd)
            return 0, f"Database “{r['database']}” is ready in the shared Postgres (host {OP.PG}, network {OP.NET}). Variables saved (values hidden): {', '.join(r['names'])}"
        if rest[:1] == ["import"] and len(rest) >= 2:
            return 0, await OP.db_import(s, p["id"], rest[1], *(rest[2:4]))
        return 2, "usage: shared-db create | shared-db import <old-postgres-service> [database] [user] | shared-redis"
    except (OP.OptError, S.ServerError) as e:
        return 1, "✗ " + str(e)


def tool_env(pid: str, target: str) -> dict:
    """Окружение для Claude: команда immersa-devops в PATH и длинные таймауты Bash (сборка бывает долгой)."""
    import os
    return {"PATH": str(TOOLS_DIR) + os.pathsep + os.environ.get("PATH", ""), "IMMERSA_PID": pid, "IMMERSA_TARGET": target,
            "IMMERSA_PY": sys.executable.replace("\\", "/"), "IMMERSA_AGENT": "http://127.0.0.1:8102",
            "BASH_DEFAULT_TIMEOUT_MS": "2400000", "BASH_MAX_TIMEOUT_MS": "3600000"}


# ---------------- DEVOPS.md в проекте ----------------
AUTO_A, AUTO_B = "<!-- AUTO:START -->", "<!-- AUTO:END -->"


def ensure_docs(p: dict, w: Path) -> Path:
    f = w / "DEVOPS.md"
    if not f.exists():
        f.write_text(f"""# DevOps — {p['title']}

This folder is maintained by Immersa. The “auto” block below is rewritten after every deploy;
the “Notes” section is written by Claude and you — it is never overwritten.

{AUTO_A}
_not deployed yet_
{AUTO_B}

## Notes

_Empty for now — Claude fills this in on the first deploy._
""", encoding="utf-8")
    return f


def _fmt_time(ms) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime((ms or 0) / 1000)) if ms else "—"


def write_docs(p: dict, w: Path) -> None:
    f = ensure_docs(p, w)
    s = load(w)
    g = s.get("graph") or {}
    targets = s.get("targets") or {}
    L = ["## Where it runs", "", "| Server | Address | Last test | Updated |", "|---|---|---|---|"]
    for name, t in targets.items():
        lt = t.get("lastTest") or {}
        where = t.get("url") or (f"http://localhost:{t.get('port')}" if name == "local" and t.get("port") else "—")
        srv = TITLES.get(name, name) + (f" · {t.get('server')}" if t.get("server") else "")
        L.append(f"| {srv} | {where} | {'✓ passed' if lt.get('ok') else ('✗ failed' if lt else '—')} | {_fmt_time(t.get('deployedAt'))} |")
    if not targets:
        L.append("| — | — | — | — |")
    L += ["", "## Services and connections", ""]
    if g.get("nodes"):
        L += ["| Service | Image / build | Published | Volumes |", "|---|---|---|---|"]
        for n in g["nodes"]:
            L.append(f"| {n['id']}{' (entry)' if n['id'] == g.get('entry') else ''} | {n.get('image') or '—'} | "
                     f"{', '.join(map(str, n.get('ports') or [])) or '—'} | {', '.join(filter(None, n.get('volumes') or [])) or '—'} |")
        L += ["", "```mermaid", "flowchart LR", "  internet((Internet)) --> edge[HTTPS / tunnel]", f"  edge --> {g.get('entry')}"]
        L += [f"  {e['from']} -->|{e['kind']}| {e['to']}" for e in g.get("edges") or []]
        L += ["```"]
    else:
        L.append("_the map appears after the first deploy_")
    env_names = []
    try:
        env_names = [l.split("=", 1)[0].strip() for l in (w / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#")]
    except OSError:
        pass
    L += ["", "## Environment variables", "",
          "Values live in `.immersa_cache/deploy/.env` (never committed to git; generated secrets are in `.immersa_cache/deploy/secrets.json`).", ""]
    L.append(", ".join(f"`{n}`" for n in env_names) if env_names else "_none_")
    L += ["", "## How to manage it", "",
          "- In Immersa: DevOps world → Hosting (deploy / update / stop), Tests and Servers (what runs where).",
          "- Claude manages it with the `immersa-devops` command (up, ps, logs, restart, exec, http, test, suite, graph, down).",
          f"- Manually on the PC, from `.immersa_cache/deploy`: `docker compose -p {H.project_name(p['id'])} --env-file .env up -d --build`",
          f"- On the server: `ssh {O.user()}@<ip>`, folder `~/apps/{p['id']}/.immersa_cache/deploy`, same commands with `sudo`.", ""]
    for name, t in targets.items():
        lt = t.get("lastTest")
        if lt:
            L += [f"## Last test — {TITLES.get(name, name)} ({_fmt_time(lt.get('at'))})", "", "```", report_text(lt), "```", ""]
    auto = "\n".join(L).rstrip()
    text = f.read_text(encoding="utf-8", errors="replace")
    if AUTO_A in text and AUTO_B in text:
        text = text[:text.index(AUTO_A) + len(AUTO_A)] + "\n" + auto + "\n" + text[text.index(AUTO_B):]
    else:
        text = text.rstrip() + f"\n\n{AUTO_A}\n{auto}\n{AUTO_B}\n"
    f.write_text(text, encoding="utf-8")


# ---------------- меню «Серверы» ----------------
_srv_cache: tuple[float, dict] | None = None


def _labels(s: str) -> dict:
    out = {}
    for part in (s or "").split(","):
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def _containers(out: str) -> list[dict]:
    rows = []
    for r in parse_json_lines(out):
        lab = r.get("Labels") if isinstance(r.get("Labels"), dict) else _labels(r.get("Labels", ""))
        status = r.get("Status") or ""
        health = "healthy" if "(healthy)" in status else "unhealthy" if "(unhealthy)" in status else "starting" if "starting" in status else ""
        rows.append({"name": r.get("Names") or r.get("Name"), "project": lab.get("com.docker.compose.project", ""),
                     "service": lab.get("com.docker.compose.service", ""), "state": r.get("State", ""), "health": health,
                     "status": status, "ports": r.get("Ports", "")})
    return rows


async def servers(projects: list[dict]) -> dict:
    """Что где запущено и как связано: этот ПК и выбранный сервер, проекты на них, живые статусы контейнеров."""
    global _srv_cache
    if _srv_cache and time.time() - _srv_cache[0] < 8:
        return _srv_cache[1]
    deployed = []
    for pp in projects:
        w = Path(pp.get("workDir") or "") / ".immersa_cache" / "deploy"
        if (w / "devops.json").exists():
            deployed.append((pp, w, load(w)))
    # этот ПК
    online = await H.docker_ready()
    local_rows = []
    if online:
        code, out = await H.sh(None, [H.docker_exe() or "docker", "ps", "-a", "--format", "json"], ROOT, timeout=30)
        local_rows = _containers(out) if code == 0 else []
    res = [{"id": "local", "title": "This PC", "kind": "pc", "online": online,
            "detail": "Docker Desktop" + ("" if online else " is not running"), "edge": "Cloudflare Quick Tunnel", "projects": []}]
    # выбранный сервер
    st = O.state()
    ora_rows, ora_mem, ora_online = [], "", False
    if st.get("ip"):
        code, out = await O.ssh(None, "sudo docker ps -a --format json; echo ===MEM===; free -m | head -2", timeout=25)
        ora_online = code == 0
        part, _, mem = out.partition("===MEM===")
        ora_rows = _containers(part) if ora_online else []
        m = re.search(r"Mem:\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+\d+\s+(\d+)", mem)
        ora_mem = f"memory {m.group(2)}/{m.group(1)} MB, {m.group(3)} MB free" if m else ""
        edge = next((r for r in ora_rows if r["name"] == "vrsb-edge"), None)
        res.append({"id": "oracle", "title": st.get("shape") or "Your server", "kind": "vm", "online": ora_online,
                    "detail": " · ".join(filter(None, [st.get("shape"), st.get("region"), st.get("ip"), ora_mem])) if ora_online
                    else f"{st.get('shape')} · {st.get('ip')} — not answering over SSH",
                    "edge": "Caddy HTTPS (vrsb-edge)" + ("" if not edge else f" · {edge['state']}"), "projects": []})
    for pp, w, s in deployed:
        for srv in res:
            tgt = (s.get("targets") or {}).get(srv["id"])
            if not tgt:
                continue
            rows = local_rows if srv["id"] == "local" else ora_rows
            name = H.project_name(pp["id"])
            cont = [r for r in rows if r["project"] == name]
            alive = bool(cont) and all(r["state"] == "running" for r in cont if r["state"] != "exited")
            url = tgt.get("url", "") or (target_of(pp, "oracle").public_url() if srv["id"] == "oracle" else "")
            if srv["id"] == "local" and url and not H.tunnel_pid(w):
                url = ""
            srv["projects"].append({"pid": pp["id"], "title": pp.get("title"), "url": url,
                                    "local": f"http://localhost:{tgt.get('port')}" if srv["id"] == "local" and tgt.get("port") else "",
                                    "running": alive, "graph": s.get("graph") or {}, "containers": cont,
                                    "test": tgt.get("lastTest") or {},
                                    "deployedAt": tgt.get("deployedAt"), "docs": str(w / "DEVOPS.md")})
    data = {"servers": res, "at": int(time.time() * 1000)}
    _srv_cache = (time.time(), data)
    return data


# ---------------- сценарные тесты (пишет Claude, запускаются без него) ----------------
SUITE_FILE = "tests.json"
VAR_RE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def expand_each(tests: list) -> list:
    """A test with "each": [{...row...}, ...] becomes one test per row: every {{key}} of the row is filled into the whole test (name, covers, steps).
    One compact entry replaces dozens of copies (e.g. "401 without a token" for every private endpoint) - far fewer tokens for Claude to write."""
    out = []
    for tc in tests:
        rows = tc.get("each") if isinstance(tc, dict) else None
        if not isinstance(rows, list) or not rows:
            out.append(tc)
            continue
        base = {k: v for k, v in tc.items() if k != "each"}
        for row in rows:
            if isinstance(row, dict):
                out.append(_sub(base, {str(k): v for k, v in row.items()}))
    return out


def suite_cfg(w: Path) -> dict:
    try:
        s = json.loads((w / SUITE_FILE).read_text(encoding="utf-8"))
        if not (isinstance(s, dict) and isinstance(s.get("tests"), list)):
            return {}
        s["tests"] = expand_each(s["tests"])
        try:  # tests Immersa generates itself from the saved OpenAPI contract (see auto_tests); "auto": false in tests.json switches them off
            spec = json.loads((w / AUTO_FILE).read_text(encoding="utf-8")) if s.get("auto", True) else None
            if spec:
                have = {str(t.get("name")) for t in s["tests"]}
                s["tests"] = s["tests"] + [t for t in auto_tests(spec, s.get("setup")) if t["name"] not in have]
        except (OSError, ValueError):
            pass
        return s
    except (OSError, ValueError):
        return {}


def _norm_ep(method: str, path: str) -> str:
    segs = ["*" if (x.startswith((":", "{", "[", "<")) or "{{" in x) else x.lower() for x in str(path).split("?")[0].strip("/").split("/") if x]
    return f"{str(method).upper()} /{'/'.join(segs)}"


def known_endpoints(w: Path, endpoints: list[dict] | None = None) -> list[dict]:
    """Everything the app can do over HTTP: the contract of the running site (when it has one) plus the endpoints of the architecture."""
    try:
        spec = json.loads((w / AUTO_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        spec = None
    out, seen = [], set()
    for e in [*Q.spec_endpoints(spec if isinstance(spec, dict) else None), *(endpoints or [])]:
        k = Q.key_of(e.get("method"), e.get("path") or "/")
        if e.get("path") and k not in seen:
            seen.add(k)
            out.append(e)
    return out


def suite_info(w: Path, endpoints: list[dict] | None = None) -> dict:
    s = suite_cfg(w)
    f = w / SUITE_FILE
    tests = s.get("tests") or []
    groups: dict[str, int] = {}
    for x in tests:
        g = str(x.get("group") or "other")
        groups[g] = groups.get(g, 0) + 1
    out = {"count": len(tests), "names": [str(x.get("name", "")) for x in tests][:MAX_TESTS], "groups": [str(x.get("group") or "other") for x in tests][:MAX_TESTS],
           "byGroup": groups, "at": int(f.stat().st_mtime * 1000) if f.exists() else None}
    if s.get("setup"):
        out["names"] = ["setup: shared test account (created once for all tests)"] + out["names"]
        out["groups"] = ["setup"] + out["groups"]
        if s.get("teardown"):
            out["names"].append("teardown: remove the shared test account")
            out["groups"].append("setup")
    eps = known_endpoints(w, endpoints)
    if tests:
        g = Q.gate(s, eps, w)
        out["quality"] = {k: g[k] for k in ("ok", "bad", "weak", "findings", "parity")}
        if eps:
            out["coverage"] = g["coverage"]
    return out


def _sub(v, env: dict):
    if isinstance(v, str):
        full = VAR_RE.fullmatch(v.strip())
        if full and full.group(1) in env and not isinstance(env[full.group(1)], str):
            return env[full.group(1)]  # «{{id}}» целиком — подставляем число/объект как есть
        return VAR_RE.sub(lambda m: str(env.get(m.group(1), m.group(0))), v)
    if isinstance(v, list):
        return [_sub(x, env) for x in v]
    if isinstance(v, dict):
        return {k: _sub(x, env) for k, x in v.items()}
    return v


def _dig(obj, path: str):
    for part in str(path).split("."):
        if isinstance(obj, list) and part.isdigit():
            obj = obj[int(part)] if int(part) < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(part)
        else:
            return None
    return obj


TEST_DEFAULTS = {"preDeploy": True, "local": {"mutate": True, "cleanup": True}, "public": {"mutate": True, "cleanup": True}}


def test_settings(w: Path) -> dict:
    """How the saved tests behave. local = on this PC in Docker (a throwaway copy: data may be created and left), public = the real site
    (data may be created, and removed again by the tests' own cleanup steps). Stored per project; the Tests panel edits it."""
    cur = load(w).get("testSettings") or {}
    out = {"preDeploy": bool(cur.get("preDeploy", TEST_DEFAULTS["preDeploy"]))}
    for m in ("local", "public"):
        out[m] = {k: bool((cur.get(m) or {}).get(k, v)) for k, v in TEST_DEFAULTS[m].items()}
    out["local"]["mutate"] = True  # nothing is skipped on this PC (an old project may still have the switch off)
    return out


def not_checked_row(name: str, why: str, mutates: bool = False, tc: dict | None = None) -> dict:
    """A test that may not run here (test data is switched off, nothing would remove it from the real site). There are no skipped tests: what was not checked
    is not green, it is shown as a problem together with what to do about it."""
    return {**_blocked_row(name, why, mutates, tc), "detail": "not checked: " + why}


def _blocked_row(name: str, why: str, mutates: bool = False, tc: dict | None = None) -> dict:
    """A test that could not run because a step it depends on failed (the sign-up, the shared account, a cleanup). It is NOT skipped: it counts as failed,
    and the Tests tab lists it under "Blocked", so a broken first step can never make a suite look green."""
    return {"name": f"scenario: {name}", "ok": False, "detail": "blocked: " + why, "level": "fail", "mutates": mutates, "skipped": False, "blocked": True, "cleanup": "",
            "group": str((tc or {}).get("group") or ""), "covers": list((tc or {}).get("covers") or [])[:12], "ms": 0}


def _unresolved(v) -> bool:
    return bool(VAR_RE.search(json.dumps(v, ensure_ascii=False)))


async def _steps(c: httpx.AsyncClient, steps: list, env: dict, lines: list[str], cleanup: bool = False, exec_fn=None) -> tuple[bool, str]:
    """Run request steps one after another; returns (ok, why-not). In cleanup mode a step whose variables were never filled in
    (the test stopped before the sign-up) is skipped, and `exec` steps (a command inside a service) are allowed."""
    for st in steps:
        st = _sub(st, env)
        if cleanup and _unresolved(st):
            continue
        if cleanup and isinstance(st.get("exec"), dict):
            if not exec_fn:
                return False, "exec step: no running service to run it in"
            x = st["exec"]
            code, out = await exec_fn(str(x.get("service") or ""), str(x.get("command") or ""))
            lines.append(f"exec {x.get('service')} → {'ok' if code == 0 else 'exit ' + str(code)}")
            if code != 0:
                return False, f"exec in {x.get('service')} failed: {str(out).strip()[-160:]}"
            continue
        method = str(st.get("method") or "GET").upper()
        path = "/" + str(st.get("path") or "/").lstrip("/")
        headers = dict(st.get("headers") or {})
        if st.get("auth"):
            headers["Authorization"] = str(st["auth"])
        s0 = time.time()
        try:
            r = await c.request(method, path, params=st.get("query") or None, headers=headers,
                                json=st.get("json") if "json" in st else None, data=st.get("form") if "form" in st else None,
                                content=str(st["body"]).encode() if "body" in st else None)
        except httpx.HTTPError as e:
            return False, f"{method} {path}: no response ({e.__class__.__name__})"
        ms = (time.time() - s0) * 1000
        exp = st.get("expect", 200)
        exp_list = exp if isinstance(exp, list) else [exp]
        line = f"{method} {path} → {r.status_code} ({ms:.0f} ms)"
        lines.append(line)
        try:
            body = r.json()
        except ValueError:
            body = None
        if r.status_code not in [int(x) for x in exp_list if str(x).isdigit()]:
            return False, f"{line}, expected {exp}: {r.text[:160]}"
        if st.get("contains") and str(st["contains"]) not in r.text:
            return False, f"{line}: response does not contain “{st['contains']}”"
        nc = st.get("notContains")
        for x in ([nc] if isinstance(nc, str) else (nc or [])):
            if str(x).lower() in r.text.lower():
                return False, f"{line}: the response must not contain “{x}”"
        for hn, hv in (st.get("expectHeader") or {}).items():
            got = r.headers.get(hn)
            if hv == "absent":
                if got is not None:
                    return False, f"{line}: header {hn} must be absent, got {got!r}"
            elif got is None or str(hv).lower() not in got.lower():
                return False, f"{line}: header {hn} = {got!r}, expected it to contain {hv!r}"
        for k, ty in (st.get("types") or {}).items():
            v = _dig(body, k)
            ok_ty = {"str": isinstance(v, str), "int": isinstance(v, int) and not isinstance(v, bool), "num": isinstance(v, (int, float)) and not isinstance(v, bool),
                     "bool": isinstance(v, bool), "list": isinstance(v, list), "dict": isinstance(v, dict), "null": v is None, "exists": v is not None}.get(str(ty))
            if ok_ty is None:
                return False, f"{line}: unknown type “{ty}” for {k} (use str, int, num, bool, list, dict, null, exists)"
            if not ok_ty:
                return False, f"{line}: {k} is {type(v).__name__} ({str(v)[:40]!r}), expected {ty}"
        bad = next(((k, v) for k, v in (st.get("check") or {}).items()
                    if (v == "exists" and _dig(body, k) is None) or (v != "exists" and str(_dig(body, k)) != str(v))), None)
        if bad:
            return False, f"{line}: {bad[0]} = {_dig(body, bad[0])!r}, expected {bad[1]!r}"
        if st.get("maxMs") and ms > float(st["maxMs"]):
            return False, f"{line}: slower than {st['maxMs']} ms"
        for var, pth in (st.get("save") or {}).items():
            val = r.headers.get(pth[7:]) if str(pth).startswith("header:") else _dig(body, pth)
            if val is None:
                return False, f"{line}: could not find “{pth}” in the response to save as {var}"
            env[var] = val
    return True, ""


TEST_HEADER = "X-Immersa-Test"


def test_token(w: Path) -> str:
    """One secret per project. Immersa sends it in the X-Immersa-Test header with every test request, and the project's rate limiter skips
    requests that carry it (the app reads the same value from the IMMERSA_TEST_TOKEN env variable). It is stored in deploy/.env, so a deploy
    uploads it to the server as well. Created once, never changes."""
    import secrets as _sec
    from . import secrets_store as SS
    f = w / "test-token.txt"
    try:
        tok = f.read_text(encoding="utf-8").strip()
    except OSError:
        tok = ""
    if not tok:
        tok = _sec.token_urlsafe(24)
        w.mkdir(parents=True, exist_ok=True)
        f.write_text(tok + "\n", encoding="utf-8")
    try:
        SS._set_lines(w / ".env", {"IMMERSA_TEST_TOKEN": tok})
        SS.ensure_gitignore(w.parent.parent, w) if (w.parent.parent / ".immersa_cache").is_dir() else None
        (w / ".gitignore").touch(exist_ok=True)
        g = (w / ".gitignore").read_text(encoding="utf-8", errors="replace")
        if "test-token.txt" not in g:
            (w / ".gitignore").write_text(g.rstrip("\n") + "\ntest-token.txt\n", encoding="utf-8")
    except Exception:
        pass
    return tok


def ignored_set(w: Path) -> set:
    """Tests the user chose to ignore (they still run, a failure is shown but does not stop a deploy)."""
    return {str(x) for x in (load(w).get("ignoredTests") or [])}


def set_ignored(w: Path, names: list[str], on: bool) -> list[str]:
    cur = [x for x in (load(w).get("ignoredTests") or []) if isinstance(x, str)]
    for n in names:
        n = str(n)
        if on and n not in cur:
            cur.append(n)
        if not on and n in cur:
            cur.remove(n)
    save(w, ignoredTests=cur)
    return cur


async def openapi_spec(base: str, headers: dict | None = None) -> dict | None:
    try:
        async with httpx.AsyncClient(base_url=base, timeout=15, trust_env=False, headers=headers) as c:
            r = await c.get("/openapi.json")
        spec = r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return spec if isinstance(spec, dict) and isinstance(spec.get("paths"), dict) else None


async def openapi_digest(base: str, headers: dict | None = None, limit: int = 14000, spec: dict | None = None) -> str:
    """Compact text of the site's /openapi.json (method, path, auth, parameters, body fields, status codes). Claude gets it in the prompt instead of
    spending tool turns to fetch and read the schema itself."""
    spec = spec or await openapi_spec(base, headers)
    if not spec:
        return ""
    comps = (spec.get("components") or {}).get("schemas") or {}

    def ref(s):
        if isinstance(s, dict) and "$ref" in s:
            return comps.get(str(s["$ref"]).rsplit("/", 1)[-1]) or {}
        return s if isinstance(s, dict) else {}

    def fields(s):
        s = ref(s)
        req = set(s.get("required") or [])
        out = []
        for k, v in (s.get("properties") or {}).items():
            v = ref(v) or v
            ty = v.get("type") or ("enum" if v.get("enum") else "obj")
            extra = "".join([f" {x}={v[x]}" for x in ("minLength", "maxLength", "minimum", "maximum", "format") if x in v] + ([f" enum={v['enum'][:6]}"] if v.get("enum") else []))
            out.append(f"{k}{'*' if k in req else ''}:{ty}{extra}")
        return ", ".join(out[:14])
    lines = []
    for path, ops in spec["paths"].items():
        for m, o in (ops or {}).items():
            if m.lower() not in ("get", "post", "put", "patch", "delete") or not isinstance(o, dict):
                continue
            ps = ", ".join(f"{x.get('name')}{'*' if x.get('required') else ''}({x.get('in')})" for x in (o.get("parameters") or []) if isinstance(x, dict))
            body = ""
            rb = (((o.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
            if rb:
                body = fields(rb)
            codes = ",".join(sorted(str(k) for k in (o.get("responses") or {}))[:6])
            auth = " AUTH" if o.get("security") else ""
            lines.append(f"{m.upper()} {path}{auth}" + (f" | params: {ps}" if ps else "") + (f" | body: {body}" if body else "") + f" | {codes}")
    txt = "\n".join(lines)
    return txt[:limit] + ("\n…(cut)" if len(txt) > limit else "")


SKIP_DIRS = {".git", "node_modules", ".immersa_cache", ".immersa", "__pycache__", "venv", ".venv", "dist", "build", ".next", "coverage", "data", "uploads"}
CODE_EXTS = (".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rb", ".php", ".java", ".cs", ".kt", ".rs", ".sql", ".yml", ".yaml", ".env.example")


def changed_files(root: str, since_ms: int | None, limit: int = 40) -> list[str]:
    """Code files of the project changed after the saved tests were written (newest first): what the tests may not know about yet."""
    import os
    if not since_ms or not root:
        return []
    found: list[tuple[float, str]] = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
        for f in files:
            if not f.endswith(CODE_EXTS):
                continue
            fp = os.path.join(d, f)
            try:
                m = os.path.getmtime(fp)
            except OSError:
                continue
            if m * 1000 > since_ms + 2000:  # +2 s: the file the tests were written together with is not "new"
                found.append((m, os.path.relpath(fp, root).replace("\\", "/")))
    return [r for _, r in sorted(found, reverse=True)[:limit]]


def code_snippets(root: str, endpoints: list[str], limit: int = 12000) -> str:
    """The code that handles the given endpoints ("GET /api/items/{id}"): file + the lines around where the path is declared. Put into the fix prompt, so
    Claude does not need a dozen search/read turns (each turn pays for the whole context again)."""
    import os
    exts = (".py", ".js", ".ts", ".go", ".rb", ".php", ".java", ".cs", ".kt")
    skip = {"node_modules", ".git", ".immersa_cache", "__pycache__", "dist", "build", ".venv", "venv", "tests", "test"}
    want = []
    for e in endpoints:
        pth = str(e).split(" ", 1)[-1].split("?")[0].rstrip("/")
        segs = [x for x in pth.split("/") if x and not x.startswith(("{", ":", "<"))]
        if segs:
            want.append(("/" + "/".join(segs[-2:]) if len(segs) > 1 else "/" + segs[-1], str(e)))
    seen, out, total = set(), [], 0
    for dp, dn, fn_ in os.walk(root):
        dn[:] = [x for x in dn if x not in skip]
        for f in fn_:
            if not f.endswith(exts):
                continue
            fp = os.path.join(dp, f)
            try:
                if os.path.getsize(fp) > 200_000:
                    continue
                lines = Path(fp).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for needle, e in want:
                hits = [i for i, l in enumerate(lines) if needle.strip("/").split("/")[-1] in l and ("/" in l) and any(k in l for k in ("route", "get(", "post(", "put(", "patch(", "delete(", "@", "router", "app."))]
                if not hits or (fp, e) in seen:
                    continue
                seen.add((fp, e))
                i = hits[0]
                chunk = "\n".join(lines[max(0, i - 3):i + 45])
                block = f"--- {os.path.relpath(fp, root)} (around {e}, line {i + 1}) ---\n{chunk}\n"
                if total + len(block) > limit:
                    return "\n".join(out)
                out.append(block)
                total += len(block)
    return "\n".join(out)


def _sample(spec: dict, sch, name: str = "", depth: int = 0):
    """A plausible value for a schema, for the generated test skeleton ({{rand}} keeps it unique)."""
    s = _schema_of(spec, sch)
    n = name.lower()
    if s.get("enum"):
        return s["enum"][0]
    ty = s.get("type")
    if "email" in n or s.get("format") == "email":
        return "{{email}}"
    if "password" in n:
        return "{{password}}"
    if ty == "integer":
        return max(int(s.get("minimum", 1) or 1), 1)
    if ty == "number":
        return 1.5
    if ty == "boolean":
        return True
    if ty == "array":
        return [] if depth > 1 else ([_sample(spec, s.get("items"), name, depth + 1)] if s.get("items") and s.get("minItems") else [])
    if ty == "object" or s.get("properties"):
        if depth > 2:
            return {}
        req = set(s.get("required") or [])
        return {k: _sample(spec, v, k, depth + 1) for k, v in (s.get("properties") or {}).items() if k in req}
    f = s.get("format")
    if f == "uuid":
        return "00000000-0000-0000-0000-000000000000"
    if f == "date-time":
        return "2031-01-01T10:00:00Z"
    if f == "date":
        return "2031-01-01"
    v = f"t-{{{{rand}}}}-{name or 'x'}"[: int(s.get("maxLength") or 60)]
    return v + "x" * max(0, int(s.get("minLength") or 0) - len(v))


def skeleton_suite(spec: dict) -> dict:
    """A first tests.json that Immersa writes itself from the OpenAPI contract: the shared account (setup/teardown) and one working request per endpoint
    (create -> read -> delete for resources). Claude only has to run it, correct what the real API does differently and add the scenarios that need thinking."""
    paths = spec.get("paths") or {}

    def op(path, m):
        o = (paths.get(path) or {}).get(m)
        return o if isinstance(o, dict) else None

    def body_of(o):
        return (((o.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
    reg = next((pt for pt in paths if re.search(r"register|sign-?up", pt, re.I) and op(pt, "post")), None) or \
        next((pt for pt in paths if re.search(r"/users/?$", pt, re.I) and op(pt, "post") and not (op(pt, "post") or {}).get("security")), None)
    log = next((pt for pt in paths if re.search(r"login|sign-?in|/token", pt, re.I) and op(pt, "post")), None)
    dele = next((pt for pt in paths if re.search(r"/(me|account|profile/me|users/me)/?$", pt, re.I) and op(pt, "delete")), None)
    vars_ = {"email": "immersa-test-{{rand}}@example.com", "password": "Immersa-{{rand}}-Pass1"}
    out: dict = {"vars": vars_, "tests": []}
    if reg and log:
        rb = _sample(spec, body_of(op(reg, "post")) or {}, "")
        lb = _sample(spec, body_of(op(log, "post")) or {}, "")
        tokp = "access_token"
        lsch = _schema_of(spec, ((((op(log, "post") or {}).get("responses") or {}).get("200") or {}).get("content") or {}).get("application/json", {}).get("schema"))
        for cand in ("access_token", "token", "accessToken", "jwt"):
            if cand in (lsch.get("properties") or {}):
                tokp = cand
        form = "x-www-form-urlencoded" in json.dumps(((op(log, "post") or {}).get("requestBody") or {}))
        lstep = {"method": "POST", "path": log, **({"form": {"username": "{{email}}", "password": "{{password}}"}} if form else {"json": lb or {"email": "{{email}}", "password": "{{password}}"}}),
                 "expect": 200, "save": {"token": tokp}}
        out["setup"] = [{"method": "POST", "path": reg, "json": rb or {"email": "{{email}}", "password": "{{password}}"}, "expect": [200, 201]}, lstep]
        if dele:
            out["teardown"] = [{"method": "DELETE", "path": dele, "auth": "Bearer {{token}}", "expect": [200, 204, 404]}]
    has_setup = bool(out.get("setup"))
    seen_create = {}
    for path in paths:
        if path in (reg, log):
            continue
        for m in ("get", "post"):
            o = op(path, m)
            if not o:
                continue
            M = m.upper()
            needs = bool(o.get("security"))
            if needs and not has_setup:
                continue
            if "{" in path and m == "get":
                continue
            step = {"method": M, "path": path, **({"auth": "Bearer {{token}}"} if needs and has_setup else {}), "expect": [200, 201] if M == "POST" else 200}
            t = {"name": f"{'crud' if M == 'POST' else 'smoke'}: {M} {path} works", "group": "crud" if M == "POST" else "smoke", "covers": [f"{M} {path}"], "steps": [step]}
            if needs:
                t["needsSetup"] = True
            if M == "POST":
                b = body_of(o)
                if b:
                    step["json"] = _sample(spec, b, "")
                step["save"] = {"id": "id"}
                t["mutates"] = True
                item = path.rstrip("/") + "/{id}"
                got = next((pt for pt in paths if re.sub(r"\{[^}]+\}", "{id}", pt).rstrip("/") == item and op(pt, "get")), None)
                gone = next((pt for pt in paths if re.sub(r"\{[^}]+\}", "{id}", pt).rstrip("/") == item and op(pt, "delete")), None)
                if got:
                    t["steps"].append({"method": "GET", "path": re.sub(r"\{[^}]+\}", "{{id}}", got), **({"auth": "Bearer {{token}}"} if needs and has_setup else {}), "expect": 200})
                    t["covers"].append(f"GET {got}")
                if gone:
                    t["cleanup"] = [{"method": "DELETE", "path": re.sub(r"\{[^}]+\}", "{{id}}", gone), **({"auth": "Bearer {{token}}"} if needs and has_setup else {}), "expect": [200, 204, 404]}]
                    t["covers"].append(f"DELETE {gone}")
            out["tests"].append(t)
    out["tests"].insert(0, {"name": "smoke: home page opens", "group": "smoke", "covers": ["GET /"], "steps": [{"path": "/", "expect": 200}]})
    return out


def test_headers(w: Path) -> dict:
    return {TEST_HEADER: test_token(w)}


AUTO_FILE = "openapi.cache.json"


def _schema_of(spec: dict, s):
    if isinstance(s, dict) and "$ref" in s:
        return ((spec.get("components") or {}).get("schemas") or {}).get(str(s["$ref"]).rsplit("/", 1)[-1]) or {}
    return s if isinstance(s, dict) else {}


def auto_tests(spec: dict, setup: list | None) -> list[dict]:
    """Tests Immersa generates itself from the OpenAPI contract - no Claude, no tokens, always up to date with the API:
      - authz: every endpoint that needs sign-in must refuse a request without a token (401/403);
      - errors: an unknown id is a clean 4xx (404), never a 500 (only with a signed-in shared account when the endpoint needs one);
      - validation: an empty body and a broken JSON body are rejected with 400/422, never a 500.
    Claude writes everything that needs thinking (happy paths, lifecycles, other users' data, business rules)."""
    has_bearer = any("token" in (s.get("save") or {}) for s in (setup or []) if isinstance(s, dict))
    can_auth = bool(setup)
    out: list[dict] = []
    for path, ops in (spec.get("paths") or {}).items():
        shared = (ops or {}).get("parameters") or []
        for m, o in (ops or {}).items():
            if m.lower() not in ("get", "post", "put", "patch", "delete") or not isinstance(o, dict):
                continue
            M = m.upper()
            tpl = f"{M} {path}"
            needs_auth = bool(o.get("security"))
            plist = [_schema_of(spec, x) for x in [*shared, *(o.get("parameters") or [])]]
            vals = {}
            for x in plist:
                if x.get("in") == "path":
                    sc = _schema_of(spec, x.get("schema"))
                    vals[x.get("name")] = "999999" if sc.get("type") == "integer" else "00000000-0000-0000-0000-000000000000" if sc.get("format") == "uuid" else "does-not-exist"
            real = re.sub(r"\{([^}]+)\}", lambda mo: vals.get(mo.group(1), "x"), path)
            base = {"covers": [tpl]}
            auth = {"auth": "Bearer {{token}}"} if (needs_auth and has_bearer) else {}
            sess = {"needsSetup": True} if (needs_auth and can_auth) else {}
            if needs_auth:
                out.append({"name": f"auto authz: {tpl} without a token is refused", "group": "authz", **base,
                            "steps": [{"method": M, "path": real, "expect": [401, 403], "notContains": ["Traceback"]}]})
            if vals and M != "POST" and (not needs_auth or can_auth):
                out.append({"name": f"auto errors: {tpl} with an unknown id is a clean 4xx", "group": "errors", **base, **sess,
                            "steps": [{"method": M, "path": real, **auth, "expect": [400, 404, 422], "notContains": ["Traceback"]}]})
            body = (((o.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
            if body and (not needs_auth or can_auth):
                req = _schema_of(spec, body).get("required") or []
                hdr = {"Content-Type": "application/json"}
                if req:
                    out.append({"name": f"auto validation: {tpl} with an empty body is rejected", "group": "validation", **base, **sess,
                                "steps": [{"method": M, "path": real, **auth, "json": {}, "expect": [400, 422], "notContains": ["Traceback"]}]})
                out.append({"name": f"auto validation: {tpl} with broken JSON is rejected", "group": "validation", **base, **sess,
                            "steps": [{"method": M, "path": real, **auth, "body": "{bad json", "headers": hdr, "expect": [400, 422], "notContains": ["Traceback"]}]})
    return out


MAX_TESTS = 1000  # a safety limit, far above any real suite: nothing may be left out silently


def _leaves_data(tc: dict) -> bool:
    """A test that creates data but neither cleans up (`cleanup` steps) nor deletes (a DELETE request among its own steps) would stay on the real site."""
    return bool(tc.get("mutates")) and not tc.get("cleanup") and not any(str(x.get("method", "")).upper() == "DELETE" for x in tc.get("steps") or [] if isinstance(x, dict))


def tests_for(suite: dict, mode: str) -> list[dict]:
    """The tests that belong to this place. "only": "public" checks (HTTPS, the real domain) do not exist on this PC: they are not "skipped" here, they run there."""
    return [t for t in (suite.get("tests") or [])[:MAX_TESTS] if isinstance(t, dict) and str(t.get("only") or "") in ("", mode)]


async def run_suite(base: str, suite: dict, on_result=None, mode: str = "public", settings: dict | None = None, exec_fn=None, headers: dict | None = None, ignored: set | None = None) -> list[dict]:
    """Each test is a chain of requests with shared variables and cookies. mode: "local" (Docker on this PC, before a deploy) or "public"
    (the real site). settings = {"mutate": may tests that create data run, "cleanup": run each test's `cleanup` steps afterwards}.
    A test's `cleanup` steps run after it, pass or fail, so a test user that was created can be deleted again."""
    import secrets as _s
    st_ = {"mutate": True, "cleanup": True, **(settings or {})}
    out = []
    # Shared account: `setup` runs ONCE (e.g. sign up + sign in, `save` the token), every test that needs it gets the same variables and cookies,
    # `teardown` runs at the very end (delete the account). Tests that must not depend on it simply do not use it.
    shared: dict = {}
    jar = httpx.Cookies()
    setup_ok: bool | None = None  # None: there is no setup
    setup_steps, teardown_steps = suite.get("setup") or [], suite.get("teardown") or []
    todo = tests_for(suite, mode)
    if mode == "local":
        st_["mutate"] = True  # a throw-away copy on this PC: nothing to protect, so nothing is left out
    base_env = {"rand": _s.token_hex(4), "ts": str(int(time.time())), "mode": mode, "base": base}
    base_env.update(_sub(suite.get("vars") or {}, base_env))
    base_env.update(_sub(((suite.get("env") or {}).get(mode) or {}).get("vars") or {}, base_env))
    dirty = False  # a cleanup failed on the real site: no more test data is created there
    setup_failed = False  # the setup ran and failed: the tests that need the shared account are blocked (they count as failed), not skipped
    if setup_steps:
        if mode == "public" and st_["mutate"] and not teardown_steps:
            setup_ok = False
            out.append(not_checked_row("setup: shared test account", "the real site would keep the test account (there is no `teardown` that deletes it). Press “Raise quality with Claude” to add one", True, {}))
        elif not st_["mutate"]:
            setup_ok = False
            out.append(not_checked_row("setup: shared test account", "tests that create data are switched off for the public site (settings below)", True, {}))
        else:
            shared = dict(base_env)
            lines0: list[str] = []
            t0 = time.time()
            async with httpx.AsyncClient(base_url=base, timeout=20, follow_redirects=False, trust_env=False, verify=True, headers=headers) as c:
                setup_ok, why = await _steps(c, setup_steps, shared, lines0)
                setup_failed = not setup_ok
                jar = httpx.Cookies(c.cookies)
            ms0 = (time.time() - t0) * 1000
            out.append({"name": "scenario: setup: shared test account (created once for all tests)", "ok": setup_ok, "level": "ok" if setup_ok else "fail", "mutates": True, "skipped": False,
                        "cleanup": "", "group": "setup", "covers": [], "ms": round(ms0),
                        "detail": (f"{len(lines0)} step(s) in {ms0:.0f} ms" if setup_ok else why + "\nTests that need the shared account are blocked: they count as failed.") + ("\n  " + "\n  ".join(lines0) if lines0 else "")})
        if on_result:
            on_result(out[-1])
    for i, tc in enumerate(todo):
        name = str(tc.get("name") or f"test {i + 1}")
        mutates = bool(tc.get("mutates"))
        if not [x for x in tc.get("steps") or [] if isinstance(x, dict)]:
            out.append(_blocked_row(name, "the test has no steps, so it checks nothing", mutates, tc))
        elif tc.get("needsSetup") and setup_ok is not True:
            if setup_failed:
                out.append(_blocked_row(name, "the shared test account could not be created (see the setup row)", mutates, tc))
            else:
                out.append(not_checked_row(name, "the shared test account was not created (see the setup row)", mutates, tc))
        elif mutates and not st_["mutate"]:
            out.append(not_checked_row(name, "tests that create data are switched off for the public site (DevOps → Tests → settings)", True, tc))
        elif mode == "public" and not tc.get("needsSetup") and _leaves_data(tc):
            out.append(not_checked_row(name, "it creates data and has no `cleanup` steps, so the test data would stay in your real database. Press “Raise quality with Claude” to add them", True, tc))
        elif mode == "public" and mutates and dirty:
            out.append(_blocked_row(name, "an earlier test could not clean up after itself, so no more test data is created on the real site", True, tc))
        else:
            env = dict(shared) if tc.get("needsSetup") else {"rand": _s.token_hex(4), "ts": str(int(time.time())), "mode": mode, "base": base}
            if not tc.get("needsSetup"):
                env.update(_sub(suite.get("vars") or {}, env))
                env.update(_sub(((suite.get("env") or {}).get(mode) or {}).get("vars") or {}, env))
            env.update(_sub(tc.get("vars") or {}, env))
            steps_txt: list[str] = []
            t0 = time.time()
            async with httpx.AsyncClient(base_url=base, timeout=20, follow_redirects=False, trust_env=False, verify=True, headers=headers,
                                         cookies=jar if tc.get("needsSetup") else None) as c:
                ok, why = await _steps(c, tc.get("steps") or [], env, steps_txt)
                cl = ""
                if tc.get("cleanup"):
                    if st_["cleanup"] and mutates:
                        c_lines: list[str] = []
                        cok, cwhy = await _steps(c, tc["cleanup"], env, c_lines, cleanup=True, exec_fn=exec_fn)
                        cl = "done" if cok else "failed: " + cwhy
                        dirty = dirty or (not cok and mode == "public")
                        steps_txt += ["cleanup:"] + c_lines
                    else:
                        cl = "off"
            total = (time.time() - t0) * 1000
            detail = (f"{len(steps_txt)} step(s) in {total:.0f} ms" if ok else why)
            if cl.startswith("failed"):
                detail += f"\n⚠ cleanup {cl} — remove the test data by hand"
            detail += ("\n  " + "\n  ".join(steps_txt) if steps_txt else "")
            out.append({"name": f"scenario: {name}", "ok": ok, "detail": detail, "level": "ok" if ok else "fail", "mutates": mutates,
                        "skipped": False, "cleanup": cl, "group": str(tc.get("group") or ""),
                        "covers": list(tc.get("covers") or [])[:12], "ms": round(total)})
        out[-1]["tname"] = name
        if ignored and name in ignored and not out[-1].get("skipped") and not out[-1]["ok"]:
            out[-1]["ignored"] = True  # still run and shown, but it does not block a deploy
        if on_result:
            on_result(out[-1])
    if setup_ok and teardown_steps:
        if st_["cleanup"]:
            lines1: list[str] = []
            async with httpx.AsyncClient(base_url=base, timeout=20, follow_redirects=False, trust_env=False, verify=True, headers=headers, cookies=jar) as c:
                tok, twhy = await _steps(c, teardown_steps, shared, lines1, cleanup=True, exec_fn=exec_fn)
            out.append({"name": "scenario: teardown: remove the shared test account", "ok": tok, "level": "ok" if tok else "fail", "mutates": True, "skipped": False,
                        "cleanup": "done" if tok else "failed: " + twhy, "group": "setup", "covers": [], "ms": 0,
                        "detail": ("removed" if tok else twhy + "\n⚠ remove the shared test account by hand") + ("\n  " + "\n  ".join(lines1) if lines1 else "")})
        else:
            out.append({"name": "scenario: teardown: remove the shared test account", "ok": True, "level": "warn", "mutates": True, "skipped": False, "cleanup": "off", "group": "setup",
                        "covers": [], "ms": 0, "detail": "cleanup is switched off for this place: the shared test account stays"})
        if on_result:
            on_result(out[-1])
    if st_["cleanup"] and st_["mutate"] and exec_fn and getattr(exec_fn, "services", None) and any(r.get("mutates") and not r.get("skipped") for r in out):
        try:  # safety net: whatever the tests' own cleanup missed (no DELETE endpoint, a test stopped half way) is removed from the database
            from . import testdata as TD
            sw = await TD.sweep(exec_fn, await exec_fn.services(), suite)
            if sw["removed"] or sw["note"]:
                na = bool(sw.get("na"))  # nothing to look in: said, never counted as passed or failed
                bad = bool(sw["note"]) and not sw["removed"] and not na
                out.append({"name": "scenario: cleanup: leftover test data", "ok": not bad, "level": "fail" if bad else "warn", "mutates": True, "skipped": False,
                            "cleanup": "done" if sw["removed"] else "", "group": "setup", "covers": [], "ms": 0, "na": na,
                            "detail": (f"removed {sw['removed']} leftover row(s) of the tests from: {', '.join(sw['tables'])} (their own cleanup missed them)" if sw["removed"] else sw["note"])
                                      + (f"\n{sw['note']}" if sw["removed"] and sw["note"] else "")})
                if on_result:
                    on_result(out[-1])
        except Exception as e:  # a safety net must never fail a run
            out.append({"name": "scenario: cleanup: leftover test data", "ok": True, "level": "warn", "mutates": True, "skipped": False, "cleanup": "", "group": "setup",
                        "covers": [], "ms": 0, "na": True, "detail": f"Not checked: {str(e)[:120]}"})
    for r in out:  # the checks around the tests (test account, teardown, leftovers) can be ignored too, not only the tests
        if ignored and not r["ok"] and not r.get("skipped") and r["name"].replace("scenario: ", "", 1) in ignored:
            r["ignored"] = True
    return out


def exec_in(t: Target):
    """A function that runs a shell command inside one service of the project's compose (used by tests' cleanup steps)."""
    async def run(service: str, command: str) -> tuple[int, str]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", service):
            return 2, "bad service name"
        return await t.compose(None, "exec", "-T", service, "sh", "-c", command, timeout=90)

    async def services() -> list[str]:
        code, out = await t.compose(None, "config", "--services", timeout=60)
        return [x.strip() for x in out.splitlines() if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", x.strip())] if code == 0 else []
    run.services = services
    return run


def suite_record(rows: list[dict], target: str | None, base: str, mode: str) -> dict:
    ran = [r for r in rows if not r.get("skipped") and not r.get("na")]
    return {"ok": bool(ran) and all(r["ok"] or r.get("ignored") for r in ran), "at": int(time.time() * 1000), "target": target, "base": base, "mode": mode,
            "rows": [{"name": r["name"][10:] if str(r["name"]).startswith("scenario: ") else r["name"], "ok": bool(r["ok"]), "detail": str(r["detail"])[:900],
                      "mutates": bool(r.get("mutates")), "skipped": bool(r.get("skipped")), "blocked": bool(r.get("blocked")), "cleanup": r.get("cleanup", ""),
                      "ignored": bool(r.get("ignored")), "tname": r.get("tname", ""), "group": str(r.get("group") or ""), "na": bool(r.get("na"))} for r in rows]}


def record_suite(d: dict, mode: str, rec: dict) -> None:
    """d = the project's deploy meta (changed in place): the last run of the saved tests for each place (this PC / the public site) plus a short history."""
    runs = dict(d.get("suiteRuns") or {})
    ran = [r for r in rec["rows"] if not r.get("skipped") and not r.get("na")]
    hist = list((runs.get(mode) or {}).get("history") or [])[-11:]
    hist.append({"at": rec["at"], "ok": rec["ok"], "passed": sum(1 for r in ran if r["ok"]), "ran": len(ran)})
    runs[mode] = {**rec, "history": hist}
    d["suiteRuns"] = runs
    d["lastSuite"] = runs[mode]


def suite_base(t: Target, port: int | None) -> str:
    """ПК — напрямую на входной порт; сервер — через публичный HTTPS (проверяем то, что видят пользователи)."""
    if t.name == "oracle":
        return t.public_url()
    return f"http://127.0.0.1:{port}" if port else ""


TESTS_HELP = """Format of .immersa_cache/deploy/tests.json:
{"vars": {"email": "immersa-test-{{rand}}@example.com", "password": "Immersa-{{rand}}-Pass1"},
 "tests": [
  {"name": "Home page opens", "steps": [{"method": "GET", "path": "/", "expect": 200, "contains": "<html"}]},
  {"name": "Sign up → sign in → profile", "mutates": true, "steps": [
    {"method": "POST", "path": "/api/auth/register", "json": {"email": "{{email}}", "password": "{{password}}"}, "expect": [200, 201]},
    {"method": "POST", "path": "/api/auth/login", "json": {"email": "{{email}}", "password": "{{password}}"}, "expect": 200,
     "save": {"token": "access_token"}},
    {"method": "GET", "path": "/api/profile/me", "auth": "Bearer {{token}}", "expect": 200, "check": {"email": "{{email}}"}}]},
  {"name": "Profile is private without sign-in", "steps": [{"method": "GET", "path": "/api/profile/me", "expect": [401, 403]}]}
 ]}
Test fields: name, group ("smoke", "auth", "authz", "crud", "validation", "errors", "security", "performance"), covers ["GET /api/items/{id}", ...] (the endpoints the test exercises:
used for the coverage figure), steps, mutates, cleanup, only, vars.
Step fields: method, path, query{}, json{}, form{}, body (a raw string, e.g. broken JSON; set headers {"Content-Type": "application/json"}), headers{}, auth ("Bearer {{token}}"),
expect (code or list), contains (substring of the response), notContains (string or list: e.g. ["Traceback", "stack"]), check {"a.b": value | "exists"},
types {"a.b": "str" | "int" | "num" | "bool" | "list" | "dict" | "null" | "exists"}, expectHeader {"content-type": "json", "x-powered-by": "absent"},
save {"variable": "json.path" | "header:Name"}, maxMs.
Variables: {{rand}} (unique per test), {{ts}}, {{mode}} ("local" = Docker on this PC before a deploy, "public" = the real site), vars and anything stored via save.
Cookies are kept within a test automatically.
Cleaning up test data: a test that creates data has "mutates": true and a "cleanup": [steps] list. The cleanup steps run after the test (pass or fail) when the
run settings allow it (by default: on the public site yes, on this PC no), so a created test user can be deleted again. Steps whose variables were never
filled in (the test stopped before sign-up) are skipped. Besides normal request steps a cleanup may contain {"exec": {"service": "db", "command": "psql -U app -c \\"delete from users where email='{{email}}'\\""}}
- a command inside a docker compose service - for apps that have no "delete my account" endpoint.
HARD RULE for the real site: a test that creates data and has neither `cleanup` steps nor its own DELETE step is NOT RUN there and counts as FAILED (it would stay in the user's
database), a shared `setup` without `teardown` counts as failed too, and after one failed cleanup no more test data is created. Always write the cleanup (or a teardown that deletes the account).
Shared account (sign-up happens ONCE for the whole run, not in every test): top-level "setup": [steps] runs first (sign up + sign in, `save` the token and ids), tests that need that account
have "needsSetup": true and just use {{token}} / {{email}} (cookies are shared too), top-level "teardown": [steps] runs at the very end and deletes the account (a request step or {"exec": ...}).
Tests that must create their own users (sign-up, duplicate e-mail, wrong password, "user B must not see user A's data") do not use needsSetup. Example:
 "setup": [{"method": "POST", "path": "/api/auth/register", "json": {"email": "{{email}}", "password": "{{password}}"}, "expect": [200, 201]},
           {"method": "POST", "path": "/api/auth/login", "json": {"email": "{{email}}", "password": "{{password}}"}, "expect": 200, "save": {"token": "access_token"}}],
 "teardown": [{"method": "DELETE", "path": "/api/users/me", "auth": "Bearer {{token}}", "expect": [200, 204, 404]}]
Compact repeated tests with "each": {"name": "authz: {{m}} {{p}} without a token - 401", "each": [{"m": "GET", "p": "/api/me"}, {"m": "DELETE", "p": "/api/items/1"}],
 "covers": ["{{m}} {{p}}"], "steps": [{"method": "{{m}}", "path": "{{p}}", "expect": [401, 403]}]} becomes one test per row (a row's {{key}} fills the whole test; "expect": "{{code}}" keeps the number).
There is no way to skip a test: "skip", "disabled" and similar keys are reported as defects, a test without steps fails.
Per-environment: "only": "local" | "public" limits a test to one place; "env": {"local": {"vars": {...}}, "public": {"vars": {...}}} adds variables per place.
Private endpoints: sign up a new test user in the test itself, then call the private endpoints with its token (save the token with "save")."""
