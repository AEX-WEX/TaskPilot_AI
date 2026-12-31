"""LangGraph checkpointer lifecycle.

Production/dev uses AsyncPostgresSaver (durable across restarts). If Postgres is unreachable the
app degrades to an in-memory saver so the product keeps working (with a warning in the logs).
Tests inject their own InMemorySaver.

Windows note: psycopg's async driver cannot run on the ProactorEventLoop that uvicorn selects on
Windows. To stay portable we run the saver on its own dedicated SelectorEventLoop thread and proxy
every async call onto it, so the API server works with plain ``uvicorn app.main:app`` everywhere.
"""
from __future__ import annotations

import asyncio
import inspect
import threading
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger("graphs.checkpointer")

# Module state: the active saver, plus the connection, loop and thread that must be closed at shutdown.
_saver: Any = None
_saver_cm: Any = None
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None
_kind: str = "uninitialised"


def checkpointer_kind() -> str:
    """Which saver is active: "postgres", "memory" or "uninitialised". Shown by the health endpoint."""
    return _kind


class _LoopBoundCheckpointer(BaseCheckpointSaver):
    """Proxy that executes every async saver method on a dedicated event-loop thread.

    It subclasses ``BaseCheckpointSaver`` because LangGraph validates the compiled checkpointer
    with ``isinstance(..., BaseCheckpointSaver)``. All async checkpoint operations are forwarded
    to the real saver running on its own SelectorEventLoop thread.
    """

    def __init__(self, saver: Any, loop: asyncio.AbstractEventLoop, thread: threading.Thread, cm: Any):
        super().__init__()
        self._saver = saver
        self._loop = loop
        self._thread = thread
        self._cm = cm
        # Share the real saver's serializer so checkpoint payloads round-trip identically.
        self.serde = saver.serde

    def _submit(self, coro: Any):
        # Run the coroutine on the saver's own loop and give the caller something it can await on its loop.
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return asyncio.wrap_future(future)

    @property
    def config_specs(self) -> list:
        return self._saver.config_specs

    def get_next_version(self, current: Any, channel: Any) -> Any:
        # These two do no I/O, so they can be called directly from any thread.
        return self._saver.get_next_version(current, channel)

    def __getattr__(self, name: str) -> Any:
        # Only reached for names that are not defined on BaseCheckpointSaver.
        saver = object.__getattribute__(self, "_saver")
        attr = getattr(saver, name)
        if inspect.iscoroutinefunction(attr):
            def call(*args: Any, **kwargs: Any):
                return self._submit(attr(*args, **kwargs))

            call.__name__ = name
            return call
        return attr

    async def aget_tuple(self, config: Any) -> Any:
        return await self._submit(self._saver.aget_tuple(config))

    async def alist(self, config: Any, *, filter: Any = None, before: Any = None, limit: int | None = None):
        # An async generator cannot be used from two event loops, so collect everything there first.
        async def _collect() -> list:
            return [item async for item in self._saver.alist(config, filter=filter, before=before, limit=limit)]

        for item in await self._submit(_collect()):
            yield item

    async def aput(self, config: Any, checkpoint: Any, metadata: Any, new_versions: Any) -> Any:
        return await self._submit(self._saver.aput(config, checkpoint, metadata, new_versions))

    async def aput_writes(self, config: Any, writes: Any, task_id: str, task_path: str = "") -> Any:
        return await self._submit(self._saver.aput_writes(config, writes, task_id, task_path))

    async def adelete_thread(self, thread_id: str) -> Any:
        return await self._submit(self._saver.adelete_thread(thread_id))

    async def adelete_for_runs(self, run_ids: Any) -> Any:
        return await self._submit(self._saver.adelete_for_runs(list(run_ids)))

    async def acopy_thread(self, source_thread_id: str, target_thread_id: str) -> Any:
        return await self._submit(self._saver.acopy_thread(source_thread_id, target_thread_id))

    async def aprune(self, thread_ids: Any, *, strategy: str = "keep_latest") -> Any:
        return await self._submit(self._saver.aprune(thread_ids, strategy=strategy))

    async def aclose(self) -> None:
        # Close the connection on the loop that opened it, then stop that loop.
        async def _shutdown() -> None:
            try:
                if self._cm is not None:
                    await self._cm.__aexit__(None, None, None)
            finally:
                self._loop.call_soon(self._loop.stop)

        try:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(_shutdown(), self._loop))
        except Exception as exc:  # noqa: BLE001
            log.warning("checkpointer_close_failed", error=str(exc)[:200])
            self._loop.call_soon_threadsafe(self._loop.stop)
        # Join in a worker thread, so waiting (5 seconds at most) does not block the server's event loop.
        await asyncio.to_thread(self._thread.join, 5)


