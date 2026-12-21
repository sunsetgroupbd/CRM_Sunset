"""Import sales employee details (mobile, joining date, department, designation) from JSON.

    python -m app.employee_import employees.json            # show what would change
    python -m app.employee_import employees.json --apply    # save the changes
    python -m app.employee_import - --apply < employees.json

Rows without a valid 11-digit Bangladeshi mobile number are skipped. Existing
employees are matched by ID and name; only their missing details are filled.
"""

import argparse
import json
import sys

from app.core.database import SessionLocal
from app.services.employee_import import EmployeeImportResult, import_employees


def _load_payload(path: str):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _print_result(result: EmployeeImportResult, apply: bool, stream) -> None:
    add_verb = "Added" if apply else "Would add"
    fill_verb = "Filled" if apply else "Would fill"
    print(f"Checked {result.total} row(s): {result.valid} valid, {len(result.errors)} invalid.", file=stream)
    if result.errors:
        print(f"\nSkipped {len(result.errors)} invalid row(s):", file=stream)
        for error in result.errors:
            label = " ".join(part for part in (error.code, error.name) if part)
            print(f"  row {error.row}{f' ({label})' if label else ''}: {error.message}", file=stream)
    if result.creates:
        print(f"\n{add_verb} {len(result.creates)} new employee(s):", file=stream)
        for row in result.creates:
            print(f"  {row.code}  {row.name}  {row.mobile}", file=stream)
    if result.updates:
        print(f"\n{fill_verb} missing details on {len(result.updates)} existing employee(s):", file=stream)
        for change in result.updates:
            print(f"  {change.row.code}  {change.row.name}: {', '.join(change.fields)}", file=stream)
    if result.unchanged:
        print(f"\nAlready complete: {len(result.unchanged)} employee(s)", file=stream)
    if result.skipped:
        print(f"\nSkipped {len(result.skipped)} conflicting row(s):", file=stream)
        for row, reason in result.skipped:
            print(f"  {row.code}  {row.name}: {reason}", file=stream)
    if not apply:
        print("\nNothing was saved. Run again with --apply to import.", file=stream)


def main(argv: list[str] | None = None, *, stdout=None) -> int:
    parser = argparse.ArgumentParser(description="Import sales employees from a JSON export.")
    parser.add_argument("file", help="JSON file path, or - to read from standard input")
    parser.add_argument("--apply", action="store_true", help="save the changes (default: dry run)")
    args = parser.parse_args(argv)
    stream = stdout or sys.stdout
    try:
        payload = _load_payload(args.file)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Cannot read the file: {exc}", file=sys.stderr)
        return 1
    session = SessionLocal()
    try:
        result = import_employees(session, payload, apply=args.apply)
    except ValueError as exc:
        session.rollback()
        print(f"Cannot import the file: {exc}", file=sys.stderr)
        return 1
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    _print_result(result, args.apply, stream)
    return 0


if __name__ == "__main__":
    sys.exit(main())
