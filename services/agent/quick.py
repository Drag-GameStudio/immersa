"""Messages a script can answer: no Claude, no tokens.

A typed message in the DevOps / Tests chat that is nothing but a plain request ("logs api", "status", "restart web", "run tests", "coverage") is answered by Immersa itself.
Anything with a question word or any other content goes to Claude as before. The rules are deliberately strict: a wrong match costs the user more than a spent token."""
from __future__ import annotations

import re

MAX_LEN = 60  # longer messages are conversations, not commands
SERVICE = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,40}"
FILLER = r"(?:(?:please|пожалуйста|покажи|показать|show|give me|дай|дай мне|открой|выведи|мне)\s+)*"
THINKY = re.compile(r"\b(why|how|what|почему|как|зачем|что делать|не работает|ошибк|error|fail|fix|исправ|почин|измени|удали|delete|remove|deploy|задеплой)\b", re.I)

DEVOPS = [
    (re.compile(rf"^{FILLER}(?:статус|status|состояние|контейнеры|containers|ps|что запущено|what'?s running)$", re.I), lambda m: ["ps"]),
    (re.compile(rf"^{FILLER}(?:логи|лог|logs?)(?:\s+(?:сервиса\s+|of\s+)?(?P<svc>{SERVICE}))?(?:\s+(?P<n>\d{{1,4}}))?$", re.I),
     lambda m: ["logs", *([m["svc"]] if m["svc"] else []), *(["--tail", m["n"]] if m["n"] else [])]),
    (re.compile(rf"^{FILLER}(?:тома|volumes|данные|data volumes)$", re.I), lambda m: ["volumes"]),
    (re.compile(rf"^{FILLER}(?:info|инфо|информацию|адрес сайта|url|где (?:задеплоен\w*|развернут\w*))$", re.I), lambda m: ["info"]),
    (re.compile(rf"^(?:проверь|validate|check)\s+(?:compose|конфиг|config)$", re.I), lambda m: ["config"]),
    (re.compile(rf"^(?:перезапусти|рестарт|restart)\s+(?P<svc>{SERVICE})$", re.I), lambda m: ["restart", m["svc"]]),
    (re.compile(r"^(?:запусти |run |сделай )?(?:полный )?(?:тест|test|проверку)(?: сайта)?$", re.I), lambda m: ["test"]),
]
TESTS = [
    (re.compile(r"^(?:запусти|run|прогони|выполни)\s+(?:все\s+|all\s+)?(?:сохран\w+\s+|saved\s+)?(?:тесты|tests)$", re.I), "run"),
    (re.compile(r"^(?:сколько тестов|how many tests|покрытие(?: тестов)?|coverage|что не покрыто|what is not covered|что не покрыто тестами)$", re.I), "coverage"),
]


def match(ch: str, text: str):
    """-> ("op", [immersa-devops args]) | ("suite", None) | ("coverage", None) | None"""
    t = " ".join((text or "").strip().rstrip("?!.").split())
    if not t or len(t) > MAX_LEN or "\n" in (text or "").strip() or THINKY.search(t):
        return None
    if ch == "devops":
        for rx, mk in DEVOPS:
            m = rx.match(t)
            if m:
                return "op", mk(m)
    elif ch == "tests":
        for rx, what in TESTS:
            if rx.match(t):
                return (("suite", None) if what == "run" else ("coverage", None))
    return None


def tail(out: str, lines: int = 40, chars: int = 3500) -> str:
    """The end of a long output (the latest log lines matter most), cut at a line boundary."""
    rows = (out or "").strip().splitlines()
    body = "\n".join(rows[-lines:])
    if len(body) > chars:
        body = body[-chars:].split("\n", 1)[-1]
    more = len(rows) - len(body.splitlines())
    return (f"… {more} earlier line(s) not shown\n" if more > 0 else "") + body


def coverage_text(info: dict) -> str:
    cov = info.get("coverage") or {}
    head = f"{info.get('count', 0)} saved test(s)"
    if info.get("byGroup"):
        head += " — " + ", ".join(f"{g}: {n}" for g, n in info["byGroup"].items())
    if not cov:
        return head + ". Coverage per endpoint is unknown until the architecture has endpoints."
    left = cov.get("uncovered") or []
    return (head + f". Endpoints with a test: {cov.get('covered', 0)} of {cov.get('total', 0)}." +
            (("\nWithout a test:\n" + "\n".join("- " + x for x in left)) if left else " Everything is covered."))
