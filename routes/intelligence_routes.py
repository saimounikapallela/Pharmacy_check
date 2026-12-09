"""Dashboard analytics and 5 Intelligence Engine API endpoints."""

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

import config
from database.db import get_db
from routes.common import require_admin_access, require_facility
from services import audit, intelligence_engine
from services import cache as response_cache
from services.validation import clean_text

router = APIRouter(prefix="/api", tags=["Intelligence & Analytics"])


class ProcurementCreateRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    medicine_id: int = Field(..., ge=1)
    suggested_qty: int = Field(..., ge=1, le=config.MAX_ORDER_QUANTITY)
    notes: str = Field(
        default="Approved from Intelligence Procurement Plan",
        min_length=1,
        max_length=config.MAX_NOTES_LENGTH,
    )

    @field_validator("notes")
    @classmethod
    def _clean_notes(cls, value: str) -> str:
        return clean_text(value)


@router.get("/dashboard")
def dashboard(facility_id: int = Query(1, ge=1)) -> dict[str, Any]:
    """Return KPIs, chart datasets and top AI insights for one facility.

    The payload is cached for a few seconds; any successful write clears it.
    """
    key = f"dashboard:{facility_id}"
    cached_payload = response_cache.get(key)
    if cached_payload is not None:
        return cached_payload

    with get_db() as conn:
        require_facility(conn, facility_id)
        payload = intelligence_engine.get_dashboard_summary(conn, facility_id=facility_id)
    response_cache.set(key, payload, ttl=config.ANALYTICS_CACHE_TTL_SECONDS)
    return payload


@router.get("/intelligence/stockout")
def intelligence_stockout(
    facility_id: int = Query(1, ge=1),
    limit: int = Query(config.DEFAULT_PAGE_SIZE, ge=1, le=config.MAX_PAGE_SIZE),
    offset: int = Query(0, ge=0, le=1_000_000),
) -> dict[str, Any]:
    """Module 1: Predictive Stockout Intelligence with optional paging."""
    with get_db() as conn:
        require_facility(conn, facility_id)
        items = intelligence_engine.get_stockout_predictions(conn, facility_id=facility_id)
    total = len(items)
    page = items[offset:][:limit]
    return {
        "items": page,
        "count": len(page),
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < total,
    }


@router.get("/intelligence/expiry")
def intelligence_expiry(facility_id: int = Query(1, ge=1)) -> dict[str, Any]:
    """Module 2: Medicine Expiry Intelligence."""
    with get_db() as conn:
        require_facility(conn, facility_id)
        return {"items": intelligence_engine.get_expiry_intelligence(conn, facility_id=facility_id)}


@router.get("/intelligence/redistribution")
def intelligence_redistribution() -> dict[str, Any]:
    """Module 3: Smart Resource Redistribution recommendations."""
    with get_db() as conn:
        return {"items": intelligence_engine.get_redistribution_recommendations(conn)}


@router.get("/intelligence/procurement")
def intelligence_procurement(facility_id: int = Query(1, ge=1)) -> dict[str, Any]:
    """Module 4: Intelligent Procurement Planning & least-bought advisories."""
    with get_db() as conn:
        require_facility(conn, facility_id)
        return intelligence_engine.get_procurement_plan(conn, facility_id=facility_id)


@router.get("/intelligence/decisions")
def intelligence_decisions(facility_id: int = Query(1, ge=1)) -> dict[str, Any]:
    """Module 5: AI Decision Intelligence explanations."""
    with get_db() as conn:
        require_facility(conn, facility_id)
        return {
            "items": intelligence_engine.get_decision_intelligence(conn, facility_id=facility_id)
        }


@router.get("/intelligence/summary")
def intelligence_summary(facility_id: int = Query(1, ge=1)) -> dict[str, Any]:
    """Combined payload for all 5 intelligence modules using a single metrics pass.

    Cached for a few seconds so rapid view switches skip the aggregation work.
    """
    key = f"intelligence-summary:{facility_id}"
    cached_payload = response_cache.get(key)
    if cached_payload is not None:
        return cached_payload

    with get_db() as conn:
        require_facility(conn, facility_id)
        metrics = intelligence_engine.build_metrics(conn)
        payload = {
            "stockout": intelligence_engine.get_stockout_predictions(
                conn, facility_id, metrics=metrics
            ),
            "expiry": intelligence_engine.get_expiry_intelligence(
                conn, facility_id, metrics=metrics
            ),
            "redistribution": intelligence_engine.get_redistribution_recommendations(
                conn, metrics=metrics
            ),
            "procurement": intelligence_engine.get_procurement_plan(
                conn, facility_id, metrics=metrics
            ),
            "decisions": intelligence_engine.get_decision_intelligence(
                conn, facility_id, metrics=metrics
            ),
            "procurement_orders": intelligence_engine.list_procurement_orders(
                conn, facility_id=facility_id
            ),
        }
    response_cache.set(key, payload, ttl=config.ANALYTICS_CACHE_TTL_SECONDS)
    return payload


@router.post("/procurement/create")
def create_procurement(
    payload: ProcurementCreateRequest,
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Save an approved purchase order to SQLite."""
    require_admin_access(request, x_admin_token)
    try:
        with get_db(immediate=True) as conn:
            require_facility(conn, payload.facility_id)
            order = intelligence_engine.create_procurement_order(
                conn,
                facility_id=payload.facility_id,
                medicine_id=payload.medicine_id,
                suggested_qty=payload.suggested_qty,
                notes=payload.notes,
            )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log_event(
        "procurement_created",
        request,
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        order_id=order["id"],
    )
    return {"status": "ok", "order": order}
