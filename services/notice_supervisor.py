"""Fence-local admission and local-only receipt recovery for ended attempts."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from weakref import WeakKeyDictionary

from db.writer_fence import WriterFence

MAX_OWNED = 32
ClaimKey = tuple[int, int, str]


@dataclass
class ActiveAttempt:
    owner: asyncio.Task
    done: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class PendingReceipt:
    persist: Callable[[], Awaitable[None]]
    retry_after: float
    delays: int = 0


class NoticeSupervisor:
    def __init__(self, generation: str, *, capacity: int = MAX_OWNED):
        self.generation = generation
        self.capacity = capacity
        self.active: dict[ClaimKey, ActiveAttempt] = {}
        self.pending: dict[ClaimKey, PendingReceipt] = {}
        self.jobs: dict[asyncio.Task, asyncio.Event] = {}
        self.closing = False
        self._retry = asyncio.Lock()

    def admit(self, key: ClaimKey) -> bool:
        owner = asyncio.current_task()
        if (
            owner is None
            or self.closing
            or len(self.active.keys() | self.pending.keys()) >= self.capacity
        ):
            return False
        self.active[key] = ActiveAttempt(owner)
        return True

    def ended(self, key: ClaimKey) -> None:
        self.active.pop(key).done.set()

    def retain(self, key: ClaimKey, persist: Callable[[], Awaitable[None]]) -> None:
        # The active attempt already reserved this slot. Do not evict other receipts.
        self.pending.setdefault(
            key, PendingReceipt(persist, asyncio.get_running_loop().time())
        )

    async def retry_due(self, *, force: bool = False) -> None:
        async with self._retry:
            now = asyncio.get_running_loop().time()
            for key, proof in tuple(self.pending.items()):
                if key in self.active or (not force and proof.retry_after > now):
                    continue
                try:
                    await local_write(proof.persist())
                except Exception:  # noqa: BLE001 - preserve the exact local proof
                    proof.delays += 1
                    proof.retry_after = now + min(60, 2 ** min(proof.delays, 6))
                else:
                    self.pending.pop(key, None)

    @asynccontextmanager
    async def job(self):
        owner = asyncio.current_task()
        if owner is None or self.closing:
            yield False
            return
        done = self.jobs[owner] = asyncio.Event()
        try:
            yield True
        finally:
            self.jobs.pop(owner, None)
            done.set()

    async def shutdown(self) -> None:
        self.closing = True
        attempts = tuple(self.active.values())
        jobs = tuple(self.jobs.items())
        owners = {item.owner for item in attempts} | {owner for owner, _ in jobs}
        for owner in owners:
            if owner is not asyncio.current_task():
                owner.cancel()
        # Both requested attempts and scheduled journal jobs must be quiescent.
        for done in [item.done for item in attempts] + [event for _, event in jobs]:
            await done.wait()
        await self.retry_due(force=True)


_supervisors: WeakKeyDictionary[WriterFence, NoticeSupervisor] = WeakKeyDictionary()


def supervisor_for(fence: WriterFence) -> NoticeSupervisor:
    current = _supervisors.get(fence)
    if current is None or current.generation != fence.generation:
        current = NoticeSupervisor(fence.generation)
        _supervisors[fence] = current
    return current


async def stop_notice_supervisor(fence: WriterFence) -> None:
    current = _supervisors.get(fence)
    if current is not None and current.generation == fence.generation:
        # Keep the writer lock until transports and unavoidable SQLite work have ended.
        await local_write(current.shutdown())


async def local_write(awaitable, *, may_cancel=None):
    """Join local DB work before propagating caller cancellation."""
    task = asyncio.create_task(awaitable)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if may_cancel is not None and may_cancel():
            task.cancel()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:  # noqa: BLE001 - preserve the original cancellation
                break
        if task.done() and not task.cancelled():
            task.exception()  # The cancelled caller must not consume a late result.
        raise
