"""Analytical & Decision Intelligence Engine covering all 5 core modules."""

from datetime import date, datetime, timedelta
import math
import sqlite3
from typing import Any

import config
from services.inventory_service import classify_expiry


def _compute_facility_medicine_metrics(
    conn: sqlite3.Connection, today: date
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Compute inventory, expiry, consumption velocity, and risk metrics across all facilities."""
    today_str = today.isoformat()
    d30 = (today - timedelta(days=30)).isoformat()
    d7 = (today - timedelta(days=7)).isoformat()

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
               SUM(CASE WHEN substr(created_at, 1, 10) >= ? THEN quantity ELSE 0 END) AS sold_30d,
               SUM(CASE WHEN substr(created_at, 1, 10) >= ? THEN quantity ELSE 0 END) AS sold_7d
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
            daily_burn = round(0.6 * avg_7d + 0.4 * avg_30d, 2)

            if daily_burn >= 4.0:
                demand_tier = "High Demand"
            elif daily_burn >= 1.5:
                demand_tier = "Moderate Demand"
            else:
                demand_tier = "Least Bought"

            if daily_burn > 0:
                days_remaining = round(usable_units / daily_burn, 1)
                predicted_stockout = (today + timedelta(days=int(math.floor(days_remaining)))).isoformat()
            else:
                days_remaining = 999.0 if usable_units > 0 else 0.0
                predicted_stockout = None

            if usable_units == 0:
                stockout_risk = "critical"
            elif days_remaining <= config.STOCKOUT_CRITICAL_DAYS:
                stockout_risk = "critical"
            elif days_remaining <= config.STOCKOUT_WARNING_DAYS or usable_units <= med["min_stock_level"]:
                stockout_risk = "warning"
            elif days_remaining <= config.STOCKOUT_WATCH_DAYS:
                stockout_risk = "watch"
            else:
                stockout_risk = "healthy"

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
                    "lead_time_days": med["lead_time_days"],
                    "min_stock_level": med["min_stock_level"],
                    "usable_units": usable_units,
                    "expired_units": expired_units,
                    "critical_exp_units": critical_exp_units,
                    "warning_exp_units": warning_exp_units,
                    "sold_30d": sold_30d,
                    "sold_7d": sold_7d,
                    "daily_burn": daily_burn,
                    "demand_tier": demand_tier,
                    "days_remaining": days_remaining,
                    "predicted_stockout_date": predicted_stockout,
                    "stockout_risk": stockout_risk,
                    "batches": b_list,
                }
            )

    return metrics, facilities, medicines


def get_stockout_predictions(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> list[dict[str, Any]]:
    """Module 1: Predictive Stockout Intelligence."""
    ref_today = today or date.today()
    metrics, _, _ = _compute_facility_medicine_metrics(conn, ref_today)

    # Map backup stock per medicine across other facilities
    backups: dict[int, list[dict[str, Any]]] = {}
    for m in metrics:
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
    for m in metrics:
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
                "sold_7d": m["sold_7d"],
                "sold_30d": m["sold_30d"],
                "daily_burn": m["daily_burn"],
                "demand_tier": m["demand_tier"],
                "days_remaining": m["days_remaining"],
                "predicted_stockout_date": m["predicted_stockout_date"],
                "stockout_risk": m["stockout_risk"],
                "lead_time_days": m["lead_time_days"],
                "partner_backups": partner_list,
            }
        )

    items.sort(key=lambda x: (risk_order.get(x["stockout_risk"], 9), x["days_remaining"]))
    return items


def get_expiry_intelligence(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> list[dict[str, Any]]:
    """Module 2: Medicine Expiry Intelligence with concrete wastage-reduction actions."""
    ref_today = today or date.today()
    metrics, _, _ = _compute_facility_medicine_metrics(conn, ref_today)

    # Find partner shops with stronger demand for potential expiry-saving transfer
    partner_demand: dict[int, list[dict[str, Any]]] = {}
    for m in metrics:
        if m["facility_id"] != facility_id and m["daily_burn"] > 0:
            partner_demand.setdefault(m["medicine_id"], []).append(m)

    alerts: list[dict[str, Any]] = []
    for m in metrics:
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
                if best_partner and best_partner["daily_burn"] > m["daily_burn"]:
                    action = (
                        f"FEFO priority dispense + transfer ~{likely_waste_units} excess unit(s) to "
                        f"{best_partner['facility_name']} (higher demand: {best_partner['daily_burn']}/day)."
                    )
                else:
                    action = (
                        f"FEFO priority dispense + apply clearance/bundle plan; ~{likely_waste_units} unit(s) "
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
                    "recommended_action": action,
                }
            )

    alerts.sort(key=lambda x: x["days_to_expiry"])
    return alerts


def get_redistribution_recommendations(
    conn: sqlite3.Connection, today: date | None = None
) -> list[dict[str, Any]]:
    """Module 3: Smart Resource Redistribution across facilities."""
    ref_today = today or date.today()
    metrics, _, _ = _compute_facility_medicine_metrics(conn, ref_today)

    by_med: dict[int, list[dict[str, Any]]] = {}
    for m in metrics:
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

        # Surplus shops: either healthy high stock OR excess near-expiry stock that won't sell locally
        surpluses = []
        for f in fac_list:
            safety_floor = max(int(math.ceil(f["daily_burn"] * 10)), int(math.ceil(f["min_stock_level"] * 0.5)))
            excess_healthy = max(0, f["usable_units"] - safety_floor)
            near_exp_excess = 0
            if f["critical_exp_units"] > 0 and f["daily_burn"] > 0:
                # units beyond 20 days of local burn
                near_exp_excess = max(0, f["critical_exp_units"] - int(round(f["daily_burn"] * 15)))
            offer_qty = max(excess_healthy, near_exp_excess)
            if offer_qty >= 4:
                surpluses.append((f, offer_qty, near_exp_excess > 0))

        for target in deficits:
            needed_qty = max(
                5,
                int(math.ceil(target["daily_burn"] * (target["lead_time_days"] + 7))) - target["usable_units"],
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
                    b["quantity"]
                    for b in src["batches"]
                    if b["days_to_expiry"] >= min_valid_days
                )
                transferable = min(offer_qty, eligible_units, needed_qty)
                if transferable <= 0:
                    continue

                # Prefer saving near-expiry surplus, closer distance, and larger fill ratio
                score = (transferable / max(1, needed_qty)) * 50.0 + (40.0 / (1.0 + dist)) + (25.0 if has_near_exp else 0.0)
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
                    reason += f" ({dist:.1f} km apart)."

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
                    }
                )

    recommendations.sort(key=lambda x: (-1 if x["urgency"] == "Urgent" else 0, -x["priority_score"]))
    return recommendations


def get_procurement_plan(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Module 4: Intelligent Procurement Planning (what to buy vs. what to buy least)."""
    ref_today = today or date.today()
    metrics, _, _ = _compute_facility_medicine_metrics(conn, ref_today)

    buy_recommendations: list[dict[str, Any]] = []
    least_bought_advisories: list[dict[str, Any]] = []

    for m in metrics:
        if m["facility_id"] != facility_id:
            continue

        safety_stock = max(int(math.ceil(m["min_stock_level"] * 0.5)), int(math.ceil(m["daily_burn"] * 4)))
        target_stock = int(math.ceil(m["daily_burn"] * (m["lead_time_days"] + config.TARGET_COVERAGE_DAYS))) + safety_stock
        shortfall = max(0, target_stock - m["usable_units"])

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
                    "advice": "Do Not Reorder — slow-moving / least-bought item with excess shelf stock.",
                }
            )
            continue

        if shortfall > 0 and (
            m["stockout_risk"] in ("critical", "warning", "watch") or m["usable_units"] < m["min_stock_level"]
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
                    "suggested_order_qty": shortfall,
                    "estimated_cost": round(shortfall * m["unit_rate"], 2),
                    "priority": priority,
                }
            )

    priority_rank = {"Immediate Order": 0, "Order This Week": 1, "Planned Replenishment": 2}
    buy_recommendations.sort(key=lambda x: (priority_rank.get(x["priority"], 9), -x["daily_burn"]))
    least_bought_advisories.sort(key=lambda x: x["sold_30d"])

    return {
        "buy_recommendations": buy_recommendations,
        "least_bought_advisories": least_bought_advisories,
        "total_estimated_budget": round(sum(x["estimated_cost"] for x in buy_recommendations), 2),
    }


