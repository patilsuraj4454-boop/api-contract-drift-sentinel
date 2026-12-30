"""Generate regression tests from an OpenAPI specification.

The generated file is a self-contained ``unittest`` module (standard
library only) with one test per operation. Each test calls the endpoint
and asserts the returned status code is one the spec declares. Path
parameters are filled with sample values derived from their schemas,
required query parameters are appended, a sample JSON body is sent for
operations that declare one, and an ``Authorization`` header is added
when the ``API_AUTH_TOKEN`` environment variable is set.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from . import loader

# Sample values for well-known string formats.
FORMAT_SAMPLES = {
    "uuid": "00000000-0000-4000-8000-000000000000",
    "date": "2026-01-01",
    "date-time": "2026-01-01T00:00:00Z",
    "email": "user@example.com",
    "uri": "https://example.com",
    "hostname": "example.com",
    "ipv4": "127.0.0.1",
}


def sample_value(spec: dict[str, Any], schema: dict[str, Any]) -> Any:
    """Build a plausible sample value for a schema.

    Enum schemas use their first declared value, formatted strings use a
    canonical example for the format, and objects include every declared
    property so required fields are always present.
    """
    schema = loader.resolve_ref(spec, schema)
    enum = loader.enum_values(schema)
    if enum:
        return enum[0]

    schema_type = loader.schema_type(schema)
    if schema_type == "integer":
        return 1
    if schema_type == "number":
        return 1.0
    if schema_type == "boolean":
        return True
    if schema_type == "array":
        items = schema.get("items")
        if isinstance(items, dict):
            return [sample_value(spec, items)]
        return []
    if schema_type == "object" or schema.get("properties"):
        return {
            name: sample_value(spec, property_schema)
            for name, property_schema in loader.schema_properties(
                spec, schema
            ).items()
        }
    # Strings (and anything undeclared) fall back to a format sample.
    return FORMAT_SAMPLES.get(schema.get("format"), "sample")


def substitute_path(
    spec: dict[str, Any], path: str, operation: dict[str, Any]
) -> str:
    """Replace ``{placeholder}`` segments with sample parameter values."""
    parameters = loader.parameter_map(spec, operation)

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        parameter = parameters.get((name, "path"), {})
        schema = loader.parameter_schema(spec, parameter)
        value = sample_value(spec, schema) if schema else "1"
        return quote(str(value), safe="")

    return re.sub(r"\{([^}]+)\}", replace, path)


def _test_name(method: str, path: str, used: set[str]) -> str:
    """Derive a unique, valid test method name for an operation."""
    slug = re.sub(r"[^a-z0-9]+", "_", f"{method}_{path}".lower()).strip("_")
    name = f"test_{slug}"
    suffix = 2
    while name in used:
        name = f"test_{slug}_{suffix}"
        suffix += 1
    used.add(name)
    return name


def _required_query_params(
    spec: dict[str, Any], operation: dict[str, Any]
) -> dict[str, str]:
    """Sample values for the required query parameters of an operation."""
    query: dict[str, str] = {}
    for (name, location), parameter in loader.parameter_map(
        spec, operation
    ).items():
        if location == "query" and parameter.get("required") is True:
            schema = loader.parameter_schema(spec, parameter)
            query[name] = str(sample_value(spec, schema))
    return query


def _operation_test_lines(
    spec: dict[str, Any],
    method: str,
    path: str,
    operation: dict[str, Any],
    used_names: set[str],
) -> list[str]:
    """Render the generated test method for one operation."""
    name = _test_name(method, path, used_names)
    concrete_path = substitute_path(spec, path, operation)
    query = _required_query_params(spec, operation)
    status_codes = sorted((operation.get("responses") or {}).keys())
    status_codes = [code for code in status_codes if code.isdigit()]
    if not status_codes:
        status_codes = ["200"]

    lines = [
        f"    def {name}(self):",
        f'        """{method} {path} returns a documented status."""',
        f"        url = BASE_URL + {concrete_path!r}",
    ]
    if query:
        lines.append(f"        url += '?' + urllib.parse.urlencode({query!r})")

    body_schema = loader.request_schema(spec, operation)
    if body_schema:
        sample_body = sample_value(spec, body_schema)
        lines.append(f"        payload = {sample_body!r}")
        lines.append("        data = json.dumps(payload).encode('utf-8')")
    else:
        lines.append("        data = None")

    lines.extend(
        [
            "        request = urllib.request.Request(",
            f"            url, data=data, method={method!r}",
            "        )",
            "        request.add_header('Accept', 'application/json')",
            "        if data is not None:",
            "            request.add_header('Content-Type', 'application/json')",
            "        if AUTH_TOKEN:",
            "            request.add_header(",
            "                'Authorization', f'Bearer {AUTH_TOKEN}'",
            "            )",
            "        try:",
            "            with urllib.request.urlopen(request) as response:",
            "                status = response.status",
            "        except urllib.error.HTTPError as error:",
            "            status = error.code",
            f"        self.assertIn(str(status), {status_codes!r})",
            "",
        ]
    )
    return lines


_HEADER = '''"""Generated API contract regression tests.

Regenerate with: python3 main.py OLD.json NEW.json --tests generated_tests.py
Point them at a running server with API_BASE_URL, and set API_AUTH_TOKEN
if the API expects a bearer token.
"""

import json
import os
import unittest
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = os.environ.get("API_BASE_URL", "http://localhost:8000")
# Placeholder: export API_AUTH_TOKEN to send an Authorization header.
AUTH_TOKEN = os.environ.get("API_AUTH_TOKEN", "")


class TestAPIContract(unittest.TestCase):
    """One smoke test per operation declared in the specification."""

'''

_FOOTER = '''

if __name__ == "__main__":
    unittest.main()
'''


def gen_tests(spec: dict[str, Any]) -> str:
    """Generate a ``unittest`` module covering every operation in ``spec``."""
    lines: list[str] = []
    used_names: set[str] = set()
    for (method, path), operation in sorted(loader.operations(spec).items()):
        lines.extend(
            _operation_test_lines(spec, method, path, operation, used_names)
        )
    if not lines:
        lines = [
            "    def test_no_operations_declared(self):",
            "        self.skipTest('specification declares no operations')",
            "",
        ]
    return _HEADER + "\n".join(lines) + _FOOTER
