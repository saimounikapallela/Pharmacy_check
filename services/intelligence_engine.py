"""Analytical and decision intelligence engine covering all five core modules.

All figures are derived from the SQLite inventory, batch and dispensing data.
A single metrics pass is shared per request through the optional ``metrics``
argument so the dashboard does not re-scan the database for every module.

The module is organised in four layers:

1. formula helpers (``_calculate_daily_burn``, ``_risk_assessment`` and friends);
2. the shared metrics pass (``_compute_facility_medicine_metrics``);
3. one public function per intelligence module;
4. small builders that format one row of each module's response.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

import config
from services.inventory_service import classify_expiry

Metric = dict[str, Any]
Batch = dict[str, Any]

# Sort orders used by more than one module.
RISK_ORDER: dict[str, int] = {"critical": 0, "warning": 1, "watch": 2, "healthy": 3}
PRIORITY_ORDER: dict[str, int] = {
    "Immediate Order": 0,
    "Order This Week": 1,
    "Planned Replenishment": 2,
}
SEVERITY_ORDER: dict[str, int] = {"critical": 0, "warning": 1, "info": 2}


def money(value: float) -> str:
    """Format a simulated monetary amount using the configured currency."""
    return f"{config.CURRENCY_SYMBOL}{float(value):,.2f}"


# ---------------------------------------------------------------------------
# Formula helpers
# ---------------------------------------------------------------------------


def _safety_stock(daily_burn: float, min_stock_level: int) -> int:
    """Days-of-cover based safety stock, never below half the minimum level."""
    half_minimum = int(math.ceil(min_stock_level * 0.5))
    burn_buffer = int(math.ceil(daily_burn * config.SAFETY_STOCK_FACTOR))
    return max(half_minimum, burn_buffer)


def _target_stock(daily_burn: float, lead_time_days: int, min_stock_level: int) -> int:
    """Target on-hand units: lead-time demand + coverage window + safety stock."""
    coverage = daily_burn * (lead_time_days + config.PROCUREMENT_TARGET_COVER_DAYS)
    return int(math.ceil(coverage)) + _safety_stock(daily_burn, min_stock_level)


def _calculate_daily_burn(sold_7d: int, sold_30d: int) -> float:
    """Return the weighted daily dispensing rate (7-day velocity counts more)."""
    avg_30d = sold_30d / 30.0
    avg_7d = sold_7d / 7.0
    weighted = config.BURN_WEIGHT_7D * avg_7d + config.BURN_WEIGHT_30D * avg_30d
    return round(weighted, 2)


def _classify_demand_tier(daily_burn: float) -> str:
    """Return the demand tier label for a daily burn rate."""
    if daily_burn >= config.DEMAND_TIER_HIGH_UNITS_PER_DAY:
        return "High Demand"
    if daily_burn >= config.DEMAND_TIER_MODERATE_UNITS_PER_DAY:
        return "Moderate Demand"
    return "Least Bought"


def _project_stockout(
    usable_units: int, daily_burn: float, today: date
) -> tuple[float, str | None]:
    """Return days of cover and the projected stockout date, or None when far away."""
    if daily_burn <= 0:
        return float(config.NO_DEMAND_DAYS_SENTINEL), None
    days_remaining = round(usable_units / daily_burn, 1)
    if days_remaining > config.MAX_STOCKOUT_PROJECTION_DAYS:
        return days_remaining, None
    projected = today + timedelta(days=int(math.floor(days_remaining)))
    return days_remaining, projected.isoformat()


def _classify_stockout_risk(
    usable_units: int, days_remaining: float, min_stock_level: int
) -> tuple[str, str]:
    """Return the risk band and a human-readable reason for it."""
    if usable_units == 0:
        return "critical", "No usable stock on hand."
    if days_remaining <= config.RISK_CRITICAL_DAYS:
        return "critical", "Cover runs out within 7 days."
    if days_remaining <= config.RISK_WARNING_DAYS:
        return "warning", "Cover is below the 14-day warning line."
    if usable_units <= min_stock_level:
        return "warning", "Usable stock is at or below the minimum level."
    if days_remaining <= config.RISK_WATCH_DAYS:
        return "watch", "Cover is inside the 30-day watch window."
    return "healthy", "Cover is outside the watch window."


def _score_risk(
    usable_units: int,
    days_remaining: float,
    has_demand: bool,
    lead_time_days: int,
    min_stock_level: int,
) -> tuple[int, str | None]:
    """Return the 0-100 risk score and an optional reason override."""
    if usable_units == 0:
        return config.RISK_SCORE_MAX, None
    if not has_demand:
        reason = "No dispensing history; risk is based on minimum stock level only."
        if usable_units <= min_stock_level:
            return config.RISK_NO_DEMAND_LOW_STOCK_SCORE, reason
        return config.RISK_NO_DEMAND_SCORE, reason
    horizon = max(lead_time_days + config.RISK_WATCH_DAYS, 1)
    score = round(100 * (1 - min(days_remaining, horizon) / horizon))
    if usable_units <= min_stock_level:
        score = max(score, config.RISK_MIN_STOCK_FLOOR)
    return int(score), None


def _risk_assessment(
    usable_units: int,
    daily_burn: float,
    lead_time_days: int,
    min_stock_level: int,
    today: date,
) -> dict[str, Any]:
    """Return coverage, risk band, a 0-100 risk score and a human-readable reason."""
    has_demand = daily_burn > 0
    days_remaining, predicted_stockout = _project_stockout(usable_units, daily_burn, today)
    risk, reason = _classify_stockout_risk(usable_units, days_remaining, min_stock_level)
    score, override = _score_risk(
        usable_units, days_remaining, has_demand, lead_time_days, min_stock_level
    )
    return {
        "days_remaining": days_remaining,
        "predicted_stockout_date": predicted_stockout,
        "stockout_risk": risk,
        "risk_score": max(0, min(config.RISK_SCORE_MAX, score)),
        "risk_reason": override or reason,
        "has_demand": has_demand,
    }


# ---------------------------------------------------------------------------
# Shared metrics pass
# ---------------------------------------------------------------------------


def _annotate_batches(rows: list[sqlite3.Row], today: date) -> dict[tuple[int, int], list[Batch]]:
    """Group non-empty batches by (facility, medicine) and add expiry status."""
    batch_map: dict[tuple[int, int], list[Batch]] = {}
    for row in rows:
        days_left, status = classify_expiry(row["expiry_date"], today)
        entry = dict(row)
        entry["days_to_expiry"] = days_left
        entry["expiry_status"] = status
        batch_map.setdefault((row["facility_id"], row["medicine_id"]), []).append(entry)
    return batch_map


def _batch_unit_totals(batches: list[Batch]) -> dict[str, int]:
    """Sum usable, expired, critical and warning units for one batch list."""
    totals = {"usable": 0, "expired": 0, "critical": 0, "warning": 0}
    for batch in batches:
        status = batch["expiry_status"]
        if status == "expired":
            totals["expired"] += batch["quantity"]
            continue
        totals["usable"] += batch["quantity"]
        if status in ("critical", "warning"):
            totals[status] += batch["quantity"]
    return totals


def _sales_index(conn: sqlite3.Connection, today: date) -> dict[tuple[int, int], dict[str, Any]]:
    """Return 7-day and 30-day OUT quantities per (facility, medicine)."""
    start_30d = (today - timedelta(days=29)).isoformat()
    start_7d = (today - timedelta(days=6)).isoformat()
    rows = conn.execute(
        """
        SELECT facility_id,
               medicine_id,
               SUM(CASE WHEN created_at >= ? THEN quantity ELSE 0 END) AS sold_30d,
               SUM(CASE WHEN created_at >= ? THEN quantity ELSE 0 END) AS sold_7d
        FROM stock_movements
        WHERE movement_type = 'OUT'
        GROUP BY facility_id, medicine_id
        """,
        (start_30d, start_7d),
    ).fetchall()
    return {(row["facility_id"], row["medicine_id"]): dict(row) for row in rows}


def _build_metric(
    facility: dict[str, Any],
    medicine: dict[str, Any],
    batches: list[Batch],
    sale: dict[str, Any],
    today: date,
) -> Metric:
    """Build one facility/medicine metric row from its batches and sales."""
    totals = _batch_unit_totals(batches)
    sold_30d = int(sale["sold_30d"] or 0)
    sold_7d = int(sale["sold_7d"] or 0)
    daily_burn = _calculate_daily_burn(sold_7d, sold_30d)
    lead_time_days = int(medicine["lead_time_days"])
    min_stock_level = int(medicine["min_stock_level"])
    target_units = _target_stock(daily_burn, lead_time_days, min_stock_level)

    return {
        **_identity_fields(facility, medicine, lead_time_days, min_stock_level),
        **_demand_fields(totals, sold_7d, sold_30d, daily_burn, target_units),
        **_risk_assessment(totals["usable"], daily_burn, lead_time_days, min_stock_level, today),
        "batches": batches,
    }


def _identity_fields(
    facility: sqlite3.Row,
    medicine: sqlite3.Row,
    lead_time_days: int,
    min_stock_level: int,
) -> dict[str, Any]:
    """Return the facility and medicine identity fields of a metric row."""
    return {
        "facility_id": facility["id"],
        "facility_name": facility["name"],
        "distance_km": facility["distance_km"],
        "transport_hours": facility["transport_hours"],
        "medicine_id": medicine["id"],
        "barcode": medicine["barcode"],
        "medicine_name": medicine["name"],
        "generic_name": medicine["generic_name"],
        "category": medicine["category"],
        "unit_rate": float(medicine["unit_rate"]),
        "lead_time_days": lead_time_days,
        "min_stock_level": min_stock_level,
    }


def _demand_fields(
    totals: dict[str, int],
    sold_7d: int,
    sold_30d: int,
    daily_burn: float,
    target_units: int,
) -> dict[str, Any]:
    """Return the stock, sales and demand fields of a metric row."""
    return {
        "usable_units": totals["usable"],
        "expired_units": totals["expired"],
        "critical_exp_units": totals["critical"],
        "warning_exp_units": totals["warning"],
        "sold_30d": sold_30d,
        "sold_7d": sold_7d,
        "avg_30d": round(sold_30d / 30.0, 2),
        "avg_7d": round(sold_7d / 7.0, 2),
        "daily_burn": daily_burn,
        "demand_tier": _classify_demand_tier(daily_burn),
        "target_stock_units": target_units,
        "surplus_units": max(0, totals["usable"] - target_units),
    }


def _compute_facility_medicine_metrics(
    conn: sqlite3.Connection, today: date
) -> tuple[list[Metric], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Compute inventory, expiry, velocity and risk metrics for every pair."""
    facilities = {
        row["id"]: dict(row) for row in conn.execute("SELECT * FROM facilities").fetchall()
    }
    medicines = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM medicines").fetchall()}
    batch_map = _annotate_batches(
        conn.execute("SELECT * FROM batches WHERE quantity > 0").fetchall(), today
    )
    sales_map = _sales_index(conn, today)
    no_sales: dict[str, Any] = {"sold_30d": 0, "sold_7d": 0}

    metrics: list[Metric] = []
    for facility_id, facility in facilities.items():
        for medicine_id, medicine in medicines.items():
            batches = sorted(
                batch_map.get((facility_id, medicine_id), []),
                key=lambda batch: batch["expiry_date"],
            )
            sale = sales_map.get((facility_id, medicine_id), no_sales)
            metrics.append(_build_metric(facility, medicine, batches, sale, today))
    return metrics, facilities, medicines