def _start_loop_thread() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    """Start a background thread with its own SelectorEventLoop and wait until it runs."""
    loop = asyncio.SelectorEventLoop()
    ready = threading.Event()

    def runner() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        try:
            loop.run_forever()
        finally:
            # After loop.stop(): cancel what is still running, then close the loop.
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:  # noqa: BLE001
                pass
            finally:
                loop.close()

    # daemon=True: this thread can never keep the process alive.
    thread = threading.Thread(target=runner, name="tp-checkpointer", daemon=True)
    thread.start()
    ready.wait(5)
    return loop, thread


def get_checkpointer() -> Any:
    """Return the active saver. Creates an in-memory one if startup has not set one."""
    global _saver, _kind
    if _saver is None:
        from langgraph.checkpoint.memory import InMemorySaver

        _saver = InMemorySaver()
        _kind = "memory"
    return _saver


def set_checkpointer(saver: Any) -> None:
    """Replace the saver. The tests use this to give each run a fresh InMemorySaver."""
    global _saver, _kind
    _saver = saver
    _kind = "postgres" if saver is not None and saver.__class__.__name__.startswith("AsyncPostgres") else "memory"


async def init_checkpointer() -> Any:
    """Create the saver at startup: Postgres when it is configured and reachable, else memory.

    The choice is made once. If Postgres comes back later, a restart is needed to use it again.
    With the memory saver, pending approvals are lost on restart.
    """
    global _saver, _saver_cm, _kind, _loop, _thread
    if _saver is not None:
        return _saver
    # The tests set an empty URL, which selects the memory saver.
    dsn = (settings.checkpoint_database_url or "").strip()
    if dsn.startswith("postgresql"):
        loop: asyncio.AbstractEventLoop | None = None
        thread: threading.Thread | None = None
        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

            loop, thread = _start_loop_thread()

            async def _setup() -> tuple[Any, Any]:
                cm = AsyncPostgresSaver.from_conn_string(dsn)
                saver = await cm.__aenter__()
                # Creates or updates LangGraph's own tables. They are not part of the Alembic migrations.
                await saver.setup()
                return cm, saver

            cm, saver = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(_setup(), loop))
            proxy = _LoopBoundCheckpointer(saver, loop, thread, cm)
            _saver, _saver_cm, _loop, _thread, _kind = proxy, cm, loop, thread, "postgres"
            log.info("checkpointer_ready", kind="postgres")
            return proxy
        except Exception as exc:  # noqa: BLE001
            log.warning("checkpointer_postgres_failed_falling_back_to_memory", error=str(exc)[:300])
            # Do not leave the helper thread running when the setup failed.
            if loop is not None:
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except Exception:  # noqa: BLE001
                    pass
            _saver_cm = None
    from langgraph.checkpoint.memory import InMemorySaver

    _saver, _kind = InMemorySaver(), "memory"
    log.info("checkpointer_ready", kind="memory")
    return _saver


async def close_checkpointer() -> None:
    """Close the connection and the helper thread at shutdown, then reset the module state."""
    global _saver, _saver_cm, _kind, _loop, _thread
    saver = _saver
    if isinstance(saver, _LoopBoundCheckpointer):
        await saver.aclose()
    elif _saver_cm is not None:
        try:
            await _saver_cm.__aexit__(None, None, None)
        except Exception as exc:  # noqa: BLE001
            log.warning("checkpointer_close_failed", error=str(exc)[:200])
    _saver, _saver_cm, _loop, _thread, _kind = None, None, None, None, "uninitialised"
