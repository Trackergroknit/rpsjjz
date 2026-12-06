# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from trading_bot.core.models import ExchangeName, Side, SpreadSnapshot, TradeSignal, utc_ms


@dataclass(slots=True)
class _SignalCandidate:
    side: Side
    threshold_percent: float
    first_seen_ts_ms: int
    updates: int = 1


class SignalEngine:
    """Read-only Binance-to-target signal calculator."""

    enabled = True

    def __init__(
        self,
        thresholds: dict[str, tuple[float, float]],
        *,
        target_exchange: ExchangeName = ExchangeName.BINGX,
        min_signal_hold_ms: int = 0,
        min_signal_updates: int = 1,
        signal_cooldown_ms: int = 0,
        signal_hysteresis_percent: float = 0.0,
        min_diff_change_percent: float = 0.0,
        max_signal_flips_per_window: int = 0,
        signal_flip_window_ms: int = 60000,
        min_binance_move_percent: float = 0.0,
        binance_move_window_ms: int = 500,
        min_orderbook_imbalance_ratio: float = 0.0,
    ) -> None:
        self.thresholds = thresholds
        self.target_exchange = target_exchange
        self.current: dict[str, TradeSignal] = {}
        self.min_signal_hold_ms = max(0, min_signal_hold_ms)
        self.min_signal_updates = max(1, min_signal_updates)
        self.signal_cooldown_ms = max(0, signal_cooldown_ms)
        self.signal_hysteresis_percent = max(0.0, signal_hysteresis_percent)
        self.min_diff_change_percent = max(0.0, min_diff_change_percent)
        self.max_signal_flips_per_window = max(0, max_signal_flips_per_window)
        self.signal_flip_window_ms = max(0, signal_flip_window_ms)
        self.min_binance_move_percent = max(0.0, min_binance_move_percent)
        self.binance_move_window_ms = max(0, binance_move_window_ms)
        self.min_orderbook_imbalance_ratio = max(0.0, min_orderbook_imbalance_ratio)
        self._candidates: dict[str, _SignalCandidate] = {}
        self._last_signal_ts_ms: dict[str, int] = {}
        self._last_signal_side: dict[str, Side] = {}
        self._flip_history: dict[str, deque[int]] = {}
        self._binance_mid_history: dict[str, deque[tuple[int, float]]] = {}

    def on_spread_snapshot(self, snapshot: SpreadSnapshot) -> TradeSignal | None:
        now_ms = snapshot.received_ts_ms or utc_ms()
        self._record_binance_mid(snapshot.symbol, now_ms, snapshot.binance_mid)
        side, threshold = self._raw_signal(snapshot, now_ms)

        if side is None:
            self.current.pop(snapshot.symbol, None)
            self._candidates.pop(snapshot.symbol, None)
            return None
        if self._in_cooldown(snapshot.symbol, now_ms):
            return None
        if self._flip_limit_reached(snapshot.symbol, side, now_ms):
            return None
        if not self._candidate_confirmed(snapshot.symbol, side, threshold, now_ms):
            return None

        signal = TradeSignal(
            symbol=snapshot.symbol,
            target_exchange=self.target_exchange,
            side=side,
            diff_percent=snapshot.diff_percent,
            threshold_percent=threshold,
            binance_mid=snapshot.binance_mid,
            target_mid=snapshot.target_mid,
            lag_ms=snapshot.lag_ms,
            created_ts_ms=now_ms,
        )
        self.current[snapshot.symbol] = signal
        self._last_signal_ts_ms[snapshot.symbol] = now_ms
        self._record_signal_side(snapshot.symbol, side, now_ms)
        self._candidates.pop(snapshot.symbol, None)
        return signal

    def _raw_signal(self, snapshot: SpreadSnapshot, now_ms: int) -> tuple[Side | None, float]:
        long_threshold, short_threshold = self.thresholds.get(snapshot.symbol, (0.0, 0.0))
        long_threshold = max(0.0, long_threshold)
        short_threshold = abs(short_threshold)
        long_entry = long_threshold + self.min_diff_change_percent
        short_entry = short_threshold + self.min_diff_change_percent

        if snapshot.diff_percent > 0 and snapshot.diff_percent >= long_entry:
            side = Side.LONG
            threshold = long_threshold
        elif snapshot.diff_percent < 0 and abs(snapshot.diff_percent) >= short_entry:
            side = Side.SHORT
            threshold = short_threshold
        else:
            return None, 0.0

        last_side = self._last_signal_side.get(snapshot.symbol)
        if last_side is not None and last_side != side:
            reversal_entry = max(threshold, self.signal_hysteresis_percent) + self.min_diff_change_percent
            if abs(snapshot.diff_percent) < reversal_entry:
                return None, 0.0
        if not self._binance_moved_enough(snapshot.symbol, side):
            return None, 0.0
        if not self._orderbook_imbalance_ok(snapshot, side):
            return None, 0.0
        return side, threshold

    def _candidate_confirmed(self, symbol: str, side: Side, threshold: float, now_ms: int) -> bool:
        candidate = self._candidates.get(symbol)
        if candidate is None or candidate.side != side:
            candidate = _SignalCandidate(
                side=side,
                threshold_percent=threshold,
                first_seen_ts_ms=now_ms,
            )
            self._candidates[symbol] = candidate
        else:
            candidate.updates += 1
            candidate.threshold_percent = threshold

        held_ms = now_ms - candidate.first_seen_ts_ms
        return held_ms >= self.min_signal_hold_ms and candidate.updates >= self.min_signal_updates

    def _in_cooldown(self, symbol: str, now_ms: int) -> bool:
        last_ts_ms = self._last_signal_ts_ms.get(symbol)
        return (
            last_ts_ms is not None
            and self.signal_cooldown_ms > 0
            and now_ms - last_ts_ms < self.signal_cooldown_ms
        )

    def _flip_limit_reached(self, symbol: str, side: Side, now_ms: int) -> bool:
        if self.max_signal_flips_per_window <= 0:
            return False
        last_side = self._last_signal_side.get(symbol)
        if last_side is None or last_side == side:
            return False
        history = self._flip_history.setdefault(symbol, deque())
        self._trim_flips(history, now_ms)
        return len(history) >= self.max_signal_flips_per_window

    def _record_signal_side(self, symbol: str, side: Side, now_ms: int) -> None:
        last_side = self._last_signal_side.get(symbol)
        if last_side is not None and last_side != side:
            history = self._flip_history.setdefault(symbol, deque())
            self._trim_flips(history, now_ms)
            history.append(now_ms)
        self._last_signal_side[symbol] = side

    def _trim_flips(self, history: deque[int], now_ms: int) -> None:
        if self.signal_flip_window_ms <= 0:
            history.clear()
            return
        cutoff_ms = now_ms - self.signal_flip_window_ms
        while history and history[0] < cutoff_ms:
            history.popleft()

    def _record_binance_mid(self, symbol: str, now_ms: int, binance_mid: float) -> None:
        history = self._binance_mid_history.setdefault(symbol, deque())
        history.append((now_ms, binance_mid))
        if self.binance_move_window_ms <= 0:
            return
        cutoff_ms = now_ms - self.binance_move_window_ms
        while len(history) > 1 and history[0][0] < cutoff_ms:
            history.popleft()

    def _binance_moved_enough(self, symbol: str, side: Side) -> bool:
        if self.min_binance_move_percent <= 0:
            return True
        history = self._binance_mid_history.get(symbol)
        if not history or len(history) < 2:
            return False
        start_mid = history[0][1]
        current_mid = history[-1][1]
        if start_mid <= 0:
            return False
        move_percent = (current_mid - start_mid) / start_mid * 100
        if side == Side.LONG:
            return move_percent >= self.min_binance_move_percent
        return move_percent <= -self.min_binance_move_percent

    def _orderbook_imbalance_ok(self, snapshot: SpreadSnapshot, side: Side) -> bool:
        if self.min_orderbook_imbalance_ratio <= 0:
            return True
        bid_notional = snapshot.binance_depth_bid_notional
        ask_notional = snapshot.binance_depth_ask_notional
        if bid_notional <= 0 or ask_notional <= 0:
            return False
        if side == Side.LONG:
            return bid_notional / ask_notional >= self.min_orderbook_imbalance_ratio
        return ask_notional / bid_notional >= self.min_orderbook_imbalance_ratio
