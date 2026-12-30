"""Rendering comparison results as JSON or human-readable text."""

from __future__ import annotations

import json
from typing import Any

_SECTIONS = (
    ("breaking", "BREAKING CHANGES"),
    ("non_breaking", "NON-BREAKING CHANGES"),
)


def format_json_report(result: dict[str, Any]) -> str:
    """Render the result dict as indented JSON."""
    return json.dumps(result, indent=2)


def _format_change(change: dict[str, Any]) -> str:
    """Render one change as a single bullet line."""
    line = f"  - [{change['type']}] {change['endpoint']}"
    detail = change.get("detail")
    if detail:
        line += f" — {detail}"
    message = change.get("message")
    if message:
        line += f"\n      {message}"
    return line


def format_text_report(
    result: dict[str, Any],
    old_label: str = "old",
    new_label: str = "new",
) -> str:
    """Render a plain-text report suitable for terminals and CI logs."""
    summary = result["summary"]
    lines = [
        "API contract drift report",
        f"  old: {old_label}",
        f"  new: {new_label}",
        "",
        f"Summary: {summary['breaking']} breaking, "
        f"{summary['non_breaking']} non-breaking "
        f"({summary['total']} total)",
    ]

    by_type = summary.get("by_type") or {}
    if by_type:
        lines.append("")
        lines.append("Changes by type:")
        for change_type, count in by_type.items():
            lines.append(f"  {change_type}: {count}")

    for key, title in _SECTIONS:
        changes = result.get(key) or []
        lines.append("")
        lines.append(f"{title} ({len(changes)})")
        if changes:
            lines.extend(_format_change(change) for change in changes)
        else:
            lines.append("  (none)")

    lines.append("")
    if summary["breaking"]:
        lines.append(
            "Verdict: FAIL — breaking changes detected; "
            "existing clients may break."
        )
    else:
        lines.append("Verdict: OK — no breaking changes detected.")
    return "\n".join(lines)


def render_report(
    result: dict[str, Any],
    output_format: str = "json",
    old_label: str = "old",
    new_label: str = "new",
) -> str:
    """Render ``result`` in the requested format (``json`` or ``text``)."""
    if output_format == "text":
        return format_text_report(result, old_label, new_label)
    if output_format == "json":
        return format_json_report(result)
    raise ValueError(f"unknown report format: {output_format!r}")
