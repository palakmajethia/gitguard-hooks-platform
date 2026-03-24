"""
GitGuard – secret_scanner.py
------------------------------
Scans all staged file contents for hardcoded secrets, credentials,
and sensitive patterns using regex-based detection.

Detects:
    - API keys / tokens
    - Passwords assigned in code
    - AWS / GCP / Azure credentials
    - Private keys (PEM headers)
    - JWTs
    - Database connection strings with credentials
    - .env-style assignments of secrets

Exit codes:
    0 – No secrets detected (PASS)
    1 – One or more secrets detected (FAIL)

Usage (inside a Git hook):
    python hook_scripts/secret_scanner.py
"""

import subprocess
import sys
import re
from pathlib import Path

# ──────────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────────

SEPARATOR = "=" * 60

# Files to always skip scanning (binary / non-text / lock files)
SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
    ".pdf", ".zip", ".tar", ".gz", ".exe", ".bin",
    ".lock", ".whl", ".pyc", ".db", ".sqlite", ".sqlite3"
}

# Regex patterns: (label, compiled_pattern)
SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "Generic API Key Assignment",
        re.compile(
            r'(?i)(api_key|apikey|api_token)\s*[=:]\s*["\']?[A-Za-z0-9_\-]{16,}["\']?'
        )
    ),
    (
        "Password Assignment",
        re.compile(
            r'(?i)(password|passwd|pwd)\s*[=:]\s*["\'][^"\']{4,}["\']'
        )
    ),
    (
        "Secret Key Assignment",
        re.compile(
            r'(?i)(secret_key|secret|client_secret)\s*[=:]\s*["\'][^"\']{8,}["\']'
        )
    ),
    (
        "AWS Access Key ID",
        re.compile(
            r'(?<![A-Z0-9])(AKIA|AGPA|AIPA|ANPA|ANVA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])'
        )
    ),
    (
        "AWS Secret Access Key",
        re.compile(
            r'(?i)aws_secret_access_key\s*[=:]\s*["\']?[A-Za-z0-9/+=]{40}["\']?'
        )
    ),
    (
        "Private Key Header (PEM)",
        re.compile(
            r'-----BEGIN\s+(RSA|EC|DSA|OPENSSH|PGP)?\s*PRIVATE KEY-----'
        )
    ),
    (
        "JSON Web Token (JWT)",
        re.compile(
            r'eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+'
        )
    ),
    (
        "Database URL with Credentials",
        re.compile(
            r'(?i)(mysql|postgresql|postgres|mongodb|redis):\/\/[^:]+:[^@]+@'
        )
    ),
    (
        "GCP Service Account Key",
        re.compile(
            r'"private_key_id"\s*:\s*"[A-Za-z0-9]+"'
        )
    ),
    (
        "Azure Storage Key",
        re.compile(
            r'(?i)AccountKey=[A-Za-z0-9+/=]{44,}'
        )
    ),
    (
        "GitHub Token",
        re.compile(
            r'gh[pousr]_[A-Za-z0-9]{36,}'
        )
    ),
    (
        "Slack Token",
        re.compile(
            r'xox[baprs]-[0-9A-Za-z\-]{10,}'
        )
    ),
    (
        "Bearer Token in Code",
        re.compile(
            r'(?i)bearer\s+[A-Za-z0-9\-_\.]{20,}'
        )
    ),
    (
        "Hardcoded .env Style Secret",
        re.compile(
            r'^(?i)(TOKEN|AUTH|KEY|SECRET|CREDENTIAL)\s*=\s*.{4,}',
            re.MULTILINE
        )
    ),
]

# Lines/files that are clearly false-positive zones
WHITELIST_PATTERNS: list[re.Pattern] = [
    re.compile(r'(?i)#.*example', re.IGNORECASE),         # example comments
    re.compile(r'(?i)#.*placeholder'),                    # placeholder comments
    re.compile(r'(?i)your[_\-]?api[_\-]?key'),           # "your_api_key" placeholders
    re.compile(r'(?i)<your[_\-]?(key|token|secret)>'),   # <your_token>
    re.compile(r'(?i)xxx+'),                              # XXX... masked values
    re.compile(r'(?i)\*\*\*+'),                           # *** masked values
    re.compile(r'os\.environ'),                           # os.environ reads (not hardcoded)
    re.compile(r'getenv\('),                              # getenv() reads
    re.compile(r'dotenv'),                                # dotenv library usage
]


