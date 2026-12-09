"""Multi-facility stock search, network map data and smart redistribution execution."""

import math
import sqlite3
from datetime import date, datetime
from typing import Any

import config
from services.inventory_service import classify_expiry, record_stock_movement


def _facility_status(usable_units: int, alert_batches: int) -> str:
    """Derive a coarse facility health status from live stock and expiry alerts."""
    if usable_units <= 0:
        return "critical"
    if alert_batches > 0:
        return "warning"
    return "healthy"


def _facility_stock_totals(
    batches: list[sqlite3.Row], today: date
) -> tuple[int, int, int, set[int]]:
    """Return usable units, expired units, alert batches and active SKU ids."""
    usable = expired = alerts = 0
    skus: set[int] = set()
    for batch in batches:
        _, status = classify_expiry(batch["expiry_date"], today)
        if status == "expired":
            expired += batch["quantity"]
            alerts += 1
            continue
        usable += batch["quantity"]
        skus.add(batch["medicine_id"])
        if status in ("critical", "warning"):
            alerts += 1
    return usable, expired, alerts, skus


def _facility_entry(
    facility: sqlite3.Row, batches: list[sqlite3.Row], today: date
) -> dict[str, Any]:
    """Build one facility row with live stock, expiry and map fields."""
    usable, expired, alerts, skus = _facility_stock_totals(batches, today)
    entry = dict(facility)
    entry["usable_units"] = usable
    entry["expired_units"] = expired
    entry["alert_batches"] = alerts
    entry["active_skus"] = len(skus)
    entry["status"] = _facility_status(usable, alerts)
    entry["has_coordinates"] = entry.get("lat") is not None and entry.get("lng") is not None
    return entry


def list_facilities(conn: sqlite3.Connection, today: date | None = None) -> list[dict[str, Any]]:
    """Return all facilities with live usable stock, expiry alerts and map coordinates."""
    ref_today = today or date.today()
    rows = conn.execute(
        "SELECT * FROM facilities ORDER BY is_primary DESC, distance_km ASC, id ASC"
    ).fetchall()
    batch_rows = conn.execute(
        "SELECT facility_id, medicine_id, quantity, expiry_date FROM batches WHERE quantity > 0"
    ).fetchall()
    grouped: dict[int, list[sqlite3.Row]] = {}
    for batch in batch_rows:
        grouped.setdefault(batch["facility_id"], []).append(batch)
    return [_facility_entry(row, grouped.get(row["id"], []), ref_today) for row in rows]


def _derive_coordinates(conn: sqlite3.Connection, distance_km: float) -> tuple[float, float]:
    """Place a facility around the configured centre using its distance and a stable bearing."""
    count = conn.execute("SELECT COUNT(*) FROM facilities").fetchone()[0]
    bearing = math.radians((count * 137.5) % 360)
    lat = config.NETWORK_CENTRE_LAT + (distance_km / 111.0) * math.cos(bearing)
    lng = config.NETWORK_CENTRE_LNG + (
        distance_km / (111.0 * max(0.2, math.cos(math.radians(config.NETWORK_CENTRE_LAT))))
    ) * math.sin(bearing)
    return round(lat, 5), round(lng, 5)


