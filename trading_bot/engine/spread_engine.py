# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from trading_bot.core.models import BookUpdate, ExchangeName, SpreadSnapshot, utc_ms


@dataclass(slots=True)
class SymbolMetrics:
    symbol: str
    tick_count: int = 0
    spread_count: int = 0
    latency_samples: deque[int] = field(default_factory=lambda: deque(maxlen=10_000))
    lag_samples: deque[int] = field(default_factory=lambda: deque(maxlen=10_000))
    last_snapshot: SpreadSnapshot | None = None

    @property
    def average_latency_ms(self) -> float:
        if not self.latency_samples:
            return 0.0
        return sum(self.latency_samples) / len(self.latency_samples)

    @property
    def average_lag_ms(self) -> float:
        if not self.lag_samples:
            return 0.0
        return sum(self.lag_samples) / len(self.lag_samples)


class SpreadEngine:
    """Read-only Phase 1 spread calculator.

    It keeps the latest top-of-book update from Binance and the configured
    target exchange and returns a snapshot only when both books are fresh.
    """

    def __init__(
        self,
        *,
        max_data_delay_ms: int,
        target_exchange: ExchangeName = ExchangeName.BINGX,
    ) -> None:
        self.max_data_delay_ms = max_data_delay_ms
        self.target_exchange = target_exchange
        self.latest: dict[str, dict[ExchangeName, BookUpdate]] = {}
        self.metrics: dict[str, SymbolMetrics] = {}

    def on_book_update(self, update: BookUpdate) -> SpreadSnapshot | None:
        self.latest.setdefault(update.symbol, {})[update.exchange] = update
        metrics = self.metrics.setdefault(update.symbol, SymbolMetrics(symbol=update.symbol))
        metrics.tick_count += 1
        if update.latency_ms is not None:
            metrics.latency_samples.append(update.latency_ms)

        books = self.latest[update.symbol]
        binance = books.get(ExchangeName.BINANCE)
        target = books.get(self.target_exchange)
        if binance is None or target is None:
            return None
        if not self._fresh(binance) or not self._fresh(target):
            return None
        if target.mid_price <= 0:
            return None

        lag_ms = abs(binance.received_ts_ms - target.received_ts_ms)
        diff_percent = (binance.mid_price - target.mid_price) / target.mid_price * 100
        snapshot = SpreadSnapshot(
            symbol=update.symbol,
            binance_bid=binance.bid,
            binance_ask=binance.ask,
            target_bid=target.bid,
            target_ask=target.ask,
            binance_mid=binance.mid_price,
            target_mid=target.mid_price,
            diff_percent=diff_percent,
            target_spread_percent=target.spread_percent,
            binance_latency_ms=binance.latency_ms,
            target_latency_ms=target.latency_ms,
            lag_ms=lag_ms,
            received_ts_ms=utc_ms(),
            target_exchange=self.target_exchange,
            binance_depth_bid_notional=binance.depth_bid_notional,
            binance_depth_ask_notional=binance.depth_ask_notional,
            target_depth_bid_notional=target.depth_bid_notional,
            target_depth_ask_notional=target.depth_ask_notional,
        )
        metrics.spread_count += 1
        metrics.lag_samples.append(lag_ms)
        metrics.last_snapshot = snapshot
        return snapshot

    def _fresh(self, update: BookUpdate) -> bool:
        return utc_ms() - update.received_ts_ms <= self.max_data_delay_ms

    def summary(self) -> dict[str, dict[str, float | int | None]]:
        result: dict[str, dict[str, float | int | None]] = {}
        for symbol, metrics in self.metrics.items():
            result[symbol] = {
                "ticks": metrics.tick_count,
                "spreads": metrics.spread_count,
                "average_latency_ms": round(metrics.average_latency_ms, 3),
                "average_lag_ms": round(metrics.average_lag_ms, 3),
                "current_diff_percent": (
                    round(metrics.last_snapshot.diff_percent, 6)
                    if metrics.last_snapshot is not None
                    else None
                ),
            }
        return result
