"""Multi-pharmacy facility, network availability, and redistribution endpoints."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from database.db import get_db
from services import network_service

router = APIRouter(prefix="/api", tags=["Network & Redistribution"])


class FacilityCreateRequest(BaseModel):
    name: str = Field(..., min_length=2)
    location: str = Field(..., min_length=2)
    distance_km: float = Field(default=5.0, ge=0.0)
    transport_hours: float = Field(default=0.5, ge=0.1)
    contact: str = ""


class RedistributionExecuteRequest(BaseModel):
    from_facility_id: int = Field(..., ge=1)
    to_facility_id: int = Field(..., ge=1)
    medicine_id: int = Field(..., ge=1)
    quantity: int = Field(..., ge=1)
    reason: str = "Urgent shortage redistribution"


@router.get("/facilities")
def get_facilities() -> dict:
    """List all registered medical shops/facilities."""
    with get_db() as conn:
        return {"facilities": network_service.list_facilities(conn)}


@router.post("/facilities")
def add_facility(payload: FacilityCreateRequest) -> dict:
    """Register a new partner pharmacy/facility."""
    try:
        with get_db() as conn:
            facility = network_service.create_facility(
                conn,
                name=payload.name,
                location=payload.location,
                distance_km=payload.distance_km,
                transport_hours=payload.transport_hours,
                contact=payload.contact,
            )
            return {"status": "ok", "facility": facility}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/network/search")
def search_network(
    query: str = Query(""),
    facility_id: int = Query(1, ge=1),
    only_available: bool = Query(False),
) -> dict:
    """Check medicine stock across our shop and all partner shops."""
    with get_db() as conn:
        items = network_service.search_network(
            conn, query=query, active_facility_id=facility_id, only_available=only_available
        )
        return {"items": items, "count": len(items)}


@router.post("/redistribution/execute")
def execute_transfer(payload: RedistributionExecuteRequest) -> dict:
    """Execute a stock transfer between two facilities."""
    try:
        with get_db() as conn:
            return network_service.execute_redistribution(
                conn,
                from_facility_id=payload.from_facility_id,
                to_facility_id=payload.to_facility_id,
                medicine_id=payload.medicine_id,
                quantity=payload.quantity,
                reason=payload.reason,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/redistribution/history")
def transfer_history() -> dict:
    """Return recent completed inter-facility transfers."""
    with get_db() as conn:
        return {"transfers": network_service.list_recent_transfers(conn)}
