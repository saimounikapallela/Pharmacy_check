"""SQLite connection management and schema initialization."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

import config


def get_db_path() -> Path:
    """Return the active SQLite database path."""
    return Path(config.DB_PATH)


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection configured with Row factory and foreign keys."""
    target = Path(db_path) if db_path is not None else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def get_db(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a transactional SQLite connection."""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS facilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_primary INTEGER NOT NULL DEFAULT 0,
    location TEXT NOT NULL,
    distance_km REAL NOT NULL DEFAULT 0.0,
    transport_hours REAL NOT NULL DEFAULT 0.0,
    contact TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    generic_name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'General',
    unit_rate REAL NOT NULL,
    lead_time_days INTEGER NOT NULL DEFAULT 5,
    min_stock_level INTEGER NOT NULL DEFAULT 25
);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    batch_number TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    expiry_date TEXT NOT NULL,
    purchase_rate REAL NOT NULL,
    received_at TEXT NOT NULL,
    FOREIGN KEY (facility_id) REFERENCES facilities(id) ON DELETE CASCADE,
    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    batch_id INTEGER,
    movement_type TEXT NOT NULL CHECK (movement_type IN ('IN', 'OUT', 'TRANSFER_IN', 'TRANSFER_OUT')),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_rate REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (facility_id) REFERENCES facilities(id) ON DELETE CASCADE,
    FOREIGN KEY (medicine_id) REFERENCES medicines(id) ON DELETE CASCADE,
    FOREIGN KEY (batch_id) REFERENCES batches(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS redistribution_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_facility_id INTEGER NOT NULL,
    to_facility_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    batch_id INTEGER,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    status TEXT NOT NULL DEFAULT 'COMPLETED',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (from_facility_id) REFERENCES facilities(id),
    FOREIGN KEY (to_facility_id) REFERENCES facilities(id),
    FOREIGN KEY (medicine_id) REFERENCES medicines(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS procurement_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    facility_id INTEGER NOT NULL,
    medicine_id INTEGER NOT NULL,
    suggested_qty INTEGER NOT NULL CHECK (suggested_qty > 0),
    estimated_cost REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ORDERED',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (facility_id) REFERENCES facilities(id),
    FOREIGN KEY (medicine_id) REFERENCES medicines(id)
);

CREATE INDEX IF NOT EXISTS idx_batches_facility_med ON batches(facility_id, medicine_id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date);
CREATE INDEX IF NOT EXISTS idx_movements_facility_date ON stock_movements(facility_id, created_at);
CREATE INDEX IF NOT EXISTS idx_medicines_barcode ON medicines(barcode);
"""


def init_db(db_path: Path | None = None) -> None:
    """Create tables and indexes if they do not exist."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
