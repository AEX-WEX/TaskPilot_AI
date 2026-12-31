"""TaskPilot AI — FastAPI application entrypoint.

Creates the ``app`` object that uvicorn runs: startup and shutdown, middleware, error handlers and
the ``/api/v1`` routes. Business logic lives in ``app.services``, not here.
"""
from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.core.config import settings
from app.core.db import engine
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.core.rate_limit import RateLimitMiddleware
from app.graphs.checkpointer import close_checkpointer, init_checkpointer
from app.graphs.task_graph import reset_graph_cache

configure_logging()
log = get_logger("app.main")


def _configure_observability(app: FastAPI) -> None:
    """Optional observability: OpenTelemetry (OTLP endpoint) and Langfuse. Never required.

    Packages are imported only when configured, and a setup failure is logged and ignored.
    """
    app.state.observability = {"otel": False, "langfuse": False}
    if settings.otel_exporter_otlp_endpoint:
        try:
            from opentelemetry import trace
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider = TracerProvider(resource=Resource.create({"service.name": "taskpilot-backend"}))
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)))
            trace.set_tracer_provider(provider)
            FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
            app.state.observability["otel"] = True
        except Exception as exc:  # noqa: BLE001
            log.warning("otel_setup_skipped", error=str(exc)[:200])
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        try:
            import os

            os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key)
            os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key)
            if settings.langfuse_host:
                os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)
            from langfuse.langchain import CallbackHandler  # type: ignore

            app.state.langfuse_handler = CallbackHandler()
            app.state.observability["langfuse"] = True
        except Exception as exc:  # noqa: BLE001
            log.warning("langfuse_setup_skipped", error=str(exc)[:200])


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup work before ``yield``, cleanup after it. A failed optional part is logged, not fatal."""
    configure_logging()
    log.info("startup", app=settings.app_name, version=settings.app_version, env=settings.app_env)
    # The default secret is public in the source, so anyone could forge login tokens with it.
    if settings.is_production and settings.app_secret_key.startswith("dev-"):
        log.warning("insecure_app_secret_in_production")
    # Saved chat state (needed for pending approvals). The graph is rebuilt so it uses the new saver.
    try:
        await init_checkpointer()
        reset_graph_cache()
    except Exception as exc:  # noqa: BLE001
        log.warning("checkpointer_init_failed", error=str(exc)[:300])
    _configure_observability(app)
    try:
        # Create the upload folder now, so the first upload does not fail on a missing folder.
        settings.upload_path.mkdir(parents=True, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    yield
    await close_checkpointer()
    await engine.dispose()
    log.info("shutdown_complete")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Free, local-first AI task manager with a LangGraph copilot, job application tracker and grounded email drafting.",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

# Middleware added last runs first: request_context, then the rate limiter, then CORS, then the routes.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Without this the browser hides the header from frontend code.
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RateLimitMiddleware)


# Outermost layer: gives every response a request id and security headers, logs API calls, and turns
# an unexpected exception into a generic 500 so no internal details reach the client.
@app.middleware("http")
async def request_context(request: Request, call_next):
    # Keep the caller's id when there is one, so a request can be followed across services.
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001
        log.exception("unhandled_request_error", method=request.method, path=request.url.path, request_id=request_id)
        response = JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "Something went wrong on our side. Please try again.", "details": None}},
        )
    duration = int((time.perf_counter() - started) * 1000)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path.startswith("/api/"):
        log.info("request", method=request.method, path=request.url.path, status=response.status_code, ms=duration, request_id=request_id)
    return response


# The three handlers below give every error the same JSON shape: {"error": {code, message, details}}.
@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """Turn FastAPI's validation errors into a short message plus a list of fields."""
    errs = []
    for e in exc.errors()[:12]:
        # Drop the location prefix so the user sees "title", not "body.title".
        loc = ".".join(str(x) for x in (e.get("loc") or []) if x not in ("body", "query", "path"))
        errs.append({"field": loc or "request", "message": str(e.get("msg") or "Invalid value")})
    first = errs[0] if errs else {"field": "request", "message": "Invalid request"}
    msg = f"{first['field']}: {first['message']}" if first["field"] != "request" else first["message"]
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "validation_error", "message": msg[:300], "details": errs}},
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    """Errors raised by the framework itself, such as an unknown URL or a wrong method."""
    message = exc.detail if isinstance(exc.detail, str) else "Request failed."
    code = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 409: "conflict", 429: "rate_limited"}.get(exc.status_code, "http_error")
    if exc.status_code == 404 and message == "Not Found":
        message = "Resource not found."
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": code, "message": message, "details": None}})


app.include_router(api_router)


# Quick check that the process is up; it does not touch the database. See api/routes/health.py for more.
@app.get("/health", include_in_schema=False)
async def root_health():
    return {"status": "ok", "app": settings.app_name, "version": settings.app_version}


@app.get("/", include_in_schema=False)
async def root():
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/api/docs",
        "health": "/health",
        "api": "/api/v1",
    }
