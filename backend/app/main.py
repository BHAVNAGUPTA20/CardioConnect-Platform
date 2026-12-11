"""FastAPI application: middleware (request id, PHI-free logs, metrics, security
headers, rate limits) and router wiring."""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware

from .audit import request_id_var
from .config import get_settings
from .db import dispose_engine, engine
from .routers import auth, clinical, diet, monitoring, oversight, patients

API_PREFIX = "/api/v1"

log = logging.getLogger("cardioconnect")
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(message)s"))
log.addHandler(_handler)
log.setLevel(logging.INFO)
log.propagate = False

REQ_LATENCY = Histogram(
    "cc_request_seconds",
    "Request latency",
    ["method", "route", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
REQ_ERRORS = Counter("cc_request_errors_total", "5xx responses", ["route"])
RATE_LIMITED = Counter("cc_rate_limited_total", "Requests rejected by rate limiting", ["bucket"])


class RateLimiter:
    """Fixed one-minute windows, per worker process. For several hosts, replace with Redis."""

    def __init__(self) -> None:
        self.windows: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))
        self._last_sweep = 0

    def hit(self, key: str, limit: int) -> bool:
        minute = int(time.time() // 60)
        win, n = self.windows[key]
        if win != minute:
            win, n = minute, 0
        n += 1
        self.windows[key] = (win, n)
        if minute != self._last_sweep:
            self._last_sweep = minute
            for k in [k for k, (w, _) in self.windows.items() if w < minute - 1]:
                del self.windows[k]
        return n <= limit


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    hops = get_settings().trusted_proxy_hops
    xff = request.headers.get("x-forwarded-for")
    if xff and hops > 0:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-min(hops, len(parts))]
    return request.client.host if request.client else "unknown"


class ObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        s = get_settings()
        rid = request.headers.get("x-request-id") or str(uuid.uuid4())
        if len(rid) > 36:
            rid = rid[:36]
        token = request_id_var.set(rid)
        start = time.perf_counter()

        # --- rate limiting -------------------------------------------------
        path = request.url.path
        auth_header = request.headers.get("authorization", "")
        if path.endswith(("/auth/login", "/auth/activate", "/auth/refresh")):
            bucket, limit = f"auth:{client_ip(request)}", s.login_rate_limit_per_minute
        elif auth_header.lower().startswith("bearer "):
            bucket = "tok:" + hashlib.sha256(auth_header.encode()).hexdigest()[:20]
            limit = s.rate_limit_per_minute
        else:
            bucket, limit = f"ip:{client_ip(request)}", s.rate_limit_per_minute
        if not limiter.hit(bucket, limit):
            RATE_LIMITED.labels(bucket.split(":")[0]).inc()
            request_id_var.reset(token)
            return JSONResponse(
                {"detail": {"code": "rate_limited"}},
                status_code=429,
                headers={"Retry-After": "60", "X-Request-ID": rid},
            )

        status_code = 500
        try:
            response: Response = await call_next(request)
            status_code = response.status_code
        except Exception:
            log.exception(json.dumps({"event": "unhandled", "request_id": rid}))
            response = JSONResponse({"detail": {"code": "internal_error", "request_id": rid}}, status_code=500)
        finally:
            elapsed = time.perf_counter() - start
            route = getattr(request.scope.get("route"), "path", "unmatched")
            REQ_LATENCY.labels(request.method, route, str(status_code)).observe(elapsed)
            if status_code >= 500:
                REQ_ERRORS.labels(route).inc()
            # PHI-free access log: route template (no ids/query strings), no bodies, role only.
            log.info(
                json.dumps(
                    {
                        "ts": round(time.time(), 3),
                        "request_id": rid,
                        "method": request.method,
                        "route": route,
                        "status": status_code,
                        "ms": round(elapsed * 1000, 1),
                        "role": getattr(request.state, "actor_role", None),
                    }
                )
            )
            request_id_var.reset(token)

        response.headers["X-Request-ID"] = rid
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if s.environment == "production":
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings().validate_for_runtime()
    engine()
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    s = get_settings()
    docs = s.environment != "production"
    app = FastAPI(
        title="CardioConnect API",
        version="0.2.0",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs" if docs else None,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs else None,
        redoc_url=None,
    )
    app.add_middleware(ObservabilityMiddleware)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        # Return field paths and messages but never echo submitted values (may be PHI).
        errs = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()]
        return JSONResponse({"detail": {"code": "validation_error", "errors": errs}}, status_code=422)

    for r in (
        auth.router,
        auth.staff_router,
        patients.router,
        clinical.router,
        monitoring.router,
        diet.router,
        oversight.router,
    ):
        app.include_router(r, prefix=API_PREFIX)

    @app.get(f"{API_PREFIX}/health")
    async def health():
        async with engine().connect() as conn:
            await conn.execute(text("SELECT 1"))
        return {"status": "ok", "version": app.version}

    @app.get("/metrics")
    async def metrics(request: Request):
        token = get_settings().metrics_token
        if not token or request.headers.get("authorization") != f"Bearer {token}":
            return PlainTextResponse("forbidden", status_code=403)
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
