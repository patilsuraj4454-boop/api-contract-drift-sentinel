"""The differ: walk two specifications and collect every change.

``compare(old, new)`` is the heart of the tool. It matches operations by
``(method, path)`` and, for operations present in both specs, compares
parameters, the request body schema, and each response schema field by
field. Nested objects and arrays of objects are followed recursively, so
a renamed field three levels down is still caught. Severity decisions
live in :mod:`contract_drift.rules`.
"""

from __future__ import annotations

from typing import Any

from . import loader, rules
from .models import Change, breaking, build_result, non_breaking

# Guard against pathological nesting / self-referential schemas.
MAX_DEPTH = 12


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Compare two OpenAPI documents and classify every difference.

    Returns a dict with ``breaking`` and ``non_breaking`` lists of change
    dicts (each with ``severity``, ``type``, ``endpoint`` and, where
    relevant, ``detail``/``message``) plus a ``summary`` containing both
    counts, the total, and a ``by_type`` breakdown.
    """
    old_operations = loader.operations(old)
    new_operations = loader.operations(new)
    changes: list[Change] = []

    for key in sorted(old_operations.keys() - new_operations.keys()):
        endpoint = _endpoint_name(key)
        changes.append(
            breaking(
                "endpoint_removed",
                endpoint,
                message="Clients calling this endpoint will now fail.",
            )
        )
    for key in sorted(new_operations.keys() - old_operations.keys()):
        endpoint = _endpoint_name(key)
        changes.append(
            non_breaking(
                "endpoint_added",
                endpoint,
                message="New endpoint; existing clients are unaffected.",
            )
        )
    for key in sorted(old_operations.keys() & new_operations.keys()):
        _diff_operation(
            old,
            new,
            _endpoint_name(key),
            old_operations[key],
            new_operations[key],
            changes,
        )

    return build_result(changes)


def _endpoint_name(key: loader.OperationKey) -> str:
    """Render an operation key as ``"GET /orders"``."""
    method, path = key
    return f"{method} {path}"


def _diff_operation(
    old_spec: dict[str, Any],
    new_spec: dict[str, Any],
    endpoint: str,
    old_operation: dict[str, Any],
    new_operation: dict[str, Any],
    changes: list[Change],
) -> None:
    """Compare one operation that exists in both specifications."""
    _diff_deprecation(
        endpoint,
        old_operation,
        new_operation,
        changes,
        change_type="operation_deprecated",
        subject="Endpoint",
    )
    _diff_parameters(old_spec, new_spec, endpoint, old_operation,
                     new_operation, changes)
    _diff_request_body(old_spec, new_spec, endpoint, old_operation,
                       new_operation, changes)
    _diff_responses(old_spec, new_spec, endpoint, old_operation,
                    new_operation, changes)


def _diff_deprecation(
    endpoint: str,
    old_node: dict[str, Any],
    new_node: dict[str, Any],
    changes: list[Change],
    change_type: str,
    subject: str,
    detail: str = "",
) -> None:
    """Report a node becoming (or stopping being) deprecated."""
    was_deprecated = old_node.get("deprecated") is True
    is_deprecated = new_node.get("deprecated") is True
    if is_deprecated and not was_deprecated:
        changes.append(
            non_breaking(
                change_type,
                endpoint,
                detail,
                f"{subject} is now deprecated; plan to stop using it.",
            )
        )
    elif was_deprecated and not is_deprecated:
        changes.append(
            non_breaking(
                change_type.replace("_deprecated", "_undeprecated"),
                endpoint,
                detail,
                f"{subject} is no longer deprecated.",
            )
        )


# --- Parameters -------------------------------------------------------------


def _diff_parameters(
    old_spec: dict[str, Any],
    new_spec: dict[str, Any],
    endpoint: str,
    old_operation: dict[str, Any],
    new_operation: dict[str, Any],
    changes: list[Change],
) -> None:
    """Compare query/path/header/cookie parameters of an operation."""
    old_parameters = loader.parameter_map(old_spec, old_operation)
    new_parameters = loader.parameter_map(new_spec, new_operation)

    for key in sorted(old_parameters.keys() - new_parameters.keys()):
        name, location = key
        changes.append(
            breaking(
                "parameter_removed",
                endpoint,
                name,
                f"The {location} parameter '{name}' no longer exists.",
            )
        )

    for key in sorted(new_parameters.keys() - old_parameters.keys()):
        name, location = key
        is_required = new_parameters[key].get("required") is True
        factory = breaking if is_required else non_breaking
        kind = "required" if is_required else "optional"
        changes.append(
            factory(
                "parameter_added",
                endpoint,
                name,
                f"A new {kind} {location} parameter '{name}' was added.",
            )
        )

    for key in sorted(old_parameters.keys() & new_parameters.keys()):
        name, location = key
        old_parameter = old_parameters[key]
        new_parameter = new_parameters[key]

        was_required = old_parameter.get("required") is True
        is_required = new_parameter.get("required") is True
        if is_required and not was_required:
            changes.append(
                breaking(
                    "parameter_became_required",
                    endpoint,
                    name,
                    f"The {location} parameter '{name}' is now required.",
                )
            )
        elif was_required and not is_required:
            changes.append(
                non_breaking(
                    "parameter_became_optional",
                    endpoint,
                    name,
                    f"The {location} parameter '{name}' is now optional.",
                )
            )

        _diff_deprecation(
            endpoint,
            old_parameter,
            new_parameter,
            changes,
            change_type="parameter_deprecated",
            subject=f"Parameter '{name}'",
            detail=name,
        )
        _diff_scalar_schema(
            endpoint,
            name,
            loader.parameter_schema(old_spec, old_parameter),
            loader.parameter_schema(new_spec, new_parameter),
            context="parameter",
            changes=changes,
        )


# --- Request body -----------------------------------------------------------


def _diff_request_body(
    old_spec: dict[str, Any],
    new_spec: dict[str, Any],
    endpoint: str,
    old_operation: dict[str, Any],
    new_operation: dict[str, Any],
    changes: list[Change],
) -> None:
    """Compare request-body presence, requiredness, and schema fields."""
    old_body = loader.request_body(old_spec, old_operation)
    new_body = loader.request_body(new_spec, new_operation)

    if not old_body and not new_body:
        return
    if not old_body:
        is_required = new_body.get("required") is True
        factory = breaking if is_required else non_breaking
        kind = "required" if is_required else "optional"
        changes.append(
            factory(
                "request_body_added",
                endpoint,
                message=f"A {kind} request body is now expected.",
            )
        )
        return
    if not new_body:
        changes.append(
            breaking(
                "request_body_removed",
                endpoint,
                message="The request body is no longer accepted.",
            )
        )
        return

    was_required = old_body.get("required") is True
    is_required = new_body.get("required") is True
    if is_required and not was_required:
        changes.append(
            breaking(
                "request_body_became_required",
                endpoint,
                message="Requests without a body will now be rejected.",
            )
        )
    elif was_required and not is_required:
        changes.append(
            non_breaking(
                "request_body_became_optional",
                endpoint,
                message="The request body is no longer mandatory.",
            )
        )

    _diff_object_fields(
        old_spec,
        new_spec,
        endpoint,
        loader.request_schema(old_spec, old_operation),
        loader.request_schema(new_spec, new_operation),
        context="request",
        prefix="",
        changes=changes,
        depth=0,
    )


# --- Responses --------------------------------------------------------------


def _diff_responses(
    old_spec: dict[str, Any],
    new_spec: dict[str, Any],
    endpoint: str,
    old_operation: dict[str, Any],
    new_operation: dict[str, Any],
    changes: list[Change],
) -> None:
    """Compare response status codes and each response body schema."""
    old_responses = old_operation.get("responses") or {}
    new_responses = new_operation.get("responses") or {}

    for code in sorted(set(old_responses) - set(new_responses)):
        changes.append(
            breaking(
                "response_removed",
                endpoint,
                str(code),
                f"Status {code} is no longer returned.",
            )
        )
    for code in sorted(set(new_responses) - set(old_responses)):
        changes.append(
            non_breaking(
                "response_added",
                endpoint,
                str(code),
                f"Status {code} may now be returned.",
            )
        )

    for code in sorted(set(old_responses) & set(new_responses)):
        old_schema = loader.response_schema(old_spec, old_operation, code)
        new_schema = loader.response_schema(new_spec, new_operation, code)
        if not old_schema and not new_schema:
            continue
        prefix = f"{code}."
        _diff_scalar_schema(
            endpoint,
            str(code),
            old_schema,
            new_schema,
            context="response",
            changes=changes,
            detail_prefix="response body",
        )
        _diff_object_fields(
            old_spec,
            new_spec,
            endpoint,
            old_schema,
            new_schema,
            context="response",
            prefix=prefix,
            changes=changes,
            depth=0,
        )


# --- Schema fields ----------------------------------------------------------


def _diff_object_fields(
    old_spec: dict[str, Any],
    new_spec: dict[str, Any],
    endpoint: str,
    old_schema: dict[str, Any],
    new_schema: dict[str, Any],
    context: str,
    prefix: str,
    changes: list[Change],
    depth: int,
) -> None:
    """Compare the properties of two object schemas, recursively.

    ``context`` is ``"request"`` or ``"response"`` and decides both the
    change-type names and which direction of each edit is breaking.
    ``prefix`` carries the dotted path (``"200.address."``) so nested
    fields are reported with their full location.
    """
    if depth > MAX_DEPTH:
        return
    # Arrays of objects: compare the item schemas instead.
    old_items = _array_items(old_spec, old_schema)
    new_items = _array_items(new_spec, new_schema)
    if old_items is not None and new_items is not None:
        _diff_object_fields(
            old_spec, new_spec, endpoint, old_items, new_items,
            context, prefix, changes, depth + 1,
        )
        return

    old_properties = loader.schema_properties(old_spec, old_schema)
    new_properties = loader.schema_properties(new_spec, new_schema)
    if not old_properties and not new_properties:
        return
    old_required = loader.required_fields(old_spec, old_schema)
    new_required = loader.required_fields(new_spec, new_schema)
    is_request = context == "request"

    for name in sorted(set(old_properties) - set(new_properties)):
        change_type = (
            "request_field_removed" if is_request else "response_field_removed"
        )
        changes.append(
            breaking(
                change_type,
                endpoint,
                prefix + name,
                f"Field '{prefix + name}' was removed.",
            )
        )

    for name in sorted(set(new_properties) - set(old_properties)):
        if is_request and name in new_required:
            # Reported once, as required_field_added, below.
            continue
        change_type = (
            "optional_field_added" if is_request else "response_field_added"
        )
        changes.append(
            non_breaking(
                change_type,
                endpoint,
                prefix + name,
                f"Field '{prefix + name}' was added.",
            )
        )

    if is_request:
        for name in sorted(new_required - old_required):
            if name in old_properties or name in new_properties:
                changes.append(
                    breaking(
                        "required_field_added",
                        endpoint,
                        prefix + name,
                        f"Field '{prefix + name}' must now be sent.",
                    )
                )
        for name in sorted(old_required - new_required):
            if name in new_properties:
                changes.append(
                    non_breaking(
                        "required_field_removed",
                        endpoint,
                        prefix + name,
                        f"Field '{prefix + name}' is no longer required.",
                    )
                )
    else:
        for name in sorted(old_required - new_required):
            if name in new_properties:
                changes.append(
                    breaking(
                        "response_field_became_optional",
                        endpoint,
                        prefix + name,
                        f"Field '{prefix + name}' may now be absent.",
                    )
                )
        for name in sorted(new_required - old_required):
            if name in old_properties:
                changes.append(
                    non_breaking(
                        "response_field_became_required",
                        endpoint,
                        prefix + name,
                        f"Field '{prefix + name}' is now always present.",
                    )
                )

    for name in sorted(set(old_properties) & set(new_properties)):
        old_field = old_properties[name]
        new_field = new_properties[name]
        field_path = prefix + name
        _diff_deprecation(
            endpoint,
            old_field,
            new_field,
            changes,
            change_type=(
                "field_deprecated" if is_request
                else "response_field_deprecated"
            ),
            subject=f"Field '{field_path}'",
            detail=field_path,
        )
        _diff_scalar_schema(
            endpoint, field_path, old_field, new_field, context, changes
        )
        _diff_object_fields(
            old_spec, new_spec, endpoint, old_field, new_field,
            context, field_path + ".", changes, depth + 1,
        )


def _array_items(
    spec: dict[str, Any], schema: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the item schema when ``schema`` describes an array."""
    schema = loader.resolve_ref(spec, schema)
    items = schema.get("items")
    if loader.schema_type(schema) == "array" and isinstance(items, dict):
        return loader.resolve_ref(spec, items)
    return None


