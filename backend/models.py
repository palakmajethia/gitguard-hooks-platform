"""
GitGuard – backend/models.py
------------------------------
Database layer for GitGuard.

Handles:
    - SQLite connection management
    - Schema creation & migrations
    - All CRUD operations for hook results
    - Data validation before insert

Schema:
    hook_results table:
        id              INTEGER  PRIMARY KEY AUTOINCREMENT
        hook_name       TEXT     NOT NULL   (e.g. "pre-commit", "secret_scanner")
        status          TEXT     NOT NULL   ("pass" | "fail")
        source          TEXT               (which git hook triggered this)
        remote          TEXT               (remote name for pre-push events)
        message         TEXT               (human-readable summary)
        violations      TEXT               (JSON array of violation strings)
        details         TEXT               (JSON object with extra metadata)
        commit_type     TEXT               (parsed commit type: feat, fix, etc.)
        branch          TEXT               (git branch name at time of hook)
        created_at      TEXT     NOT NULL  (ISO 8601 timestamp)
"""

import sqlite3
import json
import os
import subprocess
from datetime import datetime, timezone
from typing import Optional

# ── Config ─────────────────────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "database", "results.db")

# Ensure database directory exists
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


# ── Allowed values ─────────────────────────────────────────────────────────────
VALID_STATUSES = {"pass", "fail", "error"}
VALID_HOOK_NAMES = {
    "file_size_checker",
    "secret_scanner",
    "commit_validator",
    "test_runner",
    "pre-commit",
    "commit-msg",
    "pre-push",
}


# ══════════════════════════════════════════════════════════════════════════════
# Connection Management
# ══════════════════════════════════════════════════════════════════════════════

def get_connection() -> sqlite3.Connection:
    """
    Opens and returns a SQLite connection with:
        - Row factory set to sqlite3.Row (dict-like access)
        - WAL journal mode (safe for concurrent reads)
        - Foreign keys enabled
        - 30s timeout to handle lock contention gracefully
    """
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_db_path() -> str:
    """Returns the absolute path to the SQLite database file."""
    return DB_PATH


# ══════════════════════════════════════════════════════════════════════════════
# Schema Initialization
# ══════════════════════════════════════════════════════════════════════════════

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS hook_results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    hook_name   TEXT    NOT NULL,
    status      TEXT    NOT NULL CHECK(status IN ('pass', 'fail', 'error')),
    source      TEXT    DEFAULT '',
    remote      TEXT    DEFAULT '',
    message     TEXT    DEFAULT '',
    violations  TEXT    DEFAULT '[]',
    details     TEXT    DEFAULT '{}',
    commit_type TEXT    DEFAULT '',
    branch      TEXT    DEFAULT '',
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_hook_results_hook_name
    ON hook_results(hook_name);

CREATE INDEX IF NOT EXISTS idx_hook_results_status
    ON hook_results(status);

CREATE INDEX IF NOT EXISTS idx_hook_results_created_at
    ON hook_results(created_at);

CREATE INDEX IF NOT EXISTS idx_hook_results_commit_type
    ON hook_results(commit_type);
