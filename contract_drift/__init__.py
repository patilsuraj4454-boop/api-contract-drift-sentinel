"""API contract drift checker for OpenAPI 3.x JSON specifications.

Public API:
    load(path)        -- read a spec JSON file
    compare(old, new) -- classify differences between two specs
    gen_tests(spec)   -- generate a unittest module for a spec
"""

from .differ import compare
from .loader import load, operations, ops, required, schema_props
from .report import format_json_report, format_text_report, render_report
from .testgen import gen_tests

__version__ = "1.0.0"

__all__ = [
    "compare",
    "format_json_report",
    "format_text_report",
    "gen_tests",
    "load",
    "operations",
    "ops",
    "render_report",
    "required",
    "schema_props",
]
