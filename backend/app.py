"""
GitGuard – backend/app.py
---------------------------
Flask application factory and entry point.

Responsibilities:
    - Creates and configures the Flask app instance
    - Registers the API Blueprint (routes.py)
    - Initializes the SQLite database on startup
    - Configures structured logging
    - Handles CORS for the dashboard
    - Provides a root health route
    - Runs the development server when executed directly

Usage:
    Development:
        python app.py

    Production (via gunicorn):
        gunicorn --bind 0.0.0.0:5000 --workers 2 app:app

    Docker:
        Built and run via docker/docker-compose.yml
"""

import os
import sys
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone

from flask import Flask, jsonify
from flask_cors import CORS

# Add backend/ to path so sibling modules (models, routes, analytics) resolve
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import models
from routes import api


# ══════════════════════════════════════════════════════════════════════════════
# Configuration
# ══════════════════════════════════════════════════════════════════════════════

BASE_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR     = os.path.join(BASE_DIR, "logs")
LOG_FILE    = os.path.join(LOG_DIR, "gitguard.log")

# Ensure log directory exists
os.makedirs(LOG_DIR, exist_ok=True)


class Config:
    """Base configuration shared by all environments."""
    SECRET_KEY          = os.environ.get("SECRET_KEY", "gitguard-dev-secret-change-in-prod")
    DEBUG               = False
    TESTING             = False
    JSON_SORT_KEYS      = False
    MAX_CONTENT_LENGTH  = 2 * 1024 * 1024   # 2MB max request body


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False


class TestingConfig(Config):
    TESTING = True
    DEBUG   = True


CONFIG_MAP = {
    "development": DevelopmentConfig,
    "production":  ProductionConfig,
    "testing":     TestingConfig,
}


# ══════════════════════════════════════════════════════════════════════════════
# Logging Setup
# ══════════════════════════════════════════════════════════════════════════════

def configure_logging(app: Flask) -> None:
    """
    Sets up:
        - Console handler (INFO level)
        - Rotating file handler  (DEBUG level, 5MB max, 3 backups)
    """
    log_format = logging.Formatter(
        "[%(asctime)s] %(levelname)-8s %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Console
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(log_format)

    # Rotating file
    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=5 * 1024 * 1024,   # 5MB
        backupCount=3,
        encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(log_format)

    # Apply to Flask logger
    app.logger.setLevel(logging.DEBUG)
    app.logger.addHandler(console_handler)
    app.logger.addHandler(file_handler)

    # Silence noisy Werkzeug request logs in production
    if not app.debug:
        logging.getLogger("werkzeug").setLevel(logging.WARNING)


# ══════════════════════════════════════════════════════════════════════════════
# Application Factory
# ══════════════════════════════════════════════════════════════════════════════

def create_app(env: str = None) -> Flask:
    """
    Flask application factory.

    Args:
        env: One of "development" | "production" | "testing".
             Falls back to FLASK_ENV environment variable, then "development".

    Returns:
        Configured Flask application instance.
    """
    env = env or os.environ.get("FLASK_ENV", "development")
    config_class = CONFIG_MAP.get(env, DevelopmentConfig)

    app = Flask(__name__)
    app.config.from_object(config_class)

    # ── CORS ──────────────────────────────────────────────────────────────
    # Allow the dashboard (served from any origin in dev) to call the API.
    # In production, restrict origins to your actual domain.
    CORS(
        app,
        resources={r"/api/*": {"origins": "*"}},
        supports_credentials=False,
    )

    # ── Logging ───────────────────────────────────────────────────────────
    configure_logging(app)

    # ── Database ──────────────────────────────────────────────────────────
    with app.app_context():
        try:
            models.init_db()
            app.logger.info(f"Database initialized at: {models.get_db_path()}")
        except Exception as e:
            app.logger.critical(f"Failed to initialize database: {e}", exc_info=True)
            raise

    # ── Register Blueprints ───────────────────────────────────────────────
    app.register_blueprint(api)
    app.logger.info("API Blueprint registered at /api")

    # ── Root route ────────────────────────────────────────────────────────
    @app.route("/")
    def root():
        """Root endpoint — confirms the service is running."""
        return jsonify({
            "service":     "GitGuard API",
            "version":     "1.0.0",
            "status":      "running",
            "environment": env,
            "docs":        "/api/health",
            "endpoints": {
                "store_result": "POST /api/hook-result",
                "get_results":  "GET  /api/results",
                "get_stats":    "GET  /api/stats",
                "get_analytics":"GET  /api/analytics",
                "health":       "GET  /api/health",
            },
            "server_time_utc": datetime.now(timezone.utc).isoformat(),
        })

    # ── Request lifecycle hooks ───────────────────────────────────────────
    @app.before_request
    def log_request():
        from flask import request
        app.logger.debug(
            f"→ {request.method} {request.path} "
            f"[{request.content_type}] {request.content_length or 0}B"
        )

    @app.after_request
    def add_security_headers(response):
        """Adds basic security headers to every response."""
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"]        = "DENY"
        response.headers["X-GitGuard-Version"]     = "1.0.0"
        return response

    # ── Global error handlers ─────────────────────────────────────────────
    @app.errorhandler(404)
    def page_not_found(e):
        return jsonify({
            "success": False,
            "error":   f"Route not found. See GET / for available endpoints.",
            "data":    None,
        }), 404

    @app.errorhandler(500)
    def server_error(e):
        app.logger.error(f"Unhandled 500 error: {e}", exc_info=True)
        return jsonify({
            "success": False,
            "error":   "Internal server error.",
            "data":    None,
        }), 500

    @app.errorhandler(413)
    def request_too_large(e):
        return jsonify({
            "success": False,
            "error":   "Request body too large. Max size is 2MB.",
            "data":    None,
        }), 413

    app.logger.info(
        f"GitGuard API started | env={env} | debug={app.debug} | "
        f"db={models.get_db_path()}"
    )

    return app


# ══════════════════════════════════════════════════════════════════════════════
# Entry Point
# ══════════════════════════════════════════════════════════════════════════════

# Module-level app instance (used by gunicorn and Docker)
app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    host = os.environ.get("HOST", "0.0.0.0")

    print()
    print("╔══════════════════════════════════════════════════════════╗")
    print("║         GitGuard API  –  Starting Server                 ║")
    print("╚══════════════════════════════════════════════════════════╝")
    print(f"  Host    : {host}")
    print(f"  Port    : {port}")
    print(f"  Debug   : {app.debug}")
    print(f"  DB      : {models.get_db_path()}")
    print(f"  Logs    : {LOG_FILE}")
    print()
    print("  Endpoints:")
    print("    GET  http://localhost:5000/")
    print("    POST http://localhost:5000/api/hook-result")
    print("    GET  http://localhost:5000/api/results")
    print("    GET  http://localhost:5000/api/stats")
    print("    GET  http://localhost:5000/api/analytics")
    print("    GET  http://localhost:5000/api/health")
    print()

    app.run(host=host, port=port, debug=app.debug)
