"""Loading OpenAPI documents and navigating their structure.

This module knows how an OpenAPI 3.x JSON document is laid out: where the
operations live, how request/response bodies point at schemas, and how
local ``$ref`` pointers (``#/components/schemas/Order`` and friends) are
resolved. The differ builds on these helpers instead of poking at raw
dictionaries itself.
"""

from __future__ import annotations

import json
from typing import Any, Optional

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}

# Media types we know how to read a schema from, in preference order.
JSON_MEDIA_TYPES = ("application/json", "application/*+json", "*/*")

Spec = dict[str, Any]
OperationKey = tuple[str, str]  # (METHOD, path)


def load(path: str) -> Spec:
    """Load an OpenAPI JSON document from ``path``.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If the file is not valid JSON or not a JSON object.
    """
    with open(path, encoding="utf-8") as handle:
        try:
            document = json.load(handle)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path} is not valid JSON: {error}") from error
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a JSON object at the top level")
    return document


def operations(spec: Spec) -> dict[OperationKey, dict[str, Any]]:
    """Return every operation in the spec keyed by ``(METHOD, path)``.

    Parameters declared at the path-item level apply to all operations on
    that path, so they are merged into each operation (operation-level
    parameters win when both declare the same name and location).
    """
    found: dict[OperationKey, dict[str, Any]] = {}
    paths = spec.get("paths") or {}
    if not isinstance(paths, dict):
        return found
    for path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        path_item = resolve_ref(spec, path_item)
        shared_parameters = path_item.get("parameters") or []
        for method, operation in path_item.items():
            if method.lower() not in HTTP_METHODS:
                continue
            operation = resolve_ref(spec, operation or {})
            merged = dict(operation)
            merged["parameters"] = _merge_parameters(
                shared_parameters, operation.get("parameters") or []
            )
            found[(method.upper(), path)] = merged
    return found


# Historical short name, kept for backwards compatibility.
ops = operations