def build_metrics(conn: sqlite3.Connection, today: date | None = None) -> list[Metric]:
    """Return one shared metrics pass for several intelligence modules."""
    ref_today = today or date.today()
    computed, _, _ = _compute_facility_medicine_metrics(conn, ref_today)
    return computed


def _get_metrics(
    conn: sqlite3.Connection, today: date, metrics: list[Metric] | None
) -> list[Metric]:
    """Reuse a metrics pass when one is supplied, otherwise compute it."""
    if metrics is not None:
        return metrics
    computed, _, _ = _compute_facility_medicine_metrics(conn, today)
    return computed


# ---------------------------------------------------------------------------
# Module 1: stockout intelligence
# ---------------------------------------------------------------------------


def _partner_backups(
    all_metrics: list[Metric], facility_id: int
) -> dict[int, list[dict[str, Any]]]:
    """Index partner facilities that hold more than their minimum stock per medicine."""
    backups: dict[int, list[dict[str, Any]]] = {}
    for metric in all_metrics:
        if metric["facility_id"] == facility_id:
            continue
        if metric["usable_units"] <= metric["min_stock_level"]:
            continue
        backups.setdefault(metric["medicine_id"], []).append(
            {
                "facility_id": metric["facility_id"],
                "facility_name": metric["facility_name"],
                "usable_units": metric["usable_units"],
                "distance_km": metric["distance_km"],
            }
        )
    return backups


