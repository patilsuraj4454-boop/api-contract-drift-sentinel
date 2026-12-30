"""Tests for the contract drift checker.

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from drift import compare, format_text_report, gen_tests, load  # noqa: E402

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def json_content(schema):
    """Wrap a schema in an application/json content map."""
    return {"application/json": {"schema": schema}}


def object_schema(properties, required=None):
    """Build a simple object schema from a property map."""
    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def make_operation(
    request_schema=None,
    response_schema=None,
    parameters=None,
    body_required=False,
    deprecated=False,
    status="200",
):
    """Build one operation dict with optional body/params/response."""
    operation = {"responses": {status: {}}}
    if response_schema is not None:
        operation["responses"][status] = {
            "content": json_content(response_schema)
        }
    if request_schema is not None:
        operation["requestBody"] = {
            "required": body_required,
            "content": json_content(request_schema),
        }
    if parameters is not None:
        operation["parameters"] = parameters
    if deprecated:
        operation["deprecated"] = True
    return operation


def make_spec(operation, path="/things", method="get", components=None):
    """Wrap one operation in a minimal OpenAPI document."""
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Test API", "version": "1"},
        "paths": {path: {method: operation}},
    }
    if components is not None:
        spec["components"] = components
    return spec


def change_types(result, severity="breaking"):
    """Return the set of change types in one severity bucket."""
    return {change["type"] for change in result[severity]}


class TestOriginalBehaviour(unittest.TestCase):
    """The three behaviours the original one-file version guaranteed."""

    def test_breaking(self):
        result = compare(load("samples/old.json"), load("samples/new.json"))
        types = change_types(result)
        self.assertTrue(
            {"endpoint_removed", "required_field_added",
             "field_type_changed"} <= types
        )

    def test_gen(self):
        generated = gen_tests(load("samples/new.json"))
        self.assertIn("def test_get_orders", generated)

    def test_same(self):
        result = compare(load("samples/old.json"), load("samples/old.json"))
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertEqual(result["summary"]["total"], 0)


class TestRefResolution(unittest.TestCase):
    def test_response_schema_ref_is_followed(self):
        old = make_spec(
            make_operation(
                response_schema={"$ref": "#/components/schemas/Order"}
            ),
            components={
                "schemas": {
                    "Order": object_schema(
                        {"id": {"type": "integer"},
                         "total": {"type": "number"}},
                        required=["id", "total"],
                    )
                }
            },
        )
        new = make_spec(
            make_operation(
                response_schema={"$ref": "#/components/schemas/Order"}
            ),
            components={
                "schemas": {
                    "Order": object_schema(
                        {"id": {"type": "string"}},
                        required=["id"],
                    )
                }
            },
        )
        result = compare(old, new)
        self.assertIn("response_field_removed", change_types(result))
        self.assertIn("response_field_type_changed", change_types(result))
        details = {c.get("detail", "") for c in result["breaking"]}
        self.assertIn("200.total", details)

    def test_request_schema_ref_required_field(self):
        def spec_with(required):
            return make_spec(
                make_operation(
                    request_schema={"$ref": "#/components/schemas/Input"},
                    body_required=True,
                ),
                method="post",
                components={
                    "schemas": {
                        "Input": object_schema(
                            {"name": {"type": "string"},
                             "email": {"type": "string"}},
                            required=required,
                        )
                    }
                },
            )

        result = compare(spec_with(["name"]), spec_with(["name", "email"]))
        self.assertIn("required_field_added", change_types(result))

    def test_allof_properties_are_merged(self):
        old_schema = {
            "allOf": [
                object_schema({"id": {"type": "integer"}}),
                object_schema({"name": {"type": "string"}}),
            ]
        }
        new_schema = {
            "allOf": [
                object_schema({"id": {"type": "integer"}}),
            ]
        }
        result = compare(
            make_spec(make_operation(response_schema=old_schema)),
            make_spec(make_operation(response_schema=new_schema)),
        )
        self.assertIn("response_field_removed", change_types(result))


class TestResponseFields(unittest.TestCase):
    def test_removed_response_field_is_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}, "name": {"type": "string"}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}}
        )))
        result = compare(old, new)
        self.assertIn("response_field_removed", change_types(result))

    def test_added_response_field_is_non_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}, "name": {"type": "string"}}
        )))
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "response_field_added", change_types(result, "non_breaking")
        )

    def test_response_field_became_optional_is_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}}, required=["id"]
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"id": {"type": "integer"}}
        )))
        result = compare(old, new)
        self.assertIn(
            "response_field_became_optional", change_types(result)
        )

    def test_nested_field_removal_reports_full_path(self):
        old = make_spec(make_operation(response_schema=object_schema({
            "address": object_schema(
                {"city": {"type": "string"}, "zip": {"type": "string"}}
            )
        })))
        new = make_spec(make_operation(response_schema=object_schema({
            "address": object_schema({"city": {"type": "string"}})
        })))
        result = compare(old, new)
        details = {c.get("detail", "") for c in result["breaking"]}
        self.assertIn("200.address.zip", details)

    def test_array_item_field_removal_is_detected(self):
        old = make_spec(make_operation(response_schema={
            "type": "array",
            "items": object_schema(
                {"id": {"type": "integer"}, "name": {"type": "string"}}
            ),
        }))
        new = make_spec(make_operation(response_schema={
            "type": "array",
            "items": object_schema({"id": {"type": "integer"}}),
        }))
        result = compare(old, new)
        self.assertIn("response_field_removed", change_types(result))


class TestEnums(unittest.TestCase):
    def _spec_with_enum(self, values, context):
        schema = object_schema(
            {"status": {"type": "string", "enum": values}}
        )
        if context == "request":
            operation = make_operation(
                request_schema=schema, body_required=True
            )
            return make_spec(operation, method="post")
        return make_spec(make_operation(response_schema=schema))

    def test_enum_value_removed_is_breaking(self):
        result = compare(
            self._spec_with_enum(["open", "closed"], "request"),
            self._spec_with_enum(["open"], "request"),
        )
        self.assertIn("enum_value_removed", change_types(result))

    def test_enum_value_added_is_non_breaking(self):
        result = compare(
            self._spec_with_enum(["open"], "request"),
            self._spec_with_enum(["open", "closed"], "request"),
        )
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn("enum_value_added", change_types(result, "non_breaking"))

    def test_response_enum_value_removed_is_breaking(self):
        result = compare(
            self._spec_with_enum(["open", "closed"], "response"),
            self._spec_with_enum(["open"], "response"),
        )
        self.assertIn("response_enum_value_removed", change_types(result))


class TestParameters(unittest.TestCase):
    def _spec_with_parameter(self, parameter):
        return make_spec(make_operation(parameters=[parameter]))

    def test_parameter_became_required_is_breaking(self):
        old = self._spec_with_parameter(
            {"name": "limit", "in": "query", "required": False,
             "schema": {"type": "integer"}}
        )
        new = self._spec_with_parameter(
            {"name": "limit", "in": "query", "required": True,
             "schema": {"type": "integer"}}
        )
        result = compare(old, new)
        self.assertIn("parameter_became_required", change_types(result))

    def test_parameter_became_optional_is_non_breaking(self):
        old = self._spec_with_parameter(
            {"name": "limit", "in": "query", "required": True,
             "schema": {"type": "integer"}}
        )
        new = self._spec_with_parameter(
            {"name": "limit", "in": "query", "required": False,
             "schema": {"type": "integer"}}
        )
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "parameter_became_optional",
            change_types(result, "non_breaking"),
        )

    def test_parameter_type_change_is_breaking(self):
        old = self._spec_with_parameter(
            {"name": "limit", "in": "query",
             "schema": {"type": "integer"}}
        )
        new = self._spec_with_parameter(
            {"name": "limit", "in": "query",
             "schema": {"type": "string"}}
        )
        result = compare(old, new)
        self.assertIn("parameter_type_changed", change_types(result))

    def test_added_required_parameter_is_breaking(self):
        old = make_spec(make_operation())
        new = self._spec_with_parameter(
            {"name": "token", "in": "header", "required": True,
             "schema": {"type": "string"}}
        )
        result = compare(old, new)
        self.assertIn("parameter_added", change_types(result))

    def test_path_level_parameters_are_compared(self):
        old = make_spec(make_operation())
        old["paths"]["/things"]["parameters"] = [
            {"name": "trace", "in": "header",
             "schema": {"type": "string"}}
        ]
        new = make_spec(make_operation())
        result = compare(old, new)
        self.assertIn("parameter_removed", change_types(result))


class TestRequestBody(unittest.TestCase):
    def test_body_became_required_is_breaking(self):
        schema = object_schema({"name": {"type": "string"}})
        old = make_spec(
            make_operation(request_schema=schema, body_required=False),
            method="post",
        )
        new = make_spec(
            make_operation(request_schema=schema, body_required=True),
            method="post",
        )
        result = compare(old, new)
        self.assertIn("request_body_became_required", change_types(result))

    def test_required_body_added_is_breaking(self):
        old = make_spec(make_operation(), method="post")
        new = make_spec(
            make_operation(
                request_schema=object_schema({"name": {"type": "string"}}),
                body_required=True,
            ),
            method="post",
        )
        result = compare(old, new)
        self.assertIn("request_body_added", change_types(result))

    def test_optional_body_added_is_non_breaking(self):
        old = make_spec(make_operation(), method="post")
        new = make_spec(
            make_operation(
                request_schema=object_schema({"name": {"type": "string"}}),
                body_required=False,
            ),
            method="post",
        )
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "request_body_added", change_types(result, "non_breaking")
        )


class TestDeprecationFormatNullable(unittest.TestCase):
    def test_deprecated_operation_is_non_breaking(self):
        old = make_spec(make_operation())
        new = make_spec(make_operation(deprecated=True))
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "operation_deprecated", change_types(result, "non_breaking")
        )

    def test_format_change_is_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"created": {"type": "string", "format": "date"}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"created": {"type": "string", "format": "date-time"}}
        )))
        result = compare(old, new)
        self.assertIn("response_field_format_changed", change_types(result))

    def test_format_widening_is_non_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"count": {"type": "integer", "format": "int32"}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"count": {"type": "integer", "format": "int64"}}
        )))
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "response_field_format_widened",
            change_types(result, "non_breaking"),
        )

    def test_integer_to_number_widening_is_non_breaking(self):
        old = make_spec(make_operation(
            request_schema=object_schema({"qty": {"type": "integer"}}),
            body_required=True,
        ), method="post")
        new = make_spec(make_operation(
            request_schema=object_schema({"qty": {"type": "number"}}),
            body_required=True,
        ), method="post")
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "field_type_widened", change_types(result, "non_breaking")
        )

    def test_request_nullable_removed_is_breaking(self):
        old = make_spec(make_operation(
            request_schema=object_schema(
                {"note": {"type": "string", "nullable": True}}
            ),
            body_required=True,
        ), method="post")
        new = make_spec(make_operation(
            request_schema=object_schema({"note": {"type": "string"}}),
            body_required=True,
        ), method="post")
        result = compare(old, new)
        self.assertIn("field_nullable_removed", change_types(result))

    def test_response_nullable_added_is_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"note": {"type": "string"}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"note": {"type": ["string", "null"]}}
        )))
        result = compare(old, new)
        self.assertIn("response_field_nullable_added", change_types(result))

    def test_response_nullable_removed_is_non_breaking(self):
        old = make_spec(make_operation(response_schema=object_schema(
            {"note": {"type": "string", "nullable": True}}
        )))
        new = make_spec(make_operation(response_schema=object_schema(
            {"note": {"type": "string"}}
        )))
        result = compare(old, new)
        self.assertEqual(result["summary"]["breaking"], 0)
        self.assertIn(
            "response_field_nullable_removed",
            change_types(result, "non_breaking"),
        )


class TestSummaryAndReport(unittest.TestCase):
    def test_summary_counts_by_type(self):
        result = compare(load("samples/old.json"), load("samples/new.json"))
        summary = result["summary"]
        self.assertEqual(summary["breaking"], 3)
        self.assertEqual(summary["non_breaking"], 2)
        self.assertEqual(summary["total"], 5)
        self.assertEqual(summary["by_type"]["endpoint_removed"], 1)
        self.assertEqual(sum(summary["by_type"].values()), 5)

    def test_text_report_mentions_verdict(self):
        result = compare(load("samples/old.json"), load("samples/new.json"))
        report = format_text_report(result, "old.json", "new.json")
        self.assertIn("BREAKING CHANGES (3)", report)
        self.assertIn("endpoint_removed", report)
        self.assertIn("Verdict: FAIL", report)

    def test_text_report_ok_when_no_breaking(self):
        spec = load("samples/old.json")
        report = format_text_report(compare(spec, spec))
        self.assertIn("Verdict: OK", report)


class TestGeneratedTests(unittest.TestCase):
    def test_path_parameter_is_substituted(self):
        spec = make_spec(
            make_operation(parameters=[
                {"name": "id", "in": "path", "required": True,
                 "schema": {"type": "integer"}}
            ]),
            path="/users/{id}",
        )
        generated = gen_tests(spec)
        self.assertIn("def test_get_users_id", generated)
        self.assertIn("'/users/1'", generated)
        self.assertNotIn("BASE_URL + '/users/{id}'", generated)

    def test_uuid_path_parameter_uses_format_sample(self):
        spec = make_spec(
            make_operation(parameters=[
                {"name": "id", "in": "path", "required": True,
                 "schema": {"type": "string", "format": "uuid"}}
            ]),
            path="/users/{id}",
        )
        generated = gen_tests(spec)
        self.assertIn("00000000-0000-4000-8000-000000000000", generated)

    def test_auth_header_placeholder_is_present(self):
        generated = gen_tests(load("samples/new.json"))
        self.assertIn("API_AUTH_TOKEN", generated)
        self.assertIn("Authorization", generated)
        self.assertIn("Bearer", generated)

    def test_required_query_parameter_is_included(self):
        spec = make_spec(make_operation(parameters=[
            {"name": "limit", "in": "query", "required": True,
             "schema": {"type": "integer"}}
        ]))
        generated = gen_tests(spec)
        self.assertIn("urlencode({'limit': '1'})", generated)

    def test_generated_code_compiles(self):
        generated = gen_tests(load("samples/new.json"))
        compile(generated, "generated_tests.py", "exec")


class TestCommandLine(unittest.TestCase):
    def run_cli(self, *arguments):
        return subprocess.run(
            [sys.executable, "main.py", *arguments],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_text_format_and_breaking_exit_code(self):
        completed = self.run_cli(
            "samples/old.json", "samples/new.json", "--format", "text"
        )
        self.assertEqual(completed.returncode, 1)
        self.assertIn("Verdict: FAIL", completed.stdout)

    def test_json_format_is_default_and_parseable(self):
        completed = self.run_cli("samples/old.json", "samples/new.json")
        self.assertEqual(completed.returncode, 1)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["summary"]["breaking"], 3)

    def test_identical_specs_exit_zero(self):
        completed = self.run_cli("samples/old.json", "samples/old.json")
        self.assertEqual(completed.returncode, 0)

    def test_missing_file_exits_two(self):
        completed = self.run_cli("samples/nope.json", "samples/new.json")
        self.assertEqual(completed.returncode, 2)

    def test_tests_option_writes_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, "generated_tests.py")
            completed = self.run_cli(
                "samples/old.json", "samples/new.json",
                "--tests", target,
            )
            self.assertEqual(completed.returncode, 1)
            with open(target, encoding="utf-8") as handle:
                self.assertIn("def test_get_orders", handle.read())


class TestLoader(unittest.TestCase):
    def test_invalid_json_raises_value_error(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False
        ) as handle:
            handle.write("{not json")
            path = handle.name
        try:
            with self.assertRaises(ValueError):
                load(path)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
