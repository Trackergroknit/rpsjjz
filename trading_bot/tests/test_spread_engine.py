# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from trading_bot.core.models import BookUpdate, ExchangeName, utc_ms
from trading_bot.engine.spread_engine import SpreadEngine


def _update(exchange: ExchangeName, bid: float, ask: float) -> BookUpdate:
    now = utc_ms()
    return BookUpdate(
        exchange=exchange,
        symbol="BTCUSDT",
        bid=bid,
        ask=ask,
        bid_size=1.0,
        ask_size=1.0,
        depth_bid_notional=bid,
        depth_ask_notional=ask,
        exchange_ts_ms=now - 3,
        received_ts_ms=now,
    )


def test_spread_engine_computes_diff_after_both_exchanges_are_available() -> None:
    engine = SpreadEngine(max_data_delay_ms=500, target_exchange=ExchangeName.MEXC)

    assert engine.on_book_update(_update(ExchangeName.BINANCE, 101.0, 103.0)) is None
    snapshot = engine.on_book_update(_update(ExchangeName.MEXC, 99.0, 101.0))

    assert snapshot is not None
    assert snapshot.target_exchange == ExchangeName.MEXC
    assert snapshot.binance_mid == 102.0
    assert snapshot.target_mid == 100.0
    assert snapshot.diff_percent == 2.0
    assert engine.summary()["BTCUSDT"]["spreads"] == 1
