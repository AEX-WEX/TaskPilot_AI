"""Pytest configuration for the TaskPilot AI backend.

Runs the whole API against a throwaway SQLite database (no Postgres, no Ollama, no Redis
required). The real FastAPI app, routers, middleware, services, LangGraph graph and
checkpointer serialization are exercised; only the storage engine and the LLM transport
are swapped out so the suite is deterministic and fast.

LLM behaviour:
* By default every test user is switched to "no provider enabled", so the product falls
  back to its deterministic rules — exactly what happens on a machine without Ollama.
* Tests that need a model monkeypatch ``ChatModelProvider.complete`` (see ``fake_llm``).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TMP_DIR = BACKEND_DIR / "tests" / ".tmp"
if TMP_DIR.exists():
    shutil.rmtree(TMP_DIR, ignore_errors=True)
TMP_DIR.mkdir(parents=True, exist_ok=True)
DB_FILE = TMP_DIR / "taskpilot_test.db"
UPLOAD_DIR = TMP_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# --- Environment must be set BEFORE importing the app (settings are read at import time). ---
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_FILE.as_posix()}"
os.environ["CHECKPOINT_DATABASE_URL"] = ""  # tests inject InMemorySaver instead of Postgres
os.environ["REDIS_URL"] = "redis://127.0.0.1:6399/0"
os.environ["CELERY_BROKER_URL"] = "redis://127.0.0.1:6399/1"
os.environ["CELERY_RESULT_BACKEND"] = "redis://127.0.0.1:6399/2"
os.environ["OLLAMA_BASE_URL"] = "http://127.0.0.1:9"  # closed port: never accidentally hit a real model
os.environ["EMBEDDINGS_BACKEND"] = "hash"
os.environ["APP_SECRET_KEY"] = "test-secret-key-for-pytest-only-0123456789abcdef"
os.environ["ENCRYPTION_KEY"] = ""
os.environ["UPLOAD_DIR"] = str(UPLOAD_DIR)
os.environ["RATE_LIMIT_GENERAL"] = "100000"
os.environ["RATE_LIMIT_AUTH"] = "100000"
os.environ["RATE_LIMIT_AI"] = "100000"
os.environ["GOOGLE_CLIENT_ID"] = ""
os.environ["GOOGLE_CLIENT_SECRET"] = ""
os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LOG_LEVEL"] = "WARNING"

import httpx  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

import app.models  # noqa: E402,F401  (registers all tables on Base.metadata)
from app.core.db import engine  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.graphs.checkpointer import set_checkpointer  # noqa: E402
from app.graphs.task_graph import reset_graph_cache  # noqa: E402
from app.llm_providers.router import router as llm_router  # noqa: E402
from app.main import app  # noqa: E402
from app.models.base import Base  # noqa: E402

API = "/api/v1"
DEFAULT_PASSWORD = "Password123!"

# SQLite ignores foreign keys (and therefore ON DELETE SET NULL / CASCADE) unless asked to enforce
# them per connection. Enforce them so the tests exercise the same relational rules as Postgres.
from sqlalchemy import event  # noqa: E402

if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_fk_on(dbapi_connection, _record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _make_client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


_schema_created = False


async def _reset_database() -> None:
    """Create the schema once, then wipe every table between tests (fast on SQLite)."""
    global _schema_created
    async with engine.begin() as conn:
        if not _schema_created:
            await conn.run_sync(Base.metadata.create_all)
            _schema_created = True
        else:
            for table in reversed(Base.metadata.sorted_tables):
                await conn.execute(table.delete())


@pytest.fixture(autouse=True)
async def _clean_state():
    """Fresh schema, fresh rate-limit buckets, fresh circuit breakers and graph per test."""
    await _reset_database()
    limiter._hits.clear()
    llm_router.breakers._states.clear()
    llm_router._health_cache.clear()
    set_checkpointer(InMemorySaver())
    reset_graph_cache()
    yield
    limiter._hits.clear()


@pytest.fixture
async def client():
    async with _make_client() as c:
        yield c


async def signup(
    client: httpx.AsyncClient | None = None,
    *,
    email: str = "pilot@example.com",
    name: str = "Test Pilot",
    password: str = DEFAULT_PASSWORD,
    timezone: str = "UTC",
    rules_only: bool = True,
) -> dict[str, Any]:
    """Register a user (turning Ollama off by default so the deterministic rules run)."""
    owns = client is None
    c = client or _make_client()
    try:
        res = await c.post(
            f"{API}/auth/register",
            json={"email": email, "name": name, "password": password, "timezone": timezone},
        )
        assert res.status_code == 201, res.text
        user = res.json()
        token = c.cookies.get("tp_token")
        if rules_only:
            off = await c.put(f"{API}/ai/providers/ollama", json={"enabled": False})
            assert off.status_code == 200, off.text
        return {"client": c, "user": user, "email": email, "password": password, "token": token, "owns_client": owns}
    except Exception:
        if owns:
            await c.aclose()
        raise


@pytest.fixture
async def user(client):
    """A registered, signed-in user with Ollama disabled (deterministic rules only)."""
    info = await signup(client)
    return info


@pytest.fixture
async def auth(user) -> dict[str, str]:
    return {"Authorization": f"Bearer {user['token']}"}
