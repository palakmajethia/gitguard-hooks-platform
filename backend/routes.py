"""
GitGuard – backend/routes.py
------------------------------
All Flask route handlers (Blueprint).

Endpoints:
    POST  /api/hook-result      Store a new hook result from a git hook
    GET   /api/results          Return all hook results (paginated, filterable)
    GET   /api/results/<id>     Return a single hook result by ID
    DELETE /api/results/<id>    Delete a single hook result by ID
    GET   /api/stats            Return summary stats for dashboard header
    GET   /api/analytics        Return full analytics payload for all charts
    GET   /api/health           Database health check
    DELETE /api/results         Clear all results (dev/testing only)

All responses follow this envelope structure:
    {
        "success": true | false,
        "data":    <payload> | null,
        "error":   null | "error message",
        "meta":    { ... optional pagination / timing info }
    }
"""

import time
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, current_app

import models
import analytics


# ── Blueprint ──────────────────────────────────────────────────────────────────
api = Blueprint("api", __name__, url_prefix="/api")


# ══════════════════════════════════════════════════════════════════════════════
# Response helpers
# ══════════════════════════════════════════════════════════════════════════════

def success_response(data, status_code: int = 200, meta: dict = None) -> tuple:
    payload = {
        "success": True,
        "data":    data,
        "error":   None,
    }
    if meta:
        payload["meta"] = meta
    return jsonify(payload), status_code


def error_response(message: str, status_code: int = 400) -> tuple:
    payload = {
        "success": False,
        "data":    None,
        "error":   message,
    }
    return jsonify(payload), status_code


# ══════════════════════════════════════════════════════════════════════════════
# POST /api/hook-result
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/hook-result", methods=["POST"])
def store_hook_result():
    """
    Stores a new hook result sent by the API client (send_results.py).

    Request body (JSON):
        {
            "hook_name":  "secret_scanner",      # required
            "status":     "fail",                # required: pass|fail|error
            "source":     "pre-commit",          # optional
            "remote":     "origin",              # optional
            "message":    "Human-readable msg",  # optional
            "violations": ["file.py:12 → ..."],  # optional list
            "details":    { ... },               # optional dict
            "commit_type": "feat",               # optional
            "branch":     "main",                # optional (auto-detected)
        }

    Response 201:
        { "success": true, "data": { ...inserted_record } }
    """
    t_start = time.monotonic()

    # ── Parse JSON body ───────────────────────────────────────────────────
    data = request.get_json(silent=True)
    if data is None:
        return error_response(
            "Request body must be valid JSON with Content-Type: application/json",
            400
        )

    # ── Validate ──────────────────────────────────────────────────────────
    is_valid, err_msg = models.validate_payload(data)
    if not is_valid:
        current_app.logger.warning(f"Invalid hook result payload: {err_msg}")
        return error_response(err_msg, 400)

    # ── Insert ────────────────────────────────────────────────────────────
    try:
        record = models.insert_result(data)
    except Exception as e:
        current_app.logger.error(f"DB insert error: {e}", exc_info=True)
        return error_response("Failed to store hook result. See server logs.", 500)

    elapsed_ms = round((time.monotonic() - t_start) * 1000, 2)

    current_app.logger.info(
        f"Hook result stored → id={record['id']} "
        f"hook={record['hook_name']} status={record['status']} "
        f"({elapsed_ms}ms)"
    )

    return success_response(
        record,
        status_code=201,
        meta={"elapsed_ms": elapsed_ms}
    )


# ══════════════════════════════════════════════════════════════════════════════
# GET /api/results
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/results", methods=["GET"])
def get_results():
    """
    Returns all hook results, newest first, with optional filters.

    Query params:
        limit     int    Max results to return (default 100, max 1000)
        offset    int    Skip N results (for pagination)
        hook_name str    Filter by hook name
        status    str    Filter by status (pass | fail | error)
        branch    str    Filter by branch name

    Response 200:
        {
            "success": true,
            "data": [ { ...record }, ... ],
            "meta": { "total": N, "limit": L, "offset": O, "count": C }
        }
    """
    t_start = time.monotonic()

    limit     = request.args.get("limit",     100,  type=int)
    offset    = request.args.get("offset",    0,    type=int)
    hook_name = request.args.get("hook_name", None, type=str)
    status    = request.args.get("status",    None, type=str)
    branch    = request.args.get("branch",    None, type=str)

    # Clamp limit
    limit = max(1, min(limit, 1000))

    try:
        results = models.get_all_results(
            limit=limit,
            offset=offset,
            hook_name=hook_name,
            status=status,
            branch=branch,
        )
        total = models.get_total_count(hook_name=hook_name, status=status)
    except Exception as e:
        current_app.logger.error(f"DB fetch error: {e}", exc_info=True)
        return error_response("Failed to retrieve results.", 500)

    elapsed_ms = round((time.monotonic() - t_start) * 1000, 2)

    return success_response(
        results,
        meta={
            "total":      total,
            "limit":      limit,
            "offset":     offset,
            "count":      len(results),
            "elapsed_ms": elapsed_ms,
        }
    )