def _merge_parameters(
    shared: list[Any], own: list[Any]
) -> list[dict[str, Any]]:
    """Merge path-level and operation-level parameter lists."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for parameter in list(shared) + list(own):
        if isinstance(parameter, dict) and "name" in parameter:
            key = (parameter["name"], parameter.get("in", "query"))
            merged[key] = parameter
    return list(merged.values())


def resolve_ref(
    spec: Optional[Spec],
    node: Any,
    _seen: Optional[frozenset[str]] = None,
) -> dict[str, Any]:
    """Resolve a local ``$ref`` pointer to the object it references.

    Only document-local references (``#/components/schemas/Order``) are
    followed; external file or URL references are returned unresolved.
    Sibling keys next to ``$ref`` (allowed in OpenAPI 3.1) override the
    referenced object. Reference cycles resolve to an empty dict instead
    of recursing forever.
    """
    if not isinstance(node, dict):
        return {}
    reference = node.get("$ref")
    if not reference or not isinstance(reference, str):
        return node
    if spec is None or not reference.startswith("#/"):
        return node

    seen = _seen or frozenset()
    if reference in seen:
        return {}

    target: Any = spec
    for raw_part in reference[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, dict) or part not in target:
            return node
        target = target[part]
    if not isinstance(target, dict):
        return node

    resolved = resolve_ref(spec, target, seen | {reference})
    siblings = {key: value for key, value in node.items() if key != "$ref"}
    if siblings:
        resolved = {**resolved, **siblings}
    return resolved


def _schema_from_content(
    spec: Optional[Spec], content: Any
) -> dict[str, Any]:
    """Pick the JSON schema out of a ``content`` map, if present."""
    if not isinstance(content, dict):
        return {}
    for media_type in JSON_MEDIA_TYPES:
        entry = content.get(media_type)
        if isinstance(entry, dict) and isinstance(entry.get("schema"), dict):
            return resolve_ref(spec, entry["schema"])
    # Fall back to the first media type that carries a schema at all.
    for entry in content.values():
        if isinstance(entry, dict) and isinstance(entry.get("schema"), dict):
            return resolve_ref(spec, entry["schema"])
    return {}


def request_body(
    spec: Optional[Spec], operation: dict[str, Any]
) -> dict[str, Any]:
    """Return the resolved ``requestBody`` object, or ``{}`` if absent."""
    body = operation.get("requestBody")
    if not isinstance(body, dict):
        return {}
    return resolve_ref(spec, body)


def request_schema(
    spec: Optional[Spec], operation: dict[str, Any]
) -> dict[str, Any]:
    """Return the JSON schema of the request body, or ``{}`` if absent."""
    body = request_body(spec, operation)
    return _schema_from_content(spec, body.get("content"))


def response_schema(
    spec: Optional[Spec], operation: dict[str, Any], status_code: str
) -> dict[str, Any]:
    """Return the JSON schema of one response, or ``{}`` if absent."""
    responses = operation.get("responses") or {}
    response = responses.get(status_code)
    if not isinstance(response, dict):
        return {}
    response = resolve_ref(spec, response)
    return _schema_from_content(spec, response.get("content"))


def schema_properties(
    spec: Optional[Spec], schema: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    """Return the properties of an object schema.

    ``allOf`` composition is flattened: properties from every branch are
    merged, with later branches winning on name clashes. Each property
    schema is ``$ref``-resolved against ``spec``.
    """
    schema = resolve_ref(spec, schema)
    properties: dict[str, dict[str, Any]] = {}
    for branch in schema.get("allOf") or []:
        if isinstance(branch, dict):
            properties.update(schema_properties(spec, branch))
    own = schema.get("properties")
    if isinstance(own, dict):
        for name, property_schema in own.items():
            if isinstance(property_schema, dict):
                properties[name] = resolve_ref(spec, property_schema)
    return properties


def required_fields(
    spec: Optional[Spec], schema: dict[str, Any]
) -> set[str]:
    """Return the set of required property names for an object schema."""
    schema = resolve_ref(spec, schema)
    required: set[str] = set()
    for branch in schema.get("allOf") or []:
        if isinstance(branch, dict):
            required |= required_fields(spec, branch)
    own = schema.get("required")
    if isinstance(own, list):
        required |= {name for name in own if isinstance(name, str)}
    return required


def schema_type(schema: dict[str, Any]) -> Optional[str]:
    """Return the primary (non-null) type of a schema, if declared.

    OpenAPI 3.1 allows ``"type": ["string", "null"]``; the first
    non-``"null"`` entry is the effective type.
    """
    declared = schema.get("type")
    if isinstance(declared, str):
        return declared
    if isinstance(declared, list):
        for entry in declared:
            if isinstance(entry, str) and entry != "null":
                return entry
    return None


def is_nullable(schema: dict[str, Any]) -> bool:
    """Return True when the schema explicitly allows ``null`` values."""
    if schema.get("nullable") is True:
        return True
    declared = schema.get("type")
    return isinstance(declared, list) and "null" in declared


def enum_values(schema: dict[str, Any]) -> Optional[list[Any]]:
    """Return the declared enum values, or None when there is no enum."""
    values = schema.get("enum")
    if isinstance(values, list):
        return values
    return None


def parameter_map(
    spec: Optional[Spec], operation: dict[str, Any]
) -> dict[tuple[str, str], dict[str, Any]]:
    """Return parameters keyed by ``(name, location)``, refs resolved."""
    parameters: dict[tuple[str, str], dict[str, Any]] = {}
    for parameter in operation.get("parameters") or []:
        if not isinstance(parameter, dict):
            continue
        parameter = resolve_ref(spec, parameter)
        name = parameter.get("name")
        if isinstance(name, str):
            parameters[(name, parameter.get("in", "query"))] = parameter
    return parameters


def parameter_schema(
    spec: Optional[Spec], parameter: dict[str, Any]
) -> dict[str, Any]:
    """Return the schema declared for a parameter, or ``{}``."""
    schema = parameter.get("schema")
    if isinstance(schema, dict):
        return resolve_ref(spec, schema)
    return {}


# --- Backwards-compatible helpers (original one-file API) -------------------


def schema_props(operation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Request-body properties of an operation, without ref resolution."""
    return schema_properties(None, request_schema(None, operation))


def required(operation: dict[str, Any]) -> set[str]:
    """Required request-body fields of an operation."""
    return required_fields(None, request_schema(None, operation))
