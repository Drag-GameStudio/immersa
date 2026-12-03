"""DevOps-инструмент: одни и те же операции для «этого ПК» и сервера Oracle.

Им пользуются и само приложение, и модель (Claude) — через команду `vrsb-devops` (tools/vrsb-devops),
которая ходит в агент по HTTP. Модель не получает доступа к shell: только эти операции, только с этим проектом.
Состояние — в папке проекта: deploy/devops.json (ведёт приложение), deploy/DEVOPS.md (описание и тонкости),
deploy/checks.json (какие адреса проверять — пишет модель).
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

from shared.config import ROOT

from . import hosting as H
from . import oracle as O

TOOLS_DIR = ROOT / "tools"
CLAUDE_TOOLS = [*H.WRITE_TOOLS, "Bash(vrsb-devops:*)", "Bash(vrsb-devops *)"]
ERR_RE = re.compile(r"Traceback|\bFATAL\b|panic:|OOMKilled|out of memory|Killed process|ECONNREFUSED|EADDRINUSE|"
                    r"\bERROR\b|Error:|exited with code [1-9]|unhealthy|permission denied", re.I)
NOISE_RE = re.compile(r"healthcheck|GET /health|level=warning|DeprecationWarning|\"level\":\"(warn|info|debug)\"", re.I)
TITLES = {"local": "Этот ПК", "oracle": "Oracle Cloud"}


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
        return "этот ПК: Windows + Docker Desktop, linux/amd64; публичная ссылка — Cloudflare Quick Tunnel на входной порт"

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
        code, out = await H.sh(None, ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}"], self.w,
                               timeout=60)
        return "\n".join(l for l in out.splitlines() if H.project_name(self.pid) in l)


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
        small = "E2.1.Micro" in (s.get("shape") or "")
        return (f"сервер Oracle Cloud Always Free: {s.get('shape')} ({s.get('arch', 'arm64')}, "
                + ("1 ГБ памяти + 4 ГБ swap — очень мало" if small else f"{s.get('ocpus') or '?'} CPU, {s.get('memory') or '?'} ГБ")
                + f"), Ubuntu 24.04, IP {s.get('ip')}. Снаружи HTTPS делает общий Caddy на ВМ (vrsb-edge) → входной порт проекта.")

    async def compose(self, holder, *args, timeout=600, on_line=None, keep=400):
        cmd = O.compose_cmd(self.pid, self.port, *(shlex.quote(a) for a in args))
        if "E2.1.Micro" in (O.state().get("shape") or ""):
            cmd = cmd.replace("COMPOSE_PROGRESS=plain", "COMPOSE_PROGRESS=plain COMPOSE_PARALLEL_LIMIT=1")
        return await O.ssh(holder, cmd + " 2>&1", timeout=timeout, on_line=on_line, keep=keep)

    async def sync(self, holder):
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
            out.append({"name": f"эндпоинт {name}", "ok": True, "detail": "пропущен: открытый изменяющий запрос, тест данные не трогает",
                        "level": "skip"})
            continue
        if has_param and not auth:
            out.append({"name": f"эндпоинт {name}", "ok": True, "detail": "пропущен: нужен id/параметр", "level": "skip"})
            continue
        plan.append((method, PARAM_RE.sub("1", path), auth, name))
    if not plan:
        return out
    results = await t.http_many(port, [(m, pth) for m, pth, _, _ in plan])
    for (method, _, auth, name), (st, ms) in zip(plan, results):
        tm = f" за {ms:.0f} мс" if st else ""
        if st is None:
            ok, lvl, det = False, "fail", "нет ответа"
        elif auth:
            if st in (401, 403):
                ok, lvl, det = True, "ok", f"{st}{tm} — защищён, без входа не пускает"
            elif st < 300:
                ok, lvl, det = False, "fail", f"{st}{tm} — ОТВЕЧАЕТ БЕЗ ВХОДА, хотя должен требовать авторизацию"
            elif st in (404, 405):
                ok, lvl, det = False, "fail", f"{st} — маршрута нет на сервере"
            elif st == 422:
                ok, lvl, det = False, "warn", f"422{tm} — проверка данных раньше авторизации (не ошибка, но странно)"
            else:
                ok, lvl, det = st < 500, ("warn" if st < 500 else "fail"), f"{st}{tm}"
        else:
            if st < 400:
                ok, lvl, det = True, "ok", f"{st}{tm}"
            elif st in (401, 403):
                ok, lvl, det = False, "warn", f"{st}{tm} — требует вход, хотя в архитектуре открыт"
            elif st == 422:
                ok, lvl, det = False, "warn", f"422{tm} — нужны параметры запроса"
            else:
                ok, lvl, det = False, "fail", f"{st}{tm}" + (" — маршрута нет" if st in (404, 405) else "")
        out.append({"name": f"эндпоинт {name}", "ok": ok, "detail": det, "level": lvl, "ms": round(ms) if st else None})
    times = [c["ms"] for c in out if c.get("ms")]
    if times:
        slow = max(times)
        out.append({"name": "скорость API", "ok": slow < 2000, "level": "ok" if slow < 2000 else "warn",
                    "detail": f"среднее {sum(times) / len(times):.0f} мс, самый медленный {slow} мс ({len(times)} запросов)"})
    return out

async def test(t: Target, public: bool = True, endpoints: list[dict] | None = None) -> dict:
    """Полная проверка: контейнеры, порт, HTTP-проверки, ошибки в логах, память, публичный адрес."""
    checks: list[dict] = []

    def add(name, ok, detail="", level="fail"):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "level": "ok" if ok else level})

    code, out = await t.compose(None, "ps", "-a", "--format", "json", timeout=90)
    rows = parse_json_lines(out) if code == 0 else []
    if not rows:
        add("контейнеры", False, "не запущены" + (f": {out[-300:]}" if code else ""))
        return finish(t, checks)
    for r in rows:
        svc, st, health, exit_code = r.get("Service") or r.get("Name"), r.get("State"), r.get("Health") or "", r.get("ExitCode", 0)
        if st == "running" and health in ("", "healthy"):
            add(f"сервис {svc}", True, "работает" + (" · healthy" if health else ""))
        elif st == "running" and health == "starting":
            add(f"сервис {svc}", False, "ещё запускается (health: starting)", "warn")
        elif st == "exited" and exit_code == 0:
            add(f"сервис {svc}", True, "разовая задача, завершилась успешно")
        else:
            add(f"сервис {svc}", False, f"{st}{' · ' + health if health else ''}{f' · код {exit_code}' if st == 'exited' else ''} — {r.get('Status', '')}")
    ports = published_ports(rows)
    port = t.port if t.port in ports else (ports[0] if ports else None)
    if not ports:
        add("входной порт", False, "наружу не открыт ни один порт — нужен ports: [\"${VRSB_PORT:-18080}:<порт>\"] у входного сервиса")
    else:
        add("входной порт", len(ports) == 1, f"{port}" + ("" if len(ports) == 1 else f" — открыто несколько: {ports}, нужен ровно один"),
            "warn")
    cfg = checks_cfg(t.w)
    paths = [{"name": "главная", "path": "/" + str(cfg.get("health") or "/").lstrip("/")}]
    for c in (cfg.get("checks") or [])[:12]:
        if isinstance(c, dict) and c.get("path"):
            paths.append({"name": str(c.get("name") or c["path"]), "path": "/" + str(c["path"]).lstrip("/"), "expect": c.get("expect")})
    if port:
        for c in paths:
            st, ms, body = await t.http(port, c["path"])
            exp = c.get("expect")
            ok = st is not None and (st == exp if isinstance(exp, int) else st < 400)
            add(f"HTTP {c['name']} {c['path']}", ok, f"{st} за {ms:.0f} мс" if st else f"нет ответа: {body[:200]}")
    if port and endpoints:
        checks.extend(await endpoint_checks(t, port, endpoints))
    code, logs = await t.compose(None, "logs", "--no-color", "--tail", "150", timeout=90)
    bad = [l for l in logs.splitlines() if ERR_RE.search(l) and not NOISE_RE.search(l)]
    oom = any(re.search(r"OOMKilled|out of memory|Killed process", l, re.I) for l in bad)
    add("ошибки в логах", not bad, (f"{len(bad)} строк, например:\n  " + "\n  ".join(b[:220] for b in bad[-4:])) if bad else "чисто",
        "fail" if oom else "warn")
    st = await t.stats()
    if st:
        m = re.search(r"Mem:\s+(\d+)\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+(\d+)", st)
        low = m and int(m.group(4)) < 80
        add("память", not low, st.strip()[:600], "warn")
    url = t.public_url()
    if public and url:
        t0 = time.time()
        try:
            async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
                r = await c.get(url)
            add("публичный адрес", r.status_code < 500, f"{url} → {r.status_code} за {(time.time() - t0) * 1000:.0f} мс, HTTPS-сертификат в порядке")
        except httpx.ConnectError as e:
            add("публичный адрес", False, f"{url} — нет соединения или сертификат не выдан: {e}")
        except httpx.HTTPError as e:
            add("публичный адрес", False, f"{url} — {e.__class__.__name__}: {e}")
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
    head = ("ТЕСТ ПРОЙДЕН" if rep["ok"] else "ТЕСТ НЕ ПРОЙДЕН") + (
        f" · ✓ {n.get('ok', 0)} · ⚠ {n.get('warn', 0)} · ✗ {n.get('fail', 0)}" + (f" · пропущено {n['skip']}" if n.get("skip") else "") if n else "")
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
        img = s.get("image") or ("сборка: " + str((s.get("build") or {}).get("dockerfile", "Dockerfile")).split("/")[-1] if s.get("build") else "")
        nodes.append({"id": n, "image": img, "public": bool(ports), "ports": ports,
                      "volumes": [v.get("source") for v in s.get("volumes") or [] if isinstance(v, dict) and v.get("type") == "volume"]})
        dep = s.get("depends_on") or {}
        for d in (dep if isinstance(dep, (dict, list)) else []):
            edges.append({"from": n, "to": d, "kind": "зависит"})
        env = s.get("environment") or {}
        text = " ".join(f"{v}" for v in (env.values() if isinstance(env, dict) else env))
        for other in names:
            if other != n and re.search(rf"(//|@|^|\s|=){re.escape(other)}(:\d+|/|\s|$)", text) and \
                    not any(e["from"] == n and e["to"] == other for e in edges):
                edges.append({"from": n, "to": other, "kind": "адрес в env"})
    entry = next((x["id"] for x in nodes if x["public"]), names[0] if names else None)
    for other in names:
        if entry and other != entry and re.search(rf"reverse_proxy[^\n]*\b{re.escape(other)}:\d+|proxy_pass\s+https?://{re.escape(other)}\b", proxy_text):
            edges.append({"from": entry, "to": other, "kind": "прокси"})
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
HELP = """vrsb-devops — управление развёртыванием этого проекта (одна команда за вызов).
  info                 куда разворачиваем, порт, архитектура, память, адрес
  config               проверить docker-compose.yml (ошибки синтаксиса и переменных)
  up [сервис…]         собрать и запустить (на сервере сначала загрузит файлы); может идти до 20–30 минут
  ps                   состояние контейнеров
  logs [сервис] [--tail N]   логи (по умолчанию 120 строк)
  restart <сервис>     перезапустить сервис
  exec <сервис> <команда…>   выполнить команду внутри контейнера (например: exec api env)
  http <путь>          запрос к сайту через входной порт (например: http /api/health)
  test                 полная проверка: контейнеры, health, checks.json, ошибки в логах, память
  graph                схема сервисов и связей
  down                 остановить и удалить контейнеры (тома с данными остаются)"""


async def op(p: dict, target: str, args: list[str], holder=None, on_line=None) -> tuple[int, str]:
    t = target_of(p, target)
    cmd, rest = (args[0] if args else "help"), args[1:]
    if cmd in ("help", "-h", "--help"):
        return 0, HELP
    if cmd == "info":
        s = load(t.w)
        return 0, (f"цель: {TITLES[t.name]} — {t.describe()}\nвходной порт на хосте: {t.port} (переменная VRSB_PORT)\n"
                   f"папка: {t.w}\nкод проекта: {Path(p['workDir'])}\nпубличный адрес: {t.public_url() or 'ещё нет'}\n"
                   f"последний тест: {'пройден' if ((s.get('targets') or {}).get(t.name) or {}).get('lastTest', {}).get('ok') else 'нет/не пройден'}")
    if cmd == "config":
        H.fill_secrets(t.w)
        if t.name == "oracle":
            await t.sync(holder)
        code, out = await t.compose(holder, "config", "--quiet", timeout=120)
        return code, "docker-compose.yml в порядке" if code == 0 else out
    if cmd == "up":
        H.fill_secrets(t.w)
        if t.name == "oracle":
            await t.sync(holder)
            await O.ensure_firewall()
        code, out = await t.compose(holder, "up", "-d", "--build", "--remove-orphans", *rest, timeout=2400, on_line=on_line)
        return code, ("✓ запущено\n" if code == 0 else "✗ не запустилось\n") + "\n".join(out.splitlines()[-80:])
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
        return (0 if st and st < 500 else 1), (f"{st} за {ms:.0f} мс\n{body}" if st else f"нет ответа: {body}")
    if cmd == "test":
        rep = await test(t, endpoints=(p.get("board") or {}).get("endpoints") or [])
        return (0 if rep["ok"] else 1), report_text(rep)
    if cmd == "graph":
        g = await graph(t)
        if not g["nodes"]:
            return 1, "схему не удалось получить из docker compose config:\n" + (load(t.w).get("graphError") or "")
        return 0, "\n".join([f"вход: {g['entry']}"] + [f"{n['id']}: {n['image']}{' · наружу ' + str(n['ports']) if n['ports'] else ''}" for n in g["nodes"]]
                            + [f"{e['from']} → {e['to']} ({e['kind']})" for e in g["edges"]])
    if cmd == "down":
        return await t.compose(holder, "down", timeout=300)
    return 2, "Неизвестная команда.\n" + HELP


def tool_env(pid: str, target: str) -> dict:
    """Окружение для Claude: команда vrsb-devops в PATH и длинные таймауты Bash (сборка бывает долгой)."""
    import os
    return {"PATH": str(TOOLS_DIR) + os.pathsep + os.environ.get("PATH", ""), "VRSB_PID": pid, "VRSB_TARGET": target,
            "VRSB_PY": sys.executable.replace("\\", "/"), "VRSB_AGENT": "http://127.0.0.1:8102",
            "BASH_DEFAULT_TIMEOUT_MS": "2400000", "BASH_MAX_TIMEOUT_MS": "3600000"}


# ---------------- DEVOPS.md в проекте ----------------
AUTO_A, AUTO_B = "<!-- AUTO:START -->", "<!-- AUTO:END -->"


def ensure_docs(p: dict, w: Path) -> Path:
    f = w / "DEVOPS.md"
    if not f.exists():
        f.write_text(f"""# DevOps — {p['title']}

