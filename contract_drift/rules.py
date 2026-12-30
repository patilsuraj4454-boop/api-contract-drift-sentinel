"""Severity rules: which differences break existing clients.

The guiding principle is the usual contract-compatibility one:

* Anything a client *sends* may only get more permissive. Requiring more
  (new required fields, narrower types, fewer enum values, no longer
  accepting ``null``) is breaking; accepting more is not.
* Anything a client *receives* may only get more predictable. Removing
  fields, changing types, or starting to return ``null`` is breaking;
  adding fields is not.

A few widenings are safe in both directions and are reported as
non-breaking instead of being flagged as type/format changes.
"""

from __future__ import annotations

from typing import Any, Optional

from .models import BREAKING, NON_BREAKING

# Type changes that only widen the set of values involved.
WIDENING_TYPES = {
    ("integer", "number"),
}

# Format changes that only widen the range/precision involved.
WIDENING_FORMATS = {
    ("int32", "int64"),
    ("float", "double"),
}


def is_type_widening(old_type: Optional[str], new_type: Optional[str]) -> bool:
    """Return True for type changes that accept/return a superset."""
    return (old_type, new_type) in WIDENING_TYPES


def is_format_widening(
    old_format: Optional[str], new_format: Optional[str]
) -> bool:
    """Return True for format changes that widen range or precision."""
    return (old_format, new_format) in WIDENING_FORMATS


def nullable_change_severity(
    context: str, was_nullable: bool, is_nullable_now: bool
) -> Optional[str]:
    """Classify a nullability flip, or return None when nothing changed.

    ``context`` is ``"request"``, ``"parameter"`` (values the client
    sends) or ``"response"`` (values the client receives). Losing the
    ability to send ``null`` breaks senders; gaining ``null`` in a
    response breaks receivers that assumed a real value.
    """
    if was_nullable == is_nullable_now:
        return None
    if context == "response":
        return BREAKING if is_nullable_now else NON_BREAKING
    return NON_BREAKING if is_nullable_now else BREAKING


def enum_diff(
    old_values: Optional[list[Any]], new_values: Optional[list[Any]]
) -> tuple[list[Any], list[Any]]:
    """Return ``(removed, added)`` enum values between two schemas.

    When either side declares no enum there is nothing meaningful to
    compare (the type change, if any, is reported separately), so both
    lists come back empty.
    """
    if old_values is None or new_values is None:
        return [], []
    removed = [value for value in old_values if value not in new_values]
    added = [value for value in new_values if value not in old_values]
    return removed, added


def describe_value(value: Any) -> str:
    """Render an enum value compactly for change details."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
