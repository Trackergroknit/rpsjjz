# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
import json
from typing import Any

import websockets
from loguru import logger

from trading_bot.core.config import MarketDataConfig
from trading_bot.core.models import BookUpdate, ExchangeName, LocalOrderBook, OrderBookLevel, utc_ms
from trading_bot.exchanges.base import MarketDataClient, Notify


def build_binance_depth_url(symbols: list[str], config: MarketDataConfig) -> str:
    streams = "/".join(
        f"{symbol.lower()}@depth{config.depth_levels}@{config.binance_update_speed_ms}ms"
        for symbol in symbols
    )
    return f"{config.binance_ws_base_url}/stream?streams={streams}"


def parse_binance_depth_message(
    message: str | bytes | dict[str, Any],
    books: dict[str, LocalOrderBook],
    depth: int,
) -> BookUpdate | None:
    payload = _json_payload(message)
    data = payload.get("data", payload)
    if data.get("e") != "depthUpdate":
        return None

    symbol = str(data["s"]).upper()
    book = books.setdefault(symbol, LocalOrderBook(exchange=ExchangeName.BINANCE, symbol=symbol))
    received_ts_ms = utc_ms()
    bids = [_parse_binance_level(level) for level in data.get("b", [])]
    asks = [_parse_binance_level(level) for level in data.get("a", [])]
    book.apply_snapshot(
        bids=bids,
        asks=asks,
        exchange_ts_ms=_safe_int(data.get("E")),
        received_ts_ms=received_ts_ms,
        sequence=_safe_int(data.get("u")),
    )
    return book.to_update(depth=depth, raw=data)


class BinanceDepthClient(MarketDataClient):
    def __init__(
        self,
        *,
        symbols: list[str],
        market_data_config: MarketDataConfig,
        output_queue: asyncio.Queue[BookUpdate],
        notify: Notify | None = None,
    ) -> None:
        super().__init__(
            exchange=ExchangeName.BINANCE,
            symbols=symbols,
            market_data_config=market_data_config,
            output_queue=output_queue,
            notify=notify,
        )
        self.books = {
            symbol: LocalOrderBook(exchange=ExchangeName.BINANCE, symbol=symbol)
            for symbol in symbols
        }

    async def _connect_and_consume(self, stop_event: asyncio.Event) -> None:
        url = build_binance_depth_url(self.symbols, self.config)
        logger.info("binance depth streams: {}", ",".join(self.symbols))
        async with websockets.connect(
            url,
            ping_interval=None,
            close_timeout=5,
            max_queue=1024,
        ) as websocket:
            while not stop_event.is_set():
                raw = await asyncio.wait_for(
                    websocket.recv(),
                    timeout=self.config.stale_connection_ms / 1000,
                )
                update = parse_binance_depth_message(raw, self.books, self.config.depth_levels)
                if update is not None:
                    await self.emit(update)


def _json_payload(message: str | bytes | dict[str, Any]) -> dict[str, Any]:
    if isinstance(message, dict):
        return message
    if isinstance(message, bytes):
        message = message.decode("utf-8")
    return json.loads(message)


def _parse_binance_level(level: list[str | float | int]) -> OrderBookLevel:
    return OrderBookLevel(price=float(level[0]), quantity=float(level[1]))


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

