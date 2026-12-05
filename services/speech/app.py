"""speech — распознавание речи. Сейчас Gemini; интерфейс готов под локальный Whisper."""
from __future__ import annotations

from pydantic import BaseModel

from shared.app import AppError, make_app
import httpx

from shared.config import STT_MODELS, TTS_MODELS, TTS_VOICE, env_value

app = make_app("speech")
_http = httpx.AsyncClient(timeout=60.0)  # отдельный клиент: внутренний токен наружу не уходит
PROMPT = "Transcribe the speech in this audio verbatim, in whatever language is spoken. Return only the transcribed text."


class SttIn(BaseModel):
    audio: str  # WAV 16 кГц, base64


@app.get("/info")
async def info():
    return {"provider": "gemini", "model": STT_MODELS[0] if STT_MODELS else None, "ready": bool(env_value("GEMINI_API_KEY"))}


@app.post("/stt")
async def stt(b: SttIn):
    key = env_value("GEMINI_API_KEY")
    if not key:
        raise AppError(400, "Voice needs a Gemini key: Settings → Keys (or type on the PC)")
    last = "Speech-to-text unavailable"
    for model in STT_MODELS:
        try:
            r = await _http.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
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
            last = "Speech not recognized"
        except Exception as e:  # сеть, таймаут, неверный JSON
            last = f"STT {model}: {e.__class__.__name__}"
    raise AppError(502, last)


# ---------------- озвучка коротких ответов Claude ----------------
import base64
import hashlib
import struct

_tts_cache: dict[str, str] = {}
_tts_dead: set[str] = set()  # модели, которых нет у этого ключа — больше не дёргаем


class TtsIn(BaseModel):
    text: str


def wav(pcm: bytes, rate: int = 24000) -> bytes:
    return (b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(pcm)) + pcm)


@app.post("/tts")
async def tts(b: TtsIn):
    text = " ".join(b.text.split())[:600]
    if not text:
        raise AppError(400, "Empty text")
    key = env_value("GEMINI_API_KEY")
    if not key:
        raise AppError(400, "No Gemini key: Settings → Keys")
    key = hashlib.sha1(text.encode()).hexdigest()
    if key in _tts_cache:
        return {"audio": _tts_cache[key], "cached": True}
    last = "Text-to-speech unavailable"
    for model in TTS_MODELS:
        if model in _tts_dead:
            continue
        try:
            r = await _http.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                json={"contents": [{"role": "user", "parts": [{"text": f"Say this calmly and warmly, in the language it is written in: {text}"}]}],
                      "generationConfig": {"responseModalities": ["AUDIO"],
                                           "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": TTS_VOICE}}}}},
                timeout=45.0)
            j = r.json() if r.content else {}
            if r.status_code >= 400:
                last = f"TTS {model}: {(j.get('error') or {}).get('message') or r.status_code}"
                if r.status_code in (400, 404):
                    _tts_dead.add(model)
                continue
            parts = ((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            data = next((p["inlineData"] for p in parts if p.get("inlineData")), None)
            if not data:
                last = f"TTS {model}: no audio"
                continue
            rate = 24000
            for kv in str(data.get("mimeType", "")).split(";"):
                if kv.strip().startswith("rate="):
                    rate = int(kv.split("=")[1])
            audio = base64.b64encode(wav(base64.b64decode(data["data"]), rate)).decode()
            if len(_tts_cache) > 60:
                _tts_cache.pop(next(iter(_tts_cache)))
            _tts_cache[key] = audio
            return {"audio": audio, "model": model}
        except Exception as e:
            last = f"TTS {model}: {e.__class__.__name__}"
    raise AppError(502, last)
