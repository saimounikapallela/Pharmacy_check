"""SQLite connection management, schema initialization and lightweight migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import config

SCHEMA_VERSION = 4


def get_db_path() -> Path:
    """Return the active SQLite database path."""
    return Path(config.DB_PATH)


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection tuned for short, concurrent web requests."""
    target = Path(db_path) if db_path is not None else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    # NORMAL is durable with WAL and avoids an fsync on every commit.
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    # 16 MB page cache and in-memory temp tables keep sorts and lookups fast.
    conn.execute("PRAGMA cache_size = -16000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    return conn


@contextmanager
def get_db(db_path: Path | None = None, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a transactional SQLite connection.

    ``immediate=True`` takes the write lock up front, so stock mutations read and
    write under one lock instead of racing another request between the two.
    """
    conn = connect(db_path)
    try:
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def facility_exists(conn: sqlite3.Connection, facility_id: int) -> bool:
    """Return True when a facility id exists in the database."""
    row = conn.execute("SELECT 1 FROM facilities WHERE id = ?", (facility_id,)).fetchone()
    return row is not None


def medicine_exists(conn: sqlite3.Connection, medicine_id: int) -> bool:
    """Return True when a medicine id exists in the database."""
    row = conn.execute("SELECT 1 FROM medicines WHERE id = ?", (medicine_id,)).fetchone()
    return row is not None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS facilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_primary INTEGER NOT NULL DEFAULT 0,
    location TEXT NOT NULL,
    distance_km REAL NOT NULL DEFAULT 0.0,
    transport_hours REAL NOT NULL DEFAULT 0.0,
    contact TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL
);

CREATE TABLE IF NOT EXISTS medicines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    generic_name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'General',
    unit_rate REAL NOT NULL CHECK (unit_rate > 0),
    lead_time_days INTEGER NOT NULL DEFAULT 5 CHECK (lead_time_days >= 1),
    min_stock_level INTEGER NOT NULL DEFAULT 25 CHECK (min_stock_level >= 0)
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
    movement_type TEXT NOT NULL
        CHECK (movement_type IN ('IN', 'OUT', 'TRANSFER_IN', 'TRANSFER_OUT')),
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

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_batches_facility_med ON batches(facility_id, medicine_id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_batches_natural
    ON batches(facility_id, medicine_id, batch_number, expiry_date);
CREATE INDEX IF NOT EXISTS idx_movements_facility_date ON stock_movements(facility_id, created_at);
CREATE INDEX IF NOT EXISTS idx_movements_medicine_date ON stock_movements(medicine_id, created_at);
-- `barcode` is the medicine code column in this schema, so this index serves
-- both /api/barcode lookups and the scanner quick-pick list.
CREATE INDEX IF NOT EXISTS idx_medicines_code ON medicines(barcode);
CREATE INDEX IF NOT EXISTS idx_redistribution_created ON redistribution_orders(created_at);
CREATE INDEX IF NOT EXISTS idx_redistribution_medicine ON redistribution_orders(medicine_id);
CREATE INDEX IF NOT EXISTS idx_batches_fac_exp ON batches(facility_id, expiry_date);
CREATE INDEX IF NOT EXISTS idx_batches_medicine_expiry ON batches(medicine_id, expiry_date);
CREATE INDEX IF NOT EXISTS idx_movements_fac_med ON stock_movements(facility_id, medicine_id);
CREATE INDEX IF NOT EXISTS idx_movements_type_fac_med_date
    ON stock_movements(movement_type, facility_id, medicine_id, created_at);
CREATE INDEX IF NOT EXISTS idx_procurement_facility ON procurement_orders(facility_id, created_at);
"""


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return the column names currently present on a table."""
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply additive migrations so older databases keep working."""
    facility_columns = _column_names(conn, "facilities")
    for column in ("lat", "lng"):
        if column not in facility_columns:
            conn.execute(f"ALTER TABLE facilities ADD COLUMN {column} REAL")

    applied = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] or 0
    if applied < SCHEMA_VERSION:
        conn.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (SCHEMA_VERSION, datetime.now().isoformat(timespec="seconds")),
        )


def init_db(db_path: Path | None = None) -> None:
    """Create tables/indexes if missing and apply additive migrations."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        _apply_migrations(conn)