def get_decision_intelligence(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> list[dict[str, Any]]:
    """Module 5: AI Decision Intelligence explaining why, who is affected, and what action helps."""
    ref_today = today or date.today()
    stockouts = get_stockout_predictions(conn, facility_id, ref_today)
    expiries = get_expiry_intelligence(conn, facility_id, ref_today)
    transfers = get_redistribution_recommendations(conn, ref_today)
    procurement = get_procurement_plan(conn, facility_id, ref_today)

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
            f"Consumption averaged {s['daily_burn']} units/day ({s['sold_7d']} sold in last 7 days), "
            f"leaving only {s['usable_units']} usable units ({s['days_remaining']} days of cover) vs. a "
            f"{s['lead_time_days']}-day supplier lead time."
        )
        affected = [f"Primary Risk: Active Shop ({s['days_remaining']}d cover)"]
        if s["partner_backups"]:
            top_backup = s["partner_backups"][0]
            affected.append(f"Surplus Available: {top_backup['facility_name']} ({top_backup['usable_units']} units)")

        actions = []
        if matching_transfer:
            actions.append(
                f"Transfer {matching_transfer['recommended_qty']} units from {matching_transfer['from_facility_name']} "
                f"({matching_transfer['distance_km']} km, ~{matching_transfer['estimated_hours']}h)"
            )
        if matching_buy:
            actions.append(
                f"Place supplier order for {matching_buy['suggested_order_qty']} units (${matching_buy['estimated_cost']:.2f})"
            )

        decisions.append(
            {
                "category": "Stockout Prevention",
                "severity": "critical" if s["stockout_risk"] == "critical" else "warning",
                "medicine_name": s["medicine_name"],
                "headline": f"{s['medicine_name']} faces stockout in {s['days_remaining']} day(s)",
                "why": why,
                "affected_facilities": affected,
                "recommended_action": " AND ".join(actions) if actions else "Expedite emergency replenishment.",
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
                    f"{e['quantity']} units worth ${e['value_at_risk']:.2f} are at risk because batch {e['batch_number']} "
                    f"is dated {e['expiry_date']}."
                ),
                "affected_facilities": ["Active Shop Inventory"],
                "recommended_action": e["recommended_action"],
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
                "affected_facilities": ["Active Shop Inventory"],
                "recommended_action": "Pause reorders, move stock only on confirmed demand, and prioritize selling existing units.",
            }
        )

    sev_rank = {"critical": 0, "warning": 1, "info": 2}
    decisions.sort(key=lambda d: sev_rank.get(d["severity"], 9))
    return decisions


