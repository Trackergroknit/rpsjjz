from __future__ import annotations

import asyncio
import gzip
import json
from contextlib import suppress
from typing import Any

import websockets
from loguru import logger

from trading_bot.core.config import MarketDataConfig
from trading_bot.core.models import BookUpdate, ExchangeName, LocalOrderBook, OrderBookLevel, utc_ms
from trading_bot.exchanges.base import MarketDataClient, Notify


def normalize_mexc_symbol(symbol: str) -> str:
    return symbol.upper().replace("_", "")


def build_mexc_subscriptions(mexc_symbols: list[str], depth: int) -> list[dict[str, Any]]:
    return [
        {
            "method": "sub.depth.full",
            "param": {"symbol": mexc_symbol, "limit": depth},
            "gzip": False,
        }
        for mexc_symbol in mexc_symbols
    ]


def decode_mexc_message(message: str | bytes | dict[str, Any]) -> dict[str, Any]:
    if isinstance(message, dict):
        return message
    if isinstance(message, bytes):
        try:
            message = gzip.decompress(message).decode("utf-8")
        except OSError:
            message = message.decode("utf-8")
    return json.loads(message)


def parse_mexc_depth_message(
    message: str | bytes | dict[str, Any],
    books: dict[str, LocalOrderBook],
    depth: int,
    symbol_aliases: dict[str, str] | None = None,
) -> BookUpdate | None:
    payload = decode_mexc_message(message)
    channel = payload.get("channel")
    if channel not in {"push.depth", "push.depth.full"}:
        return None

    mexc_symbol = str(payload.get("symbol", ""))
    symbol = _local_symbol(mexc_symbol, symbol_aliases)
    if not symbol:
        return None

    data = payload.get("data") or {}
    received_ts_ms = utc_ms()
    exchange_ts_ms = _safe_int(payload.get("ts"))
    sequence = _safe_int(data.get("version"))
    bids = [_parse_mexc_level(level) for level in data.get("bids", [])]
    asks = [_parse_mexc_level(level) for level in data.get("asks", [])]

    book = books.setdefault(symbol, LocalOrderBook(exchange=ExchangeName.MEXC, symbol=symbol))
    if channel == "push.depth.full" or (bids and asks and not book.bids and not book.asks):
        book.apply_snapshot(bids=bids, asks=asks, exchange_ts_ms=exchange_ts_ms, received_ts_ms=received_ts_ms, sequence=sequence)
    else:
        book.apply_delta(bids=bids, asks=asks, exchange_ts_ms=exchange_ts_ms, received_ts_ms=received_ts_ms, sequence=sequence)
    return book.to_update(depth=depth, raw=payload)


class MexcDepthClient(MarketDataClient):
    def __init__(
        self,
        *,
        symbol_map: dict[str, str],
        contract_sizes: dict[str, float] | None = None,
        market_data_config: MarketDataConfig,
        output_queue: asyncio.Queue[BookUpdate],
        notify: Notify | None = None,
    ) -> None:
        super().__init__(
            exchange=ExchangeName.MEXC,
            symbols=list(symbol_map),
            market_data_config=market_data_config,
            output_queue=output_queue,
            notify=notify,
        )
        self.symbol_map = symbol_map
        self.contract_sizes = contract_sizes or {}
        self.books = {
            symbol: LocalOrderBook(
                exchange=ExchangeName.MEXC,
                symbol=symbol,
                contract_size=self.contract_sizes.get(symbol, 1.0),
            )
            for symbol in symbol_map
        }
        self.symbol_aliases = _build_symbol_aliases(symbol_map)

    async def _connect_and_consume(self, stop_event: asyncio.Event) -> None:
        async with websockets.connect(
            self.config.mexc_ws_url,
            ping_interval=None,
            close_timeout=5,
            max_queue=1024,
        ) as websocket:
            for subscription in build_mexc_subscriptions(list(self.symbol_map.values()), self.config.depth_levels):
                await websocket.send(json.dumps(subscription, separators=(",", ":")))
            logger.info("mexc depth streams: {}", ",".join(self.symbol_map.values()))

            ping_task = asyncio.create_task(self._ping_loop(websocket, stop_event))
            try:
                while not stop_event.is_set():
                    raw = await asyncio.wait_for(
                        websocket.recv(),
                        timeout=self.config.stale_connection_ms / 1000,
                    )
                    update = parse_mexc_depth_message(
                        raw,
                        self.books,
                        self.config.depth_levels,
                        symbol_aliases=self.symbol_aliases,
                    )
                    if update is not None:
                        await self.emit(update)
            finally:
                ping_task.cancel()
                with suppress(asyncio.CancelledError):
                    await ping_task

    async def _ping_loop(self, websocket: websockets.WebSocketClientProtocol, stop_event: asyncio.Event) -> None:
        interval = self.config.mexc_ping_interval_ms / 1000
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except TimeoutError:
                await websocket.send(json.dumps({"method": "ping"}, separators=(",", ":")))


def _parse_mexc_level(level: list[Any]) -> OrderBookLevel:
    price = float(level[0])
    if len(level) >= 3:
        quantity = float(level[1])
        count = _safe_int(level[2])
    else:
        count = None
        quantity = float(level[1])
    return OrderBookLevel(price=price, quantity=quantity, count=count)


def _build_symbol_aliases(symbol_map: dict[str, str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for local_symbol, remote_symbol in symbol_map.items():
        aliases[remote_symbol] = local_symbol
        aliases[normalize_mexc_symbol(remote_symbol)] = local_symbol
    return aliases


def _local_symbol(mexc_symbol: str, symbol_aliases: dict[str, str] | None) -> str:
    aliases = symbol_aliases or {}
    return (
        aliases.get(mexc_symbol)
        or aliases.get(normalize_mexc_symbol(mexc_symbol))
        or normalize_mexc_symbol(mexc_symbol)
    )


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
