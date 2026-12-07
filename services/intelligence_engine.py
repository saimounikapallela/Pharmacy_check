"""Analytical and decision intelligence engine covering all five core modules.

All figures are derived from the SQLite inventory, batch and dispensing data.
A single metrics pass is shared per request through the optional ``metrics``
argument so the dashboard does not re-scan the database for every module.
"""

from datetime import date, datetime, timedelta
import math
import sqlite3
from typing import Any

import config
from services.inventory_service import classify_expiry


def money(value: float) -> str:
    """Format a simulated monetary amount using the configured currency."""
    return f"{config.CURRENCY_SYMBOL}{float(value):,.2f}"


def _safety_stock(daily_burn: float, min_stock_level: int) -> int:
    """Days-of-cover based safety stock, never below half the minimum level."""
    return max(int(math.ceil(min_stock_level * 0.5)), int(math.ceil(daily_burn * config.SAFETY_STOCK_FACTOR)))


def _target_stock(daily_burn: float, lead_time_days: int, min_stock_level: int) -> int:
    """Target on-hand units: lead-time demand + coverage window + safety stock."""
    coverage = daily_burn * (lead_time_days + config.TARGET_COVERAGE_DAYS)
    return int(math.ceil(coverage)) + _safety_stock(daily_burn, min_stock_level)


def _risk_assessment(
    usable_units: int,
    daily_burn: float,
    lead_time_days: int,
    min_stock_level: int,
    today: date,
) -> dict[str, Any]:
    """Return coverage, risk band, a 0-100 risk score and a human-readable reason."""
    has_demand = daily_burn > 0
    if has_demand:
        days_remaining = round(usable_units / daily_burn, 1)
        # Projections beyond a year are not operationally meaningful.
        predicted_stockout = (
            (today + timedelta(days=int(math.floor(days_remaining)))).isoformat()
            if days_remaining <= config.MAX_STOCKOUT_PROJECTION_DAYS
            else None
        )
    else:
        days_remaining = float(config.NO_DEMAND_DAYS_SENTINEL)
        predicted_stockout = None

    if usable_units == 0:
        risk, reason = "critical", "No usable stock on hand."
    elif days_remaining <= config.STOCKOUT_CRITICAL_DAYS:
        risk, reason = "critical", "Cover runs out within 7 days."
    elif days_remaining <= config.STOCKOUT_WARNING_DAYS:
        risk, reason = "warning", "Cover is below the 14-day warning line."
    elif usable_units <= min_stock_level:
        risk, reason = "warning", "Usable stock is at or below the minimum level."
    elif days_remaining <= config.STOCKOUT_WATCH_DAYS:
        risk, reason = "watch", "Cover is inside the 30-day watch window."
    else:
        risk, reason = "healthy", "Cover is outside the watch window."

    if usable_units == 0:
        risk_score = 100
    elif not has_demand:
        risk_score = 25 if usable_units <= min_stock_level else 5
        reason = "No dispensing history; risk is based on minimum stock level only."
    else:
        horizon = max(lead_time_days + config.STOCKOUT_WATCH_DAYS, 1)
        risk_score = round(100 * (1 - min(days_remaining, horizon) / horizon))
        if usable_units <= min_stock_level:
            risk_score = max(risk_score, 65)

    return {
        "days_remaining": days_remaining,
        "predicted_stockout_date": predicted_stockout,
        "stockout_risk": risk,
        "risk_score": max(0, min(100, int(risk_score))),
        "risk_reason": reason,
        "has_demand": has_demand,
    }


