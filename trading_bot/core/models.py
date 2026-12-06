# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from time import time_ns
from typing import Any


class Mode(StrEnum):
    PAPER = "paper"
    LIVE = "live"
    RECORD = "record"
    REPLAY = "replay"


class ExchangeName(StrEnum):
    BINANCE = "binance"
    BINGX = "bingx"
    MEXC = "mexc"


class Side(StrEnum):
    LONG = "long"
    SHORT = "short"


class PaperTradeAction(StrEnum):
    OPEN = "open"
    CLOSE = "close"


def utc_ms() -> int:
    return time_ns() // 1_000_000


@dataclass(slots=True, frozen=True)
class OrderBookLevel:
    price: float
    quantity: float
    count: int | None = None

    def notional(self, contract_size: float = 1.0) -> float:
        return self.price * self.quantity * contract_size


@dataclass(slots=True)
class LocalOrderBook:
    exchange: ExchangeName
    symbol: str
    contract_size: float = 1.0
    bids: dict[float, OrderBookLevel] | None = None
    asks: dict[float, OrderBookLevel] | None = None
    exchange_ts_ms: int | None = None
    received_ts_ms: int | None = None
    sequence: int | None = None

    def __post_init__(self) -> None:
        self.bids = {} if self.bids is None else self.bids
        self.asks = {} if self.asks is None else self.asks

    def apply_snapshot(
        self,
        bids: list[OrderBookLevel],
        asks: list[OrderBookLevel],
        exchange_ts_ms: int | None,
        received_ts_ms: int,
        sequence: int | None = None,
    ) -> None:
        self.bids = {level.price: level for level in bids if level.quantity > 0}
        self.asks = {level.price: level for level in asks if level.quantity > 0}
        self.exchange_ts_ms = exchange_ts_ms
        self.received_ts_ms = received_ts_ms
        self.sequence = sequence

    def apply_delta(
        self,
        bids: list[OrderBookLevel],
        asks: list[OrderBookLevel],
        exchange_ts_ms: int | None,
        received_ts_ms: int,
        sequence: int | None = None,
    ) -> None:
        self._apply_side_delta(self.bids or {}, bids)
        self._apply_side_delta(self.asks or {}, asks)
        self.exchange_ts_ms = exchange_ts_ms
        self.received_ts_ms = received_ts_ms
        self.sequence = sequence

    @staticmethod
    def _apply_side_delta(
        current: dict[float, OrderBookLevel],
        levels: list[OrderBookLevel],
    ) -> None:
        for level in levels:
            if level.quantity <= 0:
                current.pop(level.price, None)
            else:
                current[level.price] = level

    @property
    def best_bid(self) -> OrderBookLevel | None:
        if not self.bids:
            return None
        return self.bids[max(self.bids)]

    @property
    def best_ask(self) -> OrderBookLevel | None:
        if not self.asks:
            return None
        return self.asks[min(self.asks)]

    def top_bids(self, depth: int) -> list[OrderBookLevel]:
        return [self.bids[p] for p in sorted(self.bids or {}, reverse=True)[:depth]]

    def top_asks(self, depth: int) -> list[OrderBookLevel]:
        return [self.asks[p] for p in sorted(self.asks or {})[:depth]]

    def to_update(self, depth: int, raw: dict[str, Any] | None = None) -> "BookUpdate | None":
        bid = self.best_bid
        ask = self.best_ask
        if bid is None or ask is None or ask.price <= 0 or bid.price <= 0:
            return None
        if ask.price < bid.price:
            return None
        return BookUpdate(
            exchange=self.exchange,
            symbol=self.symbol,
            bid=bid.price,
            ask=ask.price,
            bid_size=bid.quantity,
            ask_size=ask.quantity,
            depth_bid_notional=sum(level.notional(self.contract_size) for level in self.top_bids(depth)),
            depth_ask_notional=sum(level.notional(self.contract_size) for level in self.top_asks(depth)),
            exchange_ts_ms=self.exchange_ts_ms,
            received_ts_ms=self.received_ts_ms or utc_ms(),
            contract_size=self.contract_size,
            sequence=self.sequence,
            bids=tuple(self.top_bids(depth)),
            asks=tuple(self.top_asks(depth)),
            raw=raw,
        )


@dataclass(slots=True, frozen=True)
class BookUpdate:
    exchange: ExchangeName
    symbol: str
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    depth_bid_notional: float
    depth_ask_notional: float
    exchange_ts_ms: int | None
    received_ts_ms: int
    contract_size: float = 1.0
    sequence: int | None = None
    bids: tuple[OrderBookLevel, ...] = ()
    asks: tuple[OrderBookLevel, ...] = ()
    raw: dict[str, Any] | None = None

    @property
    def mid_price(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    @property
    def spread_percent(self) -> float:
        return self.spread / self.mid_price * 100 if self.mid_price else 0.0

    @property
    def latency_ms(self) -> int | None:
        if self.exchange_ts_ms is None:
            return None
        return max(0, self.received_ts_ms - self.exchange_ts_ms)


@dataclass(slots=True, frozen=True)
class SpreadSnapshot:
    symbol: str
    binance_bid: float
    binance_ask: float
    target_bid: float
    target_ask: float
    binance_mid: float
    target_mid: float
    diff_percent: float
    target_spread_percent: float
    binance_latency_ms: int | None
    target_latency_ms: int | None
    lag_ms: int
    received_ts_ms: int
    target_exchange: ExchangeName = ExchangeName.BINGX
    binance_depth_bid_notional: float = 0.0
    binance_depth_ask_notional: float = 0.0
    target_depth_bid_notional: float = 0.0
    target_depth_ask_notional: float = 0.0

    @property
    def bingx_bid(self) -> float:
        return self.target_bid

    @property
    def bingx_ask(self) -> float:
        return self.target_ask

    @property
    def bingx_mid(self) -> float:
        return self.target_mid

    @property
    def bingx_spread_percent(self) -> float:
        return self.target_spread_percent

    @property
    def bingx_latency_ms(self) -> int | None:
        return self.target_latency_ms


@dataclass(slots=True, frozen=True)
class TradeSignal:
    symbol: str
    target_exchange: ExchangeName
    side: Side
    diff_percent: float
    threshold_percent: float
    binance_mid: float
    target_mid: float
    lag_ms: int
    created_ts_ms: int


@dataclass(slots=True, frozen=True)
class PaperPosition:
    symbol: str
    side: Side
    margin_usdt: float
    leverage: int
    notional_usdt: float
    quantity: float
    entry_price: float
    entry_ts_ms: int
    mark_price: float
    unrealized_pnl_usdt: float
    unrealized_roi_percent: float
    fee_rate: float = 0.0
    take_profit_price: float | None = None
    take_profit_price_percent: float = 0.0
    stop_loss_price: float | None = None
    stop_loss_price_percent: float = 0.0
    entry_fee_usdt: float = 0.0
    estimated_exit_fee_usdt: float = 0.0
    total_fee_usdt: float = 0.0
    unrealized_gross_pnl_usdt: float = 0.0


@dataclass(slots=True, frozen=True)
class PaperTrade:
    action: PaperTradeAction
    symbol: str
    side: Side
    price: float
    quantity: float
    margin_usdt: float
    leverage: int
    notional_usdt: float
    reason: str
    created_ts_ms: int
    realized_pnl_usdt: float | None = None
    realized_roi_percent: float | None = None
    entry_price: float | None = None
    exit_price: float | None = None
    signal_diff_percent: float | None = None
    fee_rate: float = 0.0
    fee_usdt: float = 0.0
    total_fee_usdt: float = 0.0
    gross_pnl_usdt: float | None = None
