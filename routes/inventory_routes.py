"""Inventory, barcode lookup, stock-in, and stock-out API endpoints."""

from datetime import date
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from database.db import get_db
from database.seed import seed_database
from services import inventory_service

router = APIRouter(prefix="/api", tags=["Inventory & Barcode POS"])


class StockInRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    barcode: str = Field(..., min_length=1)
    units: int = Field(..., ge=1)
    rate: float | None = Field(default=None, gt=0)
    expiry_date: str | None = None
    name: str | None = None
    generic_name: str = ""
    category: str = "General"
    batch_number: str = ""
    lead_time_days: int = Field(default=5, ge=1, le=60)
    min_stock_level: int = Field(default=25, ge=1)


class StockOutRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    barcode: str = Field(..., min_length=1)
    units: int = Field(..., ge=1)
    notes: str = "Customer sale"


@router.get("/health")
def health_check() -> dict:
    """Return service status and current server date."""
    return {"status": "ok", "today": date.today().isoformat()}


@router.get("/inventory")
def list_inventory(
    facility_id: int = Query(1, ge=1),
    search: str = Query(""),
    status: str = Query("all"),
) -> dict:
    """Return facility inventory with batch expiry comparisons against today."""
    with get_db() as conn:
        return inventory_service.get_inventory(
            conn, facility_id=facility_id, search=search, status_filter=status
        )


@router.get("/barcode/{raw_barcode:path}")
def barcode_lookup(raw_barcode: str, facility_id: int = Query(1, ge=1)) -> dict:
    """Look up a scanned barcode or QR payload for Stock-In / Stock-Out."""
    with get_db() as conn:
        return inventory_service.lookup_barcode(conn, raw_barcode, facility_id=facility_id)


@router.post("/stock-in")
def api_stock_in(payload: StockInRequest) -> dict:
    """Record incoming medicine units via barcode scan + manual units input."""
    try:
        with get_db() as conn:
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
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stock-out")
def api_stock_out(payload: StockOutRequest) -> dict:
    """Dispense/sell medicine units via barcode scan with FEFO & expiry alerts."""
    try:
        with get_db() as conn:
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
def reset_demo() -> dict:
    """Restore the pre-seeded multi-shop demo dataset."""
    seed_database(force_reset=True)
    return {"status": "ok", "message": "Demo dataset reset successfully."}
