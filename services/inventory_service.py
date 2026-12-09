"""Inventory, barcode parsing, expiry checking, and FEFO stock movement services.

The module is split into small helpers so each function does one job:

- parsing and validation of user input (``parse_barcode_input``, ``parse_date``);
- FEFO batch arithmetic (``_split_sellable_batches``, ``_deduct_sellable_batches``);
- response builders (``lookup_barcode``, ``_inventory_item``);
- the three public write/read entry points (``stock_in``, ``stock_out``,
  ``get_inventory``).
"""

from __future__ import annotations

import sqlite3
from contextlib import suppress
from datetime import date, datetime
from typing import Any

import config

Batch = dict[str, Any]


def classify_expiry(expiry_str: str, today: date | None = None) -> tuple[int, str]:
    """Return ``(days_remaining, status)`` comparing expiry_date against today."""
    reference = today or date.today()
    expiry = date.fromisoformat(expiry_str)
    days_left = (expiry - reference).days
    if days_left < 0:
        return days_left, "expired"
    if days_left <= config.EXPIRING_CRITICAL_DAYS:
        return days_left, "critical"
    if days_left <= config.EXPIRING_WARNING_DAYS:
        return days_left, "warning"
    return days_left, "safe"


def build_stock_alert(
    medicine_name: str, usable_units: int, min_stock_level: int
) -> dict[str, Any] | None:
    """Return a screen-reader friendly stock alert, or None when stock is healthy."""
    if usable_units <= 0:
        return {
            "status": "out_of_stock",
            "level": "critical",
            "title": "OUT OF STOCK",
            "message": (
                f"{medicine_name} has 0 usable units left. "
                "Restock now or request a transfer from a partner facility."
            ),
            "medicine_name": medicine_name,
            "usable_units": 0,
            "min_stock_level": min_stock_level,
        }
    if usable_units <= min_stock_level:
        return {
            "status": "low_stock",
            "level": "warning",
            "title": "LOW STOCK WARNING",
            "message": (
                f"Only {usable_units} usable unit(s) of {medicine_name} left "
                f"(minimum threshold: {min_stock_level})."
            ),
            "medicine_name": medicine_name,
            "usable_units": usable_units,
            "min_stock_level": min_stock_level,
        }
    return None


