# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from trading_bot.core.models import ExchangeName, Side, SpreadSnapshot, utc_ms
from trading_bot.engine.signal_engine import SignalEngine


def _snapshot(
    diff_percent: float,
    *,
    binance_mid: float,
    target_mid: float,
    received_ts_ms: int | None = None,
    binance_depth_bid_notional: float = 0.0,
    binance_depth_ask_notional: float = 0.0,
) -> SpreadSnapshot:
    return SpreadSnapshot(
        symbol="SKHYNIXUSDT",
        binance_bid=binance_mid - 0.05,
        binance_ask=binance_mid + 0.05,
        target_bid=target_mid - 0.05,
        target_ask=target_mid + 0.05,
        binance_mid=binance_mid,
        target_mid=target_mid,
        diff_percent=diff_percent,
        target_spread_percent=0.01,
        binance_latency_ms=2,
        target_latency_ms=5,
        lag_ms=40,
        received_ts_ms=received_ts_ms or utc_ms(),
        target_exchange=ExchangeName.MEXC,
        binance_depth_bid_notional=binance_depth_bid_notional,
        binance_depth_ask_notional=binance_depth_ask_notional,
    )


def test_signal_engine_longs_mexc_when_binance_is_higher() -> None:
    engine = SignalEngine({"SKHYNIXUSDT": (0.0, 0.0)}, target_exchange=ExchangeName.MEXC)

    signal = engine.on_spread_snapshot(_snapshot(0.002, binance_mid=2330.2, target_mid=2330.1))

    assert signal is not None
    assert signal.target_exchange == ExchangeName.MEXC
    assert signal.side == Side.LONG
    assert signal.target_mid == 2330.1


def test_signal_engine_shorts_mexc_when_binance_is_lower() -> None:
    engine = SignalEngine({"SKHYNIXUSDT": (0.0, 0.0)}, target_exchange=ExchangeName.MEXC)

    signal = engine.on_spread_snapshot(_snapshot(-0.002, binance_mid=2330.1, target_mid=2330.2))

    assert signal is not None
    assert signal.side == Side.SHORT


def test_signal_engine_respects_dead_zone_thresholds() -> None:
    engine = SignalEngine({"SKHYNIXUSDT": (0.015, 0.015)}, target_exchange=ExchangeName.MEXC)

    assert engine.on_spread_snapshot(_snapshot(0.01, binance_mid=100.01, target_mid=100.0)) is None
    assert engine.on_spread_snapshot(_snapshot(-0.01, binance_mid=99.99, target_mid=100.0)) is None

    signal = engine.on_spread_snapshot(_snapshot(0.015, binance_mid=100.015, target_mid=100.0))
    assert signal is not None
    assert signal.side == Side.LONG


def test_signal_engine_requires_signal_hold_and_updates() -> None:
    engine = SignalEngine(
        {"SKHYNIXUSDT": (0.02, 0.02)},
        target_exchange=ExchangeName.MEXC,
        min_signal_hold_ms=300,
        min_signal_updates=3,
    )

    assert (
        engine.on_spread_snapshot(
            _snapshot(0.021, binance_mid=100.021, target_mid=100.0, received_ts_ms=1_000)
        )
        is None
    )
    assert (
        engine.on_spread_snapshot(
            _snapshot(0.022, binance_mid=100.022, target_mid=100.0, received_ts_ms=1_100)
        )
        is None
    )
    signal = engine.on_spread_snapshot(
        _snapshot(0.023, binance_mid=100.023, target_mid=100.0, received_ts_ms=1_300)
    )

    assert signal is not None
    assert signal.side == Side.LONG


def test_signal_engine_applies_diff_buffer_cooldown_and_flip_limit() -> None:
    engine = SignalEngine(
        {"SKHYNIXUSDT": (0.02, 0.02)},
        target_exchange=ExchangeName.MEXC,
        min_diff_change_percent=0.005,
        signal_cooldown_ms=15000,
        max_signal_flips_per_window=1,
        signal_flip_window_ms=60000,
    )

    assert engine.on_spread_snapshot(_snapshot(0.024, binance_mid=100.024, target_mid=100.0, received_ts_ms=1_000)) is None
    first = engine.on_spread_snapshot(_snapshot(0.025, binance_mid=100.025, target_mid=100.0, received_ts_ms=1_001))
    assert first is not None
    assert first.side == Side.LONG

    assert engine.on_spread_snapshot(_snapshot(-0.03, binance_mid=99.97, target_mid=100.0, received_ts_ms=2_000)) is None
    short = engine.on_spread_snapshot(_snapshot(-0.03, binance_mid=99.97, target_mid=100.0, received_ts_ms=16_001))
    assert short is not None
    assert short.side == Side.SHORT

    assert engine.on_spread_snapshot(_snapshot(0.03, binance_mid=100.03, target_mid=100.0, received_ts_ms=32_001)) is None


def test_signal_engine_requires_binance_move_in_signal_direction() -> None:
    engine = SignalEngine(
        {"SKHYNIXUSDT": (0.02, 0.02)},
        target_exchange=ExchangeName.MEXC,
        min_binance_move_percent=0.02,
        binance_move_window_ms=500,
    )

    assert engine.on_spread_snapshot(_snapshot(0.03, binance_mid=100.0, target_mid=99.97, received_ts_ms=1_000)) is None
    signal = engine.on_spread_snapshot(_snapshot(0.03, binance_mid=100.03, target_mid=100.0, received_ts_ms=1_300))

    assert signal is not None
    assert signal.side == Side.LONG


def test_signal_engine_requires_binance_orderbook_imbalance() -> None:
    engine = SignalEngine(
        {"SKHYNIXUSDT": (0.02, 0.02)},
        target_exchange=ExchangeName.MEXC,
        min_orderbook_imbalance_ratio=2.0,
    )

    assert (
        engine.on_spread_snapshot(
            _snapshot(
                0.03,
                binance_mid=100.03,
                target_mid=100.0,
                binance_depth_bid_notional=1000,
                binance_depth_ask_notional=900,
            )
        )
        is None
    )
    signal = engine.on_spread_snapshot(
        _snapshot(
            0.03,
            binance_mid=100.03,
            target_mid=100.0,
            binance_depth_bid_notional=2000,
            binance_depth_ask_notional=900,
        )
    )

    assert signal is not None
    assert signal.side == Side.LONG