def _validate_facility(
    name: str, location: str, distance_km: float, transport_hours: float
) -> tuple[str, str]:
    """Return the cleaned name and location, or raise ValueError."""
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
    return clean_name, clean_location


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
    clean_name, clean_location = _validate_facility(name, location, distance_km, transport_hours)
    duplicate = conn.execute(
        "SELECT 1 FROM facilities WHERE LOWER(name) = LOWER(?)", (clean_name,)
    ).fetchone()
    if duplicate:
        raise ValueError("A facility with this name already exists.")
    if lat is None or lng is None:
        lat, lng = _derive_coordinates(conn, float(distance_km))

    cur = conn.execute(
        """
        INSERT INTO facilities
            (name, is_primary, location, distance_km, transport_hours, contact, lat, lng)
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


def _network_medicines(conn: sqlite3.Connection, search_text: str) -> list[sqlite3.Row]:
    """Return catalogue medicines matching the escaped search text."""
    if not search_text:
        return conn.execute("SELECT * FROM medicines ORDER BY name ASC").fetchall()
    # Escape LIKE metacharacters so user input cannot act as a wildcard.
    escaped = search_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    return conn.execute(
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


def _network_batches(conn: sqlite3.Connection) -> dict[tuple[int, int], list[sqlite3.Row]]:
    """Group all non-empty batches by (facility, medicine), earliest expiry first."""
    rows = conn.execute(
        """
        SELECT facility_id, medicine_id, quantity, expiry_date
        FROM batches
        WHERE quantity > 0
        ORDER BY expiry_date ASC
        """
    ).fetchall()
    grouped: dict[tuple[int, int], list[sqlite3.Row]] = {}
    for batch in rows:
        grouped.setdefault((batch["facility_id"], batch["medicine_id"]), []).append(batch)
    return grouped


def _shop_row(
    facility: sqlite3.Row,
    batches: list[sqlite3.Row],
    active_facility_id: int,
    today: date,
) -> dict[str, Any]:
    """Build the availability row of one facility for one medicine."""
    today_str = today.isoformat()
    valid = [batch for batch in batches if batch["expiry_date"] >= today_str]
    earliest_expiry = valid[0]["expiry_date"] if valid else None
    return {
        "facility_id": facility["id"],
        "facility_name": facility["name"],
        "is_current_shop": facility["id"] == active_facility_id,
        "location": facility["location"],
        "distance_km": facility["distance_km"],
        "transport_hours": facility["transport_hours"],
        "contact": facility["contact"],
        "usable_units": sum(batch["quantity"] for batch in valid),
        "expired_units": sum(
            batch["quantity"] for batch in batches if batch["expiry_date"] < today_str
        ),
        "earliest_expiry": earliest_expiry,
        "days_to_expiry": classify_expiry(earliest_expiry, today)[0] if earliest_expiry else None,
    }


def _medicine_result(
    medicine: sqlite3.Row, total_usable: int, shops: list[dict[str, Any]]
) -> dict[str, Any]:
    """Format one medicine row of the network search response."""
    return {
        "medicine_id": medicine["id"],
        "barcode": medicine["barcode"],
        "name": medicine["name"],
        "generic_name": medicine["generic_name"],
        "category": medicine["category"],
        "unit_rate": float(medicine["unit_rate"]),
        "total_network_usable": total_usable,
        "shops": shops,
    }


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
    medicines = _network_medicines(conn, query.strip()[: config.MAX_SEARCH_LENGTH])
    facilities = conn.execute(
        "SELECT * FROM facilities ORDER BY is_primary DESC, distance_km ASC"
    ).fetchall()
    grouped = _network_batches(conn)

    results: list[dict[str, Any]] = []
    for medicine in medicines:
        shops: list[dict[str, Any]] = []
        total_usable = 0
        for facility in facilities:
            batches = grouped.get((facility["id"], medicine["id"]), [])
            shop = _shop_row(facility, batches, active_facility_id, ref_today)
            if only_available and shop["usable_units"] <= 0:
                continue
            total_usable += shop["usable_units"]
            shops.append(shop)
        if only_available and total_usable <= 0:
            continue
        results.append(_medicine_result(medicine, total_usable, shops))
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


def _validate_transfer_request(from_facility_id: int, to_facility_id: int, quantity: int) -> None:
    """Raise ValueError for a transfer that cannot be executed."""
    if quantity <= 0:
        raise ValueError("Transfer quantity must be greater than zero.")
    if quantity > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Transfer quantity cannot exceed {config.MAX_ORDER_QUANTITY:,}.")
    if from_facility_id == to_facility_id:
        raise ValueError("Source and destination facilities must be different.")


def _load_transfer_entities(
    conn: sqlite3.Connection, from_facility_id: int, to_facility_id: int, medicine_id: int
) -> tuple[sqlite3.Row, sqlite3.Row, sqlite3.Row]:
    """Return the medicine and both facility rows, raising LookupError when missing."""
    medicine = conn.execute("SELECT * FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    if not medicine:
        raise LookupError("Medicine not found.")
    source = conn.execute("SELECT * FROM facilities WHERE id = ?", (from_facility_id,)).fetchone()
    destination = conn.execute(
        "SELECT * FROM facilities WHERE id = ?", (to_facility_id,)
    ).fetchone()
    if not source or not destination:
        raise LookupError("Source or destination facility not found.")
    return medicine, source, destination


def _valid_source_batches(
    conn: sqlite3.Connection, facility_id: int, medicine_id: int, today_str: str
) -> list[sqlite3.Row]:
    """Return the transferable, non-expired source batches in FEFO order."""
    return conn.execute(
        """
        SELECT * FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0 AND expiry_date >= ?
        ORDER BY expiry_date ASC, id ASC
        """,
        (facility_id, medicine_id, today_str),
    ).fetchall()


def _destination_batch_id(
    conn: sqlite3.Connection,
    *,
    to_facility_id: int,
    medicine_id: int,
    src_batch: sqlite3.Row,
    move_qty: int,
    created_at: str,
) -> int:
    """Add the moved units to the destination batch, creating it when needed."""
    existing = conn.execute(
        """
        SELECT id FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND batch_number = ? AND expiry_date = ?
        """,
        (to_facility_id, medicine_id, src_batch["batch_number"], src_batch["expiry_date"]),
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE batches SET quantity = quantity + ? WHERE id = ?",
            (move_qty, existing["id"]),
        )
        return existing["id"]
    return _create_destination_batch(
        conn,
        to_facility_id=to_facility_id,
        medicine_id=medicine_id,
        src_batch=src_batch,
        move_qty=move_qty,
        created_at=created_at,
    )


def _create_destination_batch(
    conn: sqlite3.Connection,
    *,
    to_facility_id: int,
    medicine_id: int,
    src_batch: sqlite3.Row,
    move_qty: int,
    created_at: str,
) -> int:
    """Insert the destination batch row and return its id."""
    cursor = conn.execute(
        """
        INSERT INTO batches
            (facility_id, medicine_id, batch_number, quantity, expiry_date, purchase_rate,
             received_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            to_facility_id,
            medicine_id,
            src_batch["batch_number"],
            move_qty,
            src_batch["expiry_date"],
            src_batch["purchase_rate"],
            created_at,
        ),
    )
    return cursor.lastrowid