def _stockout_item(metric: Metric, backups: list[dict[str, Any]]) -> dict[str, Any]:
    """Format one stockout prediction row, nearest partner first."""
    partners = sorted(backups, key=lambda partner: partner["distance_km"])
    return {
        "medicine_id": metric["medicine_id"],
        "barcode": metric["barcode"],
        "medicine_name": metric["medicine_name"],
        "category": metric["category"],
        "usable_units": metric["usable_units"],
        "min_stock_level": metric["min_stock_level"],
        "target_stock_units": metric["target_stock_units"],
        "sold_7d": metric["sold_7d"],
        "sold_30d": metric["sold_30d"],
        "daily_burn": metric["daily_burn"],
        "demand_tier": metric["demand_tier"],
        "days_remaining": metric["days_remaining"],
        "predicted_stockout_date": metric["predicted_stockout_date"],
        "stockout_risk": metric["stockout_risk"],
        "risk_score": metric["risk_score"],
        "risk_reason": metric["risk_reason"],
        "lead_time_days": metric["lead_time_days"],
        "partner_backups": partners,
    }


def get_stockout_predictions(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[Metric] | None = None,
) -> list[dict[str, Any]]:
    """Module 1: predictive stockout intelligence for one facility."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)
    backups = _partner_backups(all_metrics, facility_id)

    items = [
        _stockout_item(metric, backups.get(metric["medicine_id"], []))
        for metric in all_metrics
        if metric["facility_id"] == facility_id
    ]
    items.sort(key=lambda item: (RISK_ORDER.get(item["stockout_risk"], 9), item["days_remaining"]))
    return items


# ---------------------------------------------------------------------------
# Module 2: expiry intelligence
# ---------------------------------------------------------------------------


def _partner_demand_index(all_metrics: list[Metric], facility_id: int) -> dict[int, list[Metric]]:
    """Index partner facilities that actually dispense each medicine."""
    partner_demand: dict[int, list[Metric]] = {}
    for metric in all_metrics:
        if metric["facility_id"] == facility_id or metric["daily_burn"] <= 0:
            continue
        partner_demand.setdefault(metric["medicine_id"], []).append(metric)
    return partner_demand


def _likely_waste_units(quantity: int, days_left: int, daily_burn: float) -> int:
    """Return the units local demand cannot absorb before the batch expires."""
    projected_sales = round(max(0, days_left) * daily_burn, 1)
    return max(0, int(round(quantity - projected_sales)))


def _best_absorbing_partner(
    partners: list[Metric], daily_burn: float, days_left: int
) -> tuple[Metric | None, int]:
    """Return the highest-demand partner and the units it can absorb."""
    best = max(partners, key=lambda partner: partner["daily_burn"], default=None)
    if best is None:
        return None, 0
    enough_demand = best["daily_burn"] >= max(1.0, daily_burn * 1.5)
    if not enough_demand:
        return best, 0
    capacity = int(math.ceil(best["daily_burn"] * max(0, days_left)))
    return best, capacity


def _expiry_action(
    status: str,
    quantity: int,
    days_left: int,
    daily_burn: float,
    partners: list[Metric],
) -> str:
    """Return the wastage-reduction action for one at-risk batch."""
    if status == "expired":
        return (
            "Quarantine immediately, block POS dispensing, and initiate supplier return "
            "or safe disposal."
        )
    waste_units = _likely_waste_units(quantity, days_left, daily_burn)
    if waste_units <= 0:
        return (
            "Dispense first using FEFO; current local demand should consume this batch "
            "before expiry."
        )

    best_partner, absorb_capacity = _best_absorbing_partner(partners, daily_burn, days_left)
    transfer_units = min(waste_units, absorb_capacity)
    if best_partner is not None and transfer_units >= config.REDISTRIBUTION_MIN_TRANSFER_UNITS:
        return (
            f"FEFO priority dispense and transfer ~{transfer_units} excess unit(s) to "
            f"{best_partner['facility_name']} "
            f"(higher demand: {best_partner['daily_burn']}/day)."
        )
    return (
        f"FEFO priority dispense and apply clearance/bundle plan; ~{waste_units} unit(s) "
        f"exceed local demand before expiry."
    )


def _build_expiry_alert(
    metric: Metric, batch: Batch, partner_demand: dict[int, list[Metric]]
) -> dict[str, Any]:
    """Format one expiry alert row for one batch."""
    status = batch["expiry_status"]
    days_left = batch["days_to_expiry"]
    quantity = batch["quantity"]
    waste_units = _likely_waste_units(quantity, days_left, metric["daily_burn"])
    return {
        "batch_id": batch["id"],
        "medicine_id": metric["medicine_id"],
        "barcode": metric["barcode"],
        "medicine_name": metric["medicine_name"],
        "batch_number": batch["batch_number"],
        "quantity": quantity,
        "expiry_date": batch["expiry_date"],
        "days_to_expiry": days_left,
        "expiry_status": status,
        "value_at_risk": round(quantity * metric["unit_rate"], 2),
        "likely_waste_units": quantity if status == "expired" else waste_units,
        "unit_rate": metric["unit_rate"],
        "recommended_action": _expiry_action(
            status,
            quantity,
            days_left,
            metric["daily_burn"],
            partner_demand.get(metric["medicine_id"], []),
        ),
    }


def get_expiry_intelligence(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[Metric] | None = None,
) -> list[dict[str, Any]]:
    """Module 2: medicine expiry intelligence with wastage-reduction actions."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)
    partner_demand = _partner_demand_index(all_metrics, facility_id)

    alerts = [
        _build_expiry_alert(metric, batch, partner_demand)
        for metric in all_metrics
        if metric["facility_id"] == facility_id
        for batch in metric["batches"]
        if batch["expiry_status"] != "safe"
    ]
    alerts.sort(key=lambda alert: alert["days_to_expiry"])
    return alerts


