"""Inventory, barcode lookup, stock-in, and stock-out API endpoints."""

from datetime import date
import secrets
import sqlite3

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import config
from database.db import get_db
from database.seed import seed_database
from routes.common import require_admin_token, require_facility
from services import inventory_service

router = APIRouter(prefix="/api", tags=["Inventory & Barcode POS"])


class StockInRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    barcode: str = Field(..., min_length=1, max_length=config.MAX_BARCODE_LENGTH)
    units: int = Field(..., ge=1, le=config.MAX_ORDER_QUANTITY)
    rate: float | None = Field(default=None, gt=0, le=1_000_000)
    expiry_date: str | None = Field(default=None, max_length=10)
    name: str | None = Field(default=None, max_length=config.MAX_TEXT_LENGTH)
    generic_name: str = Field(default="", max_length=config.MAX_TEXT_LENGTH)
    category: str = Field(default="General", max_length=config.MAX_TEXT_LENGTH)
    batch_number: str = Field(default="", max_length=64)
    lead_time_days: int = Field(default=5, ge=1, le=60)
    min_stock_level: int = Field(default=25, ge=1, le=100_000)
    # Explicit opt-in: a stock-in does not silently reprice the catalogue item.
    update_catalogue_rate: bool = Field(default=False)


class StockOutRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    barcode: str = Field(..., min_length=1, max_length=config.MAX_BARCODE_LENGTH)
    units: int = Field(..., ge=1, le=config.MAX_ORDER_QUANTITY)
    notes: str = Field(default="Customer sale", min_length=1, max_length=config.MAX_NOTES_LENGTH)


@router.get("/health")
def health_check() -> JSONResponse:
    """Return service status plus a real database probe, date, currency and thresholds."""
    try:
        with get_db() as conn:
            conn.execute("SELECT 1 FROM facilities LIMIT 1").fetchone()
    except sqlite3.Error:
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "detail": "The inventory database is not reachable.",
            },
        )

    return JSONResponse(content={
        "status": "ok",
        "today": date.today().isoformat(),
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "currency": config.CURRENCY_SYMBOL,
        "thresholds": {
            "expiring_critical_days": config.EXPIRING_CRITICAL_DAYS,
            "expiring_warning_days": config.EXPIRING_WARNING_DAYS,
            "stockout_critical_days": config.STOCKOUT_CRITICAL_DAYS,
            "stockout_warning_days": config.STOCKOUT_WARNING_DAYS,
            "stockout_watch_days": config.STOCKOUT_WATCH_DAYS,
            "target_coverage_days": config.TARGET_COVERAGE_DAYS,
        },
    })


@router.get("/inventory")
def list_inventory(
    facility_id: int = Query(1, ge=1),
    search: str = Query("", max_length=config.MAX_SEARCH_LENGTH),
    status: str = Query("all"),
    limit: int = Query(config.DEFAULT_PAGE_SIZE, ge=1, le=config.MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0, le=1_000_000),
) -> dict:
    """Return facility inventory with optional ``limit``/``offset`` paging."""
    if status not in config.INVENTORY_STATUS_FILTERS:
        raise HTTPException(
            status_code=400,
            detail="Unknown status filter. Use one of: " + ", ".join(config.INVENTORY_STATUS_FILTERS),
        )
    with get_db() as conn:
        require_facility(conn, facility_id)
        try:
            return inventory_service.get_inventory(
                conn,
                facility_id=facility_id,
                search=search,
                status_filter=status,
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/barcode/{raw_barcode:path}")
def barcode_lookup(raw_barcode: str, facility_id: int = Query(1, ge=1)) -> dict:
    """Look up a scanned barcode or QR payload for Stock-In / Stock-Out."""
    if len(raw_barcode) > config.MAX_BARCODE_LENGTH:
        raise HTTPException(status_code=400, detail="Barcode payload is too long.")
    with get_db() as conn:
        require_facility(conn, facility_id)
        return inventory_service.lookup_barcode(conn, raw_barcode, facility_id=facility_id)


@router.post("/stock-in")
def api_stock_in(
    payload: StockInRequest,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict:
    """Record incoming medicine units via barcode scan + manual units input."""
    require_admin_token(x_admin_token)
    try:
        with get_db(immediate=True) as conn:
            require_facility(conn, payload.facility_id)
            return inventory_service.stock_in(
                conn,
                facility_id=payload.facility_id,
                raw_barcode=payload.barcode,
                units=payload.units,
                rate=payload.rate,
                expiry_date=payload.expiry_date,
                name=payload.name,
                generic_name=payload.generic_name,
                category=payload.category,
                batch_number=payload.batch_number,
                lead_time_days=payload.lead_time_days,
                min_stock_level=payload.min_stock_level,
                update_catalogue_rate=payload.update_catalogue_rate,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stock-out")
def api_stock_out(
    payload: StockOutRequest,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict:
    """Dispense/sell medicine units via barcode scan with FEFO & expiry alerts."""
    require_admin_token(x_admin_token)
    try:
        with get_db(immediate=True) as conn:
            require_facility(conn, payload.facility_id)
            return inventory_service.stock_out(
                conn,
                facility_id=payload.facility_id,
                raw_barcode=payload.barcode,
                units=payload.units,
                notes=payload.notes,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/demo/reset")
def reset_demo(
    x_demo_token: str | None = Header(default=None, alias="X-Demo-Token"),
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict:
    """Restore the pre-seeded multi-shop demo dataset.

    When ``PHARMACY_ADMIN_TOKEN`` is set, the caller must also present the matching
    ``X-Admin-Token`` header. When ``PHARMACY_DEMO_RESET_TOKEN`` is set, the caller
    must present the matching ``X-Demo-Token`` header. Public demo deployments can
    leave both unset.
    """
    require_admin_token(x_admin_token)
    if config.DEMO_RESET_TOKEN and not secrets.compare_digest(
        x_demo_token or "", config.DEMO_RESET_TOKEN
    ):
        raise HTTPException(
            status_code=403,
            detail="A demo reset token is required for this deployment.",
        )
    seed_database(force_reset=True)
    return {
        "status": "ok",
        "today": date.today().isoformat(),
        "message": "Demo dataset reset successfully.",
    }
