"""Errors that services and routes raise on purpose.

``app.main`` turns each one into the JSON shape the frontend expects:
``{"error": {"code", "message", "details"}}`` with the matching HTTP status.
"""
from __future__ import annotations

from typing import Any


# Base class. message is shown to the user, so keep it friendly and free of internals.
# code is a stable string for the frontend. A caller can override the default code or status.
class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None,
                 details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.details = details


class BadRequestError(AppError):
    status_code = 400
    code = "bad_request"


class UnauthorizedError(AppError):
    status_code = 401
    code = "unauthorized"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class ValidationFailedError(AppError):
    status_code = 422
    code = "validation_error"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"


# An outside service (AI model, Gmail) could not be used.
class ProviderUnavailableError(AppError):
    status_code = 503
    code = "provider_unavailable"
