"""Shared route helpers for consistent validation and error responses."""

import secrets
import sqlite3

from fastapi import HTTPException

import config
from database.db import facility_exists


def require_facility(conn: sqlite3.Connection, facility_id: int) -> None:
    """Raise a 404 when a facility id does not exist."""
    if not facility_exists(conn, facility_id):
        raise HTTPException(status_code=404, detail=f"Facility {facility_id} was not found.")


def require_admin_token(token: str | None) -> None:
    """Require the X-Admin-Token header when PHARMACY_ADMIN_TOKEN is configured."""
    if not config.ADMIN_TOKEN:
        return
    if not secrets.compare_digest(token or "", config.ADMIN_TOKEN):
        raise HTTPException(
            status_code=403,
            detail="An admin token is required for this operation.",
        )
