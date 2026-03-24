"""
GitGuard – api_client/send_results.py
---------------------------------------
HTTP client that sends hook results from Git hooks to the Flask backend.

Called by all three Git hooks after each check completes.
Designed to be fault-tolerant — API failures NEVER block Git operations.

Usage (from shell hooks):
    python api_client/send_results.py \
        --hook   "secret_scanner" \
        --status "fail" \
        --message "Hardcoded secret found in config.py" \
        --source  "pre-commit" \
        --remote  "origin"

Usage (from Python scripts):
    from api_client.send_results import send_hook_result
    send_hook_result(result_dict)

Features:
    - Auto-retry with exponential backoff (3 attempts)
    - Configurable API URL via GITGUARD_API_URL env var
    - Offline-safe: queues to local log if API unreachable
    - Structured JSON payload matching backend schema
    - Timeout: 5 seconds per request (never blocks hooks)
"""

import os
import sys
import json
import time
import argparse
import subprocess
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# ── Try to import requests; graceful fallback to urllib ───────────────────────
try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    import urllib.request
    import urllib.error
    HAS_REQUESTS = False

# ── Config ─────────────────────────────────────────────────────────────────────
DEFAULT_API_URL  = os.environ.get("GITGUARD_API_URL", "http://localhost:5000")
ENDPOINT         = "/api/hook-result"
REQUEST_TIMEOUT  = 5       # seconds — never block hooks
MAX_RETRIES      = 3
RETRY_BASE_DELAY = 0.5     # seconds (doubles each retry)

# Offline queue: written when API is unreachable
BASE_DIR         = Path(__file__).resolve().parent.parent
OFFLINE_LOG      = BASE_DIR / "logs" / "offline_queue.jsonl"

# Ensure logs/ exists
(BASE_DIR / "logs").mkdir(parents=True, exist_ok=True)

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.WARNING,
    format="[GitGuard API Client] %(levelname)s: %(message)s"
)
logger = logging.getLogger("gitguard.api_client")


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_current_branch() -> str:
    """Detects the current git branch. Returns empty string on failure."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=3
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


def get_current_commit_sha() -> str:
    """Returns the short SHA of the latest commit."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=3
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


def build_payload(
    hook_name:   str,
    status:      str,
    message:     str        = "",
    source:      str        = "",
    remote:      str        = "",
    violations:  list       = None,
    details:     dict       = None,
    commit_type: str        = "",
    branch:      str        = "",
) -> dict:
    """
    Builds a validated payload dict matching the backend schema.

    Args:
        hook_name:   Name of the hook script (e.g. "secret_scanner")
        status:      "pass" | "fail" | "error"
        message:     Human-readable summary of the result
        source:      Git hook that triggered this (pre-commit, commit-msg, pre-push)
        remote:      Remote name for pre-push events (e.g. "origin")
        violations:  List of violation strings
        details:     Dict of extra metadata
        commit_type: Conventional commit type (feat, fix, etc.)
        branch:      Git branch name (auto-detected if empty)

    Returns:
        Dict ready to POST as JSON.
    """
    return {
        "hook_name":   hook_name,
        "status":      status,
        "message":     message,
        "source":      source,
        "remote":      remote,
        "violations":  violations or [],
        "details":     details    or {},
        "commit_type": commit_type,
        "branch":      branch or get_current_branch(),
        "commit_sha":  get_current_commit_sha(),
        "created_at":  now_iso(),
        "client_version": "1.0.0",
    }


# ══════════════════════════════════════════════════════════════════════════════
# Offline Queue
# ══════════════════════════════════════════════════════════════════════════════

def write_to_offline_queue(payload: dict) -> None:
    """
    Appends a failed API payload to the offline JSONL queue.
    Called when the backend is unreachable.
    The queue can be replayed later with --replay-queue.
    """
    try:
        with open(OFFLINE_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload) + "\n")
        logger.info(f"Queued offline: {OFFLINE_LOG}")
    except Exception as e:
        logger.warning(f"Could not write offline queue: {e}")