# ---------------------------------------------------------------------------
# Module 3: redistribution intelligence
# ---------------------------------------------------------------------------


def _is_deficit(metric: Metric) -> bool:
    """Return True when a facility needs stock within its lead-time buffer."""
    if metric["stockout_risk"] not in ("critical", "warning"):
        return False
    lead_buffer = metric["lead_time_days"] + config.REDISTRIBUTION_URGENCY_LEAD_BUFFER_DAYS
    return (
        metric["days_remaining"] <= lead_buffer
        or metric["usable_units"] < metric["min_stock_level"]
    )


def _near_expiry_excess(metric: Metric) -> int:
    """Return critical-expiry units beyond what local demand can clear."""
    if metric["critical_exp_units"] <= 0 or metric["daily_burn"] <= 0:
        return 0
    buffer_units = int(round(metric["daily_burn"] * config.REDISTRIBUTION_NEAR_EXPIRY_BUFFER_DAYS))
    return max(0, metric["critical_exp_units"] - buffer_units)


def _donor_offer(metric: Metric) -> tuple[int, bool]:
    """Return offerable units and whether near-expiry stock drives the offer."""
    safety_floor = max(
        int(math.ceil(metric["daily_burn"] * config.REDISTRIBUTION_SAFETY_DAYS)),
        int(math.ceil(metric["min_stock_level"] * 0.5)),
    )
    healthy_excess = max(0, metric["usable_units"] - safety_floor)
    near_expiry_excess = _near_expiry_excess(metric)
    offer = max(healthy_excess, near_expiry_excess, metric["surplus_units"])
    return offer, near_expiry_excess > 0


def _collect_surpluses(facility_metrics: list[Metric]) -> list[tuple[Metric, int, bool]]:
    """Return every facility with enough spare stock to be a donor."""
    surpluses: list[tuple[Metric, int, bool]] = []
    for metric in facility_metrics:
        offer, has_near_expiry = _donor_offer(metric)
        if offer >= config.REDISTRIBUTION_MIN_OFFER_UNITS:
            surpluses.append((metric, offer, has_near_expiry))
    return surpluses


def _needed_units(target: Metric) -> int:
    """Return the units a deficit facility needs for its lead-time buffer."""
    lead_buffer = target["lead_time_days"] + config.REDISTRIBUTION_URGENCY_LEAD_BUFFER_DAYS
    required = int(math.ceil(target["daily_burn"] * lead_buffer))
    return required - target["usable_units"]


def _transferable_units(source: Metric, target: Metric, offer_qty: int, needed_qty: int) -> int:
    """Return the units that keep enough shelf life after transport."""
    transport_days = int(
        math.ceil(max(source["transport_hours"], target["transport_hours"]) / 24.0)
    )
    min_valid_days = config.REDISTRIBUTION_SHELF_BUFFER_DAYS + transport_days
    eligible = sum(
        batch["quantity"]
        for batch in source["batches"]
        if batch["days_to_expiry"] >= min_valid_days
    )
    return min(offer_qty, eligible, needed_qty)


def _score_donor_candidate(
    transferable: int, needed_qty: int, distance: float, has_near_expiry: bool
) -> float:
    """Score a donor on quantity fit, proximity and near-expiry rescue value."""
    quantity_score = (transferable / max(1, needed_qty)) * 50.0
    proximity_score = 40.0 / (1.0 + distance)
    rescue_bonus = 25.0 if has_near_expiry else 0.0
    return quantity_score + proximity_score + rescue_bonus


def _select_donor(
    target: Metric, surpluses: list[tuple[Metric, int, bool]], needed_qty: int
) -> tuple[tuple[Metric, int, float, bool] | None, float]:
    """Return the best donor match and its score, or (None, -1) when none fits."""
    best_match: tuple[Metric, int, float, bool] | None = None
    best_score = -1.0
    for source, offer_qty, has_near_expiry in surpluses:
        if source["facility_id"] == target["facility_id"]:
            continue
        distance = abs(float(source["distance_km"]) - float(target["distance_km"]))
        if distance > config.MAX_TRANSFER_DISTANCE_KM:
            continue
        transferable = _transferable_units(source, target, offer_qty, needed_qty)
        if transferable <= 0:
            continue
        score = _score_donor_candidate(transferable, needed_qty, distance, has_near_expiry)
        if score > best_score:
            best_score = score
            best_match = (source, transferable, distance, has_near_expiry)
    return best_match, best_score


def _redistribution_reason(
    target: Metric, source: Metric, distance: float, has_near_expiry: bool
) -> str:
    """Explain why this transfer is recommended."""
    reason = (
        f"{target['facility_name']} has only {target['days_remaining']} days of stock left "
        f"while {source['facility_name']} holds {source['usable_units']} usable units"
    )
    if has_near_expiry:
        return reason + " (including near-expiry surplus saved from wastage)."
    return reason + f" ({distance:.1f} km network gap)."


