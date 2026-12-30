# API Contract Drift & Breaking-Change Sentinel

Compares two OpenAPI 3.x JSON specifications, classifies every difference
as **breaking** or **non-breaking** for existing clients, prints a JSON or
human-readable report, and can generate regression tests for the new spec.
Standard library only — no dependencies to install.


## Quickstart

```bash
git clone <repo-url> && cd api-contract-drift-sentinel
python3 app.py            # dashboard + API on http://localhost:8000
```

No dependencies (Python 3.10+ standard library only). Set `PORT` to change the port.

```bash
curl localhost:8000/api/health
curl localhost:8000/api/sample > sample.json
# Compare two OpenAPI specs (objects, or JSON strings):
curl -X POST localhost:8000/api/compare -H 'Content-Type: application/json' \
  -d '{"old": {...old spec...}, "new": {...new spec...}}'
# Generate regression tests for a spec:
curl -X POST localhost:8000/api/tests -H 'Content-Type: application/json' -d '{"spec": {...}}'
```

Docker: `docker build -t api-contract-drift . && docker run -p 8000:8000 api-contract-drift`

Tests: `python3 -m unittest discover -s tests -v`
## The problem

An API's OpenAPI document is a contract. When it changes — an endpoint is
deleted, a response field disappears, a previously optional field becomes
required — every client built against the old contract can break silently,
usually discovered in production rather than in review. Reviewing a spec
diff by eye does not scale: schemas hide behind `$ref`s, fields nest
several levels deep, and the dangerous change is often a one-word edit
(`"required": true`) in a thousand-line file.

This tool diffs the two contracts semantically instead of textually. It
matches operations by method + path, resolves local `$ref`s, walks request
and response schemas field by field (including nested objects and arrays
of objects), and applies a fixed set of compatibility rules. The exit code
is `1` when breaking changes exist, so it can gate a CI pipeline: a pull
request that breaks the contract fails the build unless the break is
deliberate and versioned.

The guiding principle behind the rules:

- **What clients send may only get more permissive.** Requiring more (new
  required fields/parameters, narrower types, fewer enum values, no longer
  accepting `null`) is breaking; accepting more is not.
- **What clients receive may only get more predictable.** Removing fields,
  changing types, or starting to return `null` is breaking; adding fields
  is not.

## Features

- Endpoint added/removed, operation deprecation.
- Response status codes added/removed, and per-status response body schema
  diffs: removed/added fields, type and format changes, fields becoming
  optional/required, enum and nullability changes.
- Request body diffs: body added/removed, body becoming required/optional,
  required/optional field changes, field removal, type/format/enum/
  nullability changes.
- Parameter diffs (query, path, header, cookie — including path-item-level
  parameters): added/removed, required-ness flips, type/format/enum
  changes, deprecation.
- Local `$ref` resolution (`#/components/schemas/...`, `#/definitions/...`,
  parameters, request bodies, responses), `allOf` property merging, and
  recursion into nested objects and array items, with full dotted paths in
  reports (e.g. `200.address.zip`).
- Safe widenings reported as non-breaking instead of false alarms:
  `integer -> number`, `int32 -> int64`, `float -> double`.
- Summary counts plus a per-type breakdown (`summary.by_type`).
- JSON report (default, machine-readable) and text report (`--format text`)
  for terminals and CI logs.
- Generated `unittest` regression tests: one smoke test per operation,
  path parameters substituted with sample values derived from their schema
  (integers, UUIDs, enums, dates, ...), required query parameters included,
  a sample JSON body for operations that declare one, and an
  `Authorization: Bearer` header sent when `API_AUTH_TOKEN` is set.

## Install / run

Requires Python 3.10+. There is nothing to install; clone/copy the folder
and run from the project root:

```bash
# JSON report (default)
python3 main.py samples/old.json samples/new.json

# Human-readable report
python3 main.py samples/old.json samples/new.json --format text

# Also generate regression tests for the new spec
python3 main.py samples/old.json samples/new.json --tests generated_tests.py

# Run the test suite
python3 -m unittest discover -s tests -v
```

