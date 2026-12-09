"""Input cleaning and character allow-lists for user-supplied text.

Barcodes and batch numbers end up in SQL parameters and in printed labels, so
they are restricted to a small, known-safe character set. Free-form text keeps
its normal characters but loses control characters that could break a log line
or a CSV export.
"""

from __future__ import annotations

import re

# A barcode, or the leading code segment of a pipe-delimited QR payload.
BARCODE_PATTERN = re.compile(r"^[A-Za-z0-9|._-]+$")
# Batch numbers as printed by manufacturers and by the seed data.
BATCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]*$")

CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def strip_control_chars(value: str) -> str:
    """Remove control characters (including tabs and newlines) from text."""
    return CONTROL_CHARS.sub("", str(value or ""))


def clean_text(value: str) -> str:
    """Strip control characters and surrounding whitespace from free text."""
    return strip_control_chars(value).strip()


def validate_barcode(value: str) -> str:
    """Return a cleaned barcode or raise ValueError for unsafe characters.

    A custom QR payload looks like ``CODE|NAME|RATE|EXPIRY``. Only the leading
    code segment must match the strict pattern; the other segments are free
    text that the inventory service parses and bounds separately.
    """
    cleaned = strip_control_chars(value).strip()
    code = cleaned.split("|", 1)[0].strip()
    if not code or not BARCODE_PATTERN.match(code):
        raise ValueError("Barcode may only contain letters, digits, dot, dash, underscore or pipe.")
    return cleaned


def validate_batch_number(value: str) -> str:
    """Return a cleaned batch number or raise ValueError for unsafe characters."""
    cleaned = strip_control_chars(value).strip()
    if not BATCH_PATTERN.match(cleaned):
        raise ValueError(
            "Batch number may only contain letters, digits, dot, dash, underscore or slash."
        )
    return cleaned
