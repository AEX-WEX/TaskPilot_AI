"""Structured logging setup (structlog), shared by the API and the background workers.

Log calls use an event name plus fields: ``log.info("request", path=..., ms=...)``.
"""
from __future__ import annotations

import logging
import sys

import structlog

from app.core.config import settings


def configure_logging() -> None:
    """Set up structlog and the standard logging module. Safe to call more than once."""
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    # Readable text while developing, one JSON object per line everywhere else.
    if settings.app_env == "development":
        renderer = structlog.dev.ConsoleRenderer(colors=False)
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=shared_processors + [renderer],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )
    # force=True replaces handlers that were set earlier, for example by uvicorn or Celery.
    logging.basicConfig(level=level, format="%(message)s", stream=sys.stdout, force=True)
    # These libraries log every request or query at INFO, so only their warnings are kept.
    for noisy in ("uvicorn.access", "sqlalchemy.engine", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))


def get_logger(name: str = "taskpilot"):
    return structlog.get_logger(name)
