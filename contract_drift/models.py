"""Data model for a single detected contract change.

The differ works with :class:`Change` objects internally, but the public
``compare()`` API returns plain dictionaries so callers can serialise the
result straight to JSON without knowing about these classes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

BREAKING = "breaking"
NON_BREAKING = "non_breaking"


@dataclass(frozen=True)
class Change:
    """One difference between the old and the new specification.

    Attributes:
        severity: ``"breaking"`` or ``"non_breaking"``.
        type: Machine-readable change kind, e.g. ``"endpoint_removed"``.
        endpoint: Human-readable endpoint, e.g. ``"GET /orders"``.
        detail: The specific field, parameter, or value involved, if any.
        message: Optional explanation aimed at a human reader.
    """

    severity: str
    type: str
    endpoint: str
    detail: str = ""
    message: str = ""

    @property
    def is_breaking(self) -> bool:
        """Return True when this change can break existing clients."""
        return self.severity == BREAKING

    def to_dict(self) -> dict[str, Any]:
        """Convert to the plain-dict shape used by the public API."""
        result: dict[str, Any] = {
            "severity": self.severity,
            "type": self.type,
            "endpoint": self.endpoint,
        }
        if self.detail:
            result["detail"] = self.detail
        if self.message:
            result["message"] = self.message
        return result


def breaking(
    change_type: str,
    endpoint: str,
    detail: str = "",
    message: str = "",
) -> Change:
    """Build a breaking :class:`Change`."""
    return Change(BREAKING, change_type, endpoint, detail, message)


def non_breaking(
    change_type: str,
    endpoint: str,
    detail: str = "",
    message: str = "",
) -> Change:
    """Build a non-breaking :class:`Change`."""
    return Change(NON_BREAKING, change_type, endpoint, detail, message)


def build_result(changes: list[Change]) -> dict[str, Any]:
    """Assemble the public result dictionary from a list of changes.

    The result keeps the historical shape (``breaking``, ``non_breaking``
    and a ``summary`` with both counts) and adds a per-type breakdown so
    CI dashboards can chart which kinds of drift happen most often.
    """
    breaking_changes = [change for change in changes if change.is_breaking]
    other_changes = [change for change in changes if not change.is_breaking]

    by_type: dict[str, int] = {}
    for change in changes:
        by_type[change.type] = by_type.get(change.type, 0) + 1

    return {
        "breaking": [change.to_dict() for change in breaking_changes],
        "non_breaking": [change.to_dict() for change in other_changes],
        "summary": {
            "breaking": len(breaking_changes),
            "non_breaking": len(other_changes),
            "total": len(changes),
            "by_type": dict(sorted(by_type.items())),
        },
    }
