"""Realistic multi-facility seed data for Pharmacy_check."""

import random
from datetime import date, datetime, timedelta
from pathlib import Path

from database.db import get_db, init_db

# (name, is_primary, location, distance_km, transport_hours, contact, lat, lng)
FACILITIES_DATA = [
    (
        "MedCare Central Pharmacy",
        1,
        "Main Market Road, Block A",
        0.0,
        0.0,
        "+91-98100-11220",
        17.4120,
        78.4740,
    ),
    (
        "CityHealth Medical Store",
        0,
        "East Wing Avenue, Sector 4",
        4.2,
        0.5,
        "+91-98100-22331",
        17.4239,
        78.4821,
    ),
    (
        "Apollo Care Depot",
        0,
        "North Civic Hospital Lane",
        8.5,
        1.0,
        "+91-98100-33442",
        17.4435,
        78.4660,
    ),
    (
        "GreenCross Community Pharmacy",
        0,
        "South Station Square",
        14.0,
        1.5,
        "+91-98100-44553",
        17.3850,
        78.4867,
    ),
]

# (barcode, name, generic_name, category, unit_rate, lead_time_days, min_stock_level)
MEDICINES_DATA = [
    ("8901234560011", "Paracetamol 650mg", "Acetaminophen", "Analgesic", 2.50, 3, 80),
    ("8901234560028", "Amoxicillin 500mg", "Amoxicillin Trihydrate", "Antibiotic", 8.75, 5, 60),
    ("8901234560035", "Metformin 500mg", "Metformin HCl", "Antidiabetic", 4.20, 4, 70),
    ("8901234560042", "Insulin Glargine 100IU", "Insulin Glargine", "Antidiabetic", 420.00, 7, 15),
    ("8901234560059", "Azithromycin 250mg", "Azithromycin", "Antibiotic", 14.50, 5, 40),
    ("8901234560066", "Atorvastatin 20mg", "Atorvastatin Calcium", "Cardiovascular", 9.80, 4, 50),
    ("8901234560073", "Salbutamol Inhaler", "Albuterol Sulfate", "Respiratory", 145.00, 6, 20),
    ("8901234560080", "Omeprazole 20mg", "Omeprazole", "Gastrointestinal", 5.40, 3, 60),
    ("8901234560097", "ORS Electrolytes Pack", "Oral Rehydration Salts", "Pediatric", 18.00, 2, 50),
    ("8901234560103", "Vitamin D3 60000 IU", "Cholecalciferol", "Supplements", 28.00, 5, 30),
    ("8901234560110", "Orlistat 120mg", "Orlistat", "Metabolic", 55.00, 7, 10),
    ("8901234560127", "Ginkgo Biloba 60mg", "Ginkgo Extract", "Herbal / Nootropic", 34.00, 8, 10),
]

