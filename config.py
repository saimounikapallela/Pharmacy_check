"""Application configuration for Pharmacy_check."""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("PHARMACY_DB_PATH", str(DATA_DIR / "pharmacy.db")))

# Expiry thresholds (days relative to today)
EXPIRING_CRITICAL_DAYS = 30
EXPIRING_WARNING_DAYS = 90

# Stockout & replenishment thresholds
STOCKOUT_CRITICAL_DAYS = 7
STOCKOUT_WARNING_DAYS = 14
STOCKOUT_WATCH_DAYS = 30
TARGET_COVERAGE_DAYS = 21

# Redistribution constraints
MIN_SHELF_LIFE_BUFFER_DAYS = 14
MAX_TRANSFER_DISTANCE_KM = 50.0
