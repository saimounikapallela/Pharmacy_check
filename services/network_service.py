"""Multi-facility stock search, network map data and smart redistribution execution."""

from datetime import date, datetime
import math
import sqlite3
from typing import Any

import config
from services.inventory_service import classify_expiry


def _facility_status(usable_units: int, alert_batches: int) -> str:
    """Derive a coarse facility health status from live stock and expiry alerts."""
    if usable_units <= 0:
        return "critical"
    if alert_batches > 0:
        return "warning"
    return "healthy"


def list_facilities(conn: sqlite3.Connection, today: date | None = None) -> list[dict[str, Any]]:
    """Return all facilities with live usable stock, expiry alerts and map coordinates."""
    ref_today = today or date.today()
    today_str = ref_today.isoformat()

    rows = conn.execute(
        "SELECT * FROM facilities ORDER BY is_primary DESC, distance_km ASC, id ASC"
    ).fetchall()
    batch_rows = conn.execute(
        "SELECT facility_id, medicine_id, quantity, expiry_date FROM batches WHERE quantity > 0"
    ).fetchall()

    grouped: dict[int, list[sqlite3.Row]] = {}
    for b in batch_rows:
        grouped.setdefault(b["facility_id"], []).append(b)

    facilities: list[dict[str, Any]] = []
    for fac in rows:
        usable_units = 0
        expired_units = 0
        alert_batches = 0
        sku_set: set[int] = set()
        for b in grouped.get(fac["id"], []):
            days_left, status = classify_expiry(b["expiry_date"], ref_today)
            if status == "expired":
                expired_units += b["quantity"]
                alert_batches += 1
                continue
            usable_units += b["quantity"]
            sku_set.add(b["medicine_id"])
            if status in ("critical", "warning"):
                alert_batches += 1

        entry = dict(fac)
        entry["usable_units"] = usable_units
        entry["expired_units"] = expired_units
        entry["alert_batches"] = alert_batches
        entry["active_skus"] = len(sku_set)
        entry["status"] = _facility_status(usable_units, alert_batches)
        entry["has_coordinates"] = entry.get("lat") is not None and entry.get("lng") is not None
        facilities.append(entry)

    return facilities


def _derive_coordinates(conn: sqlite3.Connection, distance_km: float) -> tuple[float, float]:
    """Place a facility around the configured centre using its distance and a stable bearing."""
    count = conn.execute("SELECT COUNT(*) FROM facilities").fetchone()[0]
    bearing = math.radians((count * 137.5) % 360)
    lat = config.NETWORK_CENTRE_LAT + (distance_km / 111.0) * math.cos(bearing)
    lng = config.NETWORK_CENTRE_LNG + (
        distance_km / (111.0 * max(0.2, math.cos(math.radians(config.NETWORK_CENTRE_LAT))))
    ) * math.sin(bearing)
    return round(lat, 5), round(lng, 5)


