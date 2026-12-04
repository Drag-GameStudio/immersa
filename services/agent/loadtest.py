"""Load test of the deployed site, run from this PC against the project's own public address.

Only the project's own address can be hit (the caller passes it), at most one test runs at a time, and the numbers are capped,
so it cannot be turned into a tool against somebody else's site.
Everything is kept in memory: the last run of every project (status, per-second series, latency, errors, server load during the run).
"""
from __future__ import annotations

import asyncio
import random
import re
import time
from typing import Awaitable, Callable

MAX_USERS, MAX_SECONDS, MAX_RPS, MAX_TARGETS = 300, 300, 3000, 5
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
RES_CAP, BUCKET_CAP = 60000, 600

RUNS: dict[str, "Run"] = {}
_active: str | None = None  # pid of the running test (only one at a time)


class LoadError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


def _pct(sorted_ms: list[float], q: float) -> float:
    if not sorted_ms:
        return 0.0
    i = min(len(sorted_ms) - 1, max(0, int(round(q / 100 * (len(sorted_ms) - 1)))))
    return sorted_ms[i]


def clean_cfg(b: dict) -> dict:
    """Validate and clamp what the user typed. Raises LoadError for nonsense."""
    raw = b.get("targets") or [{"method": b.get("method", "GET"), "path": b.get("path", "/"), "body": b.get("body")}]
    targets = []
    for t in raw[:MAX_TARGETS]:
        if not isinstance(t, dict):
            continue
        m = str(t.get("method") or "GET").upper()
        if m not in METHODS:
            raise LoadError(400, f"Unknown method {m}")
        path = str(t.get("path") or "/").strip()[:500] or "/"
        if re.match(r"^[a-z][a-z0-9+.-]*://", path, re.I):
            raise LoadError(400, "Use a path like /api/health — only your own site can be tested.")
        if not path.startswith("/"):
            path = "/" + path
        body = str(t.get("body") or "")[:20000] or None
        targets.append({"method": m, "path": path, "body": body})
    if not targets:
        raise LoadError(400, "Add at least one request.")

    def num(key: str, default: float, lo: float, hi: float) -> float:
        try:
            v = float(b.get(key, default))
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    hdrs = {str(k)[:60]: str(v)[:400] for k, v in (b.get("headers") or {}).items() if re.fullmatch(r"[A-Za-z0-9-]{1,60}", str(k))}
    dur = int(num("duration", 20, 1, MAX_SECONDS))
    return {"targets": targets, "users": int(num("users", 10, 1, MAX_USERS)), "duration": dur,
            "rps": int(num("rps", 0, 0, MAX_RPS)), "ramp": int(num("ramp", 0, 0, max(0, dur // 2))),
            "timeout": num("timeout", 10, 1, 30), "stopErr": int(num("stopErr", 50, 0, 100)), "headers": hdrs}


class Run:
    def __init__(self, pid: str, base: str, cfg: dict):
        self.pid, self.base, self.cfg = pid, base, cfg
        self.id = f"{int(time.time())}-{random.randint(100, 999)}"
        self.state = "running"
        self.reason = ""
        self.t0 = time.time()
        self.t_end: float | None = None
        self.total = self.fail = self.bytes = 0
        self.status: dict[str, int] = {}
        self.errors: dict[str, int] = {}
        self.err_samples: list[str] = []
        self.lat: list[float] = []  # reservoir of latencies (ms)
        self.lat_n = 0
        self.lat_sum = 0.0
        self.lat_min = 1e12
        self.lat_max = 0.0
        self.buckets: dict[int, dict] = {}
        self.active = 0
        self.server: dict[str, dict] = {}
        self.server_series: list[dict] = []
        self.stop_flag = False
        self.tasks: list[asyncio.Task] = []

    # ---- recording ----
    def record(self, ms: float, status: int | None, err: str | None, size: int) -> None:
        self.total += 1
        self.bytes += size
        failed = err is not None or (status is not None and status >= 400)
        if failed:
            self.fail += 1
        if status is not None:
            self.status[str(status)] = self.status.get(str(status), 0) + 1
        if err:
            self.errors[err] = self.errors.get(err, 0) + 1
            if len(self.err_samples) < 5 and err not in self.err_samples:
                self.err_samples.append(err)
        self.lat_n += 1
        self.lat_sum += ms
        self.lat_min, self.lat_max = min(self.lat_min, ms), max(self.lat_max, ms)
        if len(self.lat) < RES_CAP:
            self.lat.append(ms)
        else:
            j = random.randint(0, self.lat_n - 1)
            if j < RES_CAP:
                self.lat[j] = ms
        s = int(time.time() - self.t0)
        b = self.buckets.setdefault(s, {"n": 0, "err": 0, "sum": 0.0, "lat": []})
        b["n"] += 1
        b["err"] += 1 if failed else 0
        b["sum"] += ms
        if len(b["lat"]) < BUCKET_CAP:
            b["lat"].append(ms)

    # ---- view ----
    def snapshot(self) -> dict:
        now = self.t_end or time.time()
        el = max(0.001, now - self.t0)
        srt = sorted(self.lat)
        n = self.lat_n
        lat = {"min": round(self.lat_min, 1) if n else 0, "avg": round(self.lat_sum / n, 1) if n else 0, "p50": round(_pct(srt, 50), 1),
               "p90": round(_pct(srt, 90), 1), "p95": round(_pct(srt, 95), 1), "p99": round(_pct(srt, 99), 1), "max": round(self.lat_max, 1)}
        last = int(el)
        series = []
        for s in range(0, min(last, MAX_SECONDS + 5) + 1):
            b = self.buckets.get(s)
            if not b:
                series.append({"t": s, "rps": 0, "err": 0, "avg": 0, "p95": 0})
                continue
            ls = sorted(b["lat"])
            series.append({"t": s, "rps": b["n"], "err": b["err"], "avg": round(b["sum"] / b["n"], 1), "p95": round(_pct(ls, 95), 1)})
        done = [x["rps"] for x in series[:-1]] if self.state == "running" and len(series) > 1 else [x["rps"] for x in series]
        cur = series[-2]["rps"] if self.state == "running" and len(series) > 1 else round(self.total / el)
        cfg = {k: v for k, v in self.cfg.items() if k != "headers"}
        cfg["hasHeaders"] = bool(self.cfg.get("headers"))
        return {"state": self.state, "reason": self.reason, "id": self.id, "url": self.base, "cfg": cfg, "elapsed": round(el, 1),
                "total": self.total, "ok": self.total - self.fail, "failed": self.fail,
                "errPct": round(100 * self.fail / self.total, 2) if self.total else 0, "rps": cur, "rpsAvg": round(self.total / el, 1),
                "rpsPeak": max(done) if done else 0, "lat": lat, "status": self.status, "errors": self.errors, "errSamples": self.err_samples,
                "bytes": self.bytes, "active": self.active, "series": series[-310:], "server": self.server, "serverSeries": self.server_series[-80:]}


def current(pid: str) -> dict:
    r = RUNS.get(pid)
    return r.snapshot() if r else {"state": "idle", "running": _active}


async def start(pid: str, base: str, body: dict, sampler: Callable[[], Awaitable[dict]] | None = None) -> dict:
    global _active
    if _active:
        raise LoadError(409, "A load test is already running" + (" on this project." if _active == pid else " on another project. Stop it first."))
    if not base:
        raise LoadError(400, "No public address yet — deploy first.")
    cfg = clean_cfg(body)
    run = Run(pid, base, cfg)
    RUNS[pid] = run
    _active = pid
    run.tasks = [asyncio.create_task(_drive(run, sampler))]
    return run.snapshot()


async def stop(pid: str) -> dict:
    r = RUNS.get(pid)
    if r and r.state == "running":
        r.stop_flag = True
        r.reason = "Stopped by you"
        for _ in range(40):
            if r.state != "running":
                break
            await asyncio.sleep(0.1)
    return current(pid)


async def _sample_server(run: Run, sampler: Callable[[], Awaitable[dict]]) -> None:
    """Every few seconds: server CPU, memory and the busiest containers while the test runs."""
    while run.state == "running":
        try:
            d = await asyncio.wait_for(sampler(), 25)
        except Exception:  # noqa: BLE001 — a failed sample must never break the test
            d = None
        if d:
            mem = d.get("mem") or {}
            pct = round(100 * mem.get("used", 0) / mem["total"], 1) if mem.get("total") else None
            run.server_series.append({"t": round(time.time() - run.t0, 1), "cpu": d.get("cpuPct"), "mem": pct})
            for c in d.get("containers") or []:
                nm = c.get("name") or ""
                try:
                    cpu = float(str(c.get("cpu", "0")).strip("% ") or 0)
                except ValueError:
                    cpu = 0.0
                m = re.match(r"([\d.]+)\s*([KMG]i?B)", str(c.get("mem", "")))
                mb = float(m.group(1)) * {"K": 1 / 1024, "M": 1, "G": 1024}[m.group(2)[0]] if m else 0.0
                s = run.server.setdefault(nm, {"cpuPeak": 0.0, "memPeak": 0.0})
                s["cpuPeak"] = round(max(s["cpuPeak"], cpu), 1)
                s["memPeak"] = round(max(s["memPeak"], mb), 1)
        await asyncio.sleep(4)


async def _drive(run: Run, sampler) -> None:
    global _active
    import httpx
    cfg = run.cfg
    sam = asyncio.create_task(_sample_server(run, sampler)) if sampler else None
    lock = asyncio.Lock()
    nxt = [time.time()]
    gap = 1.0 / cfg["rps"] if cfg["rps"] else 0.0
    idx = [0]
    end_at = run.t0 + cfg["duration"]
    limits = httpx.Limits(max_connections=cfg["users"] + 5, max_keepalive_connections=cfg["users"] + 5)

    async def worker(i: int, cx: "httpx.AsyncClient") -> None:
        if cfg["ramp"]:
            await asyncio.sleep(cfg["ramp"] * i / cfg["users"])
        run.active += 1
        try:
            while time.time() < end_at and not run.stop_flag:
                if gap:
                    async with lock:
                        slot = max(time.time(), nxt[0])
                        nxt[0] = slot + gap
                    if slot >= end_at:
                        break
                    if slot > time.time():
                        await asyncio.sleep(slot - time.time())
                t = cfg["targets"][idx[0] % len(cfg["targets"])]
                idx[0] += 1
                h = dict(cfg["headers"])
                if t["body"] and not any(k.lower() == "content-type" for k in h):
                    h["Content-Type"] = "application/json"
                t1 = time.perf_counter()
                st, err, size = None, None, 0
                try:
                    r = await cx.request(t["method"], run.base + t["path"], content=t["body"].encode("utf-8") if t["body"] else None, headers=h)
                    st, size = r.status_code, len(r.content)
                except httpx.TimeoutException:
                    err = "Timeout"
                except httpx.HTTPError as e:
                    err = type(e).__name__
                except Exception as e:  # noqa: BLE001
                    err = type(e).__name__
                run.record((time.perf_counter() - t1) * 1000, st, err, size)
                if cfg["stopErr"] and run.total >= 50 and 100 * run.fail / run.total >= cfg["stopErr"]:
                    run.reason = f"Stopped automatically: {cfg['stopErr']}% of requests failed"
                    run.stop_flag = True
        finally:
            run.active -= 1

    try:
        async with httpx.AsyncClient(timeout=cfg["timeout"], follow_redirects=False, limits=limits, verify=True) as cx:
            ws = [asyncio.create_task(worker(i, cx)) for i in range(cfg["users"])]
            await asyncio.gather(*ws, return_exceptions=True)
        run.state = "stopped" if run.stop_flag else "done"
    except Exception as e:  # noqa: BLE001
        run.state, run.reason = "error", f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        run.t_end = time.time()
        if run.state == "running":
            run.state = "done"
        if sam:
            sam.cancel()
        _active = None
