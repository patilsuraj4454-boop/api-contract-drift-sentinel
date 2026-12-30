"""Command-line entry point.

Examples:
    python3 main.py samples/old.json samples/new.json
    python3 main.py samples/old.json samples/new.json --format text
    python3 main.py samples/old.json samples/new.json \\
        --tests generated_tests.py

Exits with status 1 when breaking changes are found, 0 otherwise,
and 2 when an input file cannot be read or parsed.
"""

from contract_drift.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
