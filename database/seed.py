"""Realistic multi-facility seed data for Pharmacy_check."""

from datetime import date, datetime, timedelta
from pathlib import Path
import random

from database.db import get_db, init_db


FACILITIES_DATA = [
    ("MedCare Central Pharmacy", 1, "Main Market Road, Block A", 0.0, 0.0, "+91-98100-11220"),
    ("CityHealth Medical Store", 0, "East Wing Avenue, Sector 4", 4.2, 0.5, "+91-98100-22331"),
    ("Apollo Care Depot", 0, "North Civic Hospital Lane", 8.5, 1.0, "+91-98100-33442"),
    ("GreenCross Community Pharmacy", 0, "South Station Square", 14.0, 1.5, "+91-98100-44553"),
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
                """
            )

        today = date.today()
        rng = random.Random(42)

        facility_ids: dict[str, int] = {}
        for row in FACILITIES_DATA:
            cur = conn.execute(
                """
                INSERT INTO facilities (name, is_primary, location, distance_km, transport_hours, contact)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            facility_ids[row[0]] = cur.lastrowid

        med_ids: dict[str, int] = {}
        med_rates: dict[str, float] = {}
        for row in MEDICINES_DATA:
            cur = conn.execute(
                """
                INSERT INTO medicines (barcode, name, generic_name, category, unit_rate, lead_time_days, min_stock_level)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            med_ids[row[1]] = cur.lastrowid
            med_rates[row[1]] = row[4]

        f_central = facility_ids["MedCare Central Pharmacy"]
        f_city = facility_ids["CityHealth Medical Store"]
        f_apollo = facility_ids["Apollo Care Depot"]
        f_green = facility_ids["GreenCross Community Pharmacy"]

        # Deliberate inventory scenarios across the 4 facilities:
        # (facility_id, med_name, batch_no, qty, expiry_offset_days)
        batch_specs = [
            # MedCare Central Pharmacy (Primary Shop)
            (f_central, "Paracetamol 650mg", "PC-2401", 35, 18),      # Critical expiring soon (FEFO priority)
            (f_central, "Paracetamol 650mg", "PC-2409", 140, 210),    # Healthy batch
            (f_central, "Amoxicillin 500mg", "AM-2402", 16, 120),     # Low stock -> imminent stockout!
            (f_central, "Amoxicillin 500mg", "AM-OLD1", 10, -5),      # Expired batch!
            (f_central, "Metformin 500mg", "MF-2403", 28, 160),       # Low cover vs high burn
            (f_central, "Insulin Glargine 100IU", "IG-2401", 4, 95),  # Very low critical stock!
            (f_central, "Azithromycin 250mg", "AZ-2401", 85, 22),     # Expiring soon surplus -> redistribute!
            (f_central, "Atorvastatin 20mg", "AT-2405", 90, 190),
            (f_central, "Salbutamol Inhaler", "SB-2404", 12, 48),     # Warning expiry + lowish stock
            (f_central, "Omeprazole 20mg", "OM-2407", 150, 240),
            (f_central, "ORS Electrolytes Pack", "OR-2408", 42, 15),  # Expiring soon + fast mover
            (f_central, "Vitamin D3 60000 IU", "VD-2402", 65, 300),
            (f_central, "Orlistat 120mg", "OL-2311", 58, 52),         # Least bought & overstocked!
            (f_central, "Ginkgo Biloba 60mg", "GB-2309", 72, 26),     # Least bought & expiring soon!

            # CityHealth Medical Store
            (f_city, "Paracetamol 650mg", "PC-C01", 220, 260),
            (f_city, "Amoxicillin 500mg", "AM-C02", 180, 185),        # Surplus! Can help MedCare Central
            (f_city, "Metformin 500mg", "MF-C03", 190, 200),          # Surplus!
            (f_city, "Insulin Glargine 100IU", "IG-C04", 32, 140),    # Surplus!
            (f_city, "Azithromycin 250mg", "AZ-C01", 6, 150),         # Low stock -> can receive Azithromycin!
            (f_city, "Atorvastatin 20mg", "AT-C02", 70, 210),
            (f_city, "Salbutamol Inhaler", "SB-C03", 45, 195),        # Surplus!
            (f_city, "Omeprazole 20mg", "OM-C04", 95, 220),
            (f_city, "ORS Electrolytes Pack", "OR-C05", 130, 175),
            (f_city, "Vitamin D3 60000 IU", "VD-C06", 40, 240),
            (f_city, "Orlistat 120mg", "OL-C07", 24, 180),
            (f_city, "Ginkgo Biloba 60mg", "GB-C08", 18, 190),

            # Apollo Care Depot
            (f_apollo, "Paracetamol 650mg", "PC-A01", 310, 300),
            (f_apollo, "Amoxicillin 500mg", "AM-A02", 145, 210),
            (f_apollo, "Metformin 500mg", "MF-A03", 40, 24),          # Near expiry
            (f_apollo, "Insulin Glargine 100IU", "IG-A04", 26, 160),
            (f_apollo, "Azithromycin 250mg", "AZ-A05", 12, 170),
            (f_apollo, "Atorvastatin 20mg", "AT-A06", 15, 210),       # Low
            (f_apollo, "Salbutamol Inhaler", "SB-A07", 38, 220),
            (f_apollo, "Omeprazole 20mg", "OM-A08", 180, 270),
            (f_apollo, "ORS Electrolytes Pack", "OR-A09", 18, 140),
            (f_apollo, "Vitamin D3 60000 IU", "VD-A10", 90, 280),
            (f_apollo, "Orlistat 120mg", "OL-A11", 12, 200),
            (f_apollo, "Ginkgo Biloba 60mg", "GB-A12", 8, 160),

            # GreenCross Community Pharmacy
            (f_green, "Paracetamol 650mg", "PC-G01", 45, 190),
            (f_green, "Amoxicillin 500mg", "AM-G02", 95, 175),
            (f_green, "Metformin 500mg", "MF-G03", 120, 250),
            (f_green, "Insulin Glargine 100IU", "IG-G04", 18, 150),
            (f_green, "Azithromycin 250mg", "AZ-G05", 64, 190),
            (f_green, "Atorvastatin 20mg", "AT-G06", 140, 230),
            (f_green, "Salbutamol Inhaler", "SB-G07", 5, 160),        # Very low
            (f_green, "Omeprazole 20mg", "OM-G08", 110, 260),
            (f_green, "ORS Electrolytes Pack", "OR-G09", 95, 180),
            (f_green, "Vitamin D3 60000 IU", "VD-G10", 15, 19),       # Expiring soon
            (f_green, "Orlistat 120mg", "OL-G11", 20, 210),
            (f_green, "Ginkgo Biloba 60mg", "GB-G12", 14, 210),
        ]

        batch_lookup: dict[tuple[int, int], int] = {}
        received_ts = (today - timedelta(days=32)).isoformat() + "T09:00:00"

        for fac_id, med_name, batch_no, qty, exp_offset in batch_specs:
            med_id = med_ids[med_name]
            rate = med_rates[med_name]
            exp_date = (today + timedelta(days=exp_offset)).isoformat()
            cur = conn.execute(
                """
                INSERT INTO batches (facility_id, medicine_id, batch_number, quantity, expiry_date, purchase_rate, received_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (fac_id, med_id, batch_no, qty, exp_date, rate, received_ts),
            )
            batch_lookup.setdefault((fac_id, med_id), cur.lastrowid)
            conn.execute(
                """
                INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
                VALUES (?, ?, ?, 'IN', ?, ?, ?, ?)
                """,
                (fac_id, med_id, cur.lastrowid, qty + 30, rate, f"Initial stock batch {batch_no}", received_ts),
            )

        # Daily average sales profile per (facility, medicine) over the last 30 days
        # High demand vs moderate vs low/least-bought
        demand_profiles = {
            f_central: {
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
                "Orlistat 120mg": 0.25,       # Least bought
                "Ginkgo Biloba 60mg": 0.2,   # Least bought
            },
            f_city: {
                "Paracetamol 650mg": 10,
                "Amoxicillin 500mg": 4,
                "Metformin 500mg": 5,
                "Insulin Glargine 100IU": 1.0,
                "Azithromycin 250mg": 5.5,    # High demand here -> good match for Central's near-expiry surplus!
                "Atorvastatin 20mg": 3.5,
                "Salbutamol Inhaler": 1.2,
                "Omeprazole 20mg": 4.5,
                "ORS Electrolytes Pack": 4.0,
                "Vitamin D3 60000 IU": 2.0,
                "Orlistat 120mg": 0.3,
                "Ginkgo Biloba 60mg": 0.2,
            },
            f_apollo: {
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
            f_green: {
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
        }

        for days_ago in range(29, -1, -1):
            sale_day = today - timedelta(days=days_ago)
            for fac_id, med_map in demand_profiles.items():
                for med_name, avg_daily in med_map.items():
                    # Slight upward trend in last 7 days for high-demand items to make predictions realistic
                    trend_boost = 1.2 if (days_ago < 7 and avg_daily >= 6) else 1.0
                    expected = avg_daily * trend_boost
                    if expected < 1.0:
                        qty = 1 if rng.random() < expected else 0
                    else:
                        qty = max(0, int(round(expected + rng.uniform(-0.35 * expected, 0.35 * expected))))
                    if qty <= 0:
                        continue
                    med_id = med_ids[med_name]
                    rate = med_rates[med_name]
                    batch_id = batch_lookup[(fac_id, med_id)]
                    ts = datetime.combine(sale_day, datetime.min.time()).replace(
                        hour=rng.randint(9, 20), minute=rng.randint(0, 59)
                    ).isoformat()
                    conn.execute(
                        """
                        INSERT INTO stock_movements (facility_id, medicine_id, batch_id, movement_type, quantity, unit_rate, notes, created_at)
                        VALUES (?, ?, ?, 'OUT', ?, ?, 'Customer dispensing', ?)
                        """,
                        (fac_id, med_id, batch_id, qty, rate, ts),
                    )

        return True
