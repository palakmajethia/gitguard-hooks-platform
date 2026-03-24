"""
GitGuard – commit_validator.py
--------------------------------
Validates that a Git commit message follows the Conventional Commits
specification enforced by GitGuard.

Allowed format:
    <type>(<scope>): <subject>

    [optional body]

    [optional footer]

Allowed types:
    feat, fix, docs, style, refactor, test, chore, perf, ci, build, revert

Rules enforced:
    1. Message must not be empty.
    2. First line (subject line) must match: <type>[(<scope>)]: <subject>
    3. Type must be one of the allowed types (case-sensitive, lowercase).
    4. Subject must be at least 10 characters long.
    5. Subject must not end with a period.
    6. Subject must not start with an uppercase letter.
    7. Subject line must not exceed 72 characters.
    8. If a body is present, there must be a blank line after the subject.

Exit codes:
    0 – Commit message is valid (PASS)
    1 – Commit message is invalid (FAIL)

Usage (inside commit-msg hook):
    python hook_scripts/commit_validator.py <path_to_commit_msg_file>

Example:
    python hook_scripts/commit_validator.py .git/COMMIT_EDITMSG
"""

import sys
import re
from pathlib import Path

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────

SEPARATOR = "=" * 60

ALLOWED_TYPES = [
    "feat",     # A new feature
    "fix",      # A bug fix
    "docs",     # Documentation only changes
    "style",    # Formatting, missing semicolons, etc. (no code change)
    "refactor", # Code change that neither fixes a bug nor adds a feature
    "test",     # Adding or correcting tests
    "chore",    # Changes to build process or auxiliary tools
    "perf",     # Performance improvement
    "ci",       # CI/CD configuration changes
    "build",    # Changes to build system or external dependencies
    "revert",   # Reverts a previous commit
]

MAX_SUBJECT_LENGTH = 72
MIN_SUBJECT_LENGTH = 10

# Regex for the subject line: type(scope): subject  OR  type: subject
SUBJECT_LINE_REGEX = re.compile(
    r'^(?P<type>[a-z]+)(\((?P<scope>[a-zA-Z0-9_\-/]+)\))?(?P<breaking>!)?\:\s(?P<subject>.+)$'
)

# Lines to skip when reading commit message (comments, metadata)
COMMENT_PREFIXES = ("#",)


def read_commit_message(filepath: str) -> str | None:
    """
    Reads the commit message file and returns its content,
    stripping comment lines (lines starting with #).

    Args:
        filepath: Path to the .git/COMMIT_EDITMSG file.

    Returns:
        The cleaned commit message string, or None if file is unreadable.
    """
    try:
        raw = Path(filepath).read_text(encoding="utf-8")
    except (FileNotFoundError, IOError) as e:
        print(f"  ✘  Cannot read commit message file: {e}")
        return None

    lines = raw.splitlines()
    cleaned = [
        line for line in lines
        if not line.startswith(COMMENT_PREFIXES)
    ]
    return "\n".join(cleaned).strip()


