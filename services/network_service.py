"""Multi-facility stock search and smart redistribution execution service."""

from datetime import date, datetime
import sqlite3
from typing import Any

from services.inventory_service import classify_expiry


def list_facilities(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all medical shops/facilities ordered with primary shop first."""
    rows = conn.execute(
        """
        SELECT f.*,
               COALESCE((SELECT SUM(b.quantity) FROM batches b WHERE b.facility_id = f.id), 0) AS total_units,
               COALESCE((SELECT COUNT(DISTINCT b.medicine_id) FROM batches b WHERE b.facility_id = f.id AND b.quantity > 0), 0) AS active_skus
        FROM facilities f
        ORDER BY f.is_primary DESC, f.distance_km ASC, f.id ASC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def create_facility(
    conn: sqlite3.Connection,
    *,
    name: str,
    location: str,
    distance_km: float = 5.0,
    transport_hours: float = 0.5,
    contact: str = "",
) -> dict[str, Any]:
    """Register a new partner pharmacy/facility."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Facility name is required.")
    cur = conn.execute(
        """
        INSERT INTO facilities (name, is_primary, location, distance_km, transport_hours, contact)
        VALUES (?, 0, ?, ?, ?, ?)
        """,
        (clean_name, location.strip(), float(distance_km), float(transport_hours), contact.strip()),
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
    q = f"%{query.strip()}%"

    meds = conn.execute(
        """
        SELECT * FROM medicines
        WHERE ? = '%%'
           OR LOWER(name) LIKE LOWER(?)
           OR LOWER(generic_name) LIKE LOWER(?)
           OR LOWER(barcode) LIKE LOWER(?)
           OR LOWER(category) LIKE LOWER(?)
        ORDER BY name ASC
        """,
        (q, q, q, q, q),
    ).fetchall()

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

    for src_batch in valid_batches:
        if remaining <= 0:
            break
        move_qty = min(src_batch["quantity"], remaining)
        conn.execute(
            "UPDATE batches SET quantity = quantity - ? WHERE id = ?",
            (move_qty, src_batch["id"]),
        )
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
                f"Transferred to {to_fac['name']}: {reason}",
                now_iso,
            ),
        )

        # Merge into destination batch with same batch_number + expiry_date if present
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
                f"Received from {from_fac['name']}: {reason}",
                now_iso,
            ),
        )
        conn.execute(
            """
            INSERT INTO redistribution_orders (from_facility_id, to_facility_id, medicine_id, batch_id, quantity, status, reason, created_at)
            VALUES (?, ?, ?, ?, ?, 'COMPLETED', ?, ?)
            """,
            (from_facility_id, to_facility_id, medicine_id, dest_batch_id, move_qty, reason, now_iso),
        )
        transferred_batches.append(
            {
                "batch_number": src_batch["batch_number"],
                "quantity": move_qty,
                "expiry_date": src_batch["expiry_date"],
            }
        )
        remaining -= move_qty

    return {
        "status": "ok",
        "message": f"Transferred {quantity} unit(s) of {med['name']} from {from_fac['name']} to {to_fac['name']}.",
        "batches": transferred_batches,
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