Эту папку ведёт VR Stack Builder. Блок «Авто» ниже переписывается после каждого развёртывания;
раздел «Тонкости» пишут Claude и ты — его не перезаписывают.

{AUTO_A}
_ещё не разворачивалось_
{AUTO_B}

## Тонкости

_Пока пусто — Claude заполнит при первом развёртывании._
""", encoding="utf-8")
    return f


def _fmt_time(ms) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime((ms or 0) / 1000)) if ms else "—"


def write_docs(p: dict, w: Path) -> None:
    f = ensure_docs(p, w)
    s = load(w)
    g = s.get("graph") or {}
    targets = s.get("targets") or {}
    L = ["## Где запущено", "", "| Сервер | Адрес | Последний тест | Обновлено |", "|---|---|---|---|"]
    for name, t in targets.items():
        lt = t.get("lastTest") or {}
        where = t.get("url") or (f"http://localhost:{t.get('port')}" if name == "local" and t.get("port") else "—")
        srv = TITLES.get(name, name) + (f" · {t.get('server')}" if t.get("server") else "")
        L.append(f"| {srv} | {where} | {'✓ пройден' if lt.get('ok') else ('✗ не пройден' if lt else '—')} | {_fmt_time(t.get('deployedAt'))} |")
    if not targets:
        L.append("| — | — | — | — |")
    L += ["", "## Сервисы и связи", ""]
    if g.get("nodes"):
        L += ["| Сервис | Образ / сборка | Наружу | Тома |", "|---|---|---|---|"]
        for n in g["nodes"]:
            L.append(f"| {n['id']}{' (вход)' if n['id'] == g.get('entry') else ''} | {n.get('image') or '—'} | "
                     f"{', '.join(map(str, n.get('ports') or [])) or '—'} | {', '.join(filter(None, n.get('volumes') or [])) or '—'} |")
        L += ["", "```mermaid", "flowchart LR", "  internet((Интернет)) --> edge[HTTPS / туннель]", f"  edge --> {g.get('entry')}"]
        L += [f"  {e['from']} -->|{e['kind']}| {e['to']}" for e in g.get("edges") or []]
        L += ["```"]
    else:
        L.append("_схема появится после первого запуска_")
    env_names = []
    try:
        env_names = [l.split("=", 1)[0].strip() for l in (w / ".env").read_text(encoding="utf-8").splitlines() if "=" in l and not l.startswith("#")]
    except OSError:
        pass
    L += ["", "## Переменные окружения", "",
          "Значения — в `deploy/.env` (в git не попадает; сгенерированные секреты — в `deploy/secrets.json`).", ""]
    L.append(", ".join(f"`{n}`" for n in env_names) if env_names else "_нет_")
    L += ["", "## Как управлять", "",
          "- Из VR Stack Builder: мир «DevOps» → «Хостинг» (поднять / обновить / выключить) и «Серверы» (что где запущено).",
          "- Claude управляет через команду `vrsb-devops` (up, ps, logs, restart, exec, http, test, graph, down).",
          f"- Вручную на ПК, из папки `deploy`: `docker compose -p {H.project_name(p['id'])} --env-file .env up -d --build`",
          f"- На сервере Oracle: `ssh ubuntu@<ip>`, папка `~/apps/{p['id']}/deploy`, те же команды через `sudo`.", ""]
    for name, t in targets.items():
        lt = t.get("lastTest")
        if lt:
            L += [f"## Последний тест — {TITLES.get(name, name)} ({_fmt_time(lt.get('at'))})", "", "```", report_text(lt), "```", ""]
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
    """Что где запущено и как связано: этот ПК и сервер Oracle, проекты на них, живые статусы контейнеров."""
    global _srv_cache
    if _srv_cache and time.time() - _srv_cache[0] < 8:
        return _srv_cache[1]
    deployed = []
    for pp in projects:
        w = Path(pp.get("workDir") or "") / "deploy"
        if (w / "devops.json").exists():
            deployed.append((pp, w, load(w)))
    # этот ПК
    online = await H.docker_ready()
    local_rows = []
    if online:
        code, out = await H.sh(None, ["docker", "ps", "-a", "--format", "json"], ROOT, timeout=30)
        local_rows = _containers(out) if code == 0 else []
    res = [{"id": "local", "title": "Этот ПК", "kind": "pc", "online": online,
            "detail": "Docker Desktop" + ("" if online else " не запущен"), "edge": "Cloudflare Quick Tunnel", "projects": []}]
    # Oracle
    st = O.state()
    ora_rows, ora_mem, ora_online = [], "", False
    if st.get("ip"):
        code, out = await O.ssh(None, "sudo docker ps -a --format json; echo ===MEM===; free -m | head -2", timeout=25)
        ora_online = code == 0
        part, _, mem = out.partition("===MEM===")
        ora_rows = _containers(part) if ora_online else []
        m = re.search(r"Mem:\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+\d+\s+(\d+)", mem)
        ora_mem = f"память {m.group(2)}/{m.group(1)} МБ, свободно {m.group(3)} МБ" if m else ""
        edge = next((r for r in ora_rows if r["name"] == "vrsb-edge"), None)
        res.append({"id": "oracle", "title": "Oracle Cloud", "kind": "vm", "online": ora_online,
                    "detail": " · ".join(filter(None, [st.get("shape"), st.get("region"), st.get("ip"), ora_mem])) if ora_online
                    else f"{st.get('shape')} · {st.get('ip')} — не отвечает по SSH",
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
