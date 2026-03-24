"""
GitGuard – backend/analytics.py
---------------------------------
Analytics engine for GitGuard.

Computes all stats and aggregates used by:
    - GET /api/stats          → summary stats for the dashboard header
    - GET /api/analytics      → full breakdown for all dashboard charts

All functions query SQLite directly for efficiency.
No external dependencies beyond the standard library.
"""

import sqlite3
import json
from collections import defaultdict, Counter
from datetime import datetime, timezone, timedelta
from typing import Optional

from models import get_connection, row_to_dict


# ══════════════════════════════════════════════════════════════════════════════
# Core Stats  (GET /api/stats)
# ══════════════════════════════════════════════════════════════════════════════

def get_summary_stats() -> dict:
    """
    Returns high-level summary statistics for the dashboard header cards.

    Returns:
        {
            total_commits:       int   — total hook events recorded
            total_passed:        int   — events with status = "pass"
            total_failed:        int   — events with status = "fail"
            pass_rate:           float — percentage of passing events (0–100)
            failed_hooks:        int   — alias for total_failed
            most_common_error:   str   — most frequent violation message
            most_active_hook:    str   — hook_name with most records
            hooks_this_week:     int   — events in last 7 days
            hooks_today:         int   — events in last 24 hours
            avg_daily_commits:   float — average events per day (last 30 days)
        }
    """
    conn = get_connection()
    try:
        # ── Total counts ──────────────────────────────────────────────────
        row = conn.execute("""
            SELECT
                COUNT(*)                                   AS total,
                SUM(CASE WHEN status='pass' THEN 1 ELSE 0 END) AS passed,
                SUM(CASE WHEN status='fail' THEN 1 ELSE 0 END) AS failed
            FROM hook_results
        """).fetchone()

        total   = row["total"]   or 0
        passed  = row["passed"]  or 0
        failed  = row["failed"]  or 0
        pass_rate = round((passed / total * 100), 1) if total > 0 else 0.0

        # ── Most active hook ──────────────────────────────────────────────
        active_row = conn.execute("""
            SELECT hook_name, COUNT(*) AS cnt
            FROM hook_results
            GROUP BY hook_name
            ORDER BY cnt DESC
            LIMIT 1
        """).fetchone()
        most_active_hook = active_row["hook_name"] if active_row else "—"

        # ── Hooks this week / today ───────────────────────────────────────
        now_utc = datetime.now(timezone.utc)
        week_ago   = (now_utc - timedelta(days=7)).isoformat()
        day_ago    = (now_utc - timedelta(hours=24)).isoformat()
        month_ago  = (now_utc - timedelta(days=30)).isoformat()

        week_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM hook_results WHERE created_at >= ?",
            (week_ago,)
        ).fetchone()
        hooks_this_week = week_row["cnt"] if week_row else 0

        today_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM hook_results WHERE created_at >= ?",
            (day_ago,)
        ).fetchone()
        hooks_today = today_row["cnt"] if today_row else 0

        month_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM hook_results WHERE created_at >= ?",
            (month_ago,)
        ).fetchone()
        month_total = month_row["cnt"] if month_row else 0
        avg_daily = round(month_total / 30, 1)

        # ── Most common error ─────────────────────────────────────────────
        most_common_error = _get_most_common_violation(conn)

    finally:
        conn.close()

    return {
        "total_commits":     total,
        "total_passed":      passed,
        "total_failed":      failed,
        "pass_rate":         pass_rate,
        "failed_hooks":      failed,          # alias used by dashboard
        "most_common_error": most_common_error,
        "most_active_hook":  most_active_hook,
        "hooks_this_week":   hooks_this_week,
        "hooks_today":       hooks_today,
        "avg_daily_commits": avg_daily,
    }


