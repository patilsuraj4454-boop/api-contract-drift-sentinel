"""Command-line interface for the contract drift checker.

Usage:
    python3 main.py OLD.json NEW.json [--format json|text]
                                      [--tests generated_tests.py]

Exit codes: 0 when no breaking changes are found, 1 when breaking
changes exist (so CI can gate on it), 2 for usage or input errors.
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

from .differ import compare
from .loader import load
from .report import render_report
from .testgen import gen_tests


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the CLI."""
    parser = argparse.ArgumentParser(
        prog="contract-drift",
        description=(
            "Compare two OpenAPI JSON specifications and report "
            "breaking and non-breaking contract changes."
        ),
    )
    parser.add_argument("old", help="path to the old (baseline) spec JSON")
    parser.add_argument("new", help="path to the new spec JSON")
    parser.add_argument(
        "--format",
        choices=("json", "text"),
        default="json",
        help="report format (default: json)",
    )
    parser.add_argument(
        "--tests",
        metavar="FILE",
        help="also write generated regression tests for the new spec",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the CLI and return the process exit code."""
    args = build_parser().parse_args(argv)

    try:
        old_spec = load(args.old)
        new_spec = load(args.new)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    result = compare(old_spec, new_spec)
    print(render_report(result, args.format, args.old, args.new))

    if args.tests:
        try:
            with open(args.tests, "w", encoding="utf-8") as handle:
                handle.write(gen_tests(new_spec))
        except OSError as error:
            print(f"error: could not write tests: {error}", file=sys.stderr)
            return 2
        print(f"Tests written: {args.tests}", file=sys.stderr)

    return 1 if result["breaking"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
