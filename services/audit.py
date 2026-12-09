"""Structured security audit log.

Security-relevant events are written as one-line ``key=value`` records so they
are easy to grep in a hosting dashboard. Callers must never pass a token, a
cookie value or another secret in ``fields``; only the fact that a check failed.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import Request

logger = logging.getLogger("pharmacy_check.audit")

# Control characters would let user text forge a second log line.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_MAX_FIELD_LENGTH = 200


def client_ip(request: Request) -> str:
    """Return the best-effort client IP, honouring one reverse-proxy hop."""
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    if request.client is not None:
        return request.client.host
    return "unknown"


def _safe(value: Any) -> str:
    """Flatten a value to one log-safe token without control characters."""
    return _CONTROL_CHARS.sub("", str(value))[:_MAX_FIELD_LENGTH]


def log_event(
    event: str,
    request: Request | None = None,
    *,
    level: int = logging.INFO,
    **fields: Any,
) -> None:
    """Write one audit record. Never pass secrets in ``fields``."""
    parts = [f"event={_safe(event)}"]
    if request is not None:
        parts.append(f"ip={_safe(client_ip(request))}")
        parts.append(f"method={_safe(request.method)}")
        parts.append(f"path={_safe(request.url.path)}")
    for key, value in sorted(fields.items()):
        parts.append(f"{_safe(key)}={_safe(value)}")
    logger.log(level, " ".join(parts))
