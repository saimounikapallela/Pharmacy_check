"""Shared route helpers for consistent validation and error responses."""

import sqlite3

from fastapi import HTTPException

from database.db import facility_exists


def require_facility(conn: sqlite3.Connection, facility_id: int) -> None:
    """Raise a 404 when a facility id does not exist."""
    if not facility_exists(conn, facility_id):
        raise HTTPException(status_code=404, detail=f"Facility {facility_id} was not found.")