Exit codes: `0` = no breaking changes, `1` = breaking changes found,
`2` = input/usage error (missing file, invalid JSON, unwritable output).

### CLI options

| Option | Description |
| --- | --- |
| `old` | Path to the old (baseline) OpenAPI JSON spec. |
| `new` | Path to the new OpenAPI JSON spec. |
| `--format json\|text` | Report format. Default `json`. |
| `--tests FILE` | Write generated regression tests for the new spec to `FILE`. |
| `-h`, `--help` | Show usage. |

### Library use

The original one-file API still works, and the same functions are available
from the package:

```python
from drift import compare, gen_tests, load          # backwards-compatible
# or: from contract_drift import compare, gen_tests, load

result = compare(load("samples/old.json"), load("samples/new.json"))
print(result["summary"])
# {'breaking': 3, 'non_breaking': 2, 'total': 5, 'by_type': {...}}

tests_source = gen_tests(load("samples/new.json"))
```

Each change is a dict with `severity` (`"breaking"` / `"non_breaking"`),
`type`, `endpoint` (e.g. `"POST /orders"`), and usually a `detail` (the
field/parameter/value involved) and a human-readable `message`.

### Generated tests

```bash
python3 main.py samples/old.json samples/new.json --tests generated_tests.py
API_BASE_URL=http://localhost:8000 API_AUTH_TOKEN=secret \
    python3 -m unittest generated_tests -v
```

`API_BASE_URL` defaults to `http://localhost:8000`. `API_AUTH_TOKEN` is a
placeholder: when set, every generated test sends
`Authorization: Bearer <token>`; when unset, no auth header is sent. Each
test asserts the response status is one the spec documents for that
operation.

## Breaking vs non-breaking rules

| Change | Type | Severity |
| --- | --- | --- |
| Endpoint removed | `endpoint_removed` | Breaking |
| Endpoint added | `endpoint_added` | Non-breaking |
| Operation/parameter/field deprecated | `operation_deprecated`, `parameter_deprecated`, `field_deprecated`, `response_field_deprecated` | Non-breaking |
| Response status removed | `response_removed` | Breaking |
| Response status added | `response_added` | Non-breaking |
| Response field removed | `response_field_removed` | Breaking |
| Response field added | `response_field_added` | Non-breaking |
| Response field type changed | `response_field_type_changed` | Breaking |
| Response field became optional / required | `response_field_became_optional` / `response_field_became_required` | Breaking / Non-breaking |
| Request field removed | `request_field_removed` | Breaking |
| Required request field added (or became required) | `required_field_added` | Breaking |
| Optional request field added | `optional_field_added` | Non-breaking |
| Request field no longer required | `required_field_removed` | Non-breaking |
| Request field type changed | `field_type_changed` | Breaking |
| Type widened (`integer -> number`) | `field_type_widened` (and `response_field_`/`parameter_` variants) | Non-breaking |
| Format changed | `field_format_changed` (and variants) | Breaking |
| Format widened (`int32 -> int64`, `float -> double`) | `field_format_widened` (and variants) | Non-breaking |
| Enum value removed | `enum_value_removed`, `response_enum_value_removed`, `parameter_enum_value_removed` | Breaking |
| Enum value added | `enum_value_added` (and variants) | Non-breaking |
| Request/parameter stops accepting `null` | `field_nullable_removed`, `parameter_nullable_removed` | Breaking |
| Request/parameter starts accepting `null` | `field_nullable_added`, `parameter_nullable_added` | Non-breaking |
| Response may now be `null` | `response_field_nullable_added` | Breaking |
| Response no longer `null` | `response_field_nullable_removed` | Non-breaking |
| Request body became required / optional | `request_body_became_required` / `request_body_became_optional` | Breaking / Non-breaking |
| Request body added (required / optional) | `request_body_added` | Breaking / Non-breaking |
| Request body removed | `request_body_removed` | Breaking |
| Parameter removed | `parameter_removed` | Breaking |
| Parameter added (required / optional) | `parameter_added` | Breaking / Non-breaking |
| Parameter became required / optional | `parameter_became_required` / `parameter_became_optional` | Breaking / Non-breaking |
| Parameter type changed | `parameter_type_changed` | Breaking |

