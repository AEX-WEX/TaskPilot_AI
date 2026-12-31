# TaskPilot AI backend image (API, Celery worker and scheduler all use this image)
FROM python:3.12-slim

# No .pyc files, and log lines appear at once instead of being buffered.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# curl is used by the health check below.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy only the requirements first, so Docker reuses this slow layer when just the code changes.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as a normal user, not root. It needs write access to the upload folder.
RUN mkdir -p /data/uploads \
    && useradd --create-home --uid 10001 taskpilot \
    && chown -R taskpilot:taskpilot /app /data

USER taskpilot

EXPOSE 8000

# Checks the API. The worker and scheduler containers do not listen on this port.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# Update the database schema first, then start the API. docker-compose.yml replaces this command for the
# worker and scheduler.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
