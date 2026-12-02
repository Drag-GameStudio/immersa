"""speech — распознавание речи. Сейчас Gemini; интерфейс готов под локальный Whisper."""
from __future__ import annotations

from pydantic import BaseModel

from shared.app import AppError, make_app
import httpx

from shared.config import GEMINI_API_KEY, STT_MODELS

app = make_app("speech")
_http = httpx.AsyncClient(timeout=60.0)  # отдельный клиент: внутренний токен наружу не уходит
PROMPT = "Дословно транскрибируй речь из аудио (русский, украинский или английский). Верни только распознанный текст."


class SttIn(BaseModel):
    audio: str  # WAV 16 кГц, base64


@app.get("/info")
async def info():
    return {"provider": "gemini", "model": STT_MODELS[0] if STT_MODELS else None, "ready": bool(GEMINI_API_KEY)}


@app.post("/stt")
async def stt(b: SttIn):
    if not GEMINI_API_KEY:
        raise AppError(400, "Для голоса нужен GEMINI_API_KEY в .env (или пиши текстом с ПК)")
    last = "STT недоступен"
    for model in STT_MODELS:
        try:
            r = await _http.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": GEMINI_API_KEY},
                json={"contents": [{"role": "user", "parts": [{"text": PROMPT}, {"inlineData": {"mimeType": "audio/wav", "data": b.audio}}]}],
                      "generationConfig": {"temperature": 0}},
                timeout=60.0)
            j = r.json() if r.content else {}
            if r.status_code >= 400:
                last = f"STT {model}: {(j.get('error') or {}).get('message') or r.status_code}"
                continue
            parts = ((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if text:
                return {"text": text, "model": model}
            last = "Речь не распознана"
        except Exception as e:  # сеть, таймаут, неверный JSON
            last = f"STT {model}: {e.__class__.__name__}"
    raise AppError(502, last)