def _build_recommendation(
    target: Metric,
    source: Metric,
    transfer_qty: int,
    distance: float,
    has_near_expiry: bool,
    score: float,
) -> dict[str, Any]:
    """Format one redistribution recommendation row."""
    return {
        "medicine_id": target["medicine_id"],
        "barcode": target["barcode"],
        "medicine_name": target["medicine_name"],
        "from_facility_id": source["facility_id"],
        "from_facility_name": source["facility_name"],
        "to_facility_id": target["facility_id"],
        "to_facility_name": target["facility_name"],
        "recommended_qty": transfer_qty,
        "distance_km": round(distance, 1),
        "estimated_hours": round(max(source["transport_hours"], target["transport_hours"], 0.5), 1),
        "urgency": "Urgent" if target["stockout_risk"] == "critical" else "Recommended",
        "saves_near_expiry": has_near_expiry,
        "reason": _redistribution_reason(target, source, distance, has_near_expiry),
        "priority_score": round(score, 1),
        "coverage_before_days": target["days_remaining"],
    }


def get_redistribution_recommendations(
    conn: sqlite3.Connection,
    today: date | None = None,
    metrics: list[Metric] | None = None,
) -> list[dict[str, Any]]:
    """Module 3: smart resource redistribution across facilities."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    by_medicine: dict[int, list[Metric]] = {}
    for metric in all_metrics:
        by_medicine.setdefault(metric["medicine_id"], []).append(metric)

    recommendations: list[dict[str, Any]] = []
    for facility_metrics in by_medicine.values():
        deficits = [metric for metric in facility_metrics if _is_deficit(metric)]
        if not deficits:
            continue
        surpluses = _collect_surpluses(facility_metrics)
        for target in deficits:
            needed_qty = _needed_units(target)
            if needed_qty <= 0:
                continue
            match, score = _select_donor(target, surpluses, needed_qty)
            if match is None:
                continue
            source, transfer_qty, distance, has_near_expiry = match
            recommendations.append(
                _build_recommendation(
                    target, source, transfer_qty, distance, has_near_expiry, score
                )
            )

    recommendations.sort(
        key=lambda item: (-1 if item["urgency"] == "Urgent" else 0, -item["priority_score"])
    )
    return recommendations[: config.MAX_RECOMMENDED_TRANSFERS]


# ---------------------------------------------------------------------------
# Module 4: procurement intelligence
# ---------------------------------------------------------------------------


def _is_least_bought_with_excess(metric: Metric) -> bool:
    """Return True for slow movers holding more than a month of shelf stock."""
    slow_mover = metric["demand_tier"] == "Least Bought"
    excess_units = max(15, int(metric["daily_burn"] * 30))
    return slow_mover and metric["usable_units"] > excess_units


def _least_bought_advisory(metric: Metric) -> dict[str, Any]:
    """Format one "do not reorder" advisory row."""
    return {
        "medicine_id": metric["medicine_id"],
        "barcode": metric["barcode"],
        "medicine_name": metric["medicine_name"],
        "category": metric["category"],
        "usable_units": metric["usable_units"],
        "sold_30d": metric["sold_30d"],
        "daily_burn": metric["daily_burn"],
        "days_remaining": metric["days_remaining"],
        "advice": "Do Not Reorder - slow-moving item with excess shelf stock.",
    }


def _needs_reorder(metric: Metric) -> bool:
    """Return True when risk band or minimum stock calls for a purchase."""
    risky = metric["stockout_risk"] in ("critical", "warning", "watch")
    return risky or metric["usable_units"] < metric["min_stock_level"]


def _order_priority(risk_band: str) -> str:
    """Map a risk band to a procurement priority label."""
    if risk_band == "critical":
        return "Immediate Order"
    if risk_band == "warning":
        return "Order This Week"
    return "Planned Replenishment"


def _reorder_point(metric: Metric, safety_stock: int) -> int:
    """Return the stock level that triggers a reorder."""
    return int(math.ceil(metric["daily_burn"] * metric["lead_time_days"])) + safety_stock


def _buy_recommendation(
    metric: Metric, safety_stock: int, reorder_point: int, shortfall: int
) -> dict[str, Any]:
    """Format one purchase recommendation row."""
    return {
        "medicine_id": metric["medicine_id"],
        "barcode": metric["barcode"],
        "medicine_name": metric["medicine_name"],
        "category": metric["category"],
        "usable_units": metric["usable_units"],
        "daily_burn": metric["daily_burn"],
        "demand_tier": metric["demand_tier"],
        "lead_time_days": metric["lead_time_days"],
        "days_remaining": metric["days_remaining"],
        "safety_stock": safety_stock,
        "reorder_point": reorder_point,
        "target_stock_units": metric["target_stock_units"],
        "suggested_order_qty": shortfall,
        "estimated_cost": round(shortfall * metric["unit_rate"], 2),
        "priority": _order_priority(metric["stockout_risk"]),
        "reason": (
            f"Cover of {metric['days_remaining']} day(s) versus a "
            f"{metric['lead_time_days']}-day lead time; "
            f"order restores {metric['target_stock_units']} units of target cover."
        ),
    }


def get_procurement_plan(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[Metric] | None = None,
) -> dict[str, Any]:
    """Module 4: intelligent procurement planning (what to buy vs. what not to buy)."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    buys: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []
    for metric in all_metrics:
        if metric["facility_id"] != facility_id:
            continue
        if _is_least_bought_with_excess(metric):
            advisories.append(_least_bought_advisory(metric))
            continue

        safety_stock = _safety_stock(metric["daily_burn"], metric["min_stock_level"])
        shortfall = max(0, metric["target_stock_units"] - metric["usable_units"])
        if shortfall > 0 and _needs_reorder(metric):
            buys.append(
                _buy_recommendation(
                    metric,
                    safety_stock,
                    _reorder_point(metric, safety_stock),
                    shortfall,
                )
            )

    buys.sort(key=lambda item: (PRIORITY_ORDER.get(item["priority"], 9), -item["daily_burn"]))
    advisories.sort(key=lambda item: item["sold_30d"])
    return {
        "facility_id": facility_id,
        "currency": config.CURRENCY_SYMBOL,
        "buy_recommendations": buys,
        "least_bought_advisories": advisories,
        "total_estimated_budget": round(sum(item["estimated_cost"] for item in buys), 2),
    }


# ---------------------------------------------------------------------------
# Module 5: decision intelligence
# ---------------------------------------------------------------------------


