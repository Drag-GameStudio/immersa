"""Мелкие утилиты."""
from __future__ import annotations

import datetime as _dt
import re
import secrets
import socket
import time

_TR = {"а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "е": "e", "є": "ye", "ё": "e", "ж": "zh", "з": "z",
       "и": "i", "і": "i", "ї": "yi", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
       "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ы": "y",
       "ь": "", "э": "e", "ю": "yu", "я": "ya"}


def slug(s: str, limit: int = 30) -> str:
    t = "".join(_TR.get(ch, ch) for ch in str(s or "").lower())
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:limit].rstrip("-")
    return t or "project"


def new_id(n: int = 4) -> str:
    return secrets.token_hex(n)


def now_ms() -> int:
    return int(time.time() * 1000)


def stamp() -> str:
    return _dt.datetime.utcnow().strftime("%Y%m%d-%H%M")


def lan_ips() -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # основной интерфейс (без реальной отправки пакетов)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))
