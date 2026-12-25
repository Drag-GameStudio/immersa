"""Shared config for all Immersa services."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

# Two kinds of folders:
#   RES  - files that ship with the program and are only read (web/, tools/, server scripts);
#   ROOT - where Immersa writes (data, logs, certs, .env, projects). From source both are the repository folder.
# In the Windows installer build (PyInstaller) the program lives in "Program Files" (read-only), so ROOT is
# %LOCALAPPDATA%\Immersa (or IMMERSA_HOME). IMMERSA_FROZEN_TEST=1 lets the tests simulate this build on any system.
FROZEN = bool(getattr(sys, "frozen", False)) or os.environ.get("IMMERSA_FROZEN_TEST") == "1"
_SRC = Path(__file__).resolve().parents[1]
RES = Path(getattr(sys, "_MEIPASS", _SRC)) if getattr(sys, "frozen", False) else _SRC
if FROZEN:
    ROOT = Path(os.environ.get("IMMERSA_HOME") or (Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "Immersa"))
    ROOT.mkdir(parents=True, exist_ok=True)
else:
    ROOT = _SRC
_OVL = os.environ.get("IMMERSA_OVERLAY")  # set by Immersa.exe when a downloaded update (no installer) is active: its files replace the built-in ones
if _OVL and (Path(_OVL) / "VERSION").is_file():
    RES = Path(_OVL)


def _read_version() -> str:
    """The version lives in ONE place: the VERSION file in the repository root (tools/release.py changes it)."""
    for base in (RES, _SRC):
        try:
            v = (base / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if re.fullmatch(r"\d+(\.\d+){1,3}", v):
            return v
    return "0.0.0"


VERSION = _read_version()
DATA = ROOT / "data"
LOGS = ROOT / "logs"
SPECS = ROOT / "specs"
CERTS = ROOT / "certs"
WEB = RES / "web"
for _d in (DATA, LOGS, SPECS, CERTS):
    _d.mkdir(parents=True, exist_ok=True)


def _load_env() -> None:
    p = ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(2).strip("\"'")


_load_env()


# ---------------- keys the user pastes in Settings → Keys (stored in .env) ----------------
KEYS = [
    {"name": "GEMINI_API_KEY", "title": "Google Gemini", "feature": "voice",
     "use": "Voice input and spoken replies. Everything else works without it.",
     "url": "https://aistudio.google.com/apikey", "free": True},
    {"name": "IMMERSA_GITHUB_TOKEN", "title": "GitHub", "feature": "github", "private": True,
     "use": "Publish projects, push, pull and open pull requests (Code → Versions). Make a fine-grained token with Contents and Pull requests: read and write (Administration too, if Immersa should create repositories). Not needed when you are signed in to the GitHub CLI.",
     "url": "https://github.com/settings/personal-access-tokens/new", "free": True},
]
# These never enter the environment of the services: every program started from here (Claude, the tests of a project, a build) would inherit them. env_value() reads them from the file.
PRIVATE_KEYS = {k["name"] for k in KEYS if k.get("private")}
for _k in PRIVATE_KEYS:
    os.environ.pop(_k, None)
_env_cache: tuple[float, dict] = (0.0, {})


def env_value(name: str) -> str:
    """Current value from .env (re-read when the file changes), so a key saved in Settings works without a restart."""
    global _env_cache
    p = ROOT / ".env"
    try:
        mt = p.stat().st_mtime
    except OSError:
        return os.environ.get(name, "")
    if mt != _env_cache[0]:
        vals = {}
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
            if m:
                vals[m.group(1)] = m.group(2).strip("\"'")
        _env_cache = (mt, vals)
    return _env_cache[1].get(name) or os.environ.get(name, "")


def set_env(name: str, value: str) -> None:
    """Write NAME=value into .env (replace the line or add it); empty value clears it."""
    p = ROOT / ".env"
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else []
    out, done = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(name)}\s*=", line):
            out.append(f"{name}={value}"); done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{name}={value}")
    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    if name not in PRIVATE_KEYS:
        os.environ[name] = value

IS_WIN = os.name == "nt"
HOME = Path.home()

HTTP_PORT = int(os.getenv("HTTP_PORT", "8080"))
HTTPS_PORT = int(os.getenv("PORT", "8443"))
_OFF = int(os.getenv("IMMERSA_PORT_OFFSET", "0"))  # tests / a second copy next to a running Immersa: shifts the internal service ports
PORTS = {"gateway": HTTP_PORT, "projects": 8101 + _OFF, "agent": 8102 + _OFF, "vcs": 8103 + _OFF, "speech": 8104 + _OFF}


def service_url(name: str) -> str:
    return f"http://127.0.0.1:{PORTS[name]}"


INTERNAL_TOKEN = os.getenv("IMMERSA_INTERNAL_TOKEN", "")

CLAUDE_CMD = os.getenv("CLAUDE_CMD", "claude")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "")
# Экономия токенов: быстрая модель — для планов, анализа, логики, цен и DevOps; умная — для проектирования и кода.
CLAUDE_MODEL_FAST = os.getenv("CLAUDE_MODEL_FAST", "sonnet")
CLAUDE_MODEL_LIGHT = os.getenv("CLAUDE_MODEL_LIGHT", "haiku")  # simple checks (cheapest)
CHEAP_FIRST = os.getenv("IMMERSA_CHEAP_FIRST", "").lower() in ("1", "true", "yes")  # routine fixes: the light model tries first, the normal one only if that did not work
CLAUDE_MODEL_SMART = os.getenv("CLAUDE_MODEL_SMART", CLAUDE_MODEL)  # пусто = модель по умолчанию в Claude Code
CHAN_RESET_TOKENS = int(os.getenv("CHAN_RESET_TOKENS", "30000"))  # DevOps / Tests chats: above this the Claude session is dropped (no AI summary, the recent messages are replayed)
SESSION_RESET_TOKENS = int(os.getenv("SESSION_RESET_TOKENS", "45000"))  # выше — сессия сжимается в краткую выжимку и начинается заново
CLAUDE_EXTRA = [a for a in os.getenv("CLAUDE_EXTRA_ARGS", "").split(" ") if a]
FULL_ACCESS = os.getenv("CLAUDE_FULL_ACCESS", "").lower() in ("1", "true", "yes")

STT_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_STT_MODELS", "gemini-flash-lite-latest,gemini-flash-latest,gemini-3.5-flash").split(",") if m.strip()]
TTS_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_TTS_MODELS", "gemini-2.5-flash-preview-tts,gemini-2.5-flash-tts,gemini-2.5-flash-lite-preview-tts").split(",") if m.strip()]
TTS_VOICE = os.getenv("GEMINI_TTS_VOICE", "Charon")
