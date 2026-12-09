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

# Operational security settings (safe defaults; override per deployment)
ENABLE_API_DOCS = os.environ.get("PHARMACY_ENABLE_DOCS", "").strip().lower() in {"1", "true", "yes"}
DEMO_RESET_TOKEN = os.environ.get("PHARMACY_DEMO_RESET_TOKEN", "").strip()
ADMIN_TOKEN = os.environ.get("PHARMACY_ADMIN_TOKEN", "").strip()
RATE_LIMIT_WRITE_PER_MINUTE = int(os.environ.get("PHARMACY_WRITE_RATE_LIMIT", "60"))

# Page size bounds for list endpoints (inventory and stockout intelligence).
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500

# Demand model weights (7-day velocity is weighted higher than the 30-day average)
DEMAND_WEIGHT_7D = 0.6
DEMAND_WEIGHT_30D = 0.4

# Without dispensing history, cover is reported with this sentinel day count.
NO_DEMAND_DAYS_SENTINEL = 999
# Stockout dates further out than this horizon are not shown as a real date.
MAX_STOCKOUT_PROJECTION_DAYS = 365

# Inventory quick filters exposed by the UI/API
INVENTORY_STATUS_FILTERS = ("all", "expired", "expiring_soon", "low_stock", "healthy")

# Geographic centre used to place newly registered facilities on the network map.
NETWORK_CENTRE_LAT = 17.4120
NETWORK_CENTRE_LNG = 78.4740
