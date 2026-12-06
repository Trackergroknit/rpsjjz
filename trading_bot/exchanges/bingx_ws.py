# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
import gzip
import json
from typing import Any
from uuid import uuid4

import websockets
from loguru import logger

from trading_bot.core.config import MarketDataConfig
from trading_bot.core.models import BookUpdate, ExchangeName, LocalOrderBook, OrderBookLevel, utc_ms
from trading_bot.exchanges.base import MarketDataClient, Notify


def normalize_bingx_symbol(symbol: str) -> str:
    return symbol.upper().replace("-", "").replace("_", "")


def build_bingx_subscription(symbol: str, depth: int, interval_ms: int) -> dict[str, str]:
    return {
        "id": str(uuid4()),
        "reqType": "sub",
        "dataType": f"{symbol}@depth{depth}@{interval_ms}ms",
    }


def decode_bingx_message(message: str | bytes | dict[str, Any]) -> dict[str, Any] | str:
    if isinstance(message, dict):
        return message
    if isinstance(message, bytes):
        try:
            message = gzip.decompress(message).decode("utf-8")
        except OSError:
            message = message.decode("utf-8")
    try:
        return json.loads(message)
    except json.JSONDecodeError:
        return message


def is_bingx_ping(message: dict[str, Any] | str) -> bool:
    if isinstance(message, str):
        return message.lower() == "ping"
    return "ping" in {str(key).lower() for key in message}


def parse_bingx_depth_message(
    message: str | bytes | dict[str, Any],
    books: dict[str, LocalOrderBook],
    depth: int,
    symbol_aliases: dict[str, str] | None = None,
) -> BookUpdate | None:
    payload = decode_bingx_message(message)
    if not isinstance(payload, dict):
        return None

    data_type = str(payload.get("dataType", ""))
    if "@depth" not in data_type:
        return None

    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return None

    bingx_symbol = _extract_symbol(payload, data_type)
    symbol = _local_symbol(bingx_symbol, symbol_aliases)
    if not symbol:
        return None

    bids = [_parse_bingx_level(level) for level in data.get("bids", data.get("b", []))]
    asks = [_parse_bingx_level(level) for level in data.get("asks", data.get("a", []))]
    received_ts_ms = utc_ms()

    book = books.setdefault(symbol, LocalOrderBook(exchange=ExchangeName.BINGX, symbol=symbol))
    book.apply_snapshot(
        bids=bids,
        asks=asks,
        exchange_ts_ms=_extract_timestamp(payload, data),
        received_ts_ms=received_ts_ms,
        sequence=_safe_int(data.get("u", payload.get("u"))),
    )
    return book.to_update(depth=depth, raw=payload)


class BingXDepthClient(MarketDataClient):
    def __init__(
        self,
        *,
        symbol_map: dict[str, str],
        market_data_config: MarketDataConfig,
        output_queue: asyncio.Queue[BookUpdate],
        notify: Notify | None = None,
    ) -> None:
        super().__init__(
            exchange=ExchangeName.BINGX,
            symbols=list(symbol_map),
            market_data_config=market_data_config,
            output_queue=output_queue,
            notify=notify,
        )
        self.symbol_map = symbol_map
        self.books = {
            symbol: LocalOrderBook(exchange=ExchangeName.BINGX, symbol=symbol)
            for symbol in symbol_map
        }
        self.symbol_aliases = _build_symbol_aliases(symbol_map)

    async def _connect_and_consume(self, stop_event: asyncio.Event) -> None:
        async with websockets.connect(
            self.config.bingx_ws_url,
            ping_interval=None,
            close_timeout=5,
            max_queue=1024,
        ) as websocket:
            for bingx_symbol in self.symbol_map.values():
                subscription = build_bingx_subscription(
                    bingx_symbol,
                    depth=self.config.depth_levels,
                    interval_ms=self.config.bingx_depth_interval_ms,
                )
                await websocket.send(json.dumps(subscription, separators=(",", ":")))
            logger.info("bingx depth streams: {}", ",".join(self.symbol_map.values()))

            while not stop_event.is_set():
                raw = await asyncio.wait_for(
                    websocket.recv(),
                    timeout=self.config.stale_connection_ms / 1000,
                )
                decoded = decode_bingx_message(raw)
                if is_bingx_ping(decoded):
                    await websocket.send("pong")
                    continue
                update = parse_bingx_depth_message(
                    decoded,
                    self.books,
                    self.config.depth_levels,
                    symbol_aliases=self.symbol_aliases,
                )
                if update is not None:
                    await self.emit(update)


def _extract_symbol(payload: dict[str, Any], data_type: str) -> str:
    data = payload.get("data") or {}
    if isinstance(data, dict) and data.get("s"):
        return str(data["s"])
    if payload.get("s"):
        return str(payload["s"])
    return data_type.split("@", 1)[0]


def _build_symbol_aliases(symbol_map: dict[str, str]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for local_symbol, remote_symbol in symbol_map.items():
        aliases[remote_symbol] = local_symbol
        aliases[normalize_bingx_symbol(remote_symbol)] = local_symbol
    return aliases


def _local_symbol(bingx_symbol: str, symbol_aliases: dict[str, str] | None) -> str:
    aliases = symbol_aliases or {}
    return (
        aliases.get(bingx_symbol)
        or aliases.get(normalize_bingx_symbol(bingx_symbol))
        or normalize_bingx_symbol(bingx_symbol)
    )


def _extract_timestamp(payload: dict[str, Any], data: dict[str, Any]) -> int | None:
    for value in (
        data.get("E"),
        data.get("T"),
        data.get("ts"),
        data.get("time"),
        payload.get("E"),
        payload.get("T"),
        payload.get("ts"),
        payload.get("time"),
    ):
        parsed = _safe_int(value)
        if parsed is not None:
            return parsed
    return None


def _parse_bingx_level(level: Any) -> OrderBookLevel:
    if isinstance(level, dict):
        return OrderBookLevel(price=float(level["p"]), quantity=float(level["v"]))
    return OrderBookLevel(price=float(level[0]), quantity=float(level[1]))


def _safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