def get_dashboard_summary(
    conn: sqlite3.Connection, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Unified KPI + Chart.js datasets + urgent highlights for the main dashboard."""
    ref_today = today or date.today()
    metrics, _, _ = _compute_facility_medicine_metrics(conn, ref_today)
    fac_metrics = [m for m in metrics if m["facility_id"] == facility_id]

    total_skus = sum(1 for m in fac_metrics if m["usable_units"] > 0 or m["expired_units"] > 0)
    total_usable_units = sum(m["usable_units"] for m in fac_metrics)
    total_expired_units = sum(m["expired_units"] for m in fac_metrics)
    expiring_soon_units = sum(m["critical_exp_units"] for m in fac_metrics)
    critical_stockouts = sum(1 for m in fac_metrics if m["stockout_risk"] == "critical")

    # Expiry Pie Chart (units across statuses)
    safe_units = 0
    warning_units = 0
    critical_units = 0
    expired_units = 0
    for m in fac_metrics:
        for b in m["batches"]:
            if b["expiry_status"] == "safe":
                safe_units += b["quantity"]
            elif b["expiry_status"] == "warning":
                warning_units += b["quantity"]
            elif b["expiry_status"] == "critical":
                critical_units += b["quantity"]
            else:
                expired_units += b["quantity"]

    # Demand Pie Chart (SKU counts by demand tier)
    high_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "High Demand")
    mod_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "Moderate Demand")
    low_cnt = sum(1 for m in fac_metrics if m["demand_tier"] == "Least Bought")

    # High Demand vs Least Bought Bar Chart
    sorted_by_demand = sorted(fac_metrics, key=lambda x: x["sold_30d"], reverse=True)
    top_high = sorted_by_demand[:5]
    top_low = sorted_by_demand[-3:][::-1]

    # 14-day consumption trend
    start_14d = (ref_today - timedelta(days=13)).isoformat()
    trend_rows = conn.execute(
        """
        SELECT substr(created_at, 1, 10) AS day, SUM(quantity) AS units_sold
        FROM stock_movements
        WHERE facility_id = ? AND movement_type = 'OUT' AND substr(created_at, 1, 10) >= ?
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

    transfers = get_redistribution_recommendations(conn, ref_today)
    decisions = get_decision_intelligence(conn, facility_id, ref_today)

    return {
        "today": ref_today.isoformat(),
        "facility_id": facility_id,
        "kpis": {
            "total_skus": total_skus,
            "total_usable_units": total_usable_units,
            "expiring_soon_units": expiring_soon_units,
            "expired_units": total_expired_units,
            "critical_stockouts": critical_stockouts,
            "redistribution_matches": len(transfers),
        },
        "charts": {
            "expiry_pie": {
                "labels": ["Safe (>90d)", "Warning (31-90d)", "Expiring Soon (<=30d)", "Expired"],
                "values": [safe_units, warning_units, critical_units, expired_units],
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
        (facility_id, medicine_id, suggested_qty, est_cost, notes, now_iso),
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
