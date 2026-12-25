"""The rule: a server with a rate limiter gets a test key.

Automatic tests send many requests in a few seconds; a rate limiter answers them with 429 and the tests say nothing about the product. So the limiter must let requests through whose header
X-Immersa-Test carries the value of the environment variable IMMERSA_TEST_TOKEN (one secret per project, made by Immersa, never in Git). This module finds, by reading the code, whether there is
a limiter and whether it already knows the key; when it does not, Claude is sent to add it BEFORE the tests are written (app.py: ensure_test_key). The key opens the limiter only - never the sign-in.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SKIP = {".git", "node_modules", ".immersa_cache", ".immersa", "__pycache__", "venv", ".venv", "env", "dist", "build", ".next", "coverage", "tests", "test", "__tests__", "spec", "e2e", "docs", "vendor", "site-packages", "target", "bin", "obj"}
CODE = (".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rb", ".php", ".java", ".kt", ".cs", ".rs", ".ex", ".exs", ".conf", ".yml", ".yaml", ".toml", ".properties")
PLAIN = ("Caddyfile", "nginx.conf")
# a limiter that is switched on in the code or in the proxy (not only a dependency that is installed)
LIMITS = [(re.compile(p, re.I), what) for p, what in (
    (r"\bfrom\s+slowapi\b|\bimport\s+slowapi\b|\b\w*limiter\.limit\(", "slowapi / a limiter decorator"), (r"flask_limiter", "Flask-Limiter"), (r"fastapi_limiter|\bRateLimiter\(", "fastapi-limiter"),
    (r"django_ratelimit|@ratelimit\(|DEFAULT_THROTTLE_(CLASSES|RATES)|throttle_classes|(User|Anon|Scoped)RateThrottle", "Django throttling"), (r"django-?axes|\baxes\.middleware", "django-axes"),
    (r"express-rate-limit|express-slow-down|\brateLimit\s*\(\s*\{", "express-rate-limit"), (r"rate-limiter-flexible|RateLimiter(Memory|Redis|Postgres|Mongo)\b", "rate-limiter-flexible"),
    (r"@nestjs/throttler|ThrottlerModule|@Throttle\(", "NestJS throttler"), (r"@fastify/rate-limit|fastify-rate-limit|koa-ratelimit|hono-rate-limiter|@upstash/ratelimit", "a rate-limit plugin"),
    (r"golang\.org/x/time/rate|didip/tollbooth|ulule/limiter|httprate\.Limit", "a Go rate limiter"), (r"Rack::Attack", "Rack::Attack"), (r"['\"]throttle:|RateLimiter::(for|attempt|hit)", "Laravel throttle"),
    (r"bucket4j|resilience4j\.ratelimiter|@RateLimiter\(", "a Java rate limiter"), (r"AddRateLimiter|UseRateLimiter|EnableRateLimiting|AspNetCoreRateLimit", "ASP.NET rate limiting"),
    (r"tower_governor|actix_governor|actix-governor", "a Rust rate limiter"), (r"^\s*limit_req(_zone)?\s", "nginx limit_req"), (r"^\s*rate_limit\s*\{", "Caddy rate_limit"),
    (r"(status_code|status|code|statusCode)\W{1,12}429\b|\b429\s*,|HTTP_429|TOO_MANY_REQUESTS|StatusTooManyRequests|TooManyRequests", "an answer 429"))]
KEY = re.compile(r"IMMERSA_TEST_TOKEN")
HEADER = re.compile(r"x[-_]immersa[-_]test", re.I)
SAFE_EQ = re.compile(r"compare_digest|timingSafeEqual|constant_time_compare|ConstantTimeCompare|FixedTimeEquals|hash_equals|secure_compare|MessageDigest\.isEqual|ct_eq|constantTimeEquals", re.I)
OUT_429 = re.compile(r"→ 429\b")


def _files(root: Path, limit: int = 4000):
    n = 0
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP and not x.startswith(".")]
        for f in sorted(names):
            if (f.endswith(CODE) or f in PLAIN) and not re.search(r"(^|[._-])(test|spec)s?[._]|_test\.|\.lock|lock\.ya?ml$", f):
                n += 1
                if n > limit:
                    return
                yield Path(d) / f


def scan(root: str | Path) -> dict:
    """{"limited", "key", "places": [{"file", "line", "what"}], "keyFiles": [...], "unsafe": bool}. key = some source file reads both the variable and the header."""
    root = Path(root)
    places, keys, header, var, safe = [], [], False, False, False
    for f in _files(root):
        try:
            if f.stat().st_size > 400_000:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        rel = f.relative_to(root).as_posix()
        lines = [("" if ln.lstrip().startswith(("#", "//", "*")) else ln) for ln in text.splitlines()]
        code = "\n".join(lines)
        compose = f.name.startswith(("docker-compose", "compose."))
        if KEY.search(code) and not compose:
            var = True
            keys.append(rel)
            safe = safe or bool(SAFE_EQ.search(code))
        if HEADER.search(code) and not compose:
            header = True
        if compose:
            continue
        for i, ln in enumerate(lines, 1):
            hit = next((w for rx, w in LIMITS if rx.search(ln)), None)
            if hit and len(places) < 40:
                places.append({"file": rel, "line": i, "what": hit})
                if sum(p["file"] == rel for p in places) >= 4:
                    break
    # only "answers 429" in one place that handles the answer of ANOTHER service (a client that waits and repeats) is not a limiter
    real = [p for p in places if p["what"] != "an answer 429"]
    own = [p for p in places if p["what"] == "an answer 429" and re.search(r"raise|abort|return|res\.|response|status\(|send|throw|new\s|http\.Error|render", _line(root, p), re.I)
           and not re.search(r"==|===|\bin\b|\.status_code\s*=|retry", _line(root, p), re.I)]
    return {"limited": bool(real or own), "key": var and header, "places": real + own, "keyFiles": keys[:6], "unsafe": var and header and not safe}


def _line(root: Path, p: dict) -> str:
    try:
        return (root / p["file"]).read_text(encoding="utf-8", errors="ignore").splitlines()[p["line"] - 1]
    except (OSError, IndexError):
        return ""


def refused(rows: list[dict]) -> int:
    """How many results of a run were answered with 429."""
    return sum(bool(OUT_429.search(str(r.get("detail") or "").splitlines()[0] if r.get("detail") else "")) for r in rows if not r.get("ok"))


def prompt(head: str, s: dict, support: str, seen: int = 0) -> str:
    where = "\n".join(f"  - {p['file']}:{p['line']} ({p['what']})" for p in s["places"][:20])
    return (f"{head}\n\nRULE: a server with a rate limiter must have a test key, otherwise the automatic tests are answered with 429 and check nothing.\n"
            + (f"{seen} test request(s) were just answered with 429.\n" if seen else "")
            + (f"Found limiters:\n{where}\n" if where else "The limiter was not found by the script: look for middleware, decorators, the proxy configuration.\n")
            + ("The key exists but is compared with a plain ==: use a constant-time comparison.\n" if s["unsafe"] else "The key is NOT there yet: add it now.\n")
            + f"\n{support}\n"
            "Every limiter in the list must know the key (one shared function, used by all of them); a limiter in the proxy too (nginx: a map on the header that empties the limit key; the value comes from the environment "
            "through a template). Without the header, with a wrong value and with an empty IMMERSA_TEST_TOKEN the limiter works exactly as before.\n"
            "Add two short tests to the project's own tests if it has them: the right key passes the limiter, a wrong key does not.\n"
            "Change nothing else. Do not run, build or deploy anything. Final answer: one line - where the key is checked.")
