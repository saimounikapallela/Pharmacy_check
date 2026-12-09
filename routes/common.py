"""Shared route helpers for authentication, validation and error responses."""

from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3

from fastapi import HTTPException, Request

import config
from database.db import facility_exists
from services import audit


def require_facility(conn: sqlite3.Connection, facility_id: int) -> None:
    """Raise a 404 when a facility id does not exist."""
    if not facility_exists(conn, facility_id):
        raise HTTPException(status_code=404, detail=f"Facility {facility_id} was not found.")


def _digests_match(candidate: str, expected: str) -> bool:
    """Compare two secrets in constant time, including non-ASCII input."""
    return secrets.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def hash_admin_token(token: str) -> str:
    """Return a one-way digest so a cookie never carries the raw admin token."""
    material = f"{config.SESSION_COOKIE_SALT}:{token}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def admin_token_matches(token: str | None) -> bool:
    """Return True when ``token`` is the configured admin token."""
    if not config.ADMIN_TOKEN:
        return True
    if not token:
        return False
    return _digests_match(token, config.ADMIN_TOKEN)


def session_cookie_matches(cookie_value: str | None) -> bool:
    """Return True when a session cookie holds the digest of the admin token."""
    if not config.ADMIN_TOKEN or not cookie_value:
        return False
    return _digests_match(cookie_value, hash_admin_token(config.ADMIN_TOKEN))


def require_admin_access(request: Request, token: str | None) -> None:
    """Require X-Admin-Token or a signed-in session when ADMIN_TOKEN is configured.

    When ``PHARMACY_ADMIN_TOKEN`` is unset the public demo stays open and every
    check passes, so the interactive demo never returns 403.
    """
    if not config.ADMIN_TOKEN:
        return
    if admin_token_matches(token):
        return
    if session_cookie_matches(request.cookies.get(config.SESSION_COOKIE_NAME)):
        return

    audit.log_event(
        "admin_token_rejected",
        request,
        level=logging.WARNING,
        reason="missing" if not token else "invalid",
        has_session_cookie=bool(request.cookies.get(config.SESSION_COOKIE_NAME)),
    )
    raise HTTPException(
        status_code=403,
        detail="An admin token is required for this operation.",
    )