def replay_offline_queue(api_url: str) -> tuple[int, int]:
    """
    Attempts to replay all queued offline payloads.

    Returns:
        (sent_count, failed_count)
    """
    if not OFFLINE_LOG.exists():
        print("  ℹ  No offline queue found.")
        return 0, 0

    lines = OFFLINE_LOG.read_text(encoding="utf-8").strip().splitlines()
    if not lines:
        print("  ℹ  Offline queue is empty.")
        return 0, 0

    sent = 0
    failed = 0
    remaining = []

    print(f"  ℹ  Replaying {len(lines)} queued result(s)...")

    for line in lines:
        try:
            payload = json.loads(line)
            success, _ = _post_with_retry(api_url, payload)
            if success:
                sent += 1
                print(f"  ✔  Replayed: {payload.get('hook_name')} [{payload.get('status')}]")
            else:
                failed += 1
                remaining.append(line)
        except Exception as e:
            failed += 1
            remaining.append(line)

    # Rewrite queue with only the still-failed entries
    if remaining:
        OFFLINE_LOG.write_text("\n".join(remaining) + "\n", encoding="utf-8")
    else:
        OFFLINE_LOG.unlink(missing_ok=True)

    print(f"  Replay complete: {sent} sent, {failed} still failed.")
    return sent, failed


# ══════════════════════════════════════════════════════════════════════════════
# HTTP Transport
# ══════════════════════════════════════════════════════════════════════════════

def _post_with_requests(url: str, payload: dict) -> tuple[bool, Optional[dict]]:
    """
    Posts payload using the requests library.

    Returns:
        (success: bool, response_data: dict | None)
    """
    response = requests.post(
        url,
        json=payload,
        timeout=REQUEST_TIMEOUT,
        headers={
            "Content-Type": "application/json",
            "User-Agent":   "GitGuard-Hook-Client/1.0",
            "X-GitGuard-Source": payload.get("source", "unknown"),
        }
    )
    response.raise_for_status()
    return True, response.json()


def _post_with_urllib(url: str, payload: dict) -> tuple[bool, Optional[dict]]:
    """
    Posts payload using stdlib urllib (fallback when requests not installed).

    Returns:
        (success: bool, response_data: dict | None)
    """
    import urllib.request
    import urllib.error

    body = json.dumps(payload).encode("utf-8")
    req  = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent":   "GitGuard-Hook-Client/1.0",
        },
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        raw  = resp.read().decode("utf-8")
        data = json.loads(raw)
        return True, data


def _post_with_retry(
    api_url: str,
    payload: dict,
    max_retries: int = MAX_RETRIES,
) -> tuple[bool, Optional[dict]]:
    """
    Posts payload with exponential backoff retry.

    Args:
        api_url:     Base API URL (e.g. "http://localhost:5000")
        payload:     Dict to POST as JSON
        max_retries: Number of attempts before giving up

    Returns:
        (success: bool, response_data: dict | None)
    """
    url    = api_url.rstrip("/") + ENDPOINT
    fn     = _post_with_requests if HAS_REQUESTS else _post_with_urllib
    delay  = RETRY_BASE_DELAY

    for attempt in range(1, max_retries + 1):
        try:
            success, data = fn(url, payload)
            return True, data

        except Exception as e:
            is_last = (attempt == max_retries)

            if is_last:
                logger.debug(
                    f"API unreachable after {max_retries} attempts: {e}"
                )
                return False, None
            else:
                logger.debug(
                    f"Attempt {attempt} failed ({e}). "
                    f"Retrying in {delay:.1f}s..."
                )
                time.sleep(delay)
                delay *= 2   # exponential backoff


# ══════════════════════════════════════════════════════════════════════════════
# Public API
# ══════════════════════════════════════════════════════════════════════════════

def send_hook_result(
    result:  dict,
    api_url: str = None,
    silent:  bool = True,
) -> bool:
    """
    Primary function for sending a hook result dict to the backend.
    Called directly from Python hook scripts (file_size_checker.py, etc.)

    Args:
        result:  The result dict returned by run_check() in hook scripts.
                 Must contain: hook_name, status.
                 Optional:     violations, details, source, message.
        api_url: Backend URL. Defaults to GITGUARD_API_URL env var.
        silent:  If True, suppresses all output (default for hook use).

    Returns:
        True if successfully sent, False if queued or failed.
    """
    api_url = api_url or DEFAULT_API_URL

    payload = build_payload(
        hook_name  = result.get("hook_name", "unknown"),
        status     = result.get("status", "error"),
        message    = result.get("message", ""),
        source     = result.get("source", ""),
        remote     = result.get("remote", ""),
        violations = result.get("violations", []),
        details    = result.get("details", {}),
        commit_type= result.get("commit_type", ""),
        branch     = result.get("branch", ""),
    )

    success, response = _post_with_retry(api_url, payload)

    if success:
        if not silent:
            record_id = response.get("data", {}).get("id", "?")
            print(f"  ✔  Result sent to GitGuard API (id={record_id})")
        return True
    else:
        # Offline-safe: queue the result for later replay
        write_to_offline_queue(payload)
        if not silent:
            print("  ⚠  GitGuard API unreachable. Result queued offline.")
        return False


