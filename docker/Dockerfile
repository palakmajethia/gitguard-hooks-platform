# =============================================================================
# GitGuard – docker/Dockerfile
# =============================================================================
# Multi-stage build for the GitGuard Flask backend.
#
# Stage 1 (builder): Installs Python dependencies into a virtual environment
# Stage 2 (runtime): Copies only the venv and app code — no build tools
#
# Result: Lean production image (~120MB) with no pip or compiler in prod.
#
# Build:
#   docker build -f docker/Dockerfile -t gitguard:latest .
#
# Run:
#   docker run -p 5000:5000 -v $(pwd)/database:/app/database gitguard:latest
# =============================================================================


# ── Stage 1: Builder ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder

# Metadata
LABEL maintainer="GitGuard"
LABEL description="GitGuard – Intelligent Git Hooks Platform (builder)"

# Prevent Python from writing .pyc files and enable unbuffered output
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Install build dependencies (needed for some wheels)
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libffi-dev \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment
RUN python -m venv /build/venv
ENV PATH="/build/venv/bin:$PATH"

# Install Python dependencies
# Copy only requirements first to leverage Docker layer cache
COPY requirements.txt .
RUN pip install --upgrade pip \
    && pip install -r requirements.txt


# ── Stage 2: Runtime ─────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

LABEL maintainer="GitGuard"
LABEL description="GitGuard – Intelligent Git Hooks Platform"
LABEL version="1.0.0"

# Runtime environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_ENV=production \
    PORT=5000 \
    HOST=0.0.0.0 \
    # Copy venv from builder into PATH
    PATH="/app/venv/bin:$PATH" \
    PYTHONPATH="/app/backend"

# Install only runtime system dependencies (no gcc/build tools)
RUN apt-get update && apt-get install -y --no-install-recommends \
        # Required for SQLite WAL mode file locking
        libsqlite3-0 \
        # curl is used by the Docker healthcheck
        curl \
    && rm -rf /var/lib/apt/lists/* \
    # Create a non-root user for security
    && groupadd --gid 1001 gitguard \
    && useradd  --uid 1001 --gid gitguard --shell /bin/bash --create-home gitguard

WORKDIR /app

# Copy virtual environment from builder stage
COPY --from=builder /build/venv ./venv

# Copy application source code
COPY backend/        ./backend/
COPY api_client/     ./api_client/
COPY hook_scripts/   ./hook_scripts/
COPY requirements.txt .

# Create required runtime directories and set ownership
RUN mkdir -p database logs \
    && chown -R gitguard:gitguard /app

# Switch to non-root user
USER gitguard

# Expose the Flask API port
EXPOSE 5000

# ── Health check ──────────────────────────────────────────────────────────────
# Docker will mark the container as unhealthy if this fails 3 times
HEALTHCHECK \
    --interval=30s \
    --timeout=10s \
    --start-period=15s \
    --retries=3 \
    CMD curl -f http://localhost:5000/api/health || exit 1

# ── Entrypoint ────────────────────────────────────────────────────────────────
# Use gunicorn in production for multi-worker WSGI serving.
# Workers = 2 * CPU cores + 1  (2 workers is safe for SQLite)
CMD ["gunicorn", \
     "--bind",          "0.0.0.0:5000", \
     "--workers",       "2", \
     "--threads",       "2", \
     "--worker-class",  "sync", \
     "--timeout",       "60", \
     "--keep-alive",    "5", \
     "--access-logfile", "-", \
     "--error-logfile",  "-", \
     "--log-level",     "info", \
     "--chdir",         "/app/backend", \
     "app:app"]