def _get_most_common_violation(conn: sqlite3.Connection) -> str:
    """
    Scans all violation JSON arrays and returns the most frequent
    violation string fragment (first 80 chars).

    Args:
        conn: An open SQLite connection.

    Returns:
        The most common violation string, or "None" if no failures exist.
    """
    rows = conn.execute(
        "SELECT violations FROM hook_results WHERE status='fail' AND violations != '[]'"
    ).fetchall()

    if not rows:
        return "None"

    counter: Counter = Counter()
    for row in rows:
        raw = row["violations"] or "[]"
        try:
            items = json.loads(raw)
            for item in items:
                # Truncate to a comparable key (first 80 chars)
                key = str(item)[:80].strip()
                if key:
                    counter[key] += 1
        except (json.JSONDecodeError, TypeError):
            continue

    if not counter:
        return "None"

    most_common, _ = counter.most_common(1)[0]
    return most_common


# ══════════════════════════════════════════════════════════════════════════════
# Full Analytics  (GET /api/analytics)
# ══════════════════════════════════════════════════════════════════════════════

def get_full_analytics() -> dict:
    """
    Returns the complete analytics payload for all dashboard charts.

    Returns:
        {
            pass_fail_chart:         { labels, data, colors }
            commit_types_chart:      { labels, data }
            hook_breakdown:          { labels, pass_counts, fail_counts }
            top_violations:          [ { violation, count } ]
            activity_timeline:       [ { date, count } ]   last 30 days
            branch_activity:         [ { branch, count } ]
            hourly_distribution:     [ { hour, count } ]
            recent_failures:         [ { ...record } ]     last 10 failures
            summary:                 { ...get_summary_stats() }
        }
    """
    conn = get_connection()
    try:
        summary          = get_summary_stats()
        pass_fail        = _pass_fail_chart(conn)
        commit_types     = _commit_types_chart(conn)
        hook_breakdown   = _hook_breakdown(conn)
        top_violations   = _top_violations(conn, limit=10)
        activity         = _activity_timeline(conn, days=30)
        branch_activity  = _branch_activity(conn, limit=8)
        hourly           = _hourly_distribution(conn)
        recent_failures  = _recent_failures(conn, limit=10)
    finally:
        conn.close()

    return {
        "summary":             summary,
        "pass_fail_chart":     pass_fail,
        "commit_types_chart":  commit_types,
        "hook_breakdown":      hook_breakdown,
        "top_violations":      top_violations,
        "activity_timeline":   activity,
        "branch_activity":     branch_activity,
        "hourly_distribution": hourly,
        "recent_failures":     recent_failures,
    }


# ── Chart builders ─────────────────────────────────────────────────────────────

def _pass_fail_chart(conn: sqlite3.Connection) -> dict:
    """
    Data for the Pass vs Fail doughnut chart.
    """
    rows = conn.execute("""
        SELECT status, COUNT(*) AS cnt
        FROM hook_results
        GROUP BY status
    """).fetchall()

    counts = {"pass": 0, "fail": 0, "error": 0}
    for row in rows:
        counts[row["status"]] = row["cnt"]

    return {
        "labels": ["Pass", "Fail", "Error"],
        "data":   [counts["pass"], counts["fail"], counts["error"]],
        "colors": ["#22c55e", "#ef4444", "#f97316"],
    }


def _commit_types_chart(conn: sqlite3.Connection) -> dict:
    """
    Data for the Commit Types bar/pie chart.
    Only includes rows where commit_type is not empty.
    """
    rows = conn.execute("""
        SELECT commit_type, COUNT(*) AS cnt
        FROM hook_results
        WHERE commit_type != '' AND commit_type IS NOT NULL
        GROUP BY commit_type
        ORDER BY cnt DESC
        LIMIT 12
    """).fetchall()

    labels = [r["commit_type"] for r in rows]
    data   = [r["cnt"]         for r in rows]

    return {"labels": labels, "data": data}


def _hook_breakdown(conn: sqlite3.Connection) -> dict:
    """
    Data for the Hook Breakdown grouped bar chart.
    Shows pass/fail counts per hook.
    """
    rows = conn.execute("""
        SELECT
            hook_name,
            SUM(CASE WHEN status='pass' THEN 1 ELSE 0 END) AS passed,
            SUM(CASE WHEN status='fail' THEN 1 ELSE 0 END) AS failed
        FROM hook_results
        GROUP BY hook_name
        ORDER BY (passed + failed) DESC
    """).fetchall()

    labels      = [r["hook_name"] for r in rows]
    pass_counts = [r["passed"]    for r in rows]
    fail_counts = [r["failed"]    for r in rows]

    return {
        "labels":      labels,
        "pass_counts": pass_counts,
        "fail_counts": fail_counts,
    }


