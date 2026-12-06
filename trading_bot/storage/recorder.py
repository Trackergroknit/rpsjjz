# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
from contextlib import suppress

from loguru import logger

from trading_bot.core.models import BookUpdate
from trading_bot.storage.db import SQLiteStorage


class TickRecorder:
    def __init__(
        self,
        *,
        storage: SQLiteStorage,
        flush_batch_size: int,
        flush_interval_ms: int,
        queue_maxsize: int,
    ) -> None:
        self.storage = storage
        self.flush_batch_size = flush_batch_size
        self.flush_interval_s = flush_interval_ms / 1000
        self.queue: asyncio.Queue[BookUpdate | None] = asyncio.Queue(maxsize=queue_maxsize)
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self.task is not None:
            return
        self.task = asyncio.create_task(self._run(), name="tick-recorder")

    async def stop(self) -> None:
        if self.task is None:
            return
        await self.queue.put(None)
        with suppress(asyncio.CancelledError):
            await self.task
        self.task = None

    async def record(self, update: BookUpdate) -> None:
        await self.queue.put(update)

    async def _run(self) -> None:
        batch: list[BookUpdate] = []
        try:
            while True:
                try:
                    item = await asyncio.wait_for(self.queue.get(), timeout=self.flush_interval_s)
                except TimeoutError:
                    item = None
                    timed_out = True
                else:
                    timed_out = False

                if item is None:
                    if batch:
                        await self._flush(batch)
                        batch.clear()
                    if not timed_out:
                        return
                    continue

                batch.append(item)
                if len(batch) >= self.flush_batch_size:
                    await self._flush(batch)
                    batch.clear()
        finally:
            if batch:
                await self._flush(batch)

    async def _flush(self, batch: list[BookUpdate]) -> None:
        try:
            await self.storage.insert_ticks(batch)
        except Exception as exc:
            logger.exception("tick recorder flush failed: {}", exc)

