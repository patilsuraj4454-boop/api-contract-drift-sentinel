"""Backwards-compatible entry point for the contract drift checker.

The implementation lives in the :mod:`contract_drift` package; this
module simply re-exports the original one-file API so existing imports
such as ``from drift import compare, gen_tests, load`` keep working.
"""

from contract_drift import (
    compare,
    format_json_report,
    format_text_report,
    gen_tests,
    load,
    ops,
    render_report,
    required,
    schema_props,
)

__all__ = [
    "compare",
    "format_json_report",
    "format_text_report",
    "gen_tests",
    "load",
    "ops",
    "render_report",
    "required",
    "schema_props",
]
