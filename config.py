"""Application configuration for Pharmacy_check."""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("PHARMACY_DB_PATH", str(DATA_DIR / "pharmacy.db")))

APP_NAME = "Pharmacy_check"
APP_VERSION = "2.0.0"
DESCRIPTION = "AI-powered medicine supply intelligence: stockout, expiry, redistribution and procurement."

# Display currency for simulated data (the seed catalogue is priced in INR).
CURRENCY_SYMBOL = os.environ.get("PHARMACY_CURRENCY", "\u20b9")

# Expiry thresholds (days relative to today)
EXPIRING_CRITICAL_DAYS = 30
EXPIRING_WARNING_DAYS = 90

# Stockout & replenishment thresholds
STOCKOUT_CRITICAL_DAYS = 7
STOCKOUT_WARNING_DAYS = 14
STOCKOUT_WATCH_DAYS = 30
TARGET_COVERAGE_DAYS = 21
SAFETY_STOCK_FACTOR = 4  # days of average burn held as safety stock

# Redistribution constraints
MIN_SHELF_LIFE_BUFFER_DAYS = 14
MAX_TRANSFER_DISTANCE_KM = 50.0
MAX_RECOMMENDED_TRANSFERS = 12

# Input limits (guards against oversized payloads reaching the services)
MAX_SEARCH_LENGTH = 80
MAX_TEXT_LENGTH = 120
MAX_NOTES_LENGTH = 240
MAX_BARCODE_LENGTH = 200
MAX_ORDER_QUANTITY = 100_000

# Inventory quick filters exposed by the UI/API
INVENTORY_STATUS_FILTERS = ("all", "expired", "expiring_soon", "low_stock", "healthy")

# Geographic centre used to place newly registered facilities on the network map.
NETWORK_CENTRE_LAT = 17.4120
NETWORK_CENTRE_LNG = 78.4740
