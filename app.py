"""FastAPI application entry point for Pharmacy_check."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

import config
from database.seed import seed_database
from routes import intelligence_routes, inventory_routes, network_routes, pages


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite schema and seed realistic multi-shop data on first run."""
    seed_database(force_reset=False)
    yield


def create_app() -> FastAPI:
    """Create and configure the Pharmacy_check FastAPI application."""
    application = FastAPI(
        title="Pharmacy_check",
        description="Smart Pharmacy Inventory, Barcode POS & Supply-Chain Intelligence",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.mount(
        "/static",
        StaticFiles(directory=str(config.BASE_DIR / "static")),
        name="static",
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