def _log_transfer_movements(
    conn: sqlite3.Connection,
    *,
    medicine: sqlite3.Row,
    source: sqlite3.Row,
    destination: sqlite3.Row,
    src_batch_id: int,
    dest_batch_id: int,
    move_qty: int,
    reason: str,
    created_at: str,
) -> None:
    """Log the TRANSFER_OUT and TRANSFER_IN movement pair for one batch."""
    rate = float(medicine["unit_rate"])
    record_stock_movement(
        conn,
        facility_id=source["id"],
        medicine_id=medicine["id"],
        batch_id=src_batch_id,
        movement_type="TRANSFER_OUT",
        units=move_qty,
        rate=rate,
        notes=f"Transferred to {destination['name']}: {reason}",
        created_at=created_at,
    )
    record_stock_movement(
        conn,
        facility_id=destination["id"],
        medicine_id=medicine["id"],
        batch_id=dest_batch_id,
        movement_type="TRANSFER_IN",
        units=move_qty,
        rate=rate,
        notes=f"Received from {source['name']}: {reason}",
        created_at=created_at,
    )


def _insert_redistribution_order(
    conn: sqlite3.Connection,
    *,
    source_id: int,
    destination_id: int,
    medicine_id: int,
    dest_batch_id: int,
    move_qty: int,
    reason: str,
    created_at: str,
) -> None:
    """Insert the completed redistribution order row."""
    conn.execute(
        """
        INSERT INTO redistribution_orders
            (from_facility_id, to_facility_id, medicine_id, batch_id, quantity, status,
             reason, created_at)
        VALUES (?, ?, ?, ?, ?, 'COMPLETED', ?, ?)
        """,
        (source_id, destination_id, medicine_id, dest_batch_id, move_qty, reason, created_at),
    )


