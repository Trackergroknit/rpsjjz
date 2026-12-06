# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

from loguru import logger

from trading_bot.core.config import MarketDataConfig
from trading_bot.core.models import BookUpdate, ExchangeName

Notify = Callable[[str], Awaitable[None]]


class MarketDataClient(ABC):
    def __init__(
        self,
        *,
        exchange: ExchangeName,
        symbols: list[str],
        market_data_config: MarketDataConfig,
        output_queue: asyncio.Queue[BookUpdate],
        notify: Notify | None = None,
    ) -> None:
        self.exchange = exchange
        self.symbols = symbols
        self.config = market_data_config
        self.output_queue = output_queue
        self.notify = notify

    async def run(self, stop_event: asyncio.Event) -> None:
        delay_ms = self.config.reconnect_initial_delay_ms
        while not stop_event.is_set():
            try:
                logger.info("{} market-data client connecting", self.exchange.value)
                await self._connect_and_consume(stop_event)
                delay_ms = self.config.reconnect_initial_delay_ms
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("{} market-data client disconnected: {}", self.exchange.value, exc)
                if self.notify:
                    await self.notify(f"{self.exchange.value} WebSocket disconnected: {type(exc).__name__}")

            if stop_event.is_set():
                break

            await self._sleep_backoff(stop_event, delay_ms)
            delay_ms = min(delay_ms * 2, self.config.reconnect_max_delay_ms)

    async def _sleep_backoff(self, stop_event: asyncio.Event, delay_ms: int) -> None:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay_ms / 1000)
        except TimeoutError:
            return

    async def emit(self, update: BookUpdate) -> None:
        await self.output_queue.put(update)

    @abstractmethod
    async def _connect_and_consume(self, stop_event: asyncio.Event) -> None:
        raise NotImplementedError

