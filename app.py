"""FastAPI application entry point for Pharmacy_check."""

from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import os
import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import config
from database.seed import seed_database
from routes import intelligence_routes, inventory_routes, network_routes, pages

logger = logging.getLogger("pharmacy_check")

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Paths that render the single-page app; everything else mutating is an API write.
SAFE_FETCH_SITES = {"same-origin", "none"}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(self), geolocation=(), microphone=()",
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "img-src 'self' data:; script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; connect-src 'self'; form-action 'self'"
    ),
}

# Simple in-process guard against write floods from a single client.
_write_timestamps: dict[str, deque[float]] = defaultdict(deque)


def _client_key(request: Request) -> str:
    """Return a best-effort client identifier that works behind a reverse proxy."""
    forwarded = request.headers.get("x-forwarded-for", "")
    host = forwarded.split(",")[0].strip()
    if not host and request.client is not None:
        host = request.client.host
    return f"{host or 'unknown'}|{request.url.path}"


def _write_limit_hit(request: Request) -> bool:
    """Return True when this client exceeded the configured write budget."""
    limit = config.RATE_LIMIT_WRITE_PER_MINUTE
    if limit <= 0:
        return False
    now = datetime.now(tz=timezone.utc).timestamp()
    window = _write_timestamps[_client_key(request)]
    while window and now - window[0] > 60:
        window.popleft()
    window.append(now)
    return len(window) > limit


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema and seed realistic multi-shop data on first run."""
    seed_database(force_reset=False)
    yield


def create_app() -> FastAPI:
    """Create and configure the Pharmacy_check FastAPI application."""
    docs_enabled = config.ENABLE_API_DOCS
    application = FastAPI(
        title=config.APP_NAME,
        description=config.DESCRIPTION,
        version=config.APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    application.mount(
        "/static",
        StaticFiles(directory=str(config.BASE_DIR / "static")),
        name="static",
    )

    @application.middleware("http")
    async def harden_requests(request: Request, call_next):
        """Apply write throttling, cross-site write protection and security headers."""
        if request.method in WRITE_METHODS and _write_limit_hit(request):
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many write requests. Please wait a moment and retry."},
                headers={"Retry-After": "30"},
            )
            response.headers.update(SECURITY_HEADERS)
            return response

        if request.method in WRITE_METHODS:
            origin = request.headers.get("origin")
            if origin:
                expected_host = request.headers.get("host", "")
                if origin.split("://")[-1].strip("/") != expected_host:
                    response = JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-site write requests are not allowed."},
                    )
                    response.headers.update(SECURITY_HEADERS)
                    return response
            else:
                fetch_site = request.headers.get("sec-fetch-site")
                if fetch_site and fetch_site not in SAFE_FETCH_SITES:
                    response = JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-site write requests are not allowed."},
                    )
                    response.headers.update(SECURITY_HEADERS)
                    return response

        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @application.exception_handler(sqlite3.IntegrityError)
    async def integrity_error_handler(request: Request, exc: sqlite3.IntegrityError) -> JSONResponse:
        """Report a stock conflict instead of masking it as a database outage."""
        logger.warning("Integrity conflict on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(
            status_code=409,
            content={
                "detail": "The request conflicts with the current stock levels. Reload and retry."
            },
        )

    @application.exception_handler(sqlite3.Error)
    async def sqlite_error_handler(request: Request, exc: sqlite3.Error) -> JSONResponse:
        """Return a consistent JSON error instead of leaking a database traceback."""
        logger.exception("Database error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=503,
            content={"detail": "The inventory database is temporarily unavailable. Please retry."},
        )

    application.include_router(pages.router)
    application.include_router(inventory_routes.router)
    application.include_router(network_routes.router)
    application.include_router(intelligence_routes.router)
    return application


if not logging.getLogger().handlers:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "WARNING"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger.setLevel(logging.INFO)

app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