Note on response enums: an added response enum value is reported as
non-breaking, matching the request-side rule. Clients with exhaustive
switches over enum values should still review `response_enum_value_added`
entries in the report.

## Sample output

`samples/old.json` -> `samples/new.json` removes `GET /legacy`, makes
`address` a required field of `POST /orders`, changes `qty` from
`integer` to `string`, and adds an optional `note` field plus a `400`
response. With `--format text`:

```text
API contract drift report
  old: samples/old.json
  new: samples/new.json

Summary: 3 breaking, 2 non-breaking (5 total)

Changes by type:
  endpoint_removed: 1
  field_type_changed: 1
  optional_field_added: 1
  required_field_added: 1
  response_added: 1

BREAKING CHANGES (3)
  - [endpoint_removed] GET /legacy
      Clients calling this endpoint will now fail.
  - [required_field_added] POST /orders — address
      Field 'address' must now be sent.
  - [field_type_changed] POST /orders — qty: integer->string
      'qty' changed type from integer to string.

NON-BREAKING CHANGES (2)
  - [optional_field_added] POST /orders — note
      Field 'note' was added.
  - [response_added] POST /orders — 400
      Status 400 may now be returned.

Verdict: FAIL — breaking changes detected; existing clients may break.
```

(Exit code `1`.) The default JSON format carries the same information as
`{"breaking": [...], "non_breaking": [...], "summary": {...}}`.

## Dashboard

`dashboard.html` is a single-file, offline visual companion to the CLI
report — no build step, no server, no external assets. Open it directly
in a browser:

```bash
# macOS / Linux / Windows — or just double-click the file
open dashboard.html        # xdg-open on Linux, start on Windows
```

It uses a dark developer/terminal theme and renders the sample run
(`samples/old.json` -> `samples/new.json`, Shop v1 -> v2) interactively:

- **Summary stats** — breaking / non-breaking / total counts, breaking
  share with a risk meter, endpoints tracked, and the `FAIL` verdict with
  exit code `1`.
- **Endpoint list** — every route with a colour-coded method badge
  (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) and a changed / removed /
  unchanged status. Clicking an endpoint filters the change list to it;
  clicking again clears the filter.
- **Severity chart** — canvas bars for breaking vs non-breaking, plus
  CSS bars for the `summary.by_type` breakdown.
- **Change list with filter/search** — all / breaking / non-breaking
  tabs, free-text search over endpoint, type, field and message
  (press `/` to focus, `Esc` to clear), method filter, and sorting by
  severity, endpoint or type.
- **Change detail panel** — click any change for its severity, type,
  location, an old -> new diff snippet, client impact and a recommended
  action.
- **Run log and JSON export** — a terminal-style log of the diff run,
  a re-run button, and a button that copies the JSON report
  (`{"breaking": [...], "non_breaking": [...], "summary": {...}}`) to
  the clipboard.

The change set shown is exactly the sample diff: **3 breaking**
(`endpoint_removed` on `GET /legacy`, `required_field_added` for
`address`, `field_type_changed` for `qty: integer->string`) and
**2 non-breaking** (`optional_field_added` for `note`, `response_added`
for status `400`). A few extra routes (`/orders/{orderId}`,
`/products`, `/users/{userId}`, `/health`, ...) are listed as unchanged
inventory so the endpoint list can be browsed and filtered; they carry
no changes. The dashboard is a static sample view — for your own specs,
run the CLI above; generating this page from a live diff is on the
roadmap.

## Architecture