# Deliberate inventory scenarios across the 4 facilities:
# (facility index, medicine, batch_no, quantity, expiry offset in days)
BATCH_SPECS = [
    # MedCare Central Pharmacy (primary shop)
    (0, "Paracetamol 650mg", "PC-2401", 35, 18),
    (0, "Paracetamol 650mg", "PC-2409", 140, 210),
    (0, "Amoxicillin 500mg", "AM-2402", 16, 120),
    (0, "Amoxicillin 500mg", "AM-OLD1", 10, -5),
    (0, "Metformin 500mg", "MF-2403", 28, 160),
    (0, "Insulin Glargine 100IU", "IG-2401", 4, 95),
    (0, "Azithromycin 250mg", "AZ-2401", 85, 22),
    (0, "Atorvastatin 20mg", "AT-2405", 90, 190),
    (0, "Salbutamol Inhaler", "SB-2404", 12, 48),
    (0, "Omeprazole 20mg", "OM-2407", 150, 240),
    (0, "ORS Electrolytes Pack", "OR-2408", 42, 15),
    (0, "Vitamin D3 60000 IU", "VD-2402", 65, 300),
    (0, "Orlistat 120mg", "OL-2311", 58, 52),
    (0, "Ginkgo Biloba 60mg", "GB-2309", 72, 26),
    # CityHealth Medical Store
    (1, "Paracetamol 650mg", "PC-C01", 220, 260),
    (1, "Amoxicillin 500mg", "AM-C02", 180, 185),
    (1, "Metformin 500mg", "MF-C03", 190, 200),
    (1, "Insulin Glargine 100IU", "IG-C04", 32, 140),
    (1, "Azithromycin 250mg", "AZ-C01", 6, 150),
    (1, "Atorvastatin 20mg", "AT-C02", 70, 210),
    (1, "Salbutamol Inhaler", "SB-C03", 45, 195),
    (1, "Omeprazole 20mg", "OM-C04", 95, 220),
    (1, "ORS Electrolytes Pack", "OR-C05", 130, 175),
    (1, "Vitamin D3 60000 IU", "VD-C06", 40, 240),
    (1, "Orlistat 120mg", "OL-C07", 24, 180),
    (1, "Ginkgo Biloba 60mg", "GB-C08", 18, 190),
    # Apollo Care Depot
    (2, "Paracetamol 650mg", "PC-A01", 310, 300),
    (2, "Amoxicillin 500mg", "AM-A02", 145, 210),
    (2, "Metformin 500mg", "MF-A03", 40, 24),
    (2, "Insulin Glargine 100IU", "IG-A04", 26, 160),
    (2, "Azithromycin 250mg", "AZ-A05", 12, 170),
    (2, "Atorvastatin 20mg", "AT-A06", 15, 210),
    (2, "Salbutamol Inhaler", "SB-A07", 38, 220),
    (2, "Omeprazole 20mg", "OM-A08", 180, 270),
    (2, "ORS Electrolytes Pack", "OR-A09", 18, 140),
    (2, "Vitamin D3 60000 IU", "VD-A10", 90, 280),
    (2, "Orlistat 120mg", "OL-A11", 12, 200),
    (2, "Ginkgo Biloba 60mg", "GB-A12", 8, 160),
    # GreenCross Community Pharmacy
    (3, "Paracetamol 650mg", "PC-G01", 45, 190),
    (3, "Amoxicillin 500mg", "AM-G02", 95, 175),
    (3, "Metformin 500mg", "MF-G03", 120, 250),
    (3, "Insulin Glargine 100IU", "IG-G04", 18, 150),
    (3, "Azithromycin 250mg", "AZ-G05", 64, 190),
    (3, "Atorvastatin 20mg", "AT-G06", 140, 230),
    (3, "Salbutamol Inhaler", "SB-G07", 5, 160),
    (3, "Omeprazole 20mg", "OM-G08", 110, 260),
    (3, "ORS Electrolytes Pack", "OR-G09", 95, 180),
    (3, "Vitamin D3 60000 IU", "VD-G10", 15, 19),
    (3, "Orlistat 120mg", "OL-G11", 20, 210),
    (3, "Ginkgo Biloba 60mg", "GB-G12", 14, 210),
]

# Average daily dispensing per facility (index) and medicine.
DEMAND_PROFILES = [
    {
        "Paracetamol 650mg": 14,
        "Amoxicillin 500mg": 9,
        "Metformin 500mg": 8,
        "Insulin Glargine 100IU": 2.2,
        "Azithromycin 250mg": 2.0,
        "Atorvastatin 20mg": 4.5,
        "Salbutamol Inhaler": 2.5,
        "Omeprazole 20mg": 7,
        "ORS Electrolytes Pack": 6.5,
        "Vitamin D3 60000 IU": 3.0,
        "Orlistat 120mg": 0.25,
        "Ginkgo Biloba 60mg": 0.2,
    },
    {
        "Paracetamol 650mg": 10,
        "Amoxicillin 500mg": 4,
        "Metformin 500mg": 5,
        "Insulin Glargine 100IU": 1.0,
        "Azithromycin 250mg": 5.5,
        "Atorvastatin 20mg": 3.5,
        "Salbutamol Inhaler": 1.2,
        "Omeprazole 20mg": 4.5,
        "ORS Electrolytes Pack": 4.0,
        "Vitamin D3 60000 IU": 2.0,
        "Orlistat 120mg": 0.3,
        "Ginkgo Biloba 60mg": 0.2,
    },
    {
        "Paracetamol 650mg": 12,
        "Amoxicillin 500mg": 5,
        "Metformin 500mg": 6,
        "Insulin Glargine 100IU": 1.3,
        "Azithromycin 250mg": 3.5,
        "Atorvastatin 20mg": 4.0,
        "Salbutamol Inhaler": 1.5,
        "Omeprazole 20mg": 6.0,
        "ORS Electrolytes Pack": 4.8,
        "Vitamin D3 60000 IU": 2.5,
        "Orlistat 120mg": 0.2,
        "Ginkgo Biloba 60mg": 0.15,
    },
    {
        "Paracetamol 650mg": 7,
        "Amoxicillin 500mg": 3.5,
        "Metformin 500mg": 4.0,
        "Insulin Glargine 100IU": 0.8,
        "Azithromycin 250mg": 2.5,
        "Atorvastatin 20mg": 3.0,
        "Salbutamol Inhaler": 2.2,
        "Omeprazole 20mg": 4.0,
        "ORS Electrolytes Pack": 3.5,
        "Vitamin D3 60000 IU": 1.8,
        "Orlistat 120mg": 0.2,
        "Ginkgo Biloba 60mg": 0.15,
    },
]


