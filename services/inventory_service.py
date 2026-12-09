"""Inventory, barcode parsing, expiry checking, and FEFO stock movement services."""

from datetime import date, datetime
import sqlite3
from typing import Any

import config


def classify_expiry(expiry_str: str, today: date | None = None) -> tuple[int, str]:
    """Return (days_remaining, status) comparing expiry_date against today."""
    ref_today = today or date.today()
    exp_date = date.fromisoformat(expiry_str)
    days_left = (exp_date - ref_today).days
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


def parse_barcode_input(raw_input: str) -> dict[str, Any]:
    """Parse either a standard barcode string or pipe-delimited QR payload.

    Supported custom QR format: BARCODE|NAME|RATE|EXPIRY_YYYY_MM_DD
    """
    cleaned = str(raw_input or "").strip()
    if "|" in cleaned:
        parts = [p.strip() for p in cleaned.split("|")]
        parsed: dict[str, Any] = {"barcode": parts[0]}
        if len(parts) > 1 and parts[1]:
            parsed["name"] = parts[1]
        if len(parts) > 2 and parts[2]:
            try:
                parsed["rate"] = float(parts[2])
            except ValueError:
                pass
        if len(parts) > 3 and parts[3]:
            try:
                date.fromisoformat(parts[3])
                parsed["expiry_date"] = parts[3]
            except ValueError:
                pass
        return parsed
    return {"barcode": cleaned}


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
               COALESCE(SUM(CASE WHEN b.expiry_date >= ? THEN b.quantity ELSE 0 END), 0) AS available_units,
               MIN(CASE WHEN b.expiry_date >= ? AND b.quantity > 0 THEN b.expiry_date ELSE NULL END) AS earliest_expiry
        FROM facilities f
        LEFT JOIN batches b ON b.facility_id = f.id AND b.medicine_id = ?
        WHERE f.id != ?
        GROUP BY f.id
        HAVING available_units > 0
        ORDER BY f.distance_km ASC
        """,
        (today_str, today_str, medicine_id, exclude_facility_id),
    ).fetchall()
    return [dict(r) for r in rows]


def lookup_barcode(
    conn: sqlite3.Connection, raw_barcode: str, facility_id: int, today: date | None = None
) -> dict[str, Any]:
    """Look up medicine metadata, local batches, expiry alerts, and partner availability."""
    ref_today = today or date.today()
    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]

    med = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()

    if not med:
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

    batch_rows = conn.execute(
        """
        SELECT id, batch_number, quantity, expiry_date, purchase_rate, received_at
        FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0
        ORDER BY expiry_date ASC, id ASC
        """,
        (facility_id, med["id"]),
    ).fetchall()

    batches: list[dict[str, Any]] = []
    usable_units = 0
    expired_units = 0
    expiry_warnings: list[dict[str, Any]] = []

    for row in batch_rows:
        days_left, status = classify_expiry(row["expiry_date"], ref_today)
        item = dict(row)
        item["days_to_expiry"] = days_left
        item["expiry_status"] = status
        batches.append(item)

        if status == "expired":
            expired_units += row["quantity"]
            expiry_warnings.append(
                {
                    "level": "danger",
                    "batch_number": row["batch_number"],
                    "expiry_date": row["expiry_date"],
                    "days_to_expiry": days_left,
                    "quantity": row["quantity"],
                    "message": f"Batch {row['batch_number']} EXPIRED {abs(days_left)} day(s) ago ({row['expiry_date']}). Do not dispense.",
                }
            )
        else:
            usable_units += row["quantity"]
            if status in ("critical", "warning"):
                expiry_warnings.append(
                    {
                        "level": "warning" if status == "critical" else "info",
                        "batch_number": row["batch_number"],
                        "expiry_date": row["expiry_date"],
                        "days_to_expiry": days_left,
                        "quantity": row["quantity"],
                        "message": f"Batch {row['batch_number']} expires in {days_left} day(s) ({row['expiry_date']}). Prioritize FEFO dispensing.",
                    }
                )

    partners = _fetch_other_facility_stock(conn, med["id"], facility_id, ref_today)

    return {
        "found": True,
        "barcode": barcode,
        "parsed": parsed,
        "medicine": dict(med),
        "usable_units": usable_units,
        "expired_units": expired_units,
        "batches": batches,
        "expiry_warnings": expiry_warnings,
        "partner_availability": partners,
        "stock_alert": build_stock_alert(med["name"], usable_units, med["min_stock_level"]),
    }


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
    """
    if units <= 0:
        raise ValueError("Units must be greater than zero.")
    if units > config.MAX_ORDER_QUANTITY:
        raise ValueError(f"Units cannot exceed {config.MAX_ORDER_QUANTITY:,}.")

    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]
    if not barcode:
        raise ValueError("Barcode is required.")
    if len(barcode) > config.MAX_BARCODE_LENGTH:
        raise ValueError("Barcode is too long.")

    eff_expiry = expiry_date or parsed.get("expiry_date")
    if not eff_expiry:
        raise ValueError("Expiry date (YYYY-MM-DD) is required.")
    expiry = parse_date(eff_expiry)
    eff_expiry = expiry.isoformat()

    med = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()
    eff_rate = rate if rate is not None else parsed.get("rate")
    rate_notice: str | None = None

    if med is None:
        eff_name = (name or parsed.get("name") or "").strip()
        if not eff_name:
            raise ValueError("Medicine name is required for a newly scanned barcode.")
        if len(eff_name) > config.MAX_TEXT_LENGTH:
            raise ValueError("Medicine name is too long.")
        if eff_rate is None or eff_rate <= 0:
            raise ValueError("Unit rate must be greater than zero.")
        cur = conn.execute(
            """
            INSERT INTO medicines (barcode, name, generic_name, category, unit_rate, lead_time_days, min_stock_level)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                barcode,
                eff_name,
                generic_name.strip()[: config.MAX_TEXT_LENGTH],
                category.strip()[: config.MAX_TEXT_LENGTH] or "General",
                float(eff_rate),
                int(lead_time_days),
                int(min_stock_level),
            ),
        )
        med_id = cur.lastrowid
        med_name = eff_name
        final_rate = float(eff_rate)
    else:
        med_id = med["id"]
        med_name = med["name"]
        catalogue_rate = float(med["unit_rate"])
        final_rate = float(eff_rate) if (eff_rate is not None and eff_rate > 0) else catalogue_rate
        if update_catalogue_rate and abs(final_rate - catalogue_rate) > 1e-6:
            conn.execute("UPDATE medicines SET unit_rate = ? WHERE id = ?", (final_rate, med_id))
        elif abs(final_rate - catalogue_rate) > 1e-6:
            rate_notice = (
                f"Batch rate {final_rate:,.2f} differs from the catalogue rate "
                f"{catalogue_rate:,.2f}; the catalogue price was left unchanged."
            )

    eff_batch_no = (batch_number or "").strip()[:64] or f"B-{datetime.now().strftime('%y%m%d%H%M')}"
    existing_batch = conn.execute(
        """
        SELECT id, quantity FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND batch_number = ? AND expiry_date = ?
        """,
        (facility_id, med_id, eff_batch_no, eff_expiry),
    ).fetchone()

    now_iso = datetime.now().isoformat(timespec="seconds")
    if existing_batch:
        batch_id = existing_batch["id"]
        conn.execute(
            "UPDATE batches SET quantity = quantity + ?, purchase_rate = ? WHERE id = ?",
            (units, final_rate, batch_id),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO batches (facility_id, medicine_id, batch_number, quantity, expiry_date, purchase_rate, received_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (facility_id, med_id, eff_batch_no, units, eff_expiry, final_rate, now_iso),
        )
        batch_id = cur.lastrowid

    conn.execute(
        """
        INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
        VALUES (?, ?, ?, 'IN', ?, ?, ?, ?)
        """,
        (facility_id, med_id, batch_id, units, final_rate, f"Barcode Stock-In ({eff_batch_no})", now_iso),
    )

    days_left, status = classify_expiry(eff_expiry, today)
    warnings: list[str] = [rate_notice] if rate_notice else []
    if status == "expired":
        warnings.append(
            f"Batch {eff_batch_no} is already expired ({eff_expiry}) and will be quarantined from dispensing."
        )
    elif status in ("critical", "warning"):
        warnings.append(f"Batch {eff_batch_no} expires in {days_left} day(s); FEFO will dispense it first.")

    updated = lookup_barcode(conn, barcode, facility_id, today)
    return {
        "status": "ok",
        "message": f"Added {units} unit(s) of {med_name} (Batch {eff_batch_no}).",
        "expiry_status": status,
        "days_to_expiry": days_left,
        "warnings": warnings,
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
    """Sell/dispense units using FEFO while enforcing expiry checks and returning alerts."""
    if units <= 0:
        raise ValueError("Units sold must be greater than zero.")

    ref_today = today or date.today()
    parsed = parse_barcode_input(raw_barcode)
    barcode = parsed["barcode"]

    med = conn.execute("SELECT * FROM medicines WHERE barcode = ?", (barcode,)).fetchone()
    if med is None:
        raise LookupError(f"Barcode '{barcode}' is not registered in the inventory.")

    all_batches = conn.execute(
        """
        SELECT id, batch_number, quantity, expiry_date, purchase_rate
        FROM batches
        WHERE facility_id = ? AND medicine_id = ? AND quantity > 0
        ORDER BY expiry_date ASC, id ASC
        """,
        (facility_id, med["id"]),
    ).fetchall()

    today_str = ref_today.isoformat()
    sellable_batches = [b for b in all_batches if b["expiry_date"] >= today_str]
    expired_batches = [b for b in all_batches if b["expiry_date"] < today_str]
    total_sellable = sum(b["quantity"] for b in sellable_batches)

    if total_sellable < units:
        partners = _fetch_other_facility_stock(conn, med["id"], facility_id, ref_today)
        if total_sellable == 0 and expired_batches:
            raise ValueError(
                f"Cannot sell {med['name']}: remaining {sum(b['quantity'] for b in expired_batches)} unit(s) are EXPIRED. "
                f"{len(partners)} partner shop(s) have valid stock."
            )
        raise ValueError(
            f"Insufficient valid stock for {med['name']}: requested {units}, available {total_sellable}. "
            f"{len(partners)} partner shop(s) have stock available."
        )

    remaining_to_deduct = units
    deducted_batches: list[dict[str, Any]] = []
    pre_sale_warnings: list[str] = []
    now_iso = datetime.now().isoformat(timespec="seconds")

    for batch in sellable_batches:
        if remaining_to_deduct <= 0:
            break
        take = min(batch["quantity"], remaining_to_deduct)
        days_left, exp_status = classify_expiry(batch["expiry_date"], ref_today)
        if exp_status == "critical":
            pre_sale_warnings.append(
                f"Priority Expiry Alert: Batch {batch['batch_number']} expires in {days_left} day(s) ({batch['expiry_date']})."
            )
        elif exp_status == "warning":
            pre_sale_warnings.append(
                f"Near-Expiry Notice: Batch {batch['batch_number']} expires in {days_left} day(s) ({batch['expiry_date']})."
            )

        conn.execute("UPDATE batches SET quantity = quantity - ? WHERE id = ?", (take, batch["id"]))
        conn.execute(
            """
            INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
            VALUES (?, ?, ?, 'OUT', ?, ?, ?, ?)
            """,
            (
                facility_id,
                med["id"],
                batch["id"],
                take,
                float(med["unit_rate"]),
                (notes or "Customer dispensing")[: config.MAX_NOTES_LENGTH],
                now_iso,
            ),
        )
        deducted_batches.append(
            {
                "batch_number": batch["batch_number"],
                "deducted": take,
                "expiry_date": batch["expiry_date"],
                "days_to_expiry": days_left,
            }
        )
        remaining_to_deduct -= take

    updated = lookup_barcode(conn, barcode, facility_id, ref_today)
    stock_alert = build_stock_alert(
        med["name"], updated["usable_units"], med["min_stock_level"]
    )

    return {
        "status": "ok",
        "message": f"Sold {units} unit(s) of {med['name']} (Total: {units * float(med['unit_rate']):.2f}).",
        "total_amount": round(units * float(med["unit_rate"]), 2),
        "deducted_batches": deducted_batches,
        "expiry_warnings": pre_sale_warnings,
        "stock_alert": stock_alert,
        "low_stock_alert": (
            f"{stock_alert['title']}: {stock_alert['message']}" if stock_alert else None
        ),
        "inventory": updated,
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
    """Return medicine inventory for a facility, optionally sliced into one page."""
    if status_filter not in config.INVENTORY_STATUS_FILTERS:
        raise ValueError(
            "Unknown status filter. Use one of: " + ", ".join(config.INVENTORY_STATUS_FILTERS)
        )
    if len(search) > config.MAX_SEARCH_LENGTH:
        raise ValueError(f"Search text cannot exceed {config.MAX_SEARCH_LENGTH} characters.")

    ref_today = today or date.today()
    meds = conn.execute("SELECT * FROM medicines ORDER BY name ASC").fetchall()
    batch_rows = conn.execute(
        """
        SELECT b.*
        FROM batches b
        WHERE b.facility_id = ? AND b.quantity > 0
        ORDER BY b.expiry_date ASC, b.id ASC
        """,
        (facility_id,),
    ).fetchall()

    batches_by_med: dict[int, list[dict[str, Any]]] = {}
    for row in batch_rows:
        days_left, status = classify_expiry(row["expiry_date"], ref_today)
        entry = dict(row)
        entry["days_to_expiry"] = days_left
        entry["expiry_status"] = status
        batches_by_med.setdefault(row["medicine_id"], []).append(entry)

    q = search.strip().lower()
    items: list[dict[str, Any]] = []

    for med in meds:
        if q and not (
            q in med["name"].lower()
            or q in med["generic_name"].lower()
            or q in med["barcode"].lower()
            or q in med["category"].lower()
        ):
            continue

        med_batches = batches_by_med.get(med["id"], [])
        usable_qty = sum(b["quantity"] for b in med_batches if b["expiry_status"] != "expired")
        expired_qty = sum(b["quantity"] for b in med_batches if b["expiry_status"] == "expired")
        non_expired_batches = [b for b in med_batches if b["expiry_status"] != "expired"]
        earliest_expiry = non_expired_batches[0]["expiry_date"] if non_expired_batches else (
            med_batches[0]["expiry_date"] if med_batches else None
        )
        earliest_days = non_expired_batches[0]["days_to_expiry"] if non_expired_batches else (
            med_batches[0]["days_to_expiry"] if med_batches else None
        )

        if expired_qty > 0 and usable_qty == 0:
            overall_status = "expired"
        elif usable_qty == 0:
            overall_status = "out_of_stock"
        elif any(b["expiry_status"] == "critical" for b in med_batches):
            overall_status = "expiring_soon"
        elif usable_qty <= med["min_stock_level"]:
            overall_status = "low_stock"
        elif any(b["expiry_status"] == "warning" for b in med_batches):
            overall_status = "warning"
        else:
            overall_status = "healthy"

        if status_filter != "all":
            if status_filter == "expired" and expired_qty == 0:
                continue
            # Filters match the badge the row will actually display.
            if status_filter == "expiring_soon" and overall_status not in ("expiring_soon", "warning"):
                continue
            if status_filter == "low_stock" and overall_status != "low_stock":
                continue
            if status_filter == "healthy" and overall_status != "healthy":
                continue

        items.append(
            {
                "medicine_id": med["id"],
                "barcode": med["barcode"],
                "name": med["name"],
                "generic_name": med["generic_name"],
                "category": med["category"],
                "unit_rate": float(med["unit_rate"]),
                "lead_time_days": med["lead_time_days"],
                "min_stock_level": med["min_stock_level"],
                "usable_units": usable_qty,
                "expired_units": expired_qty,
                "total_units": usable_qty + expired_qty,
                "stock_ratio": round(usable_qty / med["min_stock_level"], 2) if med["min_stock_level"] else None,
                "earliest_expiry": earliest_expiry,
                "earliest_days_to_expiry": earliest_days,
                "overall_status": overall_status,
                "batches": med_batches,
            }
        )

    total = len(items)
    page = items[offset:]
    if limit is not None:
        page = page[:limit]

    return {
        "today": ref_today.isoformat(),
        "facility_id": facility_id,
        "count": len(page),
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(page) < total,
        "items": page,
    }
