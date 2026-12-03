"""Вызовы между сервисами и публикация событий в шину (gateway)."""
from __future__ import annotations

from typing import Any

import httpx

from .config import INTERNAL_TOKEN, service_url


class ServiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=5.0),
                                    headers={"x-internal-token": INTERNAL_TOKEN}, trust_env=False)
    return _client


async def call(service: str, method: str, path: str, *, json: Any = None, params: dict | None = None,
               timeout: float = 60.0) -> Any:
    try:
        r = await client().request(method, service_url(service) + path, json=json, params=params, timeout=timeout)
    except httpx.HTTPError as e:
        raise ServiceError(503, f"service {service} unavailable: {e.__class__.__name__}") from e
    if r.status_code >= 400:
        msg = r.text
        try:
            j = r.json()
            msg = j.get("error") or j.get("detail") or msg
        except ValueError:
            pass
        raise ServiceError(r.status_code, str(msg)[:500])
    if "json" in r.headers.get("content-type", ""):
        return r.json()
    return r.text


async def publish(event: dict) -> None:
    """Событие в общую шину: gateway раздаёт его всем клиентам (VR и ПК) через SSE."""
    try:
        await client().post(service_url("gateway") + "/internal/events", json=event, timeout=5.0)
    except httpx.HTTPError:
        pass


async def activity(pid: str, job: str, kind: str, text: str) -> None:
    await publish({"type": "activity", "pid": pid, "job": job, "kind": kind, "text": text})
