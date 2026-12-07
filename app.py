"""FastAPI application entry point for Pharmacy_check."""

from contextlib import asynccontextmanager
import logging
import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import config
from database.seed import seed_database
from routes import intelligence_routes, inventory_routes, network_routes, pages

logger = logging.getLogger("pharmacy_check")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema and seed realistic multi-shop data on first run."""
    seed_database(force_reset=False)
    yield


def create_app() -> FastAPI:
    """Create and configure the Pharmacy_check FastAPI application."""
    application = FastAPI(
        title=config.APP_NAME,
        description=config.DESCRIPTION,
        version=config.APP_VERSION,
        lifespan=lifespan,
    )
    application.mount(
        "/static",
        StaticFiles(directory=str(config.BASE_DIR / "static")),
        name="static",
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


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