def validate_commit_message(message: str) -> dict:
    """
    Validates the commit message against GitGuard's rules.

    Args:
        message: The full commit message string.

    Returns:
        {
            "status": "pass" | "fail",
            "violations": list[str],
            "parsed": dict | None    # parsed components if subject line matched
        }
    """
    violations = []
    parsed = None

    # ── Rule 1: Non-empty message ──────────────────────────────────────
    if not message:
        violations.append("Commit message is empty.")
        return {"status": "fail", "violations": violations, "parsed": None}

    lines = message.splitlines()
    subject_line = lines[0].strip()

    # ── Rule 7: Subject line max length ───────────────────────────────
    if len(subject_line) > MAX_SUBJECT_LENGTH:
        violations.append(
            f"Subject line is {len(subject_line)} characters long. "
            f"Maximum allowed: {MAX_SUBJECT_LENGTH}."
        )

    # ── Rule 2: Subject line format ────────────────────────────────────
    match = SUBJECT_LINE_REGEX.match(subject_line)

    if not match:
        violations.append(
            f'Subject line does not match required format.\n'
            f'    Expected : <type>(<scope>): <description>\n'
            f'    Got      : "{subject_line}"\n'
            f'    Example  : feat(auth): add JWT login support'
        )
        # Cannot continue with further type/subject checks without a match
        return {"status": "fail", "violations": violations, "parsed": None}

    commit_type = match.group("type")
    commit_scope = match.group("scope")
    commit_subject = match.group("subject").strip()
    is_breaking = match.group("breaking") == "!"
    parsed = {
        "type": commit_type,
        "scope": commit_scope,
        "subject": commit_subject,
        "breaking_change": is_breaking,
    }

    # ── Rule 3: Type must be allowed ──────────────────────────────────
    if commit_type not in ALLOWED_TYPES:
        violations.append(
            f'Commit type "{commit_type}" is not allowed.\n'
            f'    Allowed types: {", ".join(ALLOWED_TYPES)}'
        )

    # ── Rule 4: Subject minimum length ────────────────────────────────
    if len(commit_subject) < MIN_SUBJECT_LENGTH:
        violations.append(
            f'Subject description is too short ({len(commit_subject)} chars). '
            f'Minimum: {MIN_SUBJECT_LENGTH} characters.\n'
            f'    Got: "{commit_subject}"'
        )

    # ── Rule 5: Subject must not end with a period ─────────────────────
    if commit_subject.endswith("."):
        violations.append(
            f'Subject description must not end with a period.\n'
            f'    Got: "{commit_subject}"'
        )

    # ── Rule 6: Subject must not start with uppercase ─────────────────
    if commit_subject and commit_subject[0].isupper():
        violations.append(
            f'Subject description must start with a lowercase letter.\n'
            f'    Got: "{commit_subject}"'
        )

    # ── Rule 8: Blank line between subject and body ───────────────────
    if len(lines) > 1:
        if lines[1].strip() != "":
            violations.append(
                "There must be a blank line between the subject line and the body.\n"
                "    Found content on line 2 without a blank separator."
            )

    status = "pass" if not violations else "fail"
    return {"status": status, "violations": violations, "parsed": parsed}


def run_check(commit_msg_filepath: str) -> dict:
    """
    Main check function. Reads and validates the commit message file.

    Args:
        commit_msg_filepath: Path to the COMMIT_EDITMSG file.

    Returns:
        A result dict compatible with GitGuard's API client.
    """
    print(SEPARATOR)
    print("  GitGuard › Commit Message Validator")
    print(SEPARATOR)

    message = read_commit_message(commit_msg_filepath)

    if message is None:
        return {
            "hook_name": "commit_validator",
            "status": "fail",
            "violations": ["Could not read commit message file."],
            "details": {}
        }

    # Show what was captured
    print("  Commit Message Received:")
    for line in message.splitlines()[:5]:
        print(f"    │ {line}")
    if message.count("\n") > 5:
        print("    │ …")
    print()

    result = validate_commit_message(message)

    print(SEPARATOR)

    if result["status"] == "pass":
        p = result["parsed"]
        print("  ✔  Commit Message: PASSED")
        print()
        print("  Parsed Details:")
        print(f"    Type    : {p['type']}")
        print(f"    Scope   : {p['scope'] or '(none)'}")
        print(f"    Subject : {p['subject']}")
        print(f"    Breaking: {'YES ⚠' if p['breaking_change'] else 'No'}")
        print(SEPARATOR)
    else:
        print("  ✘  Commit Message: FAILED")
        print()
        print(f"  {len(result['violations'])} violation(s) found:")
        print()
        for i, v in enumerate(result["violations"], start=1):
            # Indent multi-line violation strings
            lines = v.splitlines()
            print(f"    {i}. {lines[0]}")
            for extra_line in lines[1:]:
                print(f"       {extra_line}")
            print()
        print("  ℹ  Valid examples:")
        print("     feat(auth): add google OAuth login support")
        print("     fix(api): handle null response from payment service")
        print("     docs: update README with installation steps")
        print("     refactor(db): simplify connection pool logic")
        print("     test(hooks): add unit tests for secret scanner")
        print(SEPARATOR)

    return {
        "hook_name": "commit_validator",
        "status": result["status"],
        "violations": result["violations"],
        "details": result.get("parsed") or {}
    }


# ──────────────────────────────────────────────
# Entry Point
# ──────────────────────────────────────────────
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("  ✘  Usage: python commit_validator.py <commit-msg-file>")
        print("     Example: python commit_validator.py .git/COMMIT_EDITMSG")
        sys.exit(1)

    commit_msg_file = sys.argv[1]
    result = run_check(commit_msg_file)
    sys.exit(0 if result["status"] == "pass" else 1)