def _record_transfer_batch(
    conn: sqlite3.Connection,
    *,
    medicine: sqlite3.Row,
    source: sqlite3.Row,
    destination: sqlite3.Row,
    src_batch: sqlite3.Row,
    move_qty: int,
    days_left: int,
    reason: str,
    created_at: str,
) -> dict[str, Any]:
    """Move one batch, log both movement sides and the redistribution order."""
    conn.execute(
        "UPDATE batches SET quantity = quantity - ? WHERE id = ?", (move_qty, src_batch["id"])
    )
    dest_batch_id = _destination_batch_id(
        conn,
        to_facility_id=destination["id"],
        medicine_id=medicine["id"],
        src_batch=src_batch,
        move_qty=move_qty,
        created_at=created_at,
    )
    _log_transfer_movements(
        conn,
        medicine=medicine,
        source=source,
        destination=destination,
        src_batch_id=src_batch["id"],
        dest_batch_id=dest_batch_id,
        move_qty=move_qty,
        reason=reason,
        created_at=created_at,
    )
    _insert_redistribution_order(
        conn,
        source_id=source["id"],
        destination_id=destination["id"],
        medicine_id=medicine["id"],
        dest_batch_id=dest_batch_id,
        move_qty=move_qty,
        reason=reason,
        created_at=created_at,
    )
    return {
        "batch_number": src_batch["batch_number"],
        "quantity": move_qty,
        "expiry_date": src_batch["expiry_date"],
        "days_to_expiry": days_left,
    }


def _transfer_payload(
    medicine: sqlite3.Row,
    source: sqlite3.Row,
    destination: sqlite3.Row,
    quantity: int,
    transferred: list[dict[str, Any]],
    shelf_life_days: list[int],
) -> dict[str, Any]:
    """Format the transfer response, including the shelf-life warning."""
    average = round(sum(shelf_life_days) / len(shelf_life_days), 1) if shelf_life_days else 0.0
    near_expiry = average < config.REDISTRIBUTION_SHELF_BUFFER_DAYS
    return {
        "status": "ok",
        "message": (
            f"Transferred {quantity} unit(s) of {medicine['name']} from {source['name']} "
            f"to {destination['name']}."
        ),
        "batches": transferred,
        "average_shelf_life_days": average,
        "near_expiry_transfer": near_expiry,
        "warning": (
            f"Transferred batches average {average} days of shelf life; "
            f"prioritise FEFO dispensing at the destination."
        )
        if near_expiry
        else None,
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
    _validate_transfer_request(from_facility_id, to_facility_id, quantity)
    ref_today = today or date.today()
    medicine, source, destination = _load_transfer_entities(
        conn, from_facility_id, to_facility_id, medicine_id
    )
    batches = _valid_source_batches(conn, from_facility_id, medicine_id, ref_today.isoformat())
    available = sum(batch["quantity"] for batch in batches)
    if available < quantity:
        raise ValueError(
            f"{source['name']} only has {available} valid unit(s) of {medicine['name']} "
            f"(requested {quantity})."
        )

    reason_text = (reason or "Urgent shortage redistribution")[: config.MAX_NOTES_LENGTH]
    created_at = datetime.now().isoformat(timespec="seconds")
    remaining = quantity
    transferred: list[dict[str, Any]] = []
    shelf_life_days: list[int] = []
    for src_batch in batches:
        if remaining <= 0:
            break
        move_qty = min(src_batch["quantity"], remaining)
        days_left, _ = classify_expiry(src_batch["expiry_date"], ref_today)
        transferred.append(
            _record_transfer_batch(
                conn,
                medicine=medicine,
                source=source,
                destination=destination,
                src_batch=src_batch,
                move_qty=move_qty,
                days_left=days_left,
                reason=reason_text,
                created_at=created_at,
            )
        )
        shelf_life_days.append(days_left)
        remaining -= move_qty

    return _transfer_payload(medicine, source, destination, quantity, transferred, shelf_life_days)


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
