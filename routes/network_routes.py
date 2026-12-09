"""Multi-pharmacy facility, network availability, and redistribution endpoints."""

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

import config
from database.db import get_db
from routes.common import require_admin_access, require_facility
from services import audit, network_service
from services.validation import clean_text

router = APIRouter(prefix="/api", tags=["Network & Redistribution"])


class FacilityCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=config.MAX_TEXT_LENGTH)
    location: str = Field(..., min_length=2, max_length=config.MAX_TEXT_LENGTH)
    distance_km: float = Field(default=5.0, ge=0.0, le=500.0)
    transport_hours: float = Field(default=0.5, ge=0.1, le=72.0)
    contact: str = Field(default="", max_length=64)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)

    @field_validator("name", "location", "contact")
    @classmethod
    def _clean_text_fields(cls, value: str) -> str:
        return clean_text(value)


class RedistributionExecuteRequest(BaseModel):
    from_facility_id: int = Field(..., ge=1)
    to_facility_id: int = Field(..., ge=1)
    medicine_id: int = Field(..., ge=1)
    quantity: int = Field(..., ge=1, le=config.MAX_ORDER_QUANTITY)
    reason: str = Field(
        default="Urgent shortage redistribution", min_length=1, max_length=config.MAX_NOTES_LENGTH
    )

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, value: str) -> str:
        return clean_text(value)


@router.get("/facilities")
def get_facilities() -> dict[str, Any]:
    """List all registered medical shops/facilities with live stock health."""
    with get_db() as conn:
        return {"facilities": network_service.list_facilities(conn)}


@router.post("/facilities")
def add_facility(
    payload: FacilityCreateRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Register a new partner pharmacy/facility (admin write)."""
    require_admin_access(request, x_admin_token)
    try:
        with get_db(immediate=True) as conn:
            facility = network_service.create_facility(
                conn,
                name=payload.name,
                location=payload.location,
                distance_km=payload.distance_km,
                transport_hours=payload.transport_hours,
                contact=payload.contact,
                lat=payload.lat,
                lng=payload.lng,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log_event(
        "facility_registered",
        request,
        facility_id=facility["id"],
        name=facility["name"],
    )
    return {"status": "ok", "facility": facility}


@router.get("/network/search")
def search_network(
    query: str = Query("", max_length=config.MAX_SEARCH_LENGTH),
    facility_id: int = Query(1, ge=1),
    only_available: bool = Query(False),
) -> dict[str, Any]:
    """Check medicine stock across our shop and all partner shops."""
    with get_db() as conn:
        require_facility(conn, facility_id)
        items = network_service.search_network(
            conn, query=query, active_facility_id=facility_id, only_available=only_available
        )
        return {"items": items, "count": len(items)}


@router.get("/network/map")
def network_map() -> dict[str, Any]:
    """Return map-ready facility nodes, redistribution flows and network totals."""
    with get_db() as conn:
        return network_service.get_network_overview(conn)


@router.post("/redistribution/execute")
def execute_transfer(
    payload: RedistributionExecuteRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Execute a stock transfer between two facilities."""
    require_admin_access(request, x_admin_token)
    try:
        with get_db(immediate=True) as conn:
            result = network_service.execute_redistribution(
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
    audit.log_event(
        "stock_transfer",
        request,
        from_facility_id=payload.from_facility_id,
        to_facility_id=payload.to_facility_id,
        medicine_id=payload.medicine_id,
        quantity=payload.quantity,
    )
    return result


@router.get("/redistribution/history")
def transfer_history() -> dict[str, Any]:
    """Return recent completed inter-facility transfers."""
    with get_db() as conn:
        return {"transfers": network_service.list_recent_transfers(conn)}
