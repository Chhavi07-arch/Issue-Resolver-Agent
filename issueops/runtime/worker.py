"""One lock-owning worker per persistent SQLite file; bounded restart recovery."""

import asyncio
import fcntl
import logging
from contextlib import contextmanager

from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.tools.errors import OperationError

logger = logging.getLogger(__name__)


@contextmanager
def worker_lock(path):
    with open(path + ".worker.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("A worker already owns this database; use one Uvicorn worker") from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


async def process_one(store: Store) -> bool:
    from issueops.workflows.graph import workflow
    from issueops.runtime.writes import execute_plan

    job = store.claim(settings.max_run_attempts)
    if not job:
        return False
    state = job["state"]
    run_id = job["run_id"]
    try:
        # Never escalate a queued dry-run to live if configuration changes.
        if state.get("write_plan"):
            update = await execute_plan(state)
            state.update(update)
            store.checkpoint(run_id, state)
        else:
            async for update in workflow.astream(state, stream_mode="updates"):
                for stage, delta in update.items():
                    state.update(delta)
                    store.checkpoint(run_id, state)
                    store.event(run_id, stage, state.get("current_step", "unknown"))
                    logger.info("run=%s stage=%s outcome=%s", run_id, stage, state.get("current_step"))
            if state.get("current_step") == "aborted":
                raise OperationError("input", "planner")
        store.finish(run_id)
    except OperationError as exc:
        store.finish(run_id, error=exc, max_attempts=settings.max_run_attempts)
        logger.warning("run=%s stage=%s category=%s", run_id, exc.stage, exc.category)
    except Exception:
        # Do not log arbitrary provider exceptions: they may contain sensitive payloads.
        store.finish(run_id, error=OperationError("internal", "worker"))
        logger.error("run=%s stage=worker category=internal", run_id)
    return True


async def serve(store):
    while True:
        if not await process_one(store):
            await asyncio.sleep(settings.worker_poll_seconds)