# --- Scalar schema attributes (type / format / enum / nullable) ------------


def _diff_scalar_schema(
    endpoint: str,
    detail: str,
    old_schema: dict[str, Any],
    new_schema: dict[str, Any],
    context: str,
    changes: list[Change],
    detail_prefix: str = "",
) -> None:
    """Compare type, format, enum values, and nullability of a schema.

    Used for parameters, individual fields, and whole response bodies.
    ``detail`` identifies the value in reports; ``detail_prefix`` lets
    response-body changes read as ``"response body: ..."``.
    """
    label = detail_prefix or detail
    type_prefix = {
        "request": "field",
        "response": "response_field",
        "parameter": "parameter",
    }[context]

    old_type = loader.schema_type(old_schema)
    new_type = loader.schema_type(new_schema)
    if old_type and new_type and old_type != new_type:
        if rules.is_type_widening(old_type, new_type):
            changes.append(
                non_breaking(
                    f"{type_prefix}_type_widened",
                    endpoint,
                    f"{detail}: {old_type}->{new_type}",
                    f"'{label}' widened from {old_type} to {new_type}.",
                )
            )
        else:
            # Historical name for request fields: field_type_changed.
            changes.append(
                breaking(
                    f"{type_prefix}_type_changed",
                    endpoint,
                    f"{detail}: {old_type}->{new_type}",
                    f"'{label}' changed type from {old_type} to {new_type}.",
                )
            )

    old_format = old_schema.get("format")
    new_format = new_schema.get("format")
    if old_format != new_format and (old_format or new_format):
        if rules.is_format_widening(old_format, new_format):
            changes.append(
                non_breaking(
                    f"{type_prefix}_format_widened",
                    endpoint,
                    f"{detail}: {old_format}->{new_format}",
                    f"'{label}' format widened from {old_format} "
                    f"to {new_format}.",
                )
            )
        else:
            changes.append(
                breaking(
                    f"{type_prefix}_format_changed",
                    endpoint,
                    f"{detail}: {old_format}->{new_format}",
                    f"'{label}' format changed from {old_format} "
                    f"to {new_format}.",
                )
            )

    removed_values, added_values = rules.enum_diff(
        loader.enum_values(old_schema), loader.enum_values(new_schema)
    )
    enum_prefix = "" if context == "request" else f"{context}_"
    for value in removed_values:
        rendered = rules.describe_value(value)
        changes.append(
            breaking(
                f"{enum_prefix}enum_value_removed",
                endpoint,
                f"{detail}: {rendered}",
                f"Enum value '{rendered}' was removed from '{label}'.",
            )
        )
    for value in added_values:
        rendered = rules.describe_value(value)
        changes.append(
            non_breaking(
                f"{enum_prefix}enum_value_added",
                endpoint,
                f"{detail}: {rendered}",
                f"Enum value '{rendered}' was added to '{label}'.",
            )
        )

    severity = rules.nullable_change_severity(
        context,
        loader.is_nullable(old_schema),
        loader.is_nullable(new_schema),
    )
    if severity is not None:
        now_nullable = loader.is_nullable(new_schema)
        direction = "added" if now_nullable else "removed"
        factory = breaking if severity == "breaking" else non_breaking
        changes.append(
            factory(
                f"{type_prefix}_nullable_{direction}",
                endpoint,
                detail,
                f"'{label}' {'may now be' if now_nullable else 'may no longer be'} null.",
            )
        )
