"""Dashboard analytics and 5 Intelligence Engine API endpoints."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from database.db import get_db
from services import intelligence_engine

router = APIRouter(prefix="/api", tags=["Intelligence & Analytics"])


class ProcurementCreateRequest(BaseModel):
    facility_id: int = Field(..., ge=1)
    medicine_id: int = Field(..., ge=1)
    suggested_qty: int = Field(..., ge=1)
    notes: str = "Approved from Intelligence Procurement Plan"


@router.get("/dashboard")
def dashboard(facility_id: int = Query(1, ge=1)) -> dict:
    """Return KPIs, Pie/Bar/Trend chart datasets, and top AI insights."""
    with get_db() as conn:
        return intelligence_engine.get_dashboard_summary(conn, facility_id=facility_id)


@router.get("/intelligence/stockout")
def intelligence_stockout(facility_id: int = Query(1, ge=1)) -> dict:
    """Module 1: Predictive Stockout Intelligence."""
    with get_db() as conn:
        return {"items": intelligence_engine.get_stockout_predictions(conn, facility_id=facility_id)}


@router.get("/intelligence/expiry")
def intelligence_expiry(facility_id: int = Query(1, ge=1)) -> dict:
    """Module 2: Medicine Expiry Intelligence."""
    with get_db() as conn:
        return {"items": intelligence_engine.get_expiry_intelligence(conn, facility_id=facility_id)}


@router.get("/intelligence/redistribution")
def intelligence_redistribution() -> dict:
    """Module 3: Smart Resource Redistribution recommendations."""
    with get_db() as conn:
        return {"items": intelligence_engine.get_redistribution_recommendations(conn)}


@router.get("/intelligence/procurement")
def intelligence_procurement(facility_id: int = Query(1, ge=1)) -> dict:
    """Module 4: Intelligent Procurement Planning & Least-Bought advisories."""
    with get_db() as conn:
        return intelligence_engine.get_procurement_plan(conn, facility_id=facility_id)


@router.get("/intelligence/decisions")
def intelligence_decisions(facility_id: int = Query(1, ge=1)) -> dict:
    """Module 5: AI Decision Intelligence explanations."""
    with get_db() as conn:
        return {"items": intelligence_engine.get_decision_intelligence(conn, facility_id=facility_id)}


@router.get("/intelligence/summary")
def intelligence_summary(facility_id: int = Query(1, ge=1)) -> dict:
    """Combined payload for all 5 intelligence modules."""
    with get_db() as conn:
        return {
            "stockout": intelligence_engine.get_stockout_predictions(conn, facility_id=facility_id),
            "expiry": intelligence_engine.get_expiry_intelligence(conn, facility_id=facility_id),
            "redistribution": intelligence_engine.get_redistribution_recommendations(conn),
            "procurement": intelligence_engine.get_procurement_plan(conn, facility_id=facility_id),
            "decisions": intelligence_engine.get_decision_intelligence(conn, facility_id=facility_id),
            "procurement_orders": intelligence_engine.list_procurement_orders(conn, facility_id=facility_id),
        }


@router.post("/procurement/create")
def create_procurement(payload: ProcurementCreateRequest) -> dict:
    """Save an approved purchase order to SQLite."""
    try:
        with get_db() as conn:
            order = intelligence_engine.create_procurement_order(
                conn,
                facility_id=payload.facility_id,
                medicine_id=payload.medicine_id,
                suggested_qty=payload.suggested_qty,
                notes=payload.notes,
            )
            return {"status": "ok", "order": order}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
