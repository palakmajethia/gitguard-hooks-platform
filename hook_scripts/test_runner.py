"""
GitGuard – test_runner.py
---------------------------
Runs the project's pytest test suite before allowing a push.
Captures output, reports pass/fail per test, and blocks the push
if any test fails.

Features:
    - Auto-discovers tests in the ./tests/ directory
    - Shows live output with pass/fail per test
    - Reports total passed / failed / errors
    - Returns structured result for the GitGuard API client
    - Supports a --dry-run flag for CI environments

Exit codes:
    0 – All tests passed (PASS)
    1 – One or more tests failed or an error occurred (FAIL)

Usage (inside a pre-push hook):
    python hook_scripts/test_runner.py

With dry run (no exit code 1 on failure — for reporting only):
    python hook_scripts/test_runner.py --dry-run
"""

import subprocess
import sys
import re
import os
from datetime import datetime

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────

SEPARATOR = "=" * 60
TEST_DIR = "tests"                          # directory pytest will discover
PYTEST_TIMEOUT = 120                        # max seconds to run tests
PYTEST_ARGS = [
    "pytest",
    TEST_DIR,
    "--tb=short",                           # short traceback format
    "--no-header",                          # suppress pytest header banner
    "-v",                                   # verbose: show each test name
    "--color=no",                           # no ANSI colors (we handle output)
    "-p", "no:cacheprovider",               # don't use .pytest_cache
]


# ──────────────────────────────────────────────
# Parsing helpers
# ──────────────────────────────────────────────

def parse_pytest_output(output: str) -> dict:
    """
    Parses raw pytest --verbose output to extract test-level results.

    Returns:
        {
            "passed": int,
            "failed": int,
            "errors": int,
            "skipped": int,
            "total": int,
            "test_results": list[{name, status}],
            "summary_line": str,
            "failure_details": list[str]
        }
    """
    test_results = []
    failure_details = []
    summary_line = ""

    # Match individual test lines: e.g. "tests/test_foo.py::test_bar PASSED"
    test_line_pattern = re.compile(
        r'^(tests/[^\s]+::[^\s]+)\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)',
        re.MULTILINE
    )

    for match in test_line_pattern.finditer(output):
        test_results.append({
            "name": match.group(1),
            "status": match.group(2)
        })

    # Match summary line: e.g. "5 passed, 2 failed in 1.23s"
    summary_pattern = re.compile(
        r'(\d+ passed)?[,\s]*(\d+ failed)?[,\s]*(\d+ error)?[,\s]*(\d+ warning)?[,\s]*(\d+ skipped)?.*in\s[\d.]+s'
    )
    for line in output.splitlines():
        if summary_pattern.search(line):
            summary_line = line.strip()
            break

    # Extract failure details (FAILED blocks)
    in_failure_block = False
    current_block: list[str] = []
    for line in output.splitlines():
        if line.startswith("FAILED ") or "_ FAILED _" in line:
            in_failure_block = True
            current_block = [line]
        elif in_failure_block:
            if line.startswith("=") or line.startswith("_"):
                if current_block:
                    failure_details.append("\n".join(current_block))
                    current_block = []
                in_failure_block = False
            else:
                current_block.append(line)

    if current_block:
        failure_details.append("\n".join(current_block))

    # Count by status
    status_counts = {"PASSED": 0, "FAILED": 0, "ERROR": 0, "SKIPPED": 0}
    for t in test_results:
        status = t["status"]
        if status in status_counts:
            status_counts[status] += 1

    total = sum(status_counts.values())

    return {
        "passed": status_counts["PASSED"],
        "failed": status_counts["FAILED"],
        "errors": status_counts["ERROR"],
        "skipped": status_counts["SKIPPED"],
        "total": total,
        "test_results": test_results,
        "summary_line": summary_line,
        "failure_details": failure_details,
    }


def check_tests_directory() -> bool:
    """Returns True if the tests/ directory exists and contains test files."""
    if not os.path.isdir(TEST_DIR):
        return False
    test_files = [
        f for f in os.listdir(TEST_DIR)
        if f.startswith("test_") and f.endswith(".py")
    ]
    return len(test_files) > 0