# ══════════════════════════════════════════════════════════════════════════════
# CLI Entry Point
# ══════════════════════════════════════════════════════════════════════════════

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="send_results.py",
        description="GitGuard API Client – sends hook results to the backend.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python send_results.py --hook secret_scanner --status fail --message "Secret found"
  python send_results.py --hook commit_validator --status pass --source commit-msg
  python send_results.py --replay-queue
  python send_results.py --ping
        """
    )

    parser.add_argument("--hook",     type=str, help="Hook name (e.g. secret_scanner)")
    parser.add_argument("--status",   type=str, choices=["pass","fail","error"],
                        help="Result status")
    parser.add_argument("--message",  type=str, default="", help="Summary message")
    parser.add_argument("--source",   type=str, default="", help="Git hook source")
    parser.add_argument("--remote",   type=str, default="", help="Remote name (pre-push)")
    parser.add_argument("--violations",type=str, default="[]",
                        help="JSON array of violation strings")
    parser.add_argument("--details",  type=str, default="{}",
                        help="JSON object of extra details")
    parser.add_argument("--commit-type", type=str, default="", dest="commit_type",
                        help="Conventional commit type (feat, fix, etc.)")
    parser.add_argument("--branch",   type=str, default="",
                        help="Branch name (auto-detected if not provided)")
    parser.add_argument("--api-url",  type=str, default=DEFAULT_API_URL,
                        dest="api_url", help=f"Backend URL (default: {DEFAULT_API_URL})")
    parser.add_argument("--replay-queue", action="store_true",
                        help="Replay all queued offline results")
    parser.add_argument("--ping",     action="store_true",
                        help="Ping the backend health endpoint")
    parser.add_argument("--verbose",  action="store_true",
                        help="Show detailed output")

    return parser.parse_args()


def cmd_ping(api_url: str) -> None:
    """Pings the backend health endpoint and prints the result."""
    import urllib.request
    url = api_url.rstrip("/") + "/api/health"
    print(f"  Pinging {url}...")
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            status = data.get("data", {}).get("status", "unknown")
            records = data.get("data", {}).get("total_records", "?")
            print(f"  ✔  Backend is {status.upper()} | {records} records in DB")
    except Exception as e:
        print(f"  ✘  Backend unreachable: {e}")
        sys.exit(1)


def main() -> None:
    args = parse_args()
    api_url = args.api_url

    # ── Special commands ──────────────────────────────────────────────────
    if args.ping:
        cmd_ping(api_url)
        return

    if args.replay_queue:
        replay_offline_queue(api_url)
        return

    # ── Validate required args for normal send ────────────────────────────
    if not args.hook or not args.status:
        print("  ✘  --hook and --status are required.")
        print("     Run with --help for usage.")
        sys.exit(1)

    # ── Parse JSON fields ────────────────────────────────────────────────
    try:
        violations = json.loads(args.violations)
    except json.JSONDecodeError:
        violations = [args.violations] if args.violations else []

    try:
        details = json.loads(args.details)
    except json.JSONDecodeError:
        details = {}

    # ── Build and send ────────────────────────────────────────────────────
    payload = build_payload(
        hook_name   = args.hook,
        status      = args.status,
        message     = args.message,
        source      = args.source,
        remote      = args.remote,
        violations  = violations,
        details     = details,
        commit_type = args.commit_type,
        branch      = args.branch,
    )

    if args.verbose:
        print("  Payload:")
        print(json.dumps(payload, indent=4))
        print()

    success, response = _post_with_retry(api_url, payload)

    if success:
        record_id = response.get("data", {}).get("id", "?")
        if args.verbose:
            print(f"  Response: {json.dumps(response, indent=4)}")
        print(f"  ✔  Sent to GitGuard API → id={record_id} "
              f"[{args.hook} / {args.status}]")
    else:
        write_to_offline_queue(payload)
        print(f"  ⚠  API unreachable. Result queued in {OFFLINE_LOG}")
        # Exit 0 — never block the Git hook due to API issues
        sys.exit(0)


if __name__ == "__main__":
    main()
