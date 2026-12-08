"""Request guards and CORS for the hosted API."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from easymigrate.web.settings import WebSettings

HEADER = "X-EasyMigrate"
MAX_BODY_BYTES = 64 * 1024
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _content_length(request: Request) -> int | None:
    try:
        return int(request.headers.get("content-length") or 0)
    except ValueError:
        return None


async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Mutating requests must carry the custom header (it forces a CORS preflight, so a
    cross-site form can never act) and a small body; every response gets security headers."""
    response: Response
    if request.method in _SAFE_METHODS:
        response = await call_next(request)
    elif request.headers.get(HEADER) != "1":
        response = JSONResponse(status_code=403, content={"detail": f"missing {HEADER} header"})
    else:
        length = _content_length(request)
        if length is None:
            response = JSONResponse(status_code=400, content={"detail": "bad Content-Length"})
        elif length > MAX_BODY_BYTES:
            response = JSONResponse(status_code=413, content={"detail": "request too large"})
        else:
            response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


def install(app: FastAPI, settings: WebSettings) -> None:
    app.middleware("http")(guard)
    origins = [settings.origin]
    if settings.dev:
        origins.append("http://localhost:5173")
    # Added after `guard`, so it is the outer layer: a 403/413 from `guard` still carries
    # CORS headers and the browser shows our message instead of a network error.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", HEADER],
        expose_headers=["Content-Disposition"],
    )
