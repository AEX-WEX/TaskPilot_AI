"""Reminder scheduler process.

Runs an async loop that calls ``run_scheduler_tick`` every 30 seconds. Reminder rows live in
the database with unique dedupe keys, so the loop is restart-safe, idempotent, and delivers
missed reminders on the next tick. On PostgreSQL an advisory lock guarantees only one scheduler
does work at a time even if several processes are started.

Run:  python -m app.workers.scheduler
"""
from __future__ import annotations

import asyncio
import contextlib
import signal
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import SessionLocal, engine
from app.core.logging import get_logger, configure_logging
from app.services.reminders import run_scheduler_tick

log = get_logger("workers.scheduler")
# Reminders can be this many seconds late.
INTERVAL_SECONDS = 30
# Any fixed number works, but every scheduler must use the same one.
LOCK_KEY = 846291337


async def tick_once(db: AsyncSession) -> dict:
    """Do one pass, unless another scheduler is already doing it. SQLite (tests) has no such lock."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        # The "try" version returns at once instead of waiting for the other scheduler.
        got = (await db.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})).scalar()
        if not got:
            return {"skipped": True, "reason": "another scheduler holds the lock"}
        try:
            return await run_scheduler_tick(db)
        finally:
            with contextlib.suppress(Exception):
                await db.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
    return await run_scheduler_tick(db)


async def main() -> None:
    """Run ticks until the process is asked to stop."""
    configure_logging()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        # Windows event loops do not support signal handlers; there Ctrl+C raises KeyboardInterrupt.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)
    log.info("scheduler_started", interval_seconds=INTERVAL_SECONDS)
    while not stop.is_set():
        try:
            # A new session per tick, so a failed one cannot affect the next.
            async with SessionLocal() as db:
                result = await tick_once(db)
            if result and not result.get("skipped"):
                delivered = int(result.get("delivered", 0) or 0) + int(result.get("summaries", 0) or 0)
                # Quiet ticks are not logged.
                if delivered:
                    log.info("scheduler_tick", **{k: v for k, v in result.items() if isinstance(v, (int, float, str, bool))})
        # Keep running: the database may be back at the next tick.
        except Exception as exc:  # noqa: BLE001
            log.warning("scheduler_tick_failed", error=str(exc)[:400])
        try:
            # Sleep, but wake up at once when a stop is requested.
            await asyncio.wait_for(stop.wait(), timeout=INTERVAL_SECONDS)
        except asyncio.TimeoutError:
            pass
    await engine.dispose()
    log.info("scheduler_stopped")


if __name__ == "__main__":
    # Use the selector event loop on Windows instead of the default one.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    _ = settings
