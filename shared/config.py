"""Shared config for all Immersa services."""
from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.0.0"
DATA = ROOT / "data"
LOGS = ROOT / "logs"
SPECS = ROOT / "specs"
CERTS = ROOT / "certs"
WEB = ROOT / "web"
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

IS_WIN = os.name == "nt"
HOME = Path.home()

HTTP_PORT = int(os.getenv("HTTP_PORT", "8080"))
HTTPS_PORT = int(os.getenv("PORT", "8443"))
PORTS = {"gateway": HTTP_PORT, "projects": 8101, "agent": 8102, "vcs": 8103, "speech": 8104}


def service_url(name: str) -> str:
    return f"http://127.0.0.1:{PORTS[name]}"


INTERNAL_TOKEN = os.getenv("IMMERSA_INTERNAL_TOKEN", "")

CLAUDE_CMD = os.getenv("CLAUDE_CMD", "claude")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "")
# Экономия токенов: быстрая модель — для планов, анализа, логики, цен и DevOps; умная — для проектирования и кода.
CLAUDE_MODEL_FAST = os.getenv("CLAUDE_MODEL_FAST", "sonnet")
CLAUDE_MODEL_LIGHT = os.getenv("CLAUDE_MODEL_LIGHT", "haiku")  # simple checks (cheapest)
CLAUDE_MODEL_SMART = os.getenv("CLAUDE_MODEL_SMART", CLAUDE_MODEL)  # пусто = модель по умолчанию в Claude Code
SESSION_RESET_TOKENS = int(os.getenv("SESSION_RESET_TOKENS", "150000"))  # выше — сессия сжимается в краткую выжимку и начинается заново
CLAUDE_EXTRA = [a for a in os.getenv("CLAUDE_EXTRA_ARGS", "").split(" ") if a]
FULL_ACCESS = os.getenv("CLAUDE_FULL_ACCESS", "").lower() in ("1", "true", "yes")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
STT_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_STT_MODELS", "gemini-flash-lite-latest,gemini-flash-latest,gemini-3.5-flash").split(",") if m.strip()]
TTS_MODELS = [m.strip() for m in os.getenv(
    "GEMINI_TTS_MODELS", "gemini-2.5-flash-preview-tts,gemini-2.5-flash-tts,gemini-2.5-flash-lite-preview-tts").split(",") if m.strip()]
TTS_VOICE = os.getenv("GEMINI_TTS_VOICE", "Charon")