def create_facility(
    conn: sqlite3.Connection,
    *,
    name: str,
    location: str,
    distance_km: float = 5.0,
    transport_hours: float = 0.5,
    contact: str = "",
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, Any]:
    """Register a new partner pharmacy/facility."""
    clean_name = (name or "").strip()
    clean_location = (location or "").strip()
    if not clean_name:
        raise ValueError("Facility name is required.")
    if len(clean_name) > config.MAX_TEXT_LENGTH:
        raise ValueError("Facility name is too long.")
    if not clean_location:
        raise ValueError("Facility location is required.")
    if distance_km < 0:
        raise ValueError("Distance cannot be negative.")
    if transport_hours <= 0:
        raise ValueError("Transport time must be greater than zero.")

    duplicate = conn.execute(
        "SELECT 1 FROM facilities WHERE LOWER(name) = LOWER(?)", (clean_name,)
    ).fetchone()
    if duplicate:
        raise ValueError("A facility with this name already exists.")

    if lat is None or lng is None:
        lat, lng = _derive_coordinates(conn, float(distance_km))

    cur = conn.execute(
        """
        INSERT INTO facilities (name, is_primary, location, distance_km, transport_hours, contact, lat, lng)
        VALUES (?, 0, ?, ?, ?, ?, ?, ?)
        """,
        (
            clean_name,
            clean_location[: config.MAX_TEXT_LENGTH],
            float(distance_km),
            float(transport_hours),
            (contact or "").strip()[:64],
            float(lat),
            float(lng),
        ),
    )
    row = conn.execute("SELECT * FROM facilities WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def search_network(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    active_facility_id: int = 1,
    only_available: bool = False,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Search medicines across all facilities so urgent needs can be sourced elsewhere."""
    ref_today = today or date.today()
    today_str = ref_today.isoformat()
    search_text = query.strip()[: config.MAX_SEARCH_LENGTH]

    if search_text:
        # Escape LIKE metacharacters so user input cannot act as a wildcard.
        escaped = (
            search_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        meds = conn.execute(
            """
            SELECT * FROM medicines
            WHERE LOWER(name) LIKE LOWER(?) ESCAPE '\\'
               OR LOWER(generic_name) LIKE LOWER(?) ESCAPE '\\'
               OR LOWER(barcode) LIKE LOWER(?) ESCAPE '\\'
               OR LOWER(category) LIKE LOWER(?) ESCAPE '\\'
            ORDER BY name ASC
            """,
            (pattern, pattern, pattern, pattern),
        ).fetchall()
    else:
        meds = conn.execute("SELECT * FROM medicines ORDER BY name ASC").fetchall()

    facilities = conn.execute(
        "SELECT * FROM facilities ORDER BY is_primary DESC, distance_km ASC"
    ).fetchall()

    batch_rows = conn.execute(
        """
        SELECT facility_id, medicine_id, quantity, expiry_date
        FROM batches
        WHERE quantity > 0
        ORDER BY expiry_date ASC
        """
    ).fetchall()

    grouped: dict[tuple[int, int], list[sqlite3.Row]] = {}
    for b in batch_rows:
        grouped.setdefault((b["facility_id"], b["medicine_id"]), []).append(b)

    results: list[dict[str, Any]] = []
    for med in meds:
        shop_rows: list[dict[str, Any]] = []
        total_network_usable = 0
        for fac in facilities:
            fac_batches = grouped.get((fac["id"], med["id"]), [])
            usable = sum(b["quantity"] for b in fac_batches if b["expiry_date"] >= today_str)
            expired = sum(b["quantity"] for b in fac_batches if b["expiry_date"] < today_str)
            valid_batches = [b for b in fac_batches if b["expiry_date"] >= today_str]
            earliest_exp = valid_batches[0]["expiry_date"] if valid_batches else None
            days_left = classify_expiry(earliest_exp, ref_today)[0] if earliest_exp else None

            if only_available and usable <= 0:
                continue

            total_network_usable += usable
            shop_rows.append(
                {
                    "facility_id": fac["id"],
                    "facility_name": fac["name"],
                    "is_current_shop": fac["id"] == active_facility_id,
                    "location": fac["location"],
                    "distance_km": fac["distance_km"],
                    "transport_hours": fac["transport_hours"],
                    "contact": fac["contact"],
                    "usable_units": usable,
                    "expired_units": expired,
                    "earliest_expiry": earliest_exp,
                    "days_to_expiry": days_left,
                }
            )

        if only_available and total_network_usable <= 0:
            continue

        results.append(
            {
                "medicine_id": med["id"],
                "barcode": med["barcode"],
                "name": med["name"],
                "generic_name": med["generic_name"],
                "category": med["category"],
                "unit_rate": float(med["unit_rate"]),
                "total_network_usable": total_network_usable,
                "shops": shop_rows,
            }
        )

    return results


def get_network_overview(conn: sqlite3.Connection, today: date | None = None) -> dict[str, Any]:
    """Return map-ready facility nodes, redistribution flows and network totals."""
    ref_today = today or date.today()
    facilities = list_facilities(conn, ref_today)

    from services.intelligence_engine import get_redistribution_recommendations

    recommendations = get_redistribution_recommendations(conn, ref_today)
    flows = [
        {
            "id": f"{r['from_facility_id']}-{r['to_facility_id']}-{r['medicine_id']}",
            "from_facility_id": r["from_facility_id"],
            "to_facility_id": r["to_facility_id"],
            "medicine_name": r["medicine_name"],
            "quantity": r["recommended_qty"],
            "urgency": r["urgency"],
            "distance_km": r["distance_km"],
        }
        for r in recommendations[:8]
    ]

    return {
        "today": ref_today.isoformat(),
        "nodes": facilities,
        "flows": flows,
        "totals": {
            "facilities": len(facilities),
            "network_usable_units": sum(f["usable_units"] for f in facilities),
            "network_expired_units": sum(f["expired_units"] for f in facilities),
            "alert_batches": sum(f["alert_batches"] for f in facilities),
            "urgent_transfers": sum(1 for f in flows if f["urgency"] == "Urgent"),
        },
    }


def execute_redistribution(
    conn: sqlite3.Connection,
    *,
    from_facility_id: int,
    to_facility_id: int,
    medicine_id: int,
    quantity: int,
    reason: str = "Urgent shortage redistribution",
    today: date | None = None,
) -> dict[str, Any]:
    """Atomically transfer non-expired stock from a surplus shop to a needing shop."""
    if quantity <= 0:
        raise ValueError("Transfer quantity must be greater than zero.")
    if quantity > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Transfer quantity cannot exceed {config.MAX_ORDER_QUANTITY:,}.")
    if from_facility_id == to_facility_id:
        raise ValueError("Source and destination facilities must be different.")

    ref_today = today or date.today()
    today_str = ref_today.isoformat()

    med = conn.execute("SELECT * FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    if not med:
        raise LookupError("Medicine not found.")

    from_fac = conn.execute("SELECT * FROM facilities WHERE id = ?", (from_facility_id,)).fetchone()
    to_fac = conn.execute("SELECT * FROM facilities WHERE id = ?", (to_facility_id,)).fetchone()
    if not from_fac or not to_fac:
        raise LookupError("Source or destination facility not found.")

    valid_batches = conn.execute(
        """
        SELECT * FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0 AND expiry_date >= ?
        ORDER BY expiry_date ASC, id ASC
        """,
        (from_facility_id, medicine_id, today_str),
    ).fetchall()

    available = sum(b["quantity"] for b in valid_batches)
    if available < quantity:
        raise ValueError(
            f"{from_fac['name']} only has {available} valid unit(s) of {med['name']} (requested {quantity})."
        )

    remaining = quantity
    now_iso = datetime.now().isoformat(timespec="seconds")
    transferred_batches: list[dict[str, Any]] = []
    shelf_life_days: list[int] = []

    for src_batch in valid_batches:
        if remaining <= 0:
            break
        move_qty = min(src_batch["quantity"], remaining)
        days_left, _ = classify_expiry(src_batch["expiry_date"], ref_today)
        conn.execute("UPDATE batches SET quantity = quantity - ? WHERE id = ?", (move_qty, src_batch["id"]))
        conn.execute(
            """
            INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
            VALUES (?, ?, ?, 'TRANSFER_OUT', ?, ?, ?, ?)
            """,
            (
                from_facility_id,
                medicine_id,
                src_batch["id"],
                move_qty,
                float(med["unit_rate"]),
                f"Transferred to {to_fac['name']}: {reason[: config.MAX_NOTES_LENGTH]}",
                now_iso,
            ),
        )

        dest_batch = conn.execute(
            """
            SELECT id FROM batches
            WHERE facility_id = ? AND medicine_id = ? AND batch_number = ? AND expiry_date = ?
            """,
            (to_facility_id, medicine_id, src_batch["batch_number"], src_batch["expiry_date"]),
        ).fetchone()

        if dest_batch:
            dest_batch_id = dest_batch["id"]
            conn.execute(
                "UPDATE batches SET quantity = quantity + ? WHERE id = ?",
                (move_qty, dest_batch_id),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO batches (facility_id, medicine_id, batch_number, quantity, expiry_date, purchase_rate, received_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    to_facility_id,
                    medicine_id,
                    src_batch["batch_number"],
                    move_qty,
                    src_batch["expiry_date"],
                    src_batch["purchase_rate"],
                    now_iso,
                ),
            )
            dest_batch_id = cur.lastrowid

        conn.execute(
            """
            INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
            VALUES (?, ?, ?, 'TRANSFER_IN', ?, ?, ?, ?)
            """,
            (
                to_facility_id,
                medicine_id,
                dest_batch_id,
                move_qty,
                float(med["unit_rate"]),
                f"Received from {from_fac['name']}: {reason[: config.MAX_NOTES_LENGTH]}",
                now_iso,
            ),
        )
        conn.execute(
            """
            INSERT INTO redistribution_orders (from_facility_id, to_facility_id, medicine_id, batch_id, quantity, status, reason, created_at)
            VALUES (?, ?, ?, ?, ?, 'COMPLETED', ?, ?)
            """,
            (
                from_facility_id,
                to_facility_id,
                medicine_id,
                dest_batch_id,
                move_qty,
                (reason or "Urgent shortage redistribution")[: config.MAX_NOTES_LENGTH],
                now_iso,
            ),
        )
        transferred_batches.append(
            {
                "batch_number": src_batch["batch_number"],
                "quantity": move_qty,
                "expiry_date": src_batch["expiry_date"],
                "days_to_expiry": days_left,
            }
        )
        shelf_life_days.append(days_left)
        remaining -= move_qty

    avg_shelf_life = round(sum(shelf_life_days) / len(shelf_life_days), 1) if shelf_life_days else 0.0
    near_expiry = avg_shelf_life < config.MIN_SHELF_LIFE_BUFFER_DAYS

    return {
        "status": "ok",
        "message": (
            f"Transferred {quantity} unit(s) of {med['name']} from {from_fac['name']} "
            f"to {to_fac['name']}."
        ),
        "batches": transferred_batches,
        "average_shelf_life_days": avg_shelf_life,
        "near_expiry_transfer": near_expiry,
        "warning": (
            f"Transferred batches average {avg_shelf_life} days of shelf life; "
            f"prioritise FEFO dispensing at the destination."
        )
        if near_expiry
        else None,
    }


def list_recent_transfers(conn: sqlite3.Connection, limit: int = 15) -> list[dict[str, Any]]:
    """Return recent completed redistribution transfers."""
    rows = conn.execute(
        """
        SELECT r.*,
               f1.name AS from_facility_name,
               f2.name AS to_facility_name,
               m.name AS medicine_name,
               m.barcode
        FROM redistribution_orders r
        JOIN facilities f1 ON f1.id = r.from_facility_id
        JOIN facilities f2 ON f2.id = r.to_facility_id
        JOIN medicines m ON m.id = r.medicine_id
        ORDER BY r.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