def _matching_transfer(
    stockout: dict[str, Any], transfers: list[dict[str, Any]], facility_id: int
) -> dict[str, Any] | None:
    """Return the redistribution row that covers this stockout, if any."""
    return next(
        (
            transfer
            for transfer in transfers
            if transfer["medicine_id"] == stockout["medicine_id"]
            and transfer["to_facility_id"] == facility_id
        ),
        None,
    )


def _matching_buy(
    stockout: dict[str, Any], buy_recommendations: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Return the purchase recommendation that covers this stockout, if any."""
    return next(
        (buy for buy in buy_recommendations if buy["medicine_id"] == stockout["medicine_id"]),
        None,
    )


def _stockout_why(stockout: dict[str, Any]) -> str:
    """Explain a stockout in terms of demand, cover and lead time."""
    return (
        f"Consumption averaged {stockout['daily_burn']} units/day "
        f"({stockout['sold_7d']} sold in the last 7 days), "
        f"leaving {stockout['usable_units']} usable units "
        f"({stockout['days_remaining']} days of cover) "
        f"against a {stockout['lead_time_days']}-day supplier lead time."
    )


def _stockout_actions(
    transfer: dict[str, Any] | None, buy: dict[str, Any] | None
) -> tuple[str, str]:
    """Return the joined action text and impact text for a stockout decision."""
    actions: list[str] = []
    impacts: list[str] = []
    if transfer:
        actions.append(
            f"Transfer {transfer['recommended_qty']} units from "
            f"{transfer['from_facility_name']} "
            f"({transfer['distance_km']} km, ~{transfer['estimated_hours']}h)"
        )
        impacts.append(f"{transfer['recommended_qty']} units covered by redistribution")
    if buy:
        actions.append(
            f"Place a supplier order for {buy['suggested_order_qty']} units "
            f"({money(buy['estimated_cost'])})"
        )
        impacts.append(f"{buy['suggested_order_qty']} units replenished")
    action_text = " AND ".join(actions) if actions else "Expedite emergency replenishment."
    impact_text = " + ".join(impacts) if impacts else "Shortage risk remains until restocked."
    return action_text, impact_text


def _stockout_decision(
    stockout: dict[str, Any],
    facility_name: str,
    transfer: dict[str, Any] | None,
    buy: dict[str, Any] | None,
) -> dict[str, Any]:
    """Format one stockout-prevention decision card."""
    affected = [f"{facility_name} (active shop)"]
    if stockout["partner_backups"]:
        top_backup = stockout["partner_backups"][0]
        affected.append(
            f"{top_backup['facility_name']} ({top_backup['usable_units']} surplus units)"
        )
    action_text, impact_text = _stockout_actions(transfer, buy)
    return {
        "category": "Stockout Prevention",
        "severity": "critical" if stockout["stockout_risk"] == "critical" else "warning",
        "medicine_name": stockout["medicine_name"],
        "headline": (
            f"{stockout['medicine_name']} faces stockout in {stockout['days_remaining']} day(s)"
        ),
        "why": _stockout_why(stockout),
        "evidence": [
            {"label": "7-day dispensing", "value": f"{stockout['sold_7d']} units"},
            {"label": "Daily burn", "value": f"{stockout['daily_burn']} units/day"},
            {"label": "Usable stock", "value": f"{stockout['usable_units']} units"},
            {"label": "Supplier lead time", "value": f"{stockout['lead_time_days']} days"},
        ],
        "affected_facilities": affected,
        "recommended_action": action_text,
        "impact": impact_text,
        "risk_score": stockout["risk_score"],
    }


def _expiry_decision(alert: dict[str, Any], facility_name: str) -> dict[str, Any]:
    """Format one expiry and wastage-prevention decision card."""
    is_expired = alert["expiry_status"] == "expired"
    headline_date = "has EXPIRED" if is_expired else f"expires in {alert['days_to_expiry']} days"
    return {
        "category": "Expiry & Wastage Prevention",
        "severity": "critical" if is_expired else "warning",
        "medicine_name": alert["medicine_name"],
        "headline": (f"Batch {alert['batch_number']} ({alert['medicine_name']}) {headline_date}"),
        "why": (
            f"{alert['quantity']} units worth {money(alert['value_at_risk'])} are at risk "
            f"because batch {alert['batch_number']} is dated {alert['expiry_date']}."
        ),
        "evidence": [
            {"label": "Batch quantity", "value": f"{alert['quantity']} units"},
            {"label": "Expiry date", "value": alert["expiry_date"]},
            {"label": "Days to expiry", "value": f"{alert['days_to_expiry']} days"},
            {"label": "Projected waste", "value": f"{alert['likely_waste_units']} units"},
        ],
        "affected_facilities": [facility_name],
        "recommended_action": alert["recommended_action"],
        "impact": f"{money(alert['value_at_risk'])} of stock value protected",
        "risk_score": 100 if is_expired else 75,
    }


def _least_bought_decision(advisory: dict[str, Any], facility_name: str) -> dict[str, Any]:
    """Format one demand and capital-optimisation decision card."""
    return {
        "category": "Demand & Capital Optimization",
        "severity": "info",
        "medicine_name": advisory["medicine_name"],
        "headline": (
            f"{advisory['medicine_name']} is Least Bought ({advisory['sold_30d']} sold in 30d)"
        ),
        "why": (
            f"Only {advisory['sold_30d']} unit(s) were dispensed in the last 30 days "
            f"({advisory['daily_burn']}/day), yet {advisory['usable_units']} units remain in stock."
        ),
        "evidence": [
            {"label": "30-day dispensing", "value": f"{advisory['sold_30d']} units"},
            {"label": "Stock on hand", "value": f"{advisory['usable_units']} units"},
            {"label": "Daily burn", "value": f"{advisory['daily_burn']} units/day"},
        ],
        "affected_facilities": [facility_name],
        "recommended_action": (
            "Pause reorders, move stock only on confirmed demand, and prioritize selling "
            "existing units."
        ),
        "impact": "Avoids locking working capital in slow-moving stock",
        "risk_score": 20,
    }


def get_decision_intelligence(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[Metric] | None = None,
) -> list[dict[str, Any]]:
    """Module 5: explain why each recommendation exists, who is affected and what to do."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    stockouts = get_stockout_predictions(conn, facility_id, ref_today, metrics=all_metrics)
    expiries = get_expiry_intelligence(conn, facility_id, ref_today, metrics=all_metrics)
    transfers = get_redistribution_recommendations(conn, ref_today, metrics=all_metrics)
    procurement = get_procurement_plan(conn, facility_id, ref_today, metrics=all_metrics)
    facility = conn.execute("SELECT name FROM facilities WHERE id = ?", (facility_id,)).fetchone()
    facility_name = facility["name"] if facility else f"Facility {facility_id}"

    decisions: list[dict[str, Any]] = []
    for stockout in stockouts:
        if stockout["stockout_risk"] not in ("critical", "warning"):
            continue
        decisions.append(
            _stockout_decision(
                stockout,
                facility_name,
                _matching_transfer(stockout, transfers, facility_id),
                _matching_buy(stockout, procurement["buy_recommendations"]),
            )
        )

    for alert in expiries[:4]:
        if alert["expiry_status"] not in ("expired", "critical"):
            continue
        decisions.append(_expiry_decision(alert, facility_name))

    for advisory in procurement["least_bought_advisories"][:3]:
        decisions.append(_least_bought_decision(advisory, facility_name))

    decisions.sort(key=lambda item: (SEVERITY_ORDER.get(item["severity"], 9), -item["risk_score"]))
    return decisions


# ---------------------------------------------------------------------------
# Dashboard summary
# ---------------------------------------------------------------------------


def _add_batch_to_rollup(rollup: dict[str, Any], batch: Batch, unit_rate: float) -> None:
    """Add one batch to the expiry rollup (units, value at risk, timeline)."""
    quantity = batch["quantity"]
    status = batch["expiry_status"]
    if status == "expired":
        rollup["expired"] += quantity
        rollup["value_at_risk"] += quantity * unit_rate
        rollup["alerts"] += 1
        return
    if status in ("critical", "warning"):
        rollup[status] += quantity
        rollup["value_at_risk"] += quantity * unit_rate
        rollup["alerts"] += 1
    else:
        rollup["safe"] += quantity
    rollup["timeline"][_timeline_bucket(batch["days_to_expiry"])] += quantity


def _timeline_bucket(days: int) -> int:
    """Map days to expiry onto the five dashboard timeline buckets."""
    if days <= 30:
        return 0
    if days <= 60:
        return 1
    if days <= 90:
        return 2
    if days <= 180:
        return 3
    return 4


def _expiry_rollup(facility_metrics: list[Metric]) -> dict[str, Any]:
    """Sum expiry buckets, value at risk and the forward timeline."""
    rollup: dict[str, Any] = {
        "safe": 0,
        "warning": 0,
        "critical": 0,
        "expired": 0,
        "value_at_risk": 0.0,
        "alerts": 0,
        "timeline": [0, 0, 0, 0, 0],
    }
    for metric in facility_metrics:
        for batch in metric["batches"]:
            _add_batch_to_rollup(rollup, batch, metric["unit_rate"])
    return rollup


def _demand_counts(facility_metrics: list[Metric]) -> tuple[int, int, int]:
    """Return counts of high, moderate and least-bought SKUs."""
    high = sum(1 for metric in facility_metrics if metric["demand_tier"] == "High Demand")
    moderate = sum(1 for metric in facility_metrics if metric["demand_tier"] == "Moderate Demand")
    least = sum(1 for metric in facility_metrics if metric["demand_tier"] == "Least Bought")
    return high, moderate, least


def _trend_series(
    conn: sqlite3.Connection, facility_id: int, today: date
) -> tuple[list[str], list[int]]:
    """Return the 14-day dispensing labels and values for the trend chart."""
    start_14d = (today - timedelta(days=13)).isoformat()
    rows = conn.execute(
        """
        SELECT substr(created_at, 1, 10) AS day, SUM(quantity) AS units_sold
        FROM stock_movements
        WHERE facility_id = ? AND movement_type = 'OUT' AND created_at >= ?
        GROUP BY substr(created_at, 1, 10)
        ORDER BY day ASC
        """,
        (facility_id, start_14d),
    ).fetchall()
    trend_map = {row["day"]: int(row["units_sold"]) for row in rows}
    labels: list[str] = []
    values: list[int] = []
    for offset in range(13, -1, -1):
        day_str = (today - timedelta(days=offset)).isoformat()
        labels.append(day_str[5:])
        values.append(trend_map.get(day_str, 0))
    return labels, values


def _next_stockout(facility_metrics: list[Metric]) -> dict[str, Any] | None:
    """Return the nearest real stockout for the hero card, or None."""
    at_risk = sorted(
        (
            metric
            for metric in facility_metrics
            if metric["stockout_risk"] in ("critical", "warning") and metric["has_demand"]
        ),
        key=lambda metric: metric["days_remaining"],
    )
    if not at_risk:
        return None
    nearest = at_risk[0]
    return {
        "medicine_name": nearest["medicine_name"],
        "days_remaining": nearest["days_remaining"],
        "predicted_stockout_date": nearest["predicted_stockout_date"],
        "stockout_risk": nearest["stockout_risk"],
        "risk_score": nearest["risk_score"],
    }


def _demand_comparison(facility_metrics: list[Metric]) -> dict[str, list[dict[str, Any]]]:
    """Return the highest-demand and least-bought lists for the demand chart."""
    by_sales = sorted(facility_metrics, key=lambda metric: metric["sold_30d"], reverse=True)

    def _entry(metric: Metric) -> dict[str, Any]:
        return {
            "name": metric["medicine_name"],
            "sold_30d": metric["sold_30d"],
            "usable_units": metric["usable_units"],
            "daily_burn": metric["daily_burn"],
        }

    return {
        "high_demand": [_entry(metric) for metric in by_sales[:5]],
        "least_bought": [_entry(metric) for metric in by_sales[-3:][::-1]],
    }


def _kpi_payload(
    facility_metrics: list[Metric],
    facility_count: int,
    rollup: dict[str, Any],
    transfers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build the dashboard KPI block for one facility."""
    total_usable = sum(metric["usable_units"] for metric in facility_metrics)
    total_expired = sum(metric["expired_units"] for metric in facility_metrics)
    stock_denominator = total_usable + total_expired
    health_pct = round(total_usable / stock_denominator * 100, 1) if stock_denominator else 0.0
    supply_value = sum(metric["usable_units"] * metric["unit_rate"] for metric in facility_metrics)
    return {
        "network_facilities": facility_count,
        "total_skus": sum(
            1
            for metric in facility_metrics
            if metric["usable_units"] > 0 or metric["expired_units"] > 0
        ),
        "total_usable_units": total_usable,
        "expiring_soon_units": sum(metric["critical_exp_units"] for metric in facility_metrics),
        "expired_units": total_expired,
        "expiry_alerts": rollup["alerts"],
        "critical_stockouts": sum(
            1 for metric in facility_metrics if metric["stockout_risk"] == "critical"
        ),
        "warning_stockouts": sum(
            1 for metric in facility_metrics if metric["stockout_risk"] == "warning"
        ),
        "surplus_units": sum(metric["surplus_units"] for metric in facility_metrics),
        "supply_value": round(supply_value, 2),
        "value_at_risk": round(rollup["value_at_risk"], 2),
        "stock_health_pct": health_pct,
        "redistribution_matches": len(transfers),
        "next_stockout": _next_stockout(facility_metrics),
    }


def _charts_payload(
    facility_metrics: list[Metric],
    rollup: dict[str, Any],
    demand_counts: tuple[int, int, int],
    trend: tuple[list[str], list[int]],
) -> dict[str, Any]:
    """Build the dashboard chart datasets from the shared rollup."""
    high, moderate, least = demand_counts
    trend_labels, trend_values = trend
    return {
        "expiry_pie": {
            "labels": [
                "Safe (>90d)",
                "Warning (31-90d)",
                "Expiring Soon (<=30d)",
                "Expired",
            ],
            "values": [
                rollup["safe"],
                rollup["warning"],
                rollup["critical"],
                rollup["expired"],
            ],
        },
        "expiry_timeline": {
            "labels": ["0-30 days", "31-60 days", "61-90 days", "91-180 days", "180+ days"],
            "values": rollup["timeline"],
        },
        "demand_pie": {
            "labels": ["High Demand", "Moderate Demand", "Least Bought"],
            "values": [high, moderate, least],
        },
        "demand_comparison": _demand_comparison(facility_metrics),
        "consumption_trend": {"labels": trend_labels, "values": trend_values},
    }


def get_dashboard_summary(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Unified KPI + chart datasets + urgent highlights for the main dashboard."""
    ref_today = today or date.today()
    metrics, facilities, _ = _compute_facility_medicine_metrics(conn, ref_today)
    facility_metrics = [metric for metric in metrics if metric["facility_id"] == facility_id]
    rollup = _expiry_rollup(facility_metrics)
    transfers = get_redistribution_recommendations(conn, ref_today, metrics=metrics)
    decisions = get_decision_intelligence(conn, facility_id, ref_today, metrics=metrics)
    facility_name = facilities.get(facility_id, {}).get("name", f"Facility {facility_id}")

    return {
        "today": ref_today.isoformat(),
        "facility_id": facility_id,
        "facility_name": facility_name,
        "currency": config.CURRENCY_SYMBOL,
        "kpis": _kpi_payload(facility_metrics, len(facilities), rollup, transfers),
        "charts": _charts_payload(
            facility_metrics,
            rollup,
            _demand_counts(facility_metrics),
            _trend_series(conn, facility_id, ref_today),
        ),
        "top_decisions": decisions[:5],
    }


# ---------------------------------------------------------------------------
# Procurement persistence
# ---------------------------------------------------------------------------


def _validate_procurement_inputs(
    conn: sqlite3.Connection, facility_id: int, medicine_id: int, suggested_qty: int
) -> sqlite3.Row:
    """Validate a purchase order and return the medicine row."""
    if suggested_qty <= 0:
        raise ValueError("Order quantity must be greater than zero.")
    if suggested_qty > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Order quantity cannot exceed {config.MAX_ORDER_QUANTITY:,}.")
    if not conn.execute("SELECT 1 FROM facilities WHERE id = ?", (facility_id,)).fetchone():
        raise LookupError("Facility not found.")
    medicine = conn.execute("SELECT * FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    if not medicine:
        raise LookupError("Medicine not found.")
    return medicine


def create_procurement_order(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine_id: int,
    suggested_qty: int,
    notes: str = "",
) -> dict[str, Any]:
    """Persist an approved procurement order in SQLite."""
    medicine = _validate_procurement_inputs(conn, facility_id, medicine_id, suggested_qty)
    estimated_cost = round(suggested_qty * float(medicine["unit_rate"]), 2)
    created_at = datetime.now().isoformat(timespec="seconds")
    cursor = conn.execute(
        """
        INSERT INTO procurement_orders
            (facility_id, medicine_id, suggested_qty, estimated_cost, status, notes, created_at)
        VALUES (?, ?, ?, ?, 'ORDERED', ?, ?)
        """,
        (
            facility_id,
            medicine_id,
            suggested_qty,
            estimated_cost,
            (notes or "")[: config.MAX_NOTES_LENGTH],
            created_at,
        ),
    )
    row = conn.execute(
        "SELECT * FROM procurement_orders WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    return dict(row)


def list_procurement_orders(
    conn: sqlite3.Connection, facility_id: int, limit: int = 15
) -> list[dict[str, Any]]:
    """Return recent saved procurement orders for a facility."""
    rows = conn.execute(
        """
        SELECT p.*, m.name AS medicine_name, m.barcode
        FROM procurement_orders p
        JOIN medicines m ON m.id = p.medicine_id
        WHERE p.facility_id = ?
        ORDER BY p.id DESC
        LIMIT ?
        """,
        (facility_id, limit),
    ).fetchall()
    return [dict(row) for row in rows]