def _top_violations(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    """
    Returns the top N most frequent violation strings.
    Parses the JSON violations array from each failed record.
    """
    rows = conn.execute(
        "SELECT violations FROM hook_results WHERE status='fail'"
    ).fetchall()

    counter: Counter = Counter()
    for row in rows:
        raw = row["violations"] or "[]"
        try:
            items = json.loads(raw)
            for item in items:
                key = str(item)[:100].strip()
                if key:
                    counter[key] += 1
        except (json.JSONDecodeError, TypeError):
            continue

    return [
        {"violation": v, "count": c}
        for v, c in counter.most_common(limit)
    ]


def _activity_timeline(conn: sqlite3.Connection, days: int = 30) -> list[dict]:
    """
    Returns daily hook event counts for the last N days.
    Used for the activity timeline line chart.
    """
    now_utc   = datetime.now(timezone.utc)
    since     = (now_utc - timedelta(days=days)).isoformat()

    rows = conn.execute("""
        SELECT
            DATE(created_at) AS day,
            COUNT(*)         AS cnt
        FROM hook_results
        WHERE created_at >= ?
        GROUP BY day
        ORDER BY day ASC
    """, (since,)).fetchall()

    # Build full date range (fill gaps with 0)
    date_map: dict[str, int] = {r["day"]: r["cnt"] for r in rows}
    result = []
    for i in range(days):
        day = (now_utc - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        result.append({"date": day, "count": date_map.get(day, 0)})

    return result


def _branch_activity(conn: sqlite3.Connection, limit: int = 8) -> list[dict]:
    """
    Returns the most active branches by total hook event count.
    """
    rows = conn.execute("""
        SELECT branch, COUNT(*) AS cnt
        FROM hook_results
        WHERE branch != '' AND branch IS NOT NULL
        GROUP BY branch
        ORDER BY cnt DESC
        LIMIT ?
    """, (limit,)).fetchall()

    return [{"branch": r["branch"], "count": r["cnt"]} for r in rows]


def _hourly_distribution(conn: sqlite3.Connection) -> list[dict]:
    """
    Returns hook event counts grouped by hour of day (0–23).
    Useful for identifying peak commit times.
    """
    rows = conn.execute("""
        SELECT
            CAST(strftime('%H', created_at) AS INTEGER) AS hour,
            COUNT(*) AS cnt
        FROM hook_results
        GROUP BY hour
        ORDER BY hour ASC
    """).fetchall()

    hour_map = {r["hour"]: r["cnt"] for r in rows}
    return [
        {"hour": h, "count": hour_map.get(h, 0)}
        for h in range(24)
    ]


def _recent_failures(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    """
    Returns the N most recent failed hook events.
    Used for the Recent Failures table on the dashboard.
    """
    rows = conn.execute("""
        SELECT *
        FROM hook_results
        WHERE status = 'fail'
        ORDER BY created_at DESC
        LIMIT ?
    """, (limit,)).fetchall()

    results = []
    for row in rows:
        d = row_to_dict(row)
        # Truncate violations list to first 3 for display
        if isinstance(d.get("violations"), list):
            d["violations_preview"] = d["violations"][:3]
        results.append(d)

    return results


# ══════════════════════════════════════════════════════════════════════════════
# Health Check
# ══════════════════════════════════════════════════════════════════════════════

def get_db_health() -> dict:
    """
    Returns database health information for the /api/health endpoint.
    """
    import os
    from models import DB_PATH

    try:
        conn = get_connection()
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM hook_results"
        ).fetchone()
        conn.close()
        total_records = row["cnt"]
        db_ok = True
    except Exception as e:
        total_records = -1
        db_ok = False

    db_size_bytes = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0

    return {
        "database_ok":    db_ok,
        "total_records":  total_records,
        "db_path":        DB_PATH,
        "db_size_bytes":  db_size_bytes,
        "db_size_kb":     round(db_size_bytes / 1024, 2),
    }