def parse_date(value: str, field_name: str = "Expiry date") -> date:
    """Parse an ISO date, raising a friendly ValueError on bad input."""
    try:
        return date.fromisoformat(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date.") from exc


def _parse_rate(raw_rate: str) -> float | None:
    """Return a numeric rate from a QR segment, or None when it is not a number."""
    parsed: float | None = None
    with suppress(ValueError):
        parsed = float(raw_rate)
    return parsed


def _parse_expiry_segment(raw_expiry: str) -> str | None:
    """Return a valid ISO expiry date from a QR segment, or None."""
    valid: str | None = None
    with suppress(ValueError):
        date.fromisoformat(raw_expiry)
        valid = raw_expiry
    return valid


def parse_barcode_input(raw_input: str) -> dict[str, Any]:
    """Parse either a standard barcode string or pipe-delimited QR payload.

    Supported custom QR format: ``BARCODE|NAME|RATE|EXPIRY_YYYY_MM_DD``.
    Never raises; unknown or malformed segments are simply left out.
    """
    cleaned = str(raw_input or "").strip()
    if "|" not in cleaned:
        return {"barcode": cleaned}

    parts = [part.strip() for part in cleaned.split("|")]
    parsed: dict[str, Any] = {"barcode": parts[0]}
    if len(parts) > 1 and parts[1]:
        parsed["name"] = parts[1]
    if len(parts) > 2 and parts[2]:
        rate = _parse_rate(parts[2])
        if rate is not None:
            parsed["rate"] = rate
    if len(parts) > 3 and parts[3]:
        expiry = _parse_expiry_segment(parts[3])
        if expiry is not None:
            parsed["expiry_date"] = expiry
    return parsed


def _fetch_other_facility_stock(
    conn: sqlite3.Connection, medicine_id: int, exclude_facility_id: int, today: date
) -> list[dict[str, Any]]:
    """Return available non-expired stock at partner facilities sorted by distance."""
    today_str = today.isoformat()
    rows = conn.execute(
        """
        SELECT f.id AS facility_id,
               f.name AS facility_name,
               f.location,
               f.distance_km,
               f.transport_hours,
               f.contact,
               COALESCE(
                   SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0
               ) AS available_units,
               MIN(
                   CASE WHEN b.expiry_date >= ? AND b.quantity > 0 THEN b.expiry_date END
               ) AS earliest_expiry
        FROM facilities f
        LEFT JOIN batches b ON b.facility_id = f.id AND b.medicine_id = ?
        WHERE f.id != ?
        GROUP BY f.id
        HAVING available_units > 0
        ORDER BY f.distance_km ASC
        """,
        (today_str, today_str, medicine_id, exclude_facility_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _expiry_warning(row: Batch, days_left: int, status: str) -> dict[str, Any]:
    """Format one expiry warning for a single batch."""
    if status == "expired":
        return {
            "level": "danger",
            "batch_number": row["batch_number"],
            "expiry_date": row["expiry_date"],
            "days_to_expiry": days_left,
            "quantity": row["quantity"],
            "message": (
                f"Batch {row['batch_number']} EXPIRED {abs(days_left)} day(s) ago "
                f"({row['expiry_date']}). Do not dispense."
            ),
        }
    return {
        "level": "warning" if status == "critical" else "info",
        "batch_number": row["batch_number"],
        "expiry_date": row["expiry_date"],
        "days_to_expiry": days_left,
        "quantity": row["quantity"],
        "message": (
            f"Batch {row['batch_number']} expires in {days_left} day(s) "
            f"({row['expiry_date']}). Prioritize FEFO dispensing."
        ),
    }


def _classify_batches(
    batch_rows: list[sqlite3.Row], today: date
) -> tuple[list[Batch], int, int, list[dict[str, Any]]]:
    """Split batches into rows, usable units, expired units and warnings."""
    batches: list[Batch] = []
    usable_units = 0
    expired_units = 0
    warnings: list[dict[str, Any]] = []
    for row in batch_rows:
        days_left, status = classify_expiry(row["expiry_date"], today)
        batch = dict(row)
        batch["days_to_expiry"] = days_left
        batch["expiry_status"] = status
        batches.append(batch)
        if status == "expired":
            expired_units += row["quantity"]
            warnings.append(_expiry_warning(batch, days_left, status))
            continue
        usable_units += row["quantity"]
        if status in ("critical", "warning"):
            warnings.append(_expiry_warning(batch, days_left, status))
    return batches, usable_units, expired_units, warnings


def _barcode_not_found(barcode: str, parsed: dict[str, Any]) -> dict[str, Any]:
    """Return the empty lookup payload for an unregistered barcode."""
    return {
        "found": False,
        "barcode": barcode,
        "parsed": parsed,
        "medicine": None,
        "usable_units": 0,
        "expired_units": 0,
        "batches": [],
        "expiry_warnings": [],
        "partner_availability": [],
        "stock_alert": None,
    }


def _local_batch_rows(
    conn: sqlite3.Connection, facility_id: int, medicine_id: int
) -> list[sqlite3.Row]:
    """Return the non-empty batches of one medicine at one facility, FEFO order."""
    return conn.execute(
        """
        SELECT id, batch_number, quantity, expiry_date, purchase_rate, received_at
        FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0
        ORDER BY expiry_date ASC, id ASC
        """,
        (facility_id, medicine_id),
    ).fetchall()


def _found_payload(
    medicine: sqlite3.Row,
    barcode: str,
    parsed: dict[str, Any],
    batches: list[Batch],
    usable_units: int,
    expired_units: int,
    warnings: list[dict[str, Any]],
    partners: list[dict[str, Any]],
) -> dict[str, Any]:
    """Format the lookup payload for a registered medicine."""
    return {
        "found": True,
        "barcode": barcode,
        "parsed": parsed,
        "medicine": dict(medicine),
        "usable_units": usable_units,
        "expired_units": expired_units,
        "batches": batches,
        "expiry_warnings": warnings,
        "partner_availability": partners,
        "stock_alert": build_stock_alert(
            medicine["name"], usable_units, medicine["min_stock_level"]
        ),
    }


def lookup_barcode(
    conn: sqlite3.Connection, raw_barcode: str, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Look up medicine metadata, local batches, expiry alerts and partner stock.

    Returns a dict with ``found``, the parsed barcode, medicine metadata, batch
    rows with ``days_to_expiry``/``expiry_status``, expiry warnings, partner
    availability and the current ``stock_alert``.
    """
    reference = today or date.today()
    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]

    medicine = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()
    if not medicine:
        return _barcode_not_found(barcode, parsed)

    batch_rows = _local_batch_rows(conn, facility_id, medicine["id"])
    batches, usable_units, expired_units, warnings = _classify_batches(batch_rows, reference)
    partners = _fetch_other_facility_stock(conn, medicine["id"], facility_id, reference)
    return _found_payload(
        medicine, barcode, parsed, batches, usable_units, expired_units, warnings, partners
    )


def _validate_units(units: int) -> None:
    """Raise ValueError when a unit count is outside the supported range."""
    if units <= 0:
        raise ValueError("Units must be greater than zero.")
    if units > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Units cannot exceed {config.MAX_ORDER_QUANTITY:,}.")


def _validate_barcode_value(barcode: str) -> None:
    """Raise ValueError when a barcode is missing or too long."""
    if not barcode:
        raise ValueError("Barcode is required.")
    if len(barcode) > config.MAX_BARCODE_LENGTH:
        raise ValueError("Barcode is too long.")


def _resolve_expiry(expiry_date: str | None, parsed: dict[str, Any]) -> str:
    """Return the ISO expiry date from the form or the QR payload."""
    effective = expiry_date or parsed.get("expiry_date")
    if not effective:
        raise ValueError("Expiry date (YYYY-MM-DD) is required.")
    return parse_date(effective).isoformat()


def _validated_new_medicine(
    name: str | None, parsed: dict[str, Any], rate: float | None
) -> tuple[str, float]:
    """Return a validated medicine name and rate for a new barcode."""
    medicine_name = (name or parsed.get("name") or "").strip()
    if not medicine_name:
        raise ValueError("Medicine name is required for a newly scanned barcode.")
    if len(medicine_name) > config.MAX_TEXT_LENGTH:
        raise ValueError("Medicine name is too long.")
    effective_rate = rate if rate is not None else parsed.get("rate")
    if effective_rate is None or effective_rate <= 0:
        raise ValueError("Unit rate must be greater than zero.")
    return medicine_name, float(effective_rate)


def _register_medicine(
    conn: sqlite3.Connection,
    *,
    barcode: str,
    name: str | None,
    parsed: dict[str, Any],
    rate: float | None,
    generic_name: str,
    category: str,
    lead_time_days: int,
    min_stock_level: int,
) -> tuple[int, str, float]:
    """Insert a newly scanned medicine and return its id, name and rate."""
    medicine_name, effective_rate = _validated_new_medicine(name, parsed, rate)
    cursor = conn.execute(
        """
        INSERT INTO medicines
            (barcode, name, generic_name, category, unit_rate, lead_time_days, min_stock_level)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            barcode,
            medicine_name,
            generic_name.strip()[: config.MAX_TEXT_LENGTH],
            category.strip()[: config.MAX_TEXT_LENGTH] or "General",
            float(effective_rate),
            int(lead_time_days),
            int(min_stock_level),
        ),
    )
    return cursor.lastrowid, medicine_name, float(effective_rate)


def _existing_medicine_rate(
    conn: sqlite3.Connection,
    medicine: sqlite3.Row,
    parsed_rate: float | None,
    update_catalogue_rate: bool,
) -> tuple[int, str, float, str | None]:
    """Return id, name, batch rate and an optional catalogue-rate notice."""
    medicine_id = medicine["id"]
    catalogue_rate = float(medicine["unit_rate"])
    final_rate = (
        float(parsed_rate) if (parsed_rate is not None and parsed_rate > 0) else catalogue_rate
    )
    if update_catalogue_rate and abs(final_rate - catalogue_rate) > 1e-6:
        conn.execute("UPDATE medicines SET unit_rate = ? WHERE id = ?", (final_rate, medicine_id))
        return medicine_id, medicine["name"], final_rate, None
    if abs(final_rate - catalogue_rate) > 1e-6:
        notice = (
            f"Batch rate {final_rate:,.2f} differs from the catalogue rate "
            f"{catalogue_rate:,.2f}; the catalogue price was left unchanged."
        )
        return medicine_id, medicine["name"], final_rate, notice
    return medicine_id, medicine["name"], final_rate, None


def _batch_number(batch_number: str) -> str:
    """Return the supplied batch number or a generated one."""
    supplied = (batch_number or "").strip()[:64]
    return supplied or f"B-{datetime.now().strftime('%y%m%d%H%M')}"


def _find_batch_id(
    conn: sqlite3.Connection, facility_id: int, medicine_id: int, batch_no: str, expiry: str
) -> int | None:
    """Return the id of the matching batch, or None when it does not exist yet."""
    row = conn.execute(
        """
        SELECT id FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND batch_number = ? AND expiry_date = ?
        """,
        (facility_id, medicine_id, batch_no, expiry),
    ).fetchone()
    return row["id"] if row else None


def _upsert_batch(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine_id: int,
    batch_number: str,
    units: int,
    expiry: str,
    rate: float,
    received_at: str,
) -> tuple[int, str]:
    """Add units to an existing batch or create it, returning its id and number."""
    batch_no = _batch_number(batch_number)
    existing_id = _find_batch_id(conn, facility_id, medicine_id, batch_no, expiry)
    if existing_id is not None:
        conn.execute(
            "UPDATE batches SET quantity = quantity + ?, purchase_rate = ? WHERE id = ?",
            (units, rate, existing_id),
        )
        return existing_id, batch_no

    cursor = conn.execute(
        """
        INSERT INTO batches
            (facility_id, medicine_id, batch_number, quantity, expiry_date, purchase_rate,
             received_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (facility_id, medicine_id, batch_no, units, expiry, rate, received_at),
    )
    return cursor.lastrowid, batch_no


def _stock_in_warnings(
    batch_number: str, expiry: str, status: str, days_left: int, rate_notice: str | None
) -> list[str]:
    """Return the operator warnings for a completed stock-in."""
    warnings: list[str] = [rate_notice] if rate_notice else []
    if status == "expired":
        warnings.append(
            f"Batch {batch_number} is already expired ({expiry}) and will be "
            "quarantined from dispensing."
        )
    elif status in ("critical", "warning"):
        warnings.append(
            f"Batch {batch_number} expires in {days_left} day(s); FEFO will dispense it first."
        )
    return warnings


def _resolve_stock_in_medicine(
    conn: sqlite3.Connection,
    *,
    barcode: str,
    parsed: dict[str, Any],
    rate: float | None,
    name: str | None,
    generic_name: str,
    category: str,
    lead_time_days: int,
    min_stock_level: int,
    update_catalogue_rate: bool,
) -> tuple[int, str, float, str | None]:
    """Return medicine id, name, batch rate and any catalogue-rate notice."""
    medicine = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()
    if medicine is None:
        medicine_id, medicine_name, final_rate = _register_medicine(
            conn,
            barcode=barcode,
            name=name,
            parsed=parsed,
            rate=rate,
            generic_name=generic_name,
            category=category,
            lead_time_days=lead_time_days,
            min_stock_level=min_stock_level,
        )
        return medicine_id, medicine_name, final_rate, None
    effective_rate = rate if rate is not None else parsed.get("rate")
    return _existing_medicine_rate(conn, medicine, effective_rate, update_catalogue_rate)


def record_stock_movement(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine_id: int,
    batch_id: int,
    movement_type: str,
    units: int,
    rate: float,
    notes: str,
    created_at: str,
) -> None:
    """Insert one stock movement row (IN, OUT, TRANSFER_IN or TRANSFER_OUT)."""
    conn.execute(
        """
        INSERT INTO stock_movements
            (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes,
             created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (facility_id, medicine_id, batch_id, movement_type, units, rate, notes, created_at),
    )


def _store_stock_in_batch(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine_id: int,
    batch_number: str,
    units: int,
    expiry: str,
    rate: float,
) -> str:
    """Create or extend the batch, log the IN movement and return the batch number."""
    received_at = datetime.now().isoformat(timespec="seconds")
    batch_id, batch_no = _upsert_batch(
        conn,
        facility_id=facility_id,
        medicine_id=medicine_id,
        batch_number=batch_number,
        units=units,
        expiry=expiry,
        rate=rate,
        received_at=received_at,
    )
    record_stock_movement(
        conn,
        facility_id=facility_id,
        medicine_id=medicine_id,
        batch_id=batch_id,
        movement_type="IN",
        units=units,
        rate=rate,
        notes=f"Barcode Stock-In ({batch_no})",
        created_at=received_at,
    )
    return batch_no


def stock_in(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    raw_barcode: str,
    units: int,
    rate: float | None = None,
    expiry_date: str | None = None,
    name: str | None = None,
    generic_name: str = "",
    category: str = "General",
    batch_number: str = "",
    lead_time_days: int = 5,
    min_stock_level: int = 25,
    update_catalogue_rate: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Add stock units from a scanned barcode + manual unit quantity.

    The batch keeps its own purchase rate. The catalogue rate is only changed when
    ``update_catalogue_rate`` is passed explicitly, so a single delivery cannot
    silently reprice the medicine for every facility and for historic valuation.

    Returns the new batch message, expiry status, warnings and the refreshed
    ``lookup_barcode`` payload for the medicine.
    """
    _validate_units(units)
    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]
    _validate_barcode_value(barcode)
    expiry = _resolve_expiry(expiry_date, parsed)
    medicine_id, medicine_name, final_rate, rate_notice = _resolve_stock_in_medicine(
        conn,
        barcode=barcode,
        parsed=parsed,
        rate=rate,
        name=name,
        generic_name=generic_name,
        category=category,
        lead_time_days=lead_time_days,
        min_stock_level=min_stock_level,
        update_catalogue_rate=update_catalogue_rate,
    )
    batch_no = _store_stock_in_batch(
        conn,
        facility_id=facility_id,
        medicine_id=medicine_id,
        batch_number=batch_number,
        units=units,
        expiry=expiry,
        rate=final_rate,
    )
    days_left, status = classify_expiry(expiry, today)
    return {
        "status": "ok",
        "message": f"Added {units} unit(s) of {medicine_name} (Batch {batch_no}).",
        "expiry_status": status,
        "days_to_expiry": days_left,
        "warnings": _stock_in_warnings(batch_no, expiry, status, days_left, rate_notice),
        "inventory": lookup_barcode(conn, barcode, facility_id, today),
    }


def _split_sellable_batches(
    batches: list[sqlite3.Row], today_str: str
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """Split batches into sellable (not expired) and expired lists."""
    sellable = [batch for batch in batches if batch["expiry_date"] >= today_str]
    expired = [batch for batch in batches if batch["expiry_date"] < today_str]
    return sellable, expired


def _pre_sale_warning(batch: sqlite3.Row, days_left: int, status: str) -> str | None:
    """Return the FEFO warning shown before a near-expiry batch is sold."""
    if status == "critical":
        return (
            f"Priority Expiry Alert: Batch {batch['batch_number']} expires in "
            f"{days_left} day(s) ({batch['expiry_date']})."
        )
    if status == "warning":
        return (
            f"Near-Expiry Notice: Batch {batch['batch_number']} expires in "
            f"{days_left} day(s) ({batch['expiry_date']})."
        )
    return None


def _deduct_one_batch(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine: sqlite3.Row,
    batch: sqlite3.Row,
    take: int,
    days_left: int,
    notes: str,
    created_at: str,
) -> dict[str, Any]:
    """Deduct units from one batch and log the OUT movement."""
    conn.execute("UPDATE batches SET quantity = quantity - ? WHERE id = ?", (take, batch["id"]))
    record_stock_movement(
        conn,
        facility_id=facility_id,
        medicine_id=medicine["id"],
        batch_id=batch["id"],
        movement_type="OUT",
        units=take,
        rate=float(medicine["unit_rate"]),
        notes=(notes or "Customer dispensing")[: config.MAX_NOTES_LENGTH],
        created_at=created_at,
    )
    return {
        "batch_number": batch["batch_number"],
        "deducted": take,
        "expiry_date": batch["expiry_date"],
        "days_to_expiry": days_left,
    }


def _deduct_sellable_batches(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    medicine: sqlite3.Row,
    sellable: list[sqlite3.Row],
    units: int,
    notes: str,
    created_at: str,
    today: date,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Deduct units FEFO-first and return the deducted rows and pre-sale warnings."""
    remaining = units
    deducted: list[dict[str, Any]] = []
    warnings: list[str] = []
    for batch in sellable:
        if remaining <= 0:
            break
        take = min(batch["quantity"], remaining)
        days_left, status = classify_expiry(batch["expiry_date"], today)
        warning = _pre_sale_warning(batch, days_left, status)
        if warning:
            warnings.append(warning)
        deducted.append(
            _deduct_one_batch(
                conn,
                facility_id=facility_id,
                medicine=medicine,
                batch=batch,
                take=take,
                days_left=days_left,
                notes=notes,
                created_at=created_at,
            )
        )
        remaining -= take
    return deducted, warnings


def _raise_insufficient_stock(
    conn: sqlite3.Connection,
    medicine: sqlite3.Row,
    facility_id: int,
    units: int,
    total_sellable: int,
    expired: list[sqlite3.Row],
    today: date,
) -> None:
    """Raise the correct ValueError for an under-stocked dispensing attempt."""
    partners = _fetch_other_facility_stock(conn, medicine["id"], facility_id, today)
    if total_sellable == 0 and expired:
        expired_units = sum(batch["quantity"] for batch in expired)
        raise ValueError(
            f"Cannot sell {medicine['name']}: remaining {expired_units} unit(s) are EXPIRED. "
            f"{len(partners)} partner shop(s) have valid stock."
        )
    raise ValueError(
        f"Insufficient valid stock for {medicine['name']}: requested {units}, "
        f"available {total_sellable}. {len(partners)} partner shop(s) have stock available."
    )


def _find_medicine(conn: sqlite3.Connection, barcode: str) -> sqlite3.Row:
    """Return the medicine row for a barcode, or raise LookupError."""
    medicine = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()
    if medicine is None:
        raise LookupError(f"Barcode '{barcode}' is not registered in the inventory.")
    return medicine


def _fefo_queues(
    conn: sqlite3.Connection, facility_id: int, medicine_id: int, today: date
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """Return the sellable and expired batch queues for one medicine."""
    rows = conn.execute(
        """
        SELECT id, batch_number, quantity, expiry_date, purchase_rate
        FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0
        ORDER BY expiry_date ASC, id ASC
        """,
        (facility_id, medicine_id),
    ).fetchall()
    return _split_sellable_batches(rows, today.isoformat())


def _stock_out_payload(
    conn: sqlite3.Connection,
    *,
    barcode: str,
    facility_id: int,
    medicine: sqlite3.Row,
    units: int,
    deducted: list[dict[str, Any]],
    warnings: list[str],
    today: date,
) -> dict[str, Any]:
    """Format the dispensing response, including the refreshed stock alert."""
    updated = lookup_barcode(conn, barcode, facility_id, today)
    stock_alert = build_stock_alert(
        medicine["name"], updated["usable_units"], medicine["min_stock_level"]
    )
    return {
        "status": "ok",
        "message": (
            f"Sold {units} unit(s) of {medicine['name']} "
            f"(Total: {units * float(medicine['unit_rate']):.2f})."
        ),
        "total_amount": round(units * float(medicine["unit_rate"]), 2),
        "deducted_batches": deducted,
        "expiry_warnings": warnings,
        "stock_alert": stock_alert,
        "low_stock_alert": (
            f"{stock_alert['title']}: {stock_alert['message']}" if stock_alert else None
        ),
        "inventory": updated,
    }


def stock_out(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    raw_barcode: str,
    units: int,
    notes: str = "Customer sale",
    today: date | None = None,
) -> dict[str, Any]:
    """Sell/dispense units using FEFO with expiry checks and stock alerts.

    Returns the dispensed total, the deducted batches, pre-sale expiry warnings,
    the current ``stock_alert`` and the refreshed inventory payload.
    """
    if units <= 0:
        raise ValueError("Units sold must be greater than zero.")

    reference = today or date.today()
    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]
    medicine = _find_medicine(conn, barcode)
    sellable, expired = _fefo_queues(conn, facility_id, medicine["id"], reference)
    total_sellable = sum(batch["quantity"] for batch in sellable)
    if total_sellable < units:
        _raise_insufficient_stock(
            conn, medicine, facility_id, units, total_sellable, expired, reference
        )

    deducted, warnings = _deduct_sellable_batches(
        conn,
        facility_id=facility_id,
        medicine=medicine,
        sellable=sellable,
        units=units,
        notes=notes,
        created_at=datetime.now().isoformat(timespec="seconds"),
        today=reference,
    )
    return _stock_out_payload(
        conn,
        barcode=barcode,
        facility_id=facility_id,
        medicine=medicine,
        units=units,
        deducted=deducted,
        warnings=warnings,
        today=reference,
    )


def _matches_search(medicine: sqlite3.Row, query: str) -> bool:
    """Return True when a medicine matches the search text."""
    if not query:
        return True
    return (
        query in medicine["name"].lower()
        or query in medicine["generic_name"].lower()
        or query in medicine["barcode"].lower()
        or query in medicine["category"].lower()
    )


def _overall_status(
    batches: list[Batch], usable_units: int, expired_units: int, min_stock_level: int
) -> str:
    """Derive the single badge status shown for one medicine row."""
    if expired_units > 0 and usable_units == 0:
        return "expired"
    if usable_units == 0:
        return "out_of_stock"
    if any(batch["expiry_status"] == "critical" for batch in batches):
        return "expiring_soon"
    if usable_units <= min_stock_level:
        return "low_stock"
    if any(batch["expiry_status"] == "warning" for batch in batches):
        return "warning"
    return "healthy"


def _matches_status_filter(status_filter: str, overall_status: str, expired_units: int) -> bool:
    """Return True when a row belongs to the selected quick filter."""
    if status_filter == "all":
        return True
    if status_filter == "expired":
        return expired_units > 0
    # Filters match the badge the row will actually display.
    if status_filter == "expiring_soon":
        return overall_status in ("expiring_soon", "warning")
    return overall_status == status_filter


def _inventory_item(
    medicine: sqlite3.Row, batches: list[Batch], usable_units: int, expired_units: int
) -> dict[str, Any]:
    """Format one inventory row, including its batches and status badge."""
    non_expired = [batch for batch in batches if batch["expiry_status"] != "expired"]
    earliest = non_expired[0] if non_expired else (batches[0] if batches else None)
    min_stock_level = medicine["min_stock_level"]
    return {
        "medicine_id": medicine["id"],
        "barcode": medicine["barcode"],
        "name": medicine["name"],
        "generic_name": medicine["generic_name"],
        "category": medicine["category"],
        "unit_rate": float(medicine["unit_rate"]),
        "lead_time_days": medicine["lead_time_days"],
        "min_stock_level": min_stock_level,
        "usable_units": usable_units,
        "expired_units": expired_units,
        "total_units": usable_units + expired_units,
        "stock_ratio": (round(usable_units / min_stock_level, 2) if min_stock_level else None),
        "earliest_expiry": earliest["expiry_date"] if earliest else None,
        "earliest_days_to_expiry": earliest["days_to_expiry"] if earliest else None,
        "overall_status": _overall_status(batches, usable_units, expired_units, min_stock_level),
        "batches": batches,
    }


def _validate_inventory_filters(search: str, status_filter: str) -> None:
    """Raise ValueError for an unknown status filter or oversized search text."""
    if status_filter not in config.INVENTORY_STATUS_FILTERS:
        raise ValueError(
            "Unknown status filter. Use one of: " + ", ".join(config.INVENTORY_STATUS_FILTERS)
        )
    if len(search) > config.MAX_SEARCH_LENGTH:
        raise ValueError(f"Search text cannot exceed {config.MAX_SEARCH_LENGTH} characters.")


def _annotated_batches(batch_rows: list[sqlite3.Row], today: date) -> dict[int, list[Batch]]:
    """Group batches by medicine and add days-to-expiry and expiry status."""
    grouped: dict[int, list[Batch]] = {}
    for row in batch_rows:
        days_left, status = classify_expiry(row["expiry_date"], today)
        entry = dict(row)
        entry["days_to_expiry"] = days_left
        entry["expiry_status"] = status
        grouped.setdefault(row["medicine_id"], []).append(entry)
    return grouped


def _collect_inventory_rows(
    medicines: list[sqlite3.Row],
    batches_by_medicine: dict[int, list[Batch]],
    query: str,
    status_filter: str,
) -> list[dict[str, Any]]:
    """Return the inventory rows that match the search text and quick filter."""
    items: list[dict[str, Any]] = []
    for medicine in medicines:
        if not _matches_search(medicine, query):
            continue
        batches = batches_by_medicine.get(medicine["id"], [])
        usable_units = sum(
            batch["quantity"] for batch in batches if batch["expiry_status"] != "expired"
        )
        expired_units = sum(
            batch["quantity"] for batch in batches if batch["expiry_status"] == "expired"
        )
        overall = _overall_status(batches, usable_units, expired_units, medicine["min_stock_level"])
        if not _matches_status_filter(status_filter, overall, expired_units):
            continue
        items.append(_inventory_item(medicine, batches, usable_units, expired_units))
    return items


def _inventory_response(
    items: list[dict[str, Any]],
    facility_id: int,
    today: date,
    limit: int | None,
    offset: int,
) -> dict[str, Any]:
    """Slice one page and format the inventory response envelope."""
    page = items[offset:]
    if limit is not None:
        page = page[:limit]
    return {
        "today": today.isoformat(),
        "facility_id": facility_id,
        "count": len(page),
        "total": len(items),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < len(items),
        "items": page,
    }


def get_inventory(
    conn: sqlite3.Connection,
    *,
    facility_id: int,
    search: str = "",
    status_filter: str = "all",
    limit: int | None = None,
    offset: int = 0,
    today: date | None = None,
) -> dict[str, Any]:
    """Return medicine inventory for a facility, optionally sliced into one page.

    Returns ``today``, ``facility_id``, ``count``, ``total``, ``limit``,
    ``offset``, ``has_more`` and the ``items`` rows.
    """
    _validate_inventory_filters(search, status_filter)
    reference = today or date.today()
    medicines = conn.execute("SELECT * FROM medicines ORDER BY name ASC").fetchall()
    batch_rows = conn.execute(
        """
        SELECT b.*
        FROM batches b
        WHERE b.facility_id = ? AND b.quantity > 0
        ORDER BY b.expiry_date ASC, b.id ASC
        """,
        (facility_id,),
    ).fetchall()
    batches_by_medicine = _annotated_batches(batch_rows, reference)
    items = _collect_inventory_rows(
        medicines, batches_by_medicine, search.strip().lower(), status_filter
    )
    return _inventory_response(items, facility_id, reference, limit, offset)
