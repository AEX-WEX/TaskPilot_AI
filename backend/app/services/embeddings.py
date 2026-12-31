"""Task embeddings and semantic search.

Default backend is fastembed (local ONNX MiniLM/BGE, 384 dims, no API key, free). If the model
cannot be downloaded or loaded, a deterministic hashed bag-of-words embedding is used so semantic
recall still works offline. Tests set EMBEDDINGS_BACKEND=hash.

index_task is called from the Celery jobs in app/workers/tasks.py. semantic_search is called when the
assistant builds its context.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
import threading
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.models.task import Task, TaskEmbedding

log = get_logger("embeddings")

# Vector length. Must match the embedding column and the fastembed model.
DIM = 384
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
# The model is loaded once per process, on first use. The lock is needed because embed_text runs in worker
# threads. After a failed load we do not try again until restart.
_model_lock = threading.Lock()
_model: Any = None
_model_failed = False


def _hash_embedding(text: str, dim: int = DIM) -> list[float]:
    """Embedding without a model.

    Each word and word pair is hashed to one position of the vector, so texts that share words get similar
    vectors. The result has length 1.
    """
    vec = [0.0] * dim
    tokens = _TOKEN_RE.findall((text or "").lower())
    for i, tok in enumerate(tokens):
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        # A random but fixed sign lets words that hit the same position cancel out instead of adding up.
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign * (1.0 + 0.25 * (len(tok) % 5))
        if i + 1 < len(tokens):
            bigram = f"{tok}_{tokens[i + 1]}"
            d2 = hashlib.blake2b(bigram.encode("utf-8"), digest_size=8).digest()
            vec[int.from_bytes(d2[:4], "little") % dim] += (1.0 if d2[4] % 2 == 0 else -1.0) * 0.6
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        # No usable words. Cosine similarity needs a non-zero vector.
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


def _load_model() -> Any:
    """Return the shared fastembed model, loading it on first use. None if it cannot be loaded."""
    global _model, _model_failed
    if _model is not None or _model_failed:
        return _model
    # Check again inside the lock: another thread may have loaded it while we waited.
    with _model_lock:
        if _model is not None or _model_failed:
            return _model
        try:
            from fastembed import TextEmbedding

            try:
                _model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
            except Exception:  # noqa: BLE001
                _model = TextEmbedding()
            log.info("fastembed_loaded")
        except Exception as exc:  # noqa: BLE001
            _model_failed = True
            log.warning("fastembed_unavailable", error=str(exc)[:200])
    return _model


def _fastembed(text: str) -> list[float] | None:
    """Embed with the local model. Slow and blocking, so call it from a thread. None on any problem."""
    if settings.embeddings_backend in ("hash", "off"):
        return None
    model = _load_model()
    if model is None:
        return None
    try:
        vectors = list(model.embed([text[:4000]]))
        if not vectors:
            return None
        vec = [float(v) for v in vectors[0]]
        if len(vec) != DIM:
            return None
        return vec
    except Exception as exc:  # noqa: BLE001
        log.warning("fastembed_failed", error=str(exc)[:200])
        return None


async def embed_text(text: str) -> tuple[list[float] | None, str]:
    """Return (vector, model_name). Never raises."""
    if settings.embeddings_backend == "off":
        return None, "off"
    cleaned = (text or "").strip()
    if not cleaned:
        return None, "none"
    if settings.embeddings_backend != "hash":
        vec = await asyncio.to_thread(_fastembed, cleaned)
        if vec is not None:
            return vec, "fastembed:BAAI/bge-small-en-v1.5"
        # "fastembed" means only the real model; "auto" falls through to the hash version.
        if settings.embeddings_backend == "fastembed":
            return None, "unavailable"
    return _hash_embedding(cleaned), "hash"


def task_text(task: Task) -> str:
    """The text of a task that gets embedded: title, description, start of the notes, category and tags."""
    parts = [task.title or ""]
    if task.description:
        parts.append(task.description)
    if task.notes:
        parts.append(task.notes[:600])
    if task.category is not None:
        parts.append(task.category.name)
    if task.tags:
        parts.append(" ".join(t.name for t in task.tags))
    return "\n".join(p for p in parts if p)


async def index_task(db: AsyncSession, task: Task, *, commit: bool = True) -> bool:
    """Create or refresh the embedding for a task.

    Safe to call repeatedly: a content hash skips unchanged tasks. Returns True only if something was written.
    Never raises, because a missing embedding must not fail the caller. With `commit=False` the caller commits.
    """
    try:
        content = task_text(task)
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        existing = (
            await db.execute(select(TaskEmbedding).where(TaskEmbedding.task_id == task.id))
        ).scalar_one_or_none()
        if existing is not None and existing.content_hash == content_hash and existing.embedding is not None:
            return False
        vec, model = await embed_text(content)
        if vec is None:
            return False
        if existing is None:
            existing = TaskEmbedding(user_id=task.user_id, task_id=task.id, content_hash=content_hash, embedding=vec, model=model)
            db.add(existing)
        else:
            existing.content_hash = content_hash
            existing.embedding = vec
            existing.model = model
            existing.user_id = task.user_id
        if commit:
            await db.commit()
        else:
            await db.flush()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("embedding_index_failed", task_id=str(getattr(task, "id", "")), error=str(exc)[:200])
        try:
            if commit:
                await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False


async def delete_task_embedding(db: AsyncSession, task_id: uuid.UUID) -> None:
    """Remove a task's embedding. Does not commit."""
    row = (await db.execute(select(TaskEmbedding).where(TaskEmbedding.task_id == task_id))).scalar_one_or_none()
    if row is not None:
        await db.delete(row)


