"""Admin session login for the browser UI.

The browser exchanges the admin token for an ``HttpOnly`` cookie once, so the
single-page app never keeps a secret in ``sessionStorage``. API clients keep
using the ``X-Admin-Token`` header on each write.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

import config
from routes.common import admin_token_matches, hash_admin_token
from services import audit
from services.validation import strip_control_chars

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

MAX_TOKEN_LENGTH = 512


class SessionLoginRequest(BaseModel):
    """Admin token supplied by the operator, never echoed back."""

    token: str = Field(default="", max_length=MAX_TOKEN_LENGTH)

    @field_validator("token")
    @classmethod
    def _clean_token(cls, value: str) -> str:
        return strip_control_chars(value).strip()


@router.post("/session")
def create_session(
    payload: SessionLoginRequest,
    request: Request,
    response: Response,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Validate the admin token and set an HttpOnly, SameSite=Strict cookie.

    With no ``PHARMACY_ADMIN_TOKEN`` configured the demo needs no login and this
    endpoint reports that authentication is optional.
    """
    if not config.ADMIN_TOKEN:
        return {
            "status": "ok",
            "auth_required": False,
            "authenticated": True,
            "message": "This deployment does not require an admin token.",
        }

    supplied = payload.token or (x_admin_token or "")
    if not admin_token_matches(supplied):
        audit.log_event(
            "session_login_rejected",
            request,
            level=logging.WARNING,
            reason="missing" if not supplied else "invalid",
        )
        raise HTTPException(
            status_code=403,
            detail="An admin token is required for this operation.",
        )

    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    secure_cookie = request.url.scheme == "https" or forwarded_proto == "https"
    response.set_cookie(
        key=config.SESSION_COOKIE_NAME,
        value=hash_admin_token(config.ADMIN_TOKEN),
        max_age=config.SESSION_COOKIE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="strict",
        path="/",
        secure=secure_cookie,
    )
    audit.log_event("session_login", request)
    return {
        "status": "ok",
        "auth_required": True,
        "authenticated": True,
        "expires_in": config.SESSION_COOKIE_MAX_AGE_SECONDS,
    }
