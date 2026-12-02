"""Базовая сборка FastAPI-приложения сервиса: единый формат ошибок и внутренний токен."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .client import ServiceError
from .config import INTERNAL_TOKEN, PORTS


class AppError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def make_app(name: str, *, internal_only: bool = True) -> FastAPI:
    app = FastAPI(title=f"VR Stack Builder · {name}", version="4.0")
    log = logging.getLogger(name)

    if internal_only:
        @app.middleware("http")
        async def _token(request: Request, call_next):
            if request.url.path not in ("/health", "/docs", "/openapi.json") and INTERNAL_TOKEN and \
                    request.headers.get("x-internal-token") != INTERNAL_TOKEN:
                return JSONResponse({"error": "forbidden"}, status_code=403)
            return await call_next(request)

    @app.exception_handler(AppError)
    async def _app_error(_: Request, e: AppError):
        return JSONResponse({"error": e.message}, status_code=e.status)

    @app.exception_handler(ServiceError)
    async def _svc_error(_: Request, e: ServiceError):
        return JSONResponse({"error": e.message}, status_code=e.status)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, e: StarletteHTTPException):
        return JSONResponse({"error": str(e.detail)}, status_code=e.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        return JSONResponse({"error": "некорректный запрос: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:3])}, status_code=422)

    @app.exception_handler(Exception)
    async def _any(_: Request, e: Exception):
        log.exception("необработанная ошибка")
        return JSONResponse({"error": f"{e.__class__.__name__}: {e}"}, status_code=500)

    @app.get("/health")
    async def health():
        return {"ok": True, "service": name, "port": PORTS.get(name)}

    return app


def run(app_path: str, name: str) -> None:
    import logging
    import uvicorn
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)  # обрывы соединений на Windows — не ошибки
    uvicorn.run(app_path, host="127.0.0.1", port=PORTS[name], log_level="warning", access_log=False)