def _compute_facility_medicine_metrics(
    conn: sqlite3.Connection, today: date
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Compute inventory, expiry, consumption velocity and risk metrics across all facilities."""
    d30 = (today - timedelta(days=29)).isoformat()
    d7 = (today - timedelta(days=6)).isoformat()

    facilities = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM facilities").fetchall()}
    medicines = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM medicines").fetchall()}

    batches = conn.execute("SELECT * FROM batches WHERE quantity > 0").fetchall()
    batch_map: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for b in batches:
        days_left, status = classify_expiry(b["expiry_date"], today)
        entry = dict(b)
        entry["days_to_expiry"] = days_left
        entry["expiry_status"] = status
        batch_map.setdefault((b["facility_id"], b["medicine_id"]), []).append(entry)

    sales_rows = conn.execute(
        """
        SELECT facility_id,
               medicine_id,
               SUM(CASE WHEN created_at >= ? THEN quantity ELSE 0 END) AS sold_30d,
               SUM(CASE WHEN created_at >= ? THEN quantity ELSE 0 END) AS sold_7d
        FROM stock_movements
        WHERE movement_type = 'OUT'
        GROUP BY facility_id, medicine_id
        """,
        (d30, d7),
    ).fetchall()
    sales_map = {(r["facility_id"], r["medicine_id"]): dict(r) for r in sales_rows}

    metrics: list[dict[str, Any]] = []
    for fac_id, fac in facilities.items():
        for med_id, med in medicines.items():
            b_list = sorted(batch_map.get((fac_id, med_id), []), key=lambda x: x["expiry_date"])
            usable_units = sum(b["quantity"] for b in b_list if b["expiry_status"] != "expired")
            expired_units = sum(b["quantity"] for b in b_list if b["expiry_status"] == "expired")
            critical_exp_units = sum(b["quantity"] for b in b_list if b["expiry_status"] == "critical")
            warning_exp_units = sum(b["quantity"] for b in b_list if b["expiry_status"] == "warning")

            sale = sales_map.get((fac_id, med_id), {"sold_30d": 0, "sold_7d": 0})
            sold_30d = int(sale["sold_30d"] or 0)
            sold_7d = int(sale["sold_7d"] or 0)
            avg_30d = sold_30d / 30.0
            avg_7d = sold_7d / 7.0
            daily_burn = round(
                config.DEMAND_WEIGHT_7D * avg_7d + config.DEMAND_WEIGHT_30D * avg_30d, 2
            )

            if daily_burn >= 4.0:
                demand_tier = "High Demand"
            elif daily_burn >= 1.5:
                demand_tier = "Moderate Demand"
            else:
                demand_tier = "Least Bought"

            assessment = _risk_assessment(
                usable_units,
                daily_burn,
                int(med["lead_time_days"]),
                int(med["min_stock_level"]),
                today,
            )

            target_units = _target_stock(daily_burn, int(med["lead_time_days"]), int(med["min_stock_level"]))

            metrics.append(
                {
                    "facility_id": fac_id,
                    "facility_name": fac["name"],
                    "distance_km": fac["distance_km"],
                    "transport_hours": fac["transport_hours"],
                    "medicine_id": med_id,
                    "barcode": med["barcode"],
                    "medicine_name": med["name"],
                    "generic_name": med["generic_name"],
                    "category": med["category"],
                    "unit_rate": float(med["unit_rate"]),
                    "lead_time_days": int(med["lead_time_days"]),
                    "min_stock_level": int(med["min_stock_level"]),
                    "usable_units": usable_units,
                    "expired_units": expired_units,
                    "critical_exp_units": critical_exp_units,
                    "warning_exp_units": warning_exp_units,
                    "sold_30d": sold_30d,
                    "sold_7d": sold_7d,
                    "avg_30d": round(avg_30d, 2),
                    "avg_7d": round(avg_7d, 2),
                    "daily_burn": daily_burn,
                    "demand_tier": demand_tier,
                    "target_stock_units": target_units,
                    "surplus_units": max(0, usable_units - target_units),
                    **assessment,
                    "batches": b_list,
                }
            )

    return metrics, facilities, medicines


def build_metrics(
    conn: sqlite3.Connection, today: date | None = None
) -> list[dict[str, Any]]:
    """Public entry point for one shared metrics pass across several modules."""
    ref_today = today or date.today()
    computed, _, _ = _compute_facility_medicine_metrics(conn, ref_today)
    return computed


def _get_metrics(
    conn: sqlite3.Connection, today: date, metrics: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """Reuse a metrics pass when supplied, otherwise compute one."""
    if metrics is not None:
        return metrics
    computed, _, _ = _compute_facility_medicine_metrics(conn, today)
    return computed


def get_stockout_predictions(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Module 1: predictive stockout intelligence for one facility."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    backups: dict[int, list[dict[str, Any]]] = {}
    for m in all_metrics:
        if m["facility_id"] != facility_id and m["usable_units"] > m["min_stock_level"]:
            backups.setdefault(m["medicine_id"], []).append(
                {
                    "facility_id": m["facility_id"],
                    "facility_name": m["facility_name"],
                    "usable_units": m["usable_units"],
                    "distance_km": m["distance_km"],
                }
            )

    risk_order = {"critical": 0, "warning": 1, "watch": 2, "healthy": 3}
    items = []
    for m in all_metrics:
        if m["facility_id"] != facility_id:
            continue
        partner_list = sorted(backups.get(m["medicine_id"], []), key=lambda x: x["distance_km"])
        items.append(
            {
                "medicine_id": m["medicine_id"],
                "barcode": m["barcode"],
                "medicine_name": m["medicine_name"],
                "category": m["category"],
                "usable_units": m["usable_units"],
                "min_stock_level": m["min_stock_level"],
                "target_stock_units": m["target_stock_units"],
                "sold_7d": m["sold_7d"],
                "sold_30d": m["sold_30d"],
                "daily_burn": m["daily_burn"],
                "demand_tier": m["demand_tier"],
                "days_remaining": m["days_remaining"],
                "predicted_stockout_date": m["predicted_stockout_date"],
                "stockout_risk": m["stockout_risk"],
                "risk_score": m["risk_score"],
                "risk_reason": m["risk_reason"],
                "lead_time_days": m["lead_time_days"],
                "partner_backups": partner_list,
            }
        )

    items.sort(key=lambda x: (risk_order.get(x["stockout_risk"], 9), x["days_remaining"]))
    return items


def get_expiry_intelligence(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Module 2: medicine expiry intelligence with wastage-reduction actions."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    partner_demand: dict[int, list[dict[str, Any]]] = {}
    for m in all_metrics:
        if m["facility_id"] != facility_id and m["daily_burn"] > 0:
            partner_demand.setdefault(m["medicine_id"], []).append(m)

    alerts: list[dict[str, Any]] = []
    for m in all_metrics:
        if m["facility_id"] != facility_id:
            continue
        for b in m["batches"]:
            status = b["expiry_status"]
            if status == "safe":
                continue
            days_left = b["days_to_expiry"]
            value_at_risk = round(b["quantity"] * m["unit_rate"], 2)
            projected_sales_before_exp = round(max(0, days_left) * m["daily_burn"], 1)
            likely_waste_units = max(0, int(round(b["quantity"] - projected_sales_before_exp)))

            if status == "expired":
                action = "Quarantine immediately, block POS dispensing, and initiate supplier return or safe disposal."
            elif likely_waste_units > 0:
                best_partner = max(
                    partner_demand.get(m["medicine_id"], []),
                    key=lambda p: p["daily_burn"],
                    default=None,
                )
                # Only route stock to a partner with enough real demand to absorb it.
                partner_can_absorb = best_partner is not None and best_partner["daily_burn"] >= max(
                    1.0, m["daily_burn"] * 1.5
                )
                absorb_capacity = (
                    int(math.ceil(best_partner["daily_burn"] * max(0, days_left)))
                    if partner_can_absorb
                    else 0
                )
                transfer_units = min(likely_waste_units, absorb_capacity)
                if partner_can_absorb and transfer_units >= 5:
                    action = (
                        f"FEFO priority dispense and transfer ~{transfer_units} excess unit(s) to "
                        f"{best_partner['facility_name']} (higher demand: {best_partner['daily_burn']}/day)."
                    )
                else:
                    action = (
                        f"FEFO priority dispense and apply clearance/bundle plan; ~{likely_waste_units} unit(s) "
                        f"exceed local demand before expiry."
                    )
            else:
                action = "Dispense first using FEFO; current local demand should consume this batch before expiry."

            alerts.append(
                {
                    "batch_id": b["id"],
                    "medicine_id": m["medicine_id"],
                    "barcode": m["barcode"],
                    "medicine_name": m["medicine_name"],
                    "batch_number": b["batch_number"],
                    "quantity": b["quantity"],
                    "expiry_date": b["expiry_date"],
                    "days_to_expiry": days_left,
                    "expiry_status": status,
                    "value_at_risk": value_at_risk,
                    "likely_waste_units": b["quantity"] if status == "expired" else likely_waste_units,
                    "unit_rate": m["unit_rate"],
                    "recommended_action": action,
                }
            )

    alerts.sort(key=lambda x: x["days_to_expiry"])
    return alerts


def get_redistribution_recommendations(
    conn: sqlite3.Connection,
    today: date | None = None,
    metrics: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Module 3: smart resource redistribution across facilities."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    by_med: dict[int, list[dict[str, Any]]] = {}
    for m in all_metrics:
        by_med.setdefault(m["medicine_id"], []).append(m)

    recommendations: list[dict[str, Any]] = []

    for med_id, fac_list in by_med.items():
        deficits = [
            f
            for f in fac_list
            if f["stockout_risk"] in ("critical", "warning")
            and (f["days_remaining"] <= f["lead_time_days"] + 7 or f["usable_units"] < f["min_stock_level"])
        ]
        if not deficits:
            continue

        surpluses: list[tuple[dict[str, Any], int, bool]] = []
        for f in fac_list:
            safety_floor = max(int(math.ceil(f["daily_burn"] * 10)), int(math.ceil(f["min_stock_level"] * 0.5)))
            excess_healthy = max(0, f["usable_units"] - safety_floor)
            near_exp_excess = 0
            if f["critical_exp_units"] > 0 and f["daily_burn"] > 0:
                near_exp_excess = max(0, f["critical_exp_units"] - int(round(f["daily_burn"] * 15)))
            offer_qty = max(excess_healthy, near_exp_excess, f["surplus_units"])
            if offer_qty >= 4:
                surpluses.append((f, offer_qty, near_exp_excess > 0))

        for target in deficits:
            needed_qty = (
                int(math.ceil(target["daily_burn"] * (target["lead_time_days"] + 7)))
                - target["usable_units"]
            )
            if needed_qty <= 0:
                continue

            best_match = None
            best_score = -1.0
            for src, offer_qty, has_near_exp in surpluses:
                if src["facility_id"] == target["facility_id"]:
                    continue
                dist = abs(float(src["distance_km"]) - float(target["distance_km"]))
                if dist > config.MAX_TRANSFER_DISTANCE_KM:
                    continue

                transport_days = int(math.ceil(max(src["transport_hours"], target["transport_hours"]) / 24.0))
                min_valid_days = config.MIN_SHELF_LIFE_BUFFER_DAYS + transport_days
                eligible_units = sum(
                    b["quantity"] for b in src["batches"] if b["days_to_expiry"] >= min_valid_days
                )
                transferable = min(offer_qty, eligible_units, needed_qty)
                if transferable <= 0:
                    continue

                score = (
                    (transferable / max(1, needed_qty)) * 50.0
                    + (40.0 / (1.0 + dist))
                    + (25.0 if has_near_exp else 0.0)
                )
                if score > best_score:
                    best_score = score
                    best_match = (src, transferable, dist, has_near_exp)

            if best_match:
                src, transfer_qty, dist, has_near_exp = best_match
                urgency = "Urgent" if target["stockout_risk"] == "critical" else "Recommended"
                reason = (
                    f"{target['facility_name']} has only {target['days_remaining']} days of stock left "
                    f"while {src['facility_name']} holds {src['usable_units']} usable units"
                )
                if has_near_exp:
                    reason += " (including near-expiry surplus saved from wastage)."
                else:
                    reason += f" ({dist:.1f} km network gap)."

                recommendations.append(
                    {
                        "medicine_id": med_id,
                        "barcode": target["barcode"],
                        "medicine_name": target["medicine_name"],
                        "from_facility_id": src["facility_id"],
                        "from_facility_name": src["facility_name"],
                        "to_facility_id": target["facility_id"],
                        "to_facility_name": target["facility_name"],
                        "recommended_qty": transfer_qty,
                        "distance_km": round(dist, 1),
                        "estimated_hours": round(max(src["transport_hours"], target["transport_hours"], 0.5), 1),
                        "urgency": urgency,
                        "saves_near_expiry": has_near_exp,
                        "reason": reason,
                        "priority_score": round(best_score, 1),
                        "coverage_before_days": target["days_remaining"],
                    }
                )

    recommendations.sort(key=lambda x: (-1 if x["urgency"] == "Urgent" else 0, -x["priority_score"]))
    return recommendations[: config.MAX_RECOMMENDED_TRANSFERS]


def get_procurement_plan(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Module 4: intelligent procurement planning (what to buy vs. what not to buy)."""
    ref_today = today or date.today()
    all_metrics = _get_metrics(conn, ref_today, metrics)

    buy_recommendations: list[dict[str, Any]] = []
    least_bought_advisories: list[dict[str, Any]] = []

    for m in all_metrics:
        if m["facility_id"] != facility_id:
            continue

        safety_stock = _safety_stock(m["daily_burn"], m["min_stock_level"])
        target_stock = m["target_stock_units"]
        shortfall = max(0, target_stock - m["usable_units"])
        reorder_point = int(math.ceil(m["daily_burn"] * m["lead_time_days"])) + safety_stock

        if m["demand_tier"] == "Least Bought" and m["usable_units"] > max(15, int(m["daily_burn"] * 30)):
            least_bought_advisories.append(
                {
                    "medicine_id": m["medicine_id"],
                    "barcode": m["barcode"],
                    "medicine_name": m["medicine_name"],
                    "category": m["category"],
                    "usable_units": m["usable_units"],
                    "sold_30d": m["sold_30d"],
                    "daily_burn": m["daily_burn"],
                    "days_remaining": m["days_remaining"],
                    "advice": "Do Not Reorder - slow-moving item with excess shelf stock.",
                }
            )
            continue

        if shortfall > 0 and (
            m["stockout_risk"] in ("critical", "warning", "watch")
            or m["usable_units"] < m["min_stock_level"]
        ):
            if m["stockout_risk"] == "critical":
                priority = "Immediate Order"
            elif m["stockout_risk"] == "warning":
                priority = "Order This Week"
            else:
                priority = "Planned Replenishment"

            buy_recommendations.append(
                {
                    "medicine_id": m["medicine_id"],
                    "barcode": m["barcode"],
                    "medicine_name": m["medicine_name"],
                    "category": m["category"],
                    "usable_units": m["usable_units"],
                    "daily_burn": m["daily_burn"],
                    "demand_tier": m["demand_tier"],
                    "lead_time_days": m["lead_time_days"],
                    "days_remaining": m["days_remaining"],
                    "safety_stock": safety_stock,
                    "reorder_point": reorder_point,
                    "target_stock_units": target_stock,
                    "suggested_order_qty": shortfall,
                    "estimated_cost": round(shortfall * m["unit_rate"], 2),
                    "priority": priority,
                    "reason": (
                        f"Cover of {m['days_remaining']} day(s) versus a {m['lead_time_days']}-day lead time; "
                        f"order restores {target_stock} units of target cover."
                    ),
                }
            )

    priority_rank = {"Immediate Order": 0, "Order This Week": 1, "Planned Replenishment": 2}
    buy_recommendations.sort(key=lambda x: (priority_rank.get(x["priority"], 9), -x["daily_burn"]))
    least_bought_advisories.sort(key=lambda x: x["sold_30d"])

    return {
        "facility_id": facility_id,
        "currency": config.CURRENCY_SYMBOL,
        "buy_recommendations": buy_recommendations,
        "least_bought_advisories": least_bought_advisories,
        "total_estimated_budget": round(sum(x["estimated_cost"] for x in buy_recommendations), 2),
    }


def get_decision_intelligence(
    conn: sqlite3.Connection,
    facility_id: int,
    today: date | None = None,
    metrics: list[dict[str, Any]] | None = None,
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

    for s in stockouts:
        if s["stockout_risk"] not in ("critical", "warning"):
            continue
        matching_transfer = next(
            (t for t in transfers if t["medicine_id"] == s["medicine_id"] and t["to_facility_id"] == facility_id),
            None,
        )
        matching_buy = next(
            (b for b in procurement["buy_recommendations"] if b["medicine_id"] == s["medicine_id"]),
            None,
        )
        why = (
            f"Consumption averaged {s['daily_burn']} units/day ({s['sold_7d']} sold in the last 7 days), "
            f"leaving {s['usable_units']} usable units ({s['days_remaining']} days of cover) against a "
            f"{s['lead_time_days']}-day supplier lead time."
        )
        affected = [f"{facility_name} (active shop)"]
        if s["partner_backups"]:
            top_backup = s["partner_backups"][0]
            affected.append(f"{top_backup['facility_name']} ({top_backup['usable_units']} surplus units)")

        actions = []
        impact_parts = []
        if matching_transfer:
            actions.append(
                f"Transfer {matching_transfer['recommended_qty']} units from "
                f"{matching_transfer['from_facility_name']} "
                f"({matching_transfer['distance_km']} km, ~{matching_transfer['estimated_hours']}h)"
            )
            impact_parts.append(f"{matching_transfer['recommended_qty']} units covered by redistribution")
        if matching_buy:
            actions.append(
                f"Place a supplier order for {matching_buy['suggested_order_qty']} units "
                f"({money(matching_buy['estimated_cost'])})"
            )
            impact_parts.append(f"{matching_buy['suggested_order_qty']} units replenished")

        decisions.append(
            {
                "category": "Stockout Prevention",
                "severity": "critical" if s["stockout_risk"] == "critical" else "warning",
                "medicine_name": s["medicine_name"],
                "headline": f"{s['medicine_name']} faces stockout in {s['days_remaining']} day(s)",
                "why": why,
                "evidence": [
                    {"label": "7-day dispensing", "value": f"{s['sold_7d']} units"},
                    {"label": "Daily burn", "value": f"{s['daily_burn']} units/day"},
                    {"label": "Usable stock", "value": f"{s['usable_units']} units"},
                    {"label": "Supplier lead time", "value": f"{s['lead_time_days']} days"},
                ],
                "affected_facilities": affected,
                "recommended_action": " AND ".join(actions) if actions else "Expedite emergency replenishment.",
                "impact": " + ".join(impact_parts) if impact_parts else "Shortage risk remains until restocked.",
                "risk_score": s["risk_score"],
            }
        )

    for e in expiries[:4]:
        if e["expiry_status"] not in ("expired", "critical"):
            continue
        decisions.append(
            {
                "category": "Expiry & Wastage Prevention",
                "severity": "critical" if e["expiry_status"] == "expired" else "warning",
                "medicine_name": e["medicine_name"],
                "headline": f"Batch {e['batch_number']} ({e['medicine_name']}) "
                + ("has EXPIRED" if e["expiry_status"] == "expired" else f"expires in {e['days_to_expiry']} days"),
                "why": (
                    f"{e['quantity']} units worth {money(e['value_at_risk'])} are at risk because batch "
                    f"{e['batch_number']} is dated {e['expiry_date']}."
                ),
                "evidence": [
                    {"label": "Batch quantity", "value": f"{e['quantity']} units"},
                    {"label": "Expiry date", "value": e["expiry_date"]},
                    {"label": "Days to expiry", "value": f"{e['days_to_expiry']} days"},
                    {"label": "Projected waste", "value": f"{e['likely_waste_units']} units"},
                ],
                "affected_facilities": [facility_name],
                "recommended_action": e["recommended_action"],
                "impact": f"{money(e['value_at_risk'])} of stock value protected",
                "risk_score": 100 if e["expiry_status"] == "expired" else 75,
            }
        )

    for lb in procurement["least_bought_advisories"][:3]:
        decisions.append(
            {
                "category": "Demand & Capital Optimization",
                "severity": "info",
                "medicine_name": lb["medicine_name"],
                "headline": f"{lb['medicine_name']} is Least Bought ({lb['sold_30d']} sold in 30d)",
                "why": (
                    f"Only {lb['sold_30d']} unit(s) were dispensed in the last 30 days ({lb['daily_burn']}/day), "
                    f"yet {lb['usable_units']} units remain in stock."
                ),
                "evidence": [
                    {"label": "30-day dispensing", "value": f"{lb['sold_30d']} units"},
                    {"label": "Stock on hand", "value": f"{lb['usable_units']} units"},
                    {"label": "Daily burn", "value": f"{lb['daily_burn']} units/day"},
                ],
                "affected_facilities": [facility_name],
                "recommended_action": "Pause reorders, move stock only on confirmed demand, and prioritize selling existing units.",
                "impact": "Avoids locking working capital in slow-moving stock",
                "risk_score": 20,
            }
        )

    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    decisions.sort(key=lambda d: (sev_rank.get(d["severity"], 9), -d["risk_score"]))
    return decisions


def get_dashboard_summary(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Unified KPI + chart datasets + urgent highlights for the main dashboard."""
    ref_today = today or date.today()
    metrics, facilities, _ = _compute_facility_medicine_metrics(conn, ref_today)
    fac_metrics = [m for m in metrics if m["facility_id"] == facility_id]

    total_skus = sum(1 for m in fac_metrics if m["usable_units"] > 0 or m["expired_units"] > 0)
    total_usable_units = sum(m["usable_units"] for m in fac_metrics)
    total_expired_units = sum(m["expired_units"] for m in fac_metrics)
    expiring_soon_units = sum(m["critical_exp_units"] for m in fac_metrics)
    critical_stockouts = sum(1 for m in fac_metrics if m["stockout_risk"] == "critical")
    warning_stockouts = sum(1 for m in fac_metrics if m["stockout_risk"] == "warning")
    surplus_units = sum(m["surplus_units"] for m in fac_metrics)
    supply_value = round(sum(m["usable_units"] * m["unit_rate"] for m in fac_metrics), 2)

    safe_units = warning_units = critical_units = expired_units = 0
    value_at_risk = 0.0
    expiry_alerts = 0
    timeline = [0, 0, 0, 0, 0]  # 0-30, 31-60, 61-90, 91-180, 180+
    for m in fac_metrics:
        for b in m["batches"]:
            qty = b["quantity"]
            status = b["expiry_status"]
            days = b["days_to_expiry"]
            if status == "expired":
                expired_units += qty
                value_at_risk += qty * m["unit_rate"]
                expiry_alerts += 1
                continue
            if status == "critical":
                critical_units += qty
                value_at_risk += qty * m["unit_rate"]
                expiry_alerts += 1
            elif status == "warning":
                warning_units += qty
                value_at_risk += qty * m["unit_rate"]
                expiry_alerts += 1
            else:
                safe_units += qty

            if days <= 30:
                timeline[0] += qty
            elif days <= 60:
                timeline[1] += qty
            elif days <= 90:
                timeline[2] += qty
            elif days <= 180:
                timeline[3] += qty
            else:
                timeline[4] += qty

    stock_denominator = total_usable_units + total_expired_units
    stock_health_pct = round(total_usable_units / stock_denominator * 100, 1) if stock_denominator else 0.0

    high_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "High Demand")
    mod_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "Moderate Demand")
    low_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "Least Bought")

    sorted_by_demand = sorted(fac_metrics, key=lambda x: x["sold_30d"], reverse=True)
    top_high = sorted_by_demand[:5]
    top_low = sorted_by_demand[-3:][::-1]

    start_14d = (ref_today - timedelta(days=13)).isoformat()
    trend_rows = conn.execute(
        """
        SELECT substr(created_at, 1, 10) AS day, SUM(quantity) AS units_sold
        FROM stock_movements
        WHERE facility_id = ? AND movement_type = 'OUT' AND created_at >= ?
        GROUP BY substr(created_at, 1, 10)
        ORDER BY day ASC
        """,
        (facility_id, start_14d),
    ).fetchall()
    trend_map = {r["day"]: int(r["units_sold"]) for r in trend_rows}
    trend_labels = []
    trend_values = []
    for i in range(13, -1, -1):
        d_str = (ref_today - timedelta(days=i)).isoformat()
        trend_labels.append(d_str[5:])
        trend_values.append(trend_map.get(d_str, 0))

    transfers = get_redistribution_recommendations(conn, ref_today, metrics=metrics)
    decisions = get_decision_intelligence(conn, facility_id, ref_today, metrics=metrics)

    at_risk = sorted(
        (m for m in fac_metrics if m["stockout_risk"] in ("critical", "warning") and m["has_demand"]),
        key=lambda m: m["days_remaining"],
    )
    next_stockout = None
    if at_risk:
        m = at_risk[0]
        next_stockout = {
            "medicine_name": m["medicine_name"],
            "days_remaining": m["days_remaining"],
            "predicted_stockout_date": m["predicted_stockout_date"],
            "stockout_risk": m["stockout_risk"],
            "risk_score": m["risk_score"],
        }

    facility_name = facilities.get(facility_id, {}).get("name", f"Facility {facility_id}")

    return {
        "today": ref_today.isoformat(),
        "facility_id": facility_id,
        "facility_name": facility_name,
        "currency": config.CURRENCY_SYMBOL,
        "kpis": {
            "network_facilities": len(facilities),
            "total_skus": total_skus,
            "total_usable_units": total_usable_units,
            "expiring_soon_units": expiring_soon_units,
            "expired_units": total_expired_units,
            "expiry_alerts": expiry_alerts,
            "critical_stockouts": critical_stockouts,
            "warning_stockouts": warning_stockouts,
            "surplus_units": surplus_units,
            "supply_value": supply_value,
            "value_at_risk": round(value_at_risk, 2),
            "stock_health_pct": stock_health_pct,
            "redistribution_matches": len(transfers),
            "next_stockout": next_stockout,
        },
        "charts": {
            "expiry_pie": {
                "labels": ["Safe (>90d)", "Warning (31-90d)", "Expiring Soon (<=30d)", "Expired"],
                "values": [safe_units, warning_units, critical_units, expired_units],
            },
            "expiry_timeline": {
                "labels": ["0-30 days", "31-60 days", "61-90 days", "91-180 days", "180+ days"],
                "values": timeline,
            },
            "demand_pie": {
                "labels": ["High Demand", "Moderate Demand", "Least Bought"],
                "values": [high_cnt, mod_cnt, low_cnt],
            },
            "demand_comparison": {
                "high_demand": [
                    {
                        "name": m["medicine_name"],
                        "sold_30d": m["sold_30d"],
                        "usable_units": m["usable_units"],
                        "daily_burn": m["daily_burn"],
                    }
                    for m in top_high
                ],
                "least_bought": [
                    {
                        "name": m["medicine_name"],
                        "sold_30d": m["sold_30d"],
                        "usable_units": m["usable_units"],
                        "daily_burn": m["daily_burn"],
                    }
                    for m in top_low
                ],
            },
            "consumption_trend": {
                "labels": trend_labels,
                "values": trend_values,
            },
        },
        "top_decisions": decisions[:5],
    }


def create_procurement_order(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine_id: int,
    suggested_qty: int,
    notes: str = "",
) -> dict[str, Any]:
    """Persist an approved procurement order in SQLite."""
    if suggested_qty <= 0:
        raise ValueError("Order quantity must be greater than zero.")
    if suggested_qty > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Order quantity cannot exceed {config.MAX_ORDER_QUANTITY:,}.")
    if not conn.execute("SELECT 1 FROM facilities WHERE id = ?", (facility_id,)).fetchone():
        raise LookupError("Facility not found.")
    med = conn.execute("SELECT * FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    if not med:
        raise LookupError("Medicine not found.")

    est_cost = round(suggested_qty * float(med["unit_rate"]), 2)
    now_iso = datetime.now().isoformat(timespec="seconds")
    cur = conn.execute(
        """
        INSERT INTO procurement_orders (facility_id, medicine_id, suggested_qty, estimated_cost, status, notes, created_at)
        VALUES (?, ?, ?, ?, 'ORDERED', ?, ?)
        """,
        (
            facility_id,
            medicine_id,
            suggested_qty,
            est_cost,
            (notes or "")[: config.MAX_NOTES_LENGTH],
            now_iso,
        ),
    )
    row = conn.execute("SELECT * FROM procurement_orders WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_procurement_orders(conn: sqlite3.Connection, facility_id: int, limit: int = 15) -> list[dict[str, Any]]:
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
    return [dict(r) for r in rows]
