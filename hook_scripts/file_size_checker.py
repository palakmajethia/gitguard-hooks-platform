"""
GitGuard – file_size_checker.py
--------------------------------
Checks all staged files for size violations.
Rejects any file larger than MAX_FILE_SIZE_MB (default: 5MB).

Exit codes:
    0 – All files are within the allowed size limit (PASS)
    1 – One or more files exceed the limit (FAIL)

Usage (inside a Git hook):
    python hook_scripts/file_size_checker.py
"""

import subprocess
import os
import sys

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────
MAX_FILE_SIZE_MB = 5
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024

SEPARATOR = "=" * 60


def get_staged_files() -> list[str]:
    """
    Returns a list of file paths that are currently staged (git add).
    Uses --cached --name-only to list only staged file names.
    """
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        capture_output=True,
        text=True
    )
    files = result.stdout.strip().splitlines()
    return [f for f in files if f]  # remove empty strings


def check_file_size(filepath: str) -> tuple[bool, float]:
    """
    Checks if a single file exceeds the maximum allowed size.

    Args:
        filepath: Relative path to the file from the repo root.

    Returns:
        (passed: bool, size_mb: float)
    """
    if not os.path.exists(filepath):
        # File might be staged but deleted from disk — skip
        return True, 0.0

    size_bytes = os.path.getsize(filepath)
    size_mb = size_bytes / (1024 * 1024)
    passed = size_bytes <= MAX_FILE_SIZE_BYTES
    return passed, round(size_mb, 3)


def run_check() -> dict:
    """
    Main check function. Iterates over all staged files and validates size.

    Returns:
        A result dict compatible with GitGuard's API client:
        {
            "hook_name": str,
            "status": "pass" | "fail",
            "violations": list[str],
            "details": list[dict]
        }
    """
    print(SEPARATOR)
    print("  GitGuard › File Size Checker")
    print(f"  Limit: {MAX_FILE_SIZE_MB} MB per file")
    print(SEPARATOR)

    staged_files = get_staged_files()

    if not staged_files:
        print("  ✔  No staged files found. Skipping size check.")
        print(SEPARATOR)
        return {
            "hook_name": "file_size_checker",
            "status": "pass",
            "violations": [],
            "details": []
        }

    print(f"  Staged files ({len(staged_files)}):")
    for f in staged_files:
        print(f"    • {f}")
    print()

    violations = []
    details = []
    all_passed = True

    for filepath in staged_files:
        passed, size_mb = check_file_size(filepath)
        status_icon = "✔" if passed else "✘"
        status_label = "OK" if passed else "EXCEEDS LIMIT"

        print(f"  {status_icon}  {filepath}  [{size_mb} MB] → {status_label}")

        details.append({
            "file": filepath,
            "size_mb": size_mb,
            "status": "pass" if passed else "fail"
        })

        if not passed:
            all_passed = False
            violations.append(
                f"{filepath} is {size_mb} MB (limit: {MAX_FILE_SIZE_MB} MB)"
            )

    print()
    print(SEPARATOR)

    if all_passed:
        print("  ✔  File Size Check: PASSED")
        print(SEPARATOR)
        return {
            "hook_name": "file_size_checker",
            "status": "pass",
            "violations": [],
            "details": details
        }
    else:
        print("  ✘  File Size Check: FAILED")
        print()
        print("  Violations:")
        for v in violations:
            print(f"    ✘  {v}")
        print()
        print("  ℹ  Remove or compress large files before committing.")
        print("     Consider using Git LFS for binary/large assets.")
        print(SEPARATOR)
        return {
            "hook_name": "file_size_checker",
            "status": "fail",
            "violations": violations,
            "details": details
        }


# ──────────────────────────────────────────────
# Entry Point
# ──────────────────────────────────────────────
if __name__ == "__main__":
    result = run_check()
    sys.exit(0 if result["status"] == "pass" else 1)