async def _as_vector(raw: Any) -> list[float] | None:
    """Normalise whatever the DB driver returned (list, tuple, numpy array, JSON string)."""
    if raw is None:
        return None
    if hasattr(raw, "tolist"):
        raw = raw.tolist()
    if isinstance(raw, str):
        try:
            import json

            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            return None
    try:
        return [float(v) for v in raw]
    except Exception:  # noqa: BLE001
        return None


def _cosine(a: list[float], b: list[float]) -> float:
    """Similarity of two vectors, from -1 to 1. Different lengths give 0."""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


async def semantic_search(db: AsyncSession, user_id: uuid.UUID, query: str, *, limit: int = 6) -> list[dict]:
    """Hybrid semantic + keyword task search. Works identically on Postgres/pgvector and SQLite.

    Similarity is computed in Python over the user's stored task embeddings (bounded to 1500 rows),
    which keeps the query portable across the pgvector/JSON column type and, importantly, never
    needs a rollback that would expire ORM objects held by the caller (e.g. the assistant graph).
    """
    from app.core.timeutil import iso

    query = (query or "").strip()
    if not query:
        return []
    results: dict[uuid.UUID, dict] = {}

    if settings.embeddings_backend != "off":
        vec, _ = await embed_text(query)
        if vec is not None:
            try:
                rows = (
                    await db.execute(
                        select(Task, TaskEmbedding.embedding)
                        .join(TaskEmbedding, TaskEmbedding.task_id == Task.id)
                        .where(
                            Task.user_id == user_id,
                            Task.parent_id.is_(None),
                            TaskEmbedding.embedding.is_not(None),
                        )
                        .limit(1500)
                    )
                ).unique().all()
                scored: list[tuple[float, Task]] = []
                for task, raw in rows:
                    emb = _as_vector(raw)
                    if emb is None:
                        continue
                    sim = _cosine(vec, emb)
                    # Drop tasks that have almost nothing in common with the query.
                    if sim > 0.05:
                        scored.append((sim, task))
                scored.sort(key=lambda pair: -pair[0])
                # Keep twice the limit, because the keyword pass can still change the order.
                for sim, task in scored[: limit * 2]:
                    results[task.id] = {
                        "id": str(task.id), "title": task.title, "status": task.status,
                        "priority": int(task.priority), "due_at": iso(task.due_at),
                        "score": round(max(0.0, sim), 3), "match": "semantic",
                    }
            except Exception as exc:  # noqa: BLE001
                # Never roll back the caller's session here: that would expire ORM objects the
                # request is still using. The keyword pass below still returns useful matches.
                log.warning("semantic_search_failed", error=str(exc)[:200])

    # Keyword pass. Used only when the pass above did not fill the list. An exact phrase counts most, then the
    # share of query words found. A task found by both passes gets a higher score.
    tokens = [t for t in _TOKEN_RE.findall(query.lower()) if len(t) > 2 and t not in {"the", "and", "for", "with", "what", "when", "about", "that", "this", "have", "does", "from"}]
    if not results or len(results) < limit:
        rows = (
            await db.execute(
                select(Task).where(
                    Task.user_id == user_id,
                    Task.parent_id.is_(None),
                    Task.status.in_(["active", "completed"]),
                ).limit(800)
            )
        ).unique().scalars().all()
        q_low = query.lower()
        for task in rows:
            hay = f"{task.title} {task.description or ''} {task.notes or ''}".lower()
            score = 0.0
            if q_low in hay:
                score += 0.8
            hits = sum(1 for t in tokens if t in hay)
            if tokens:
                score += 0.5 * hits / len(tokens)
            if score <= 0:
                continue
            if task.id in results:
                results[task.id]["score"] = round(results[task.id]["score"] + score * 0.4, 3)
                continue
            results[task.id] = {
                "id": str(task.id), "title": task.title, "status": task.status,
                "priority": int(task.priority), "due_at": iso(task.due_at),
                "score": round(score, 3), "match": "keyword",
            }
    ranked = sorted(results.values(), key=lambda r: -r["score"])[:limit]
    return ranked
