"""FastAPI application entry point for Pharmacy_check."""

import logging
import os
import sqlite3
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import config
from database.seed import seed_database
from routes import auth_routes, intelligence_routes, inventory_routes, network_routes, pages
from services import audit
from services import cache as response_cache

logger = logging.getLogger("pharmacy_check")

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Paths that render the single-page app; everything else mutating is an API write.
SAFE_FETCH_SITES = {"same-origin", "none"}

# Browser caching policy per asset group. Versioned vendor assets never change in
# place, so they can be cached for a year; app assets revalidate daily.
CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
CACHE_DAILY = "public, max-age=86400"
CACHE_NONE = "no-store"

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(self), geolocation=(), microphone=()",
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "img-src 'self' data:; script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; connect-src 'self'; form-action 'self'"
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


def _cache_control_for(path: str) -> str | None:
    """Return the Cache-Control value for a request path, or None to leave it."""
    if path.startswith("/static/vendor/"):
        return CACHE_IMMUTABLE
    if path.startswith("/static/"):
        return CACHE_DAILY
    if path.startswith("/api/"):
        return CACHE_NONE
    return None


def _is_cross_site_write(request: Request) -> bool:
    """Return True when a write did not come from this page's own origin.

    Browsers send ``Sec-Fetch-Site: same-origin`` for their own fetches, and
    page script cannot set that header. It stays correct even behind a reverse
    proxy that rewrites the Host header (the preview proxy does this). Without
    that signal, the request Origin must match the Host header.
    """
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site == "same-origin":
        return False
    origin = request.headers.get("origin")
    if origin:
        expected_host = request.headers.get("host", "")
        return origin.split("://")[-1].strip("/") != expected_host
    return bool(fetch_site and fetch_site not in SAFE_FETCH_SITES)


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
    # Compress HTML, CSS, JS and JSON on the wire. Added last so it wraps the
    # security middleware and also compresses static file streams.
    application.add_middleware(GZipMiddleware, minimum_size=500)

    @application.middleware("http")
    async def harden_requests(request: Request, call_next):
        """Apply write throttling, cross-site write protection and security headers."""
        if request.method in WRITE_METHODS and _write_limit_hit(request):
            audit.log_event("write_rate_limited", request, level=logging.WARNING)
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many write requests. Please wait a moment and retry."},
                headers={"Retry-After": "30"},
            )
            response.headers.update(SECURITY_HEADERS)
            response.headers["Cache-Control"] = CACHE_NONE
            return response

        if request.method in WRITE_METHODS and _is_cross_site_write(request):
            audit.log_event(
                "cross_site_write_rejected",
                request,
                level=logging.WARNING,
                origin=request.headers.get("origin", ""),
                host=request.headers.get("host", ""),
                sec_fetch_site=request.headers.get("sec-fetch-site", ""),
            )
            response = JSONResponse(
                status_code=403,
                content={"detail": "Cross-site write requests are not allowed."},
            )
            response.headers.update(SECURITY_HEADERS)
            return response

        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        cache_control = _cache_control_for(request.url.path)
        if cache_control:
            response.headers["Cache-Control"] = cache_control
        if request.method in WRITE_METHODS and response.status_code < 400:
            # Any successful write can change dashboard and summary numbers.
            response_cache.clear()
        return response

    @application.exception_handler(sqlite3.IntegrityError)
    async def integrity_error_handler(
        request: Request, exc: sqlite3.IntegrityError
    ) -> JSONResponse:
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

    # Reject requests for a Host name this deployment does not serve. Added last
    # so the check runs before any route or rate-limit work. ALLOWED_HOSTS="*"
    # keeps local development open; production defaults to onrender.com hosts.
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=config.ALLOWED_HOSTS,
    )

    @application.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        """Return a generic message; details stay in the server log."""
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "The request could not be completed. Please retry."},
        )

    application.include_router(pages.router)
    application.include_router(auth_routes.router)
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
    # Security audit records are informational for operators; keep them on.
    logging.getLogger("pharmacy_check.audit").setLevel(logging.INFO)

app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