"""


def init_db() -> None:
    """
    Creates the database schema if it doesn't already exist.
    Safe to call multiple times (uses CREATE IF NOT EXISTS).
    Called automatically when the Flask app starts.
    """
    conn = get_connection()
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def now_iso() -> str:
    """Returns the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def get_current_branch() -> str:
    """
    Attempts to detect the current git branch name.
    Returns empty string if not in a git repo.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except Exception:
        return ""


def row_to_dict(row: sqlite3.Row) -> dict:
    """
    Converts a sqlite3.Row to a plain Python dict.
    Safely deserializes JSON fields (violations, details).
    """
    d = dict(row)

    # Deserialize JSON fields
    for json_field in ("violations", "details"):
        raw = d.get(json_field, "")
        if isinstance(raw, str) and raw:
            try:
                d[json_field] = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                d[json_field] = [] if json_field == "violations" else {}
        else:
            d[json_field] = [] if json_field == "violations" else {}

    return d


def validate_payload(data: dict) -> tuple[bool, str]:
    """
    Validates an incoming hook result payload.

    Args:
        data: The raw dict from the POST request body.

    Returns:
        (is_valid: bool, error_message: str)
    """
    if not isinstance(data, dict):
        return False, "Request body must be a JSON object."

    # Required fields
    if not data.get("hook_name"):
        return False, "Missing required field: hook_name"
    if not data.get("status"):
        return False, "Missing required field: status"

    # Validate status
    if data["status"] not in VALID_STATUSES:
        return False, (
            f"Invalid status: '{data['status']}'. "
            f"Must be one of: {', '.join(sorted(VALID_STATUSES))}"
        )

    return True, ""


# ══════════════════════════════════════════════════════════════════════════════
# CRUD Operations
# ══════════════════════════════════════════════════════════════════════════════

def insert_result(data: dict) -> dict:
    """
    Inserts a new hook result record into the database.

    Args:
        data: Validated hook result dict. Expected keys:
            - hook_name     (str, required)
            - status        (str, required: "pass"|"fail"|"error")
            - source        (str, optional)
            - remote        (str, optional)
            - message       (str, optional)
            - violations    (list[str], optional)
            - details       (dict, optional)
            - commit_type   (str, optional)
            - branch        (str, optional — auto-detected if absent)

    Returns:
        The newly inserted record as a dict.
    """
    branch = data.get("branch") or get_current_branch()
    commit_type = data.get("commit_type", "")

    # Auto-extract commit_type from details if commit_validator ran
    if not commit_type and isinstance(data.get("details"), dict):
        commit_type = data["details"].get("type", "")

    conn = get_connection()
    try:
        cursor = conn.execute(
            """
            INSERT INTO hook_results
                (hook_name, status, source, remote, message,
                 violations, details, commit_type, branch, created_at)
            VALUES
                (:hook_name, :status, :source, :remote, :message,
                 :violations, :details, :commit_type, :branch, :created_at)
            """,
            {
                "hook_name":   data["hook_name"],
                "status":      data["status"],
                "source":      data.get("source", ""),
                "remote":      data.get("remote", ""),
                "message":     data.get("message", ""),
                "violations":  json.dumps(data.get("violations", [])),
                "details":     json.dumps(data.get("details", {})),
                "commit_type": commit_type,
                "branch":      branch,
                "created_at":  data.get("created_at") or now_iso(),
            }
        )
        conn.commit()
        record_id = cursor.lastrowid
    finally:
        conn.close()

    return get_result_by_id(record_id)


def get_result_by_id(record_id: int) -> Optional[dict]:
    """
    Fetches a single hook result by its primary key.

    Args:
        record_id: The integer ID of the record.

    Returns:
        A dict representing the record, or None if not found.
    """
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM hook_results WHERE id = ?",
            (record_id,)
        ).fetchone()
    finally:
        conn.close()

    return row_to_dict(row) if row else None


def get_all_results(
    limit: int = 200,
    offset: int = 0,
    hook_name: Optional[str] = None,
    status: Optional[str] = None,
    branch: Optional[str] = None,
) -> list[dict]:
    """
    Returns a paginated list of hook results, newest first.

    Args:
        limit:      Max number of records to return (default 200, max 1000).
        offset:     Number of records to skip for pagination.
        hook_name:  Optional filter by hook name.
        status:     Optional filter by status ("pass" or "fail").
        branch:     Optional filter by branch name.

    Returns:
        List of record dicts.
    """
    limit = min(int(limit), 1000)
    offset = max(int(offset), 0)

    conditions = []
    params: list = []

    if hook_name:
        conditions.append("hook_name = ?")
        params.append(hook_name)
    if status:
        conditions.append("status = ?")
        params.append(status)
    if branch:
        conditions.append("branch = ?")
        params.append(branch)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT * FROM hook_results
        {where_clause}
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
    """
    params.extend([limit, offset])

    conn = get_connection()
    try:
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    return [row_to_dict(r) for r in rows]


def get_total_count(
    hook_name: Optional[str] = None,
    status: Optional[str] = None,
) -> int:
    """Returns total number of records matching optional filters."""
    conditions = []
    params: list = []

    if hook_name:
        conditions.append("hook_name = ?")
        params.append(hook_name)
    if status:
        conditions.append("status = ?")
        params.append(status)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    conn = get_connection()
    try:
        row = conn.execute(
            f"SELECT COUNT(*) as cnt FROM hook_results {where_clause}",
            params
        ).fetchone()
    finally:
        conn.close()

    return row["cnt"] if row else 0


def delete_result(record_id: int) -> bool:
    """
    Deletes a single record by ID.

    Returns:
        True if deleted, False if record not found.
    """
    conn = get_connection()
    try:
        cursor = conn.execute(
            "DELETE FROM hook_results WHERE id = ?",
            (record_id,)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def clear_all_results() -> int:
    """
    Deletes ALL records from hook_results.
    Used for testing or dashboard reset.

    Returns:
        Number of records deleted.
    """
    conn = get_connection()
    try:
        cursor = conn.execute("DELETE FROM hook_results")
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()