def get_staged_files() -> list[str]:
    """Returns a list of staged file paths (added/copied/modified)."""
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        capture_output=True,
        text=True
    )
    files = result.stdout.strip().splitlines()
    return [f for f in files if f]


def get_staged_file_content(filepath: str) -> str | None:
    """
    Reads the staged version of a file using git show.
    Returns file content as string, or None if unreadable / binary.
    """
    ext = Path(filepath).suffix.lower()
    if ext in SKIP_EXTENSIONS:
        return None

    result = subprocess.run(
        ["git", "show", f":{filepath}"],
        capture_output=True
    )

    if result.returncode != 0:
        return None

    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None  # binary file — skip


def is_whitelisted(line: str) -> bool:
    """Returns True if the line matches any whitelist pattern (false positive)."""
    return any(pattern.search(line) for pattern in WHITELIST_PATTERNS)


def scan_content(filepath: str, content: str) -> list[dict]:
    """
    Scans file content line-by-line against all secret patterns.

    Returns:
        List of finding dicts: {file, line_number, line_content, pattern_label}
    """
    findings = []
    lines = content.splitlines()

    for line_num, line in enumerate(lines, start=1):
        # Skip whitelisted lines
        if is_whitelisted(line):
            continue

        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                # Redact the actual secret value in output for safety
                display_line = line.strip()
                if len(display_line) > 120:
                    display_line = display_line[:120] + "…"

                findings.append({
                    "file": filepath,
                    "line_number": line_num,
                    "line_content": display_line,
                    "pattern_label": label
                })
                break  # one match per line is enough — avoid duplicate reports

    return findings


def run_check() -> dict:
    """
    Main check function. Scans all staged files for secrets.

    Returns:
        A result dict compatible with GitGuard's API client.
    """
    print(SEPARATOR)
    print("  GitGuard › Secret Scanner")
    print("  Scanning staged files for hardcoded secrets...")
    print(SEPARATOR)

    staged_files = get_staged_files()

    if not staged_files:
        print("  ✔  No staged files to scan.")
        print(SEPARATOR)
        return {
            "hook_name": "secret_scanner",
            "status": "pass",
            "violations": [],
            "details": []
        }

    print(f"  Staged files ({len(staged_files)}):")
    for f in staged_files:
        print(f"    • {f}")
    print()

    all_findings = []
    skipped = []

    for filepath in staged_files:
        content = get_staged_file_content(filepath)

        if content is None:
            skipped.append(filepath)
            print(f"  ─  {filepath}  [skipped – binary or unreadable]")
            continue

        findings = scan_content(filepath, content)

        if findings:
            print(f"  ✘  {filepath}  [{len(findings)} issue(s) found]")
            all_findings.extend(findings)
        else:
            print(f"  ✔  {filepath}  [clean]")

    print()

    if skipped:
        print(f"  ℹ  Skipped {len(skipped)} binary/unreadable file(s).")
        print()

    print(SEPARATOR)

    if not all_findings:
        print("  ✔  Secret Scan: PASSED")
        print("  No secrets detected in staged files.")
        print(SEPARATOR)
        return {
            "hook_name": "secret_scanner",
            "status": "pass",
            "violations": [],
            "details": []
        }

    # Build violation strings and detailed output
    print("  ✘  Secret Scan: FAILED")
    print()
    print("  Detected Secrets:")
    print()

    violations = []
    details = []

    for finding in all_findings:
        violation_msg = (
            f"{finding['file']}:{finding['line_number']} "
            f"→ [{finding['pattern_label']}]"
        )
        violations.append(violation_msg)

        print(f"    FILE  : {finding['file']}")
        print(f"    LINE  : {finding['line_number']}")
        print(f"    RULE  : {finding['pattern_label']}")
        print(f"    CODE  : {finding['line_content']}")
        print()

        details.append(finding)

    print("  ℹ  How to fix:")
    print("     1. Remove the hardcoded value from the file.")
    print("     2. Use environment variables (os.environ.get('KEY')).")
    print("     3. Use a .env file and add it to .gitignore.")
    print("     4. Consider using a secrets manager (Vault, AWS Secrets Manager).")
    print()
    print("  ⚠  Never commit real secrets to version control.")
    print(SEPARATOR)

    return {
        "hook_name": "secret_scanner",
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
