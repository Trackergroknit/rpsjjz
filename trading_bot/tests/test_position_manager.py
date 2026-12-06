# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import pytest

from trading_bot.core.models import BookUpdate, ExchangeName, Side, TradeSignal, utc_ms
from trading_bot.engine.position_manager import PositionManager


def _book(bid: float, ask: float) -> BookUpdate:
    now = utc_ms()
    return BookUpdate(
        exchange=ExchangeName.BINGX,
        symbol="XAUUSDT",
        bid=bid,
        ask=ask,
        bid_size=1.0,
        ask_size=1.0,
        depth_bid_notional=bid,
        depth_ask_notional=ask,
        exchange_ts_ms=now - 2,
        received_ts_ms=now,
    )


def _signal(side: Side) -> TradeSignal:
    return TradeSignal(
        symbol="XAUUSDT",
        target_exchange=ExchangeName.BINGX,
        side=side,
        diff_percent=0.01 if side == Side.LONG else -0.01,
        threshold_percent=0.0,
        binance_mid=100.0,
        target_mid=99.9,
        lag_ms=20,
        created_ts_ms=utc_ms(),
    )


def test_position_manager_opens_and_flips_position() -> None:
    manager = PositionManager(
        margin_usdt=10,
        leverage=200,
        fee_rate=0.0005,
        min_expected_net_usdt=-10,
    )

    opened = manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))

    assert len(opened) == 1
    assert opened[0].action == "open"
    assert opened[0].fee_usdt == pytest.approx(1.0)
    assert manager.positions["XAUUSDT"].side == Side.LONG
    assert manager.positions["XAUUSDT"].notional_usdt == 2_000
    assert manager.positions["XAUUSDT"].unrealized_gross_pnl_usdt == pytest.approx(-2.0)
    assert manager.positions["XAUUSDT"].unrealized_pnl_usdt == pytest.approx(-3.999)

    flipped = manager.on_signal(_signal(Side.SHORT), _book(101.0, 101.1))

    assert [trade.action for trade in flipped] == ["close", "open"]
    assert flipped[0].gross_pnl_usdt == pytest.approx(20.0)
    assert flipped[0].total_fee_usdt == pytest.approx(2.01)
    assert flipped[0].realized_pnl_usdt == pytest.approx(17.99)
    assert flipped[0].realized_roi_percent == pytest.approx(179.9)
    assert manager.positions["XAUUSDT"].side == Side.SHORT


def test_position_manager_skips_negative_expected_net_entry() -> None:
    manager = PositionManager(margin_usdt=10, leverage=200, fee_rate=0.0005)

    trades = manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))

    assert trades == []
    assert manager.positions == {}
    summary = manager.summary()
    assert summary["last_edge_passed"] is False
    assert summary["last_edge_net_pnl_usdt"] < 0


def test_position_manager_does_not_flip_when_current_close_is_negative_net() -> None:
    manager = PositionManager(
        margin_usdt=10,
        leverage=200,
        fee_rate=0.0005,
        min_expected_net_usdt=-10,
    )
    opened = manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))
    assert len(opened) == 1

    flipped = manager.on_signal(_signal(Side.SHORT), _book(99.8, 99.9))

    assert flipped == []
    assert manager.positions["XAUUSDT"].side == Side.LONG
    assert manager.positions["XAUUSDT"].unrealized_pnl_usdt < 0


def test_position_manager_closes_on_stop_loss() -> None:
    manager = PositionManager(
        margin_usdt=10,
        leverage=200,
        fee_rate=0.0005,
        min_expected_net_usdt=-10,
        stop_loss_price_percent=0.5,
    )
    opened = manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))
    assert len(opened) == 1

    stopped = manager.on_book_update(_book(99.4, 99.5))

    assert len(stopped) == 1
    assert stopped[0].action == "close"
    assert stopped[0].reason == "stop_loss"
    assert manager.positions == {}


def test_position_manager_closes_on_take_profit() -> None:
    manager = PositionManager(
        margin_usdt=10,
        leverage=200,
        fee_rate=0.0005,
        min_expected_net_usdt=-10,
        take_profit_price_percent=0.5,
        stop_loss_price_percent=0.25,
    )
    opened = manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))
    assert len(opened) == 1
    position = manager.positions["XAUUSDT"]
    assert position.take_profit_price == pytest.approx(100.5)
    assert position.stop_loss_price == pytest.approx(99.75)

    closed = manager.on_book_update(_book(100.5, 100.6))

    assert len(closed) == 1
    assert closed[0].action == "close"
    assert closed[0].reason == "take_profit"
    assert manager.positions == {}


def test_position_manager_blocks_reentry_near_last_entry_price() -> None:
    manager = PositionManager(
        margin_usdt=10,
        leverage=200,
        fee_rate=0.0005,
        min_expected_net_usdt=-10,
        take_profit_price_percent=0.5,
        min_reentry_price_move_percent=0.05,
    )
    assert len(manager.on_signal(_signal(Side.LONG), _book(99.9, 100.0))) == 1
    assert len(manager.on_book_update(_book(100.5, 100.6))) == 1

    blocked = manager.on_signal(_signal(Side.LONG), _book(99.94, 100.04))
    allowed = manager.on_signal(_signal(Side.LONG), _book(100.1, 100.2))

    assert blocked == []
    assert len(allowed) == 1