def seed_database(db_path: Path | None = None, force_reset: bool = False) -> bool:
    """Populate SQLite with initial multi-shop inventory and 30-day history.

    Returns True if seeding was performed, False if data already existed.
    """
    init_db(db_path)

    with get_db(db_path) as conn:
        existing_count = conn.execute("SELECT COUNT(*) FROM facilities").fetchone()[0]
        if existing_count > 0 and not force_reset:
            return False

        if force_reset:
            conn.executescript(
                """
                DELETE FROM procurement_orders;
                DELETE FROM redistribution_orders;
                DELETE FROM stock_movements;
                DELETE FROM batches;
                DELETE FROM medicines;
                DELETE FROM facilities;
                DELETE FROM sqlite_sequence
                    WHERE name IN ('facilities', 'medicines', 'batches',
                                   'stock_movements', 'redistribution_orders',
                                   'procurement_orders');
                """
            )

        today = date.today()
        rng = random.Random(42)

        facility_ids: list[int] = []
        for row in FACILITIES_DATA:
            cur = conn.execute(
                """
                INSERT INTO facilities
                    (name, is_primary, location, distance_km, transport_hours, contact,
                     lat, lng)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            facility_ids.append(cur.lastrowid)

        med_ids: dict[str, int] = {}
        med_rates: dict[str, float] = {}
        for row in MEDICINES_DATA:
            cur = conn.execute(
                """
                INSERT INTO medicines
                    (barcode, name, generic_name, category, unit_rate, lead_time_days,
                     min_stock_level)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            med_ids[row[1]] = cur.lastrowid
            med_rates[row[1]] = row[4]

        batch_lookup: dict[tuple[int, int], int] = {}
        received_ts = (today - timedelta(days=32)).isoformat() + "T09:00:00"

        for fac_index, med_name, batch_no, qty, exp_offset in BATCH_SPECS:
            fac_id = facility_ids[fac_index]
            med_id = med_ids[med_name]
            rate = med_rates[med_name]
            exp_date = (today + timedelta(days=exp_offset)).isoformat()
            cur = conn.execute(
                """
                INSERT INTO batches
                    (facility_id, medicine_id, batch_number, quantity, expiry_date,
                     purchase_rate, received_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (fac_id, med_id, batch_no, qty, exp_date, rate, received_ts),
            )
            batch_lookup.setdefault((fac_id, med_id), cur.lastrowid)
            conn.execute(
                """
                INSERT INTO stock_movements
                    (facility_id, medicine_id, batch_id, movement_type, quantity,
                     unit_rate, notes, created_at)
                VALUES (?, ?, ?, 'IN', ?, ?, ?, ?)
                """,
                (
                    fac_id,
                    med_id,
                    cur.lastrowid,
                    qty,
                    rate,
                    f"Initial stock batch {batch_no}",
                    received_ts,
                ),
            )

        for days_ago in range(29, -1, -1):
            sale_day = today - timedelta(days=days_ago)
            for fac_index, fac_id in enumerate(facility_ids):
                for med_name, avg_daily in DEMAND_PROFILES[fac_index].items():
                    # Slight upward trend in the last 7 days for high-demand items.
                    trend_boost = 1.2 if (days_ago < 7 and avg_daily >= 6) else 1.0
                    expected = avg_daily * trend_boost
                    if expected < 1.0:
                        qty = 1 if rng.random() < expected else 0
                    else:
                        qty = max(
                            0, int(round(expected + rng.uniform(-0.35 * expected, 0.35 * expected)))
                        )
                    if qty <= 0:
                        continue
                    med_id = med_ids[med_name]
                    rate = med_rates[med_name]
                    batch_id = batch_lookup[(fac_id, med_id)]
                    ts = (
                        datetime.combine(sale_day, datetime.min.time())
                        .replace(hour=rng.randint(9, 20), minute=rng.randint(0, 59))
                        .isoformat()
                    )
                    conn.execute(
                        """
                        INSERT INTO stock_movements
                            (facility_id, medicine_id, batch_id, movement_type, quantity,
                             unit_rate, notes, created_at)
                        VALUES (?, ?, ?, 'OUT', ?, ?, 'Customer dispensing', ?)
                        """,
                        (fac_id, med_id, batch_id, qty, rate, ts),
                    )

        return True