def run_check(dry_run: bool = False) -> dict:
    """
    Main check function. Runs pytest and parses the results.

    Args:
        dry_run: If True, does not sys.exit(1) on failure. Used for reporting.

    Returns:
        A result dict compatible with GitGuard's API client.
    """
    print(SEPARATOR)
    print("  GitGuard › Test Runner (pytest)")
    print(f"  Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if dry_run:
        print("  Mode: DRY RUN (failures will not block push)")
    print(SEPARATOR)

    # ── Check: does tests/ directory exist? ──────────────────────────
    if not check_tests_directory():
        print(f"  ⚠  Warning: No test files found in ./{TEST_DIR}/")
        print("     Skipping test run. Add pytest tests to enforce this gate.")
        print(SEPARATOR)
        return {
            "hook_name": "test_runner",
            "status": "pass",
            "violations": [],
            "details": {
                "warning": f"No test files found in {TEST_DIR}/",
                "total": 0,
                "passed": 0,
                "failed": 0,
            }
        }

    print(f"  Running: {' '.join(PYTEST_ARGS)}")
    print()

    # ── Run pytest ────────────────────────────────────────────────────
    try:
        proc = subprocess.run(
            PYTEST_ARGS,
            capture_output=True,
            text=True,
            timeout=PYTEST_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        print(f"  ✘  Test Runner: TIMED OUT after {PYTEST_TIMEOUT} seconds.")
        print(SEPARATOR)
        return {
            "hook_name": "test_runner",
            "status": "fail",
            "violations": [f"Test suite timed out after {PYTEST_TIMEOUT}s"],
            "details": {}
        }
    except FileNotFoundError:
        print("  ✘  pytest is not installed or not found in PATH.")
        print("     Run: pip install pytest")
        print(SEPARATOR)
        return {
            "hook_name": "test_runner",
            "status": "fail",
            "violations": ["pytest not installed"],
            "details": {}
        }

    raw_output = proc.stdout + proc.stderr
    parsed = parse_pytest_output(raw_output)

    # ── Print individual test results ─────────────────────────────────
    if parsed["test_results"]:
        print("  Test Results:")
        print()
        for t in parsed["test_results"]:
            icon = {
                "PASSED": "✔",
                "FAILED": "✘",
                "ERROR": "✘",
                "SKIPPED": "─",
                "XFAIL": "─",
                "XPASS": "✔",
            }.get(t["status"], "?")
            print(f"    {icon}  {t['name']}  [{t['status']}]")
        print()

    # ── Print failure details ─────────────────────────────────────────
    if parsed["failure_details"]:
        print("  Failure Details:")
        print()
        for block in parsed["failure_details"]:
            for line in block.splitlines():
                print(f"    {line}")
        print()

    # ── Summary ───────────────────────────────────────────────────────
    print(SEPARATOR)
    print("  Summary:")
    print(f"    Total   : {parsed['total']}")
    print(f"    Passed  : {parsed['passed']}")
    print(f"    Failed  : {parsed['failed']}")
    print(f"    Errors  : {parsed['errors']}")
    print(f"    Skipped : {parsed['skipped']}")
    if parsed["summary_line"]:
        print(f"    Pytest  : {parsed['summary_line']}")
    print()

    # ── Final status ──────────────────────────────────────────────────
    all_passed = proc.returncode == 0

    violations = []
    if parsed["failed"] > 0:
        violations.append(
            f"{parsed['failed']} test(s) failed. Fix failing tests before pushing."
        )
    if parsed["errors"] > 0:
        violations.append(
            f"{parsed['errors']} test(s) errored. Check for import or setup issues."
        )

    if all_passed:
        print("  ✔  Test Runner: PASSED")
        print("  All tests passed. Push is allowed.")
    else:
        print("  ✘  Test Runner: FAILED")
        print("  Push is blocked until all tests pass.")
        print()
        print("  ℹ  To fix:")
        print("     1. Run pytest tests/ locally to see full output.")
        print("     2. Fix the failing tests or the code they test.")
        print("     3. Stage your changes and retry.")
        if dry_run:
            print()
            print("  ℹ  DRY RUN: Exit code suppressed. Push will continue.")

    print(SEPARATOR)

    return {
        "hook_name": "test_runner",
        "status": "pass" if all_passed else "fail",
        "violations": violations,
        "details": {
            "total": parsed["total"],
            "passed": parsed["passed"],
            "failed": parsed["failed"],
            "errors": parsed["errors"],
            "skipped": parsed["skipped"],
            "summary": parsed["summary_line"],
            "test_results": parsed["test_results"],
        }
    }


# ──────────────────────────────────────────────
# Entry Point
# ──────────────────────────────────────────────
if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    result = run_check(dry_run=dry_run)

    if result["status"] == "fail" and not dry_run:
        sys.exit(1)
    else:
        sys.exit(0)