# ══════════════════════════════════════════════════════════════════════════════
# GET /api/results/<id>
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/results/<int:record_id>", methods=["GET"])
def get_result(record_id: int):
    """
    Returns a single hook result by its integer ID.

    Response 200:  { "success": true, "data": { ...record } }
    Response 404:  { "success": false, "error": "Not found" }
    """
    try:
        record = models.get_result_by_id(record_id)
    except Exception as e:
        current_app.logger.error(f"DB fetch error: {e}", exc_info=True)
        return error_response("Failed to retrieve result.", 500)

    if record is None:
        return error_response(f"No result found with id={record_id}", 404)

    return success_response(record)


# ══════════════════════════════════════════════════════════════════════════════
# DELETE /api/results/<id>
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/results/<int:record_id>", methods=["DELETE"])
def delete_result(record_id: int):
    """
    Deletes a single hook result by ID.

    Response 200:  { "success": true, "data": { "deleted_id": N } }
    Response 404:  { "success": false, "error": "Not found" }
    """
    try:
        deleted = models.delete_result(record_id)
    except Exception as e:
        current_app.logger.error(f"DB delete error: {e}", exc_info=True)
        return error_response("Failed to delete result.", 500)

    if not deleted:
        return error_response(f"No result found with id={record_id}", 404)

    return success_response({"deleted_id": record_id})


# ══════════════════════════════════════════════════════════════════════════════
# DELETE /api/results  (clear all — dev/testing only)
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/results", methods=["DELETE"])
def clear_results():
    """
    Deletes ALL hook results. Intended for testing / dashboard reset.
    Protected by a required query param: ?confirm=yes

    Response 200:  { "success": true, "data": { "deleted_count": N } }
    Response 400:  Missing confirmation
    """
    confirm = request.args.get("confirm", "")
    if confirm.lower() != "yes":
        return error_response(
            "Add ?confirm=yes to the request to clear all results.", 400
        )

    try:
        count = models.clear_all_results()
    except Exception as e:
        current_app.logger.error(f"DB clear error: {e}", exc_info=True)
        return error_response("Failed to clear results.", 500)

    current_app.logger.warning(f"All hook results cleared ({count} records deleted).")
    return success_response({"deleted_count": count})


# ══════════════════════════════════════════════════════════════════════════════
# GET /api/stats
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/stats", methods=["GET"])
def get_stats():
    """
    Returns summary statistics for the dashboard header.

    Response 200:
        {
            "success": true,
            "data": {
                "total_commits":     int,
                "total_passed":      int,
                "total_failed":      int,
                "pass_rate":         float,
                "failed_hooks":      int,
                "most_common_error": str,
                "most_active_hook":  str,
                "hooks_this_week":   int,
                "hooks_today":       int,
                "avg_daily_commits": float
            }
        }
    """
    t_start = time.monotonic()

    try:
        stats = analytics.get_summary_stats()
    except Exception as e:
        current_app.logger.error(f"Analytics stats error: {e}", exc_info=True)
        return error_response("Failed to compute stats.", 500)

    elapsed_ms = round((time.monotonic() - t_start) * 1000, 2)

    return success_response(stats, meta={"elapsed_ms": elapsed_ms})


# ══════════════════════════════════════════════════════════════════════════════
# GET /api/analytics
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/analytics", methods=["GET"])
def get_analytics():
    """
    Returns the full analytics payload for all dashboard charts.

    Response 200:
        {
            "success": true,
            "data": {
                "summary":             { ...stats },
                "pass_fail_chart":     { labels, data, colors },
                "commit_types_chart":  { labels, data },
                "hook_breakdown":      { labels, pass_counts, fail_counts },
                "top_violations":      [ { violation, count } ],
                "activity_timeline":   [ { date, count } ],
                "branch_activity":     [ { branch, count } ],
                "hourly_distribution": [ { hour, count } ],
                "recent_failures":     [ { ...record } ]
            }
        }
    """
    t_start = time.monotonic()

    try:
        data = analytics.get_full_analytics()
    except Exception as e:
        current_app.logger.error(f"Analytics full error: {e}", exc_info=True)
        return error_response("Failed to compute analytics.", 500)

    elapsed_ms = round((time.monotonic() - t_start) * 1000, 2)

    return success_response(data, meta={"elapsed_ms": elapsed_ms})


# ══════════════════════════════════════════════════════════════════════════════
# GET /api/health
# ══════════════════════════════════════════════════════════════════════════════

@api.route("/health", methods=["GET"])
def health_check():
    """
    Returns service health information.
    Used by Docker healthcheck and monitoring tools.

    Response 200:
        {
            "success": true,
            "data": {
                "status":          "healthy",
                "database_ok":     true,
                "total_records":   N,
                "db_size_kb":      N,
                "server_time_utc": "ISO string"
            }
        }
    """
    try:
        db_health = analytics.get_db_health()
    except Exception as e:
        return error_response(f"Health check failed: {e}", 503)

    return success_response({
        "status":          "healthy" if db_health["database_ok"] else "degraded",
        "database_ok":     db_health["database_ok"],
        "total_records":   db_health["total_records"],
        "db_path":         db_health["db_path"],
        "db_size_kb":      db_health["db_size_kb"],
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
    })


# ══════════════════════════════════════════════════════════════════════════════
# Error handlers (registered on the blueprint)
# ══════════════════════════════════════════════════════════════════════════════

@api.errorhandler(404)
def not_found(e):
    return error_response("Endpoint not found.", 404)


@api.errorhandler(405)
def method_not_allowed(e):
    return error_response("HTTP method not allowed on this endpoint.", 405)


@api.errorhandler(500)
def internal_error(e):
    return error_response("Internal server error.", 500)
