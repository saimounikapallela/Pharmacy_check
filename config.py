"""Application configuration for Pharmacy_check."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("PHARMACY_DB_PATH", str(DATA_DIR / "pharmacy.db")))

APP_NAME = "Pharmacy_check"
APP_VERSION = "2.0.0"
DESCRIPTION = (
    "AI-powered medicine supply intelligence: stockout, expiry, redistribution and procurement."
)

# Display currency for simulated data (the seed catalogue is priced in INR).
CURRENCY_SYMBOL = os.environ.get("PHARMACY_CURRENCY", "\u20b9")

# Expiry thresholds (days relative to today)
EXPIRING_CRITICAL_DAYS = 30
EXPIRING_WARNING_DAYS = 90

# Stockout risk bands, expressed as days of cover left.
RISK_CRITICAL_DAYS = 7
RISK_WARNING_DAYS = 14
RISK_WATCH_DAYS = 30

# Risk score bounds (0-100) and the floors used by the formula.
RISK_SCORE_MAX = 100
# A SKU at or below its minimum level is never scored below this floor.
RISK_MIN_STOCK_FLOOR = 65
RISK_NO_DEMAND_SCORE = 5
RISK_NO_DEMAND_LOW_STOCK_SCORE = 25

# Demand tiers, expressed as units dispensed per day.
DEMAND_TIER_HIGH_UNITS_PER_DAY = 4.0
DEMAND_TIER_MODERATE_UNITS_PER_DAY = 1.5

# Procurement: cover the lead time plus this many days, and hold safety stock.
PROCUREMENT_TARGET_COVER_DAYS = 21
SAFETY_STOCK_FACTOR = 4  # days of average burn held as safety stock

# Redistribution constraints
REDISTRIBUTION_SHELF_BUFFER_DAYS = 14
REDISTRIBUTION_SAFETY_DAYS = 10
REDISTRIBUTION_NEAR_EXPIRY_BUFFER_DAYS = 15
REDISTRIBUTION_MIN_OFFER_UNITS = 4
REDISTRIBUTION_MIN_TRANSFER_UNITS = 5
REDISTRIBUTION_URGENCY_LEAD_BUFFER_DAYS = 7
MAX_TRANSFER_DISTANCE_KM = 50.0
MAX_RECOMMENDED_TRANSFERS = 12

# Input limits (guards against oversized payloads reaching the services)
MAX_SEARCH_LENGTH = 80
MAX_TEXT_LENGTH = 120
MAX_NOTES_LENGTH = 240
MAX_BARCODE_LENGTH = 200
MAX_BATCH_NUMBER_LENGTH = 64
MAX_ORDER_QUANTITY = 100_000


def _optional_secret(name: str) -> str | None:
    """Return an environment secret, or None when it is unset or empty.

    Unset means "no token required" so the public demo stays interactive.
    """
    raw = os.environ.get(name, "").strip()
    return raw or None


def _normalise_host(host: str) -> str:
    """Turn a leading-dot host such as ``.onrender.com`` into ``*.onrender.com``.

    TrustedHostMiddleware only treats ``*`` and ``*.domain`` entries as wildcards,
    so a bare leading dot would reject every real host name.
    """
    return f"*{host}" if host.startswith(".") else host


def _allowed_hosts() -> list[str]:
    """Return the hosts TrustedHostMiddleware accepts.

    An explicit ``ALLOWED_HOSTS`` list always wins. Without it the host check
    stays open for local demos and locks down automatically in production
    (``PHARMACY_ENV=production`` or a Render deployment).
    """
    raw = os.environ.get("ALLOWED_HOSTS", "").strip()
    if raw:
        hosts = [host.strip() for host in raw.split(",") if host.strip()]
        if hosts:
            return [_normalise_host(host) for host in hosts]
    production = os.environ.get("PHARMACY_ENV", "").strip().lower() in {
        "prod",
        "production",
    } or bool(os.environ.get("RENDER"))
    if production:
        return ["localhost", "127.0.0.1", "*.onrender.com"]
    return ["*"]


# Operational security settings (safe defaults; override per deployment)
ENABLE_API_DOCS = os.environ.get("PHARMACY_ENABLE_DOCS", "").strip().lower() in {"1", "true", "yes"}
DEMO_RESET_TOKEN = _optional_secret("PHARMACY_DEMO_RESET_TOKEN")
ADMIN_TOKEN = _optional_secret("PHARMACY_ADMIN_TOKEN")
RATE_LIMIT_WRITE_PER_MINUTE = int(os.environ.get("PHARMACY_WRITE_RATE_LIMIT", "60"))
ALLOWED_HOSTS = _allowed_hosts()

# Browser session cookie: HttpOnly, SameSite=Strict and hashed, never the token.
SESSION_COOKIE_NAME = "pharmacy_admin_session"
SESSION_COOKIE_SALT = "pharmacy_check_session_v1"
SESSION_COOKIE_MAX_AGE_SECONDS = 8 * 60 * 60

# Seconds that expensive analytics payloads stay in the in-process cache.
# Any successful write invalidates the cache immediately.
ANALYTICS_CACHE_TTL_SECONDS = 5.0

# Page size bounds for list endpoints (inventory and stockout intelligence).
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 500

# Burn model weights: the 7-day velocity reacts faster than the 30-day average.
BURN_WEIGHT_7D = 0.6
BURN_WEIGHT_30D = 0.4

# Without dispensing history, cover is reported with this sentinel day count.
NO_DEMAND_DAYS_SENTINEL = 999
# Stockout dates further out than this horizon are not shown as a real date.
MAX_STOCKOUT_PROJECTION_DAYS = 365

# Inventory quick filters exposed by the UI/API
INVENTORY_STATUS_FILTERS = ("all", "expired", "expiring_soon", "low_stock", "healthy")

# Geographic centre used to place newly registered facilities on the network map.
NETWORK_CENTRE_LAT = 17.4120
NETWORK_CENTRE_LNG = 78.4740