```text
07-api-contract-drift/
├── dashboard.html           # Offline single-file dashboard (sample run)
├── main.py                  # CLI entry point (thin wrapper)
├── drift.py                 # Backwards-compatible re-exports
├── contract_drift/
│   ├── __init__.py          # Public API: load, compare, gen_tests, reports
│   ├── models.py            # Change dataclass, result/summary assembly
│   ├── loader.py            # Spec loading, operation discovery, $ref
│   │                        #   resolution, schema/parameter navigation
│   ├── rules.py             # Severity rules: widenings, nullable and
│   │                        #   enum classification
│   ├── differ.py            # compare(): operation/parameter/body/
│   │                        #   response/field diffing, recursion
│   ├── testgen.py           # gen_tests(): sample values, path-param
│   │                        #   substitution, unittest source rendering
│   ├── report.py            # JSON and text report rendering
│   └── cli.py               # argparse CLI, exit codes
├── samples/
│   ├── old.json             # Baseline example spec
│   └── new.json             # Example spec with breaking changes
└── tests/
    └── test_drift.py        # unittest suite (run from project root)
```

Data flow: `cli` loads both specs via `loader.load`, `differ.compare`
walks operations using `loader` helpers and classifies each difference
with `rules`, `models.build_result` shapes the result dict, and `report`
renders it. `testgen.gen_tests` independently turns the new spec into a
test module.

## CI usage

Gate pull requests on the contract by comparing the committed baseline
spec against the spec produced by the current build. Example (GitHub
Actions):

```yaml
name: contract-drift
on: [pull_request]
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # Regenerate openapi.json from the app here, then compare it
      # against the baseline committed on the main branch.
      - name: Check for breaking contract changes
        run: |
          python3 main.py baseline/openapi.json openapi.json --format text
      - name: Unit tests
        run: python3 -m unittest discover -s tests -v
```

The drift step fails the job (exit `1`) when breaking changes are found.
For a deliberate breaking change, update the baseline in the same pull
request and bump the API version, so the break is explicit in review.

## Limitations

- JSON specs only; YAML OpenAPI documents must be converted first.
- Only document-local `$ref`s (`#/ ...`) are resolved. External file/URL
  references are left unresolved and their schemas are not diffed.
- `oneOf` / `anyOf` variant sets are not diffed; `allOf` is flattened.
- Validation constraints beyond type/format/enum/nullable (e.g.
  `minimum`, `maxLength`, `pattern`, `additionalProperties`) are not
  compared yet.
- Security schemes, servers, tags, descriptions, and examples are ignored.
- Generated tests are smoke tests: they assert documented status codes,
  not response body shapes, and sample request bodies may still be
  rejected by business rules (the documented error statuses are accepted).
- Response enum additions are non-breaking (see the note above).

## Roadmap

- Diff validation constraints (`minimum`/`maximum`, length, `pattern`)
  with direction-aware severity.
- `oneOf`/`anyOf` variant comparison and discriminator handling.
- YAML input support and external `$ref` resolution.
- Allowlist file for approved breaking changes, so CI can pass on
  deliberate, reviewed breaks while still catching new ones.
- Response-body assertions in generated tests (required fields present,
  field types match the schema).
- Generated HTML report output (the dashboard, populated from a live
  diff) for publishing as a CI artifact.

## Local ML

Standard-library models trained in-process on bundled examples — no
API key or extra packages needed:

- **TF-IDF cosine similarity** over endpoint descriptions detects
  semantic drift and likely endpoint renames.
- **Logistic regression** (gradient descent) scores each change with
  a breaking-risk probability and band (low / medium / high).

`POST /api/compare` includes an `ml` section; `POST /api/ml/risk`
with `{"old": ..., "new": ...}` returns only the ML analysis.


## Production readiness

Live-wired MVP: `python3 app.py` serves the dashboard, `/health`, and JSON APIs; Docker and CI are included. Enterprise production still requires external setup: YAML/external refs, auth/SSO, persistent storage and CI artifact publishing need external setup. Add authentication, a managed database, secrets management, observability and backups before handling real customer data.
