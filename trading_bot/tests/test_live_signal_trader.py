# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import pytest

from trading_bot.core.config import LiveTradingConfig, SymbolConfig
from trading_bot.core.models import BookUpdate, ExchangeName, Side, TradeSignal
from trading_bot.engine.execution_engine import ExchangeExecutor, Position
from trading_bot.engine.live_signal_trader import LiveClosedTrade, LiveSignalTrader


@pytest.mark.asyncio
async def test_live_trader_start_stop_gates_order_submission() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(stop_loss_price_percent=1.0),
        target_exchange=ExchangeName.MEXC,
    )
    book = _book()

    await trader.start()
    await trader.on_signal(_signal(Side.LONG), book)
    assert executor.orders == []

    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), book)
    assert executor.orders == [("open_long", "BTCUSDT", 100, 10, 101.0, 99.99)]
    assert trader.dashboard_payload()["status"] == "running"

    await trader.stop_trading()
    await trader.on_signal(_signal(Side.SHORT), book)
    assert executor.orders == [("open_long", "BTCUSDT", 100, 10, 101.0, 99.99)]
    assert trader.dashboard_payload()["status"] == "stopped"


@pytest.mark.asyncio
async def test_live_trader_pauses_instead_of_disabling_on_rate_limit() -> None:
    executor = FakeExecutor(fail_open_with=RuntimeError("MEXC error 510: Requests are too frequent"))
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(stop_loss_price_percent=1.0, mexc_rate_limit_cooldown_ms=2000),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    payload = trader.dashboard_payload()
    assert payload["status"] == "paused"
    assert payload["disabled"] is False
    assert payload["trading_enabled"] is True
    assert payload["last_execution_error"] == "RuntimeError: MEXC error 510: Requests are too frequent"


@pytest.mark.asyncio
async def test_live_trader_pauses_instead_of_disabling_on_frequency_limit() -> None:
    executor = FakeExecutor(
        fail_open_with=FakeMexcError(
            "MEXC error 10014: For trading security, your Futures position-opening frequency has been temporarily limited.",
            code=10014,
        )
    )
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(stop_loss_price_percent=1.0, mexc_rate_limit_cooldown_ms=60000),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    payload = trader.dashboard_payload()
    assert payload["status"] == "paused"
    assert payload["disabled"] is False
    assert payload["trading_enabled"] is True
    assert "10014" in payload["last_execution_error"]


@pytest.mark.asyncio
async def test_live_trader_treats_missing_position_close_as_recoverable() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(stop_loss_price_percent=1.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    executor.fail_close_with = RuntimeError("MEXC error 2009: Position is nonexistent or closed")
    await trader.on_book_update(_book(bid=99.0, ask=100.0))

    payload = trader.dashboard_payload()
    assert payload["status"] == "running"
    assert payload["disabled"] is False
    assert payload["positions"] == {}
    assert payload["last_execution_error"] == "RuntimeError: MEXC error 2009: Position is nonexistent or closed"
    assert any(item["message"] == "close skipped; position already closed" for item in payload["events"])


@pytest.mark.asyncio
async def test_live_trader_closes_on_take_profit() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(take_profit_price_percent=1.0, stop_loss_price_percent=1.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    payload = trader.dashboard_payload()
    assert payload["positions"]["BTCUSDT"]["take_profit_price"] == pytest.approx(102.01)

    await trader.on_book_update(_book(bid=102.02, ask=102.5))

    assert executor.orders[-1] == ("close", "BTCUSDT", "take_profit", 102.02)
    assert trader.dashboard_payload()["positions"] == {}


@pytest.mark.asyncio
async def test_live_trader_blocks_reentry_near_last_entry_price() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(
            take_profit_price_percent=1.0,
            stop_loss_price_percent=1.0,
            min_reentry_price_move_percent=0.05,
        ),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    await trader.on_book_update(_book(bid=102.02, ask=102.5))

    orders_before = list(executor.orders)
    await trader.on_signal(_signal(Side.LONG), _book(bid=100.0, ask=101.04))
    assert executor.orders == orders_before

    await trader.on_signal(_signal(Side.LONG), _book(bid=100.0, ask=101.1))
    assert executor.orders[-1][:5] == ("open_long", "BTCUSDT", 100, 10, 101.1)
    assert executor.orders[-1][5] == pytest.approx(100.089)


@pytest.mark.asyncio
async def test_live_trader_reset_disabled_syncs_positions_and_stays_stopped() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(stop_loss_price_percent=1.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    trader.disabled = True
    trader.trading_enabled = True
    trader.last_execution_error = "RuntimeError: boom"

    payload = await trader.reset_disabled()

    assert payload["status"] == "stopped"
    assert payload["disabled"] is False
    assert payload["trading_enabled"] is False
    assert payload["last_execution_error"] is None
    assert payload["positions"] == {}
    assert any(item["message"] == "disabled reset" for item in payload["events"])


@pytest.mark.asyncio
async def test_live_trader_balance_stop_disables_trading() -> None:
    executor = FakeExecutor(account_total=1000.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(balance_stop_usdt=1000.0, auto_reset_enabled=True, auto_reset_cooldown_ms=0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()

    payload = trader.dashboard_payload()
    assert payload["status"] == "disabled"
    assert payload["disabled"] is True
    assert payload["trading_enabled"] is False
    assert payload["risk"]["balance_stop_triggered"] is True
    assert "Balance stop" in payload["last_execution_error"]


@pytest.mark.asyncio
async def test_live_trader_auto_reset_clears_execution_disabled() -> None:
    executor = FakeExecutor(fail_open_with=RuntimeError("temporary exchange error"))
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(auto_reset_enabled=True, auto_reset_cooldown_ms=0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    assert trader.dashboard_payload()["status"] == "disabled"

    await trader.refresh_account()
    payload = trader.dashboard_payload()

    assert payload["status"] == "stopped"
    assert payload["disabled"] is False
    assert payload["last_execution_error"] is None
    assert any(item["message"] == "disabled reset" and item["source"] == "auto" for item in payload["events"])


@pytest.mark.asyncio
async def test_live_trader_insufficient_balance_disables_without_auto_reset() -> None:
    executor = FakeExecutor(
        fail_open_with=FakeMexcError("MEXC error 2005:Balance insufficient", code=2005),
    )
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(auto_reset_enabled=True, auto_reset_cooldown_ms=0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    payload = trader.dashboard_payload()
    assert payload["status"] == "disabled"
    assert payload["risk"]["auto_reset_due_ms"] is None
    assert "Balance insufficient" in payload["last_execution_error"]

    await trader.refresh_account()
    assert trader.dashboard_payload()["status"] == "disabled"


@pytest.mark.asyncio
async def test_live_trader_runtime_settings_apply_balance_stop() -> None:
    executor = FakeExecutor(account_total=900.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    payload = await trader.update_runtime_settings(
        balance_stop_usdt=901.0,
        auto_reset_enabled=True,
        auto_reset_cooldown_ms=2500,
    )

    assert payload["status"] == "disabled"
    assert payload["risk"]["balance_stop_usdt"] == 901.0
    assert payload["risk"]["auto_reset_enabled"] is True
    assert payload["risk"]["auto_reset_cooldown_ms"] == 2500

    payload = await trader.update_runtime_settings(loss_burst_min_avg_loss_usdt=-0.5)
    assert payload["risk"]["balance_stop_usdt"] == 901.0
    assert payload["risk"]["loss_burst_min_avg_loss_usdt"] == 0.5


@pytest.mark.asyncio
async def test_live_trader_dynamic_balance_stop_tracks_peak_and_triggers() -> None:
    executor = FakeExecutor(account_total=100.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(
            balance_stop_usdt=None,
            dynamic_balance_stop_enabled=True,
            dynamic_balance_stop_drawdown_percent=15.0,
        ),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    payload = trader.dashboard_payload()
    assert payload["risk"]["balance_peak_usdt"] == 100.0
    assert payload["risk"]["dynamic_balance_stop_usdt"] == 85.0
    assert payload["risk"]["effective_balance_stop_usdt"] == 85.0

    executor.account_total = 120.0
    await trader.refresh_account()
    payload = trader.dashboard_payload()
    assert payload["risk"]["balance_peak_usdt"] == 120.0
    assert payload["risk"]["dynamic_balance_stop_usdt"] == 102.0

    executor.account_total = 103.0
    await trader.refresh_account()
    assert trader.dashboard_payload()["status"] == "stopped"

    executor.account_total = 101.0
    await trader.refresh_account()
    payload = trader.dashboard_payload()
    assert payload["status"] == "disabled"
    assert payload["risk"]["balance_stop_triggered"] is True
    assert "Balance stop" in payload["last_execution_error"]


@pytest.mark.asyncio
async def test_live_trader_reset_balance_peak_uses_current_positive_account_total() -> None:
    executor = FakeExecutor(account_total=100.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(
            balance_stop_usdt=None,
            dynamic_balance_stop_enabled=True,
            dynamic_balance_stop_drawdown_percent=15.0,
        ),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    executor.account_total = 120.0
    await trader.refresh_account()
    assert trader.dashboard_payload()["risk"]["balance_peak_usdt"] == 120.0

    trader.account["total_equity_usdt"] = 110.0
    payload = await trader.reset_balance_peak()

    assert payload["risk"]["balance_peak_usdt"] == 110.0
    assert payload["risk"]["dynamic_balance_stop_usdt"] == 93.5
    assert any(item["message"] == "dynamic peak reset" for item in payload["events"])


@pytest.mark.asyncio
async def test_live_trader_dynamic_margin_uses_balance_minus_reserve() -> None:
    executor = FakeExecutor(account_total=30.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=240,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(dynamic_margin_enabled=True, dynamic_margin_reserve_usdt=6.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    assert executor.orders == [("open_long", "BTCUSDT", 240.0, 10, 101.0, None)]
    sizing = trader.dashboard_payload()["risk"]["dynamic_margin_sizing"]
    assert sizing["active"] is True
    assert sizing["balance_usdt"] == 30.0
    assert sizing["margin_usdt"] == 24.0
    assert sizing["notional_usdt"] == 240.0

    executor = FakeExecutor(account_total=40.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=240,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(dynamic_margin_enabled=True, dynamic_margin_reserve_usdt=6.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    assert executor.orders == [("open_long", "BTCUSDT", 340.0, 10, 101.0, None)]
    sizing = trader.dashboard_payload()["risk"]["dynamic_margin_sizing"]
    assert sizing["margin_usdt"] == 34.0
    assert sizing["notional_usdt"] == 340.0


@pytest.mark.asyncio
async def test_live_trader_dynamic_margin_uses_available_balance_before_total_equity() -> None:
    executor = FakeExecutor(account_total=100.0, account_available=30.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=240,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(dynamic_margin_enabled=True, dynamic_margin_reserve_usdt=6.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    assert executor.orders == [("open_long", "BTCUSDT", 240.0, 10, 101.0, None)]
    sizing = trader.dashboard_payload()["risk"]["dynamic_margin_sizing"]
    assert sizing["total_equity_usdt"] == 100.0
    assert sizing["balance_usdt"] == 30.0
    assert sizing["margin_usdt"] == 24.0
    assert sizing["notional_usdt"] == 240.0


@pytest.mark.asyncio
async def test_live_trader_dynamic_margin_blocks_when_reserve_exceeds_balance() -> None:
    executor = FakeExecutor(account_total=100.0, account_available=5.0)
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=240,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(dynamic_margin_enabled=True, dynamic_margin_reserve_usdt=6.0),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())

    assert executor.orders == []
    payload = trader.dashboard_payload()
    assert payload["risk"]["dynamic_margin_sizing"]["blocked"] is True
    assert any(item["message"] == "dynamic margin blocked" for item in payload["events"])


@pytest.mark.asyncio
async def test_live_trader_loss_burst_pauses_after_fast_large_losses() -> None:
    executor = FakeExecutor()
    trader = LiveSignalTrader(
        executor=executor,
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(
            stop_loss_price_percent=1.0,
            loss_burst_enabled=True,
            loss_burst_window_ms=30000,
            loss_burst_min_loss_trades=2,
            loss_burst_min_avg_loss_usdt=0.5,
            loss_burst_max_avg_interval_ms=5000,
            loss_burst_cooldown_ms=60000,
        ),
        target_exchange=ExchangeName.MEXC,
    )

    await trader.start()
    await trader.start_trading()
    await trader.on_signal(_signal(Side.LONG), _book())
    await trader.on_book_update(_book(bid=99.0, ask=100.0))
    assert trader.dashboard_payload()["status"] == "running"

    await trader.on_signal(_signal(Side.LONG), _book())
    await trader.on_book_update(_book(bid=99.0, ask=100.0))

    payload = trader.dashboard_payload()
    assert payload["status"] == "paused"
    assert payload["disabled"] is False
    assert payload["risk"]["loss_burst_stats"]["triggered"] is True
    assert payload["risk"]["loss_burst_stats"]["consecutive_losses"] == 2
    assert any(item["message"] == "loss burst pause" for item in payload["events"])

    orders_before = list(executor.orders)
    await trader.on_signal(_signal(Side.SHORT), _book())
    assert executor.orders == orders_before


def test_live_trader_loss_burst_threshold_is_negative_pnl_magnitude() -> None:
    trader = LiveSignalTrader(
        executor=FakeExecutor(),
        symbol_configs={
            "BTCUSDT": SymbolConfig(
                long_threshold=0.0,
                short_threshold=0.0,
                max_position_usdt=100,
                leverage=10,
                mexc_symbol="BTC_USDT",
            )
        },
        config=LiveTradingConfig(
            loss_burst_window_ms=30000,
            loss_burst_min_loss_trades=2,
            loss_burst_min_avg_loss_usdt=-0.5,
            loss_burst_max_avg_interval_ms=5000,
        ),
        target_exchange=ExchangeName.MEXC,
    )
    now_ms = 1_000_000

    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms - 1000, pnl_usdt=-0.49))
    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms, pnl_usdt=-0.49))
    stats = trader._loss_burst_stats(now_ms)
    assert stats["avg_loss_usdt"] == pytest.approx(0.49)
    assert stats["rolling_pnl_usdt"] == pytest.approx(-0.98)
    assert stats["triggered"] is False

    trader.closed_trades.clear()
    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms - 1000, pnl_usdt=-0.5))
    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms, pnl_usdt=-0.6))
    stats = trader._loss_burst_stats(now_ms)
    assert stats["avg_loss_usdt"] == pytest.approx(0.55)
    assert stats["rolling_pnl_usdt"] == pytest.approx(-1.1)
    assert stats["triggered"] is True

    trader.closed_trades.clear()
    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms - 1000, pnl_usdt=-0.7))
    trader.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms, pnl_usdt=0.1))
    stats = trader._loss_burst_stats(now_ms)
    assert stats["consecutive_losses"] == 0
    assert stats["triggered"] is False


class FakeExecutor(ExchangeExecutor):
    def __init__(
        self,
        *,
        fail_open_with: Exception | None = None,
        account_total: float = 1000.0,
        account_available: float | None = None,
    ) -> None:
        self.orders: list[tuple] = []
        self.fail_open_with = fail_open_with
        self.fail_close_with: Exception | None = None
        self.account_total = account_total
        self.account_available = account_available

    async def open_long(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        if self.fail_open_with is not None:
            raise self.fail_open_with
        self.orders.append(("open_long", symbol, size_usdt, leverage, price, stop_loss_price))
        return "long-order"

    async def open_short(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        self.orders.append(("open_short", symbol, size_usdt, leverage, price, stop_loss_price))
        return "short-order"

    async def close_position(self, symbol: str, reason: str, *, price: float | None = None) -> str:
        if self.fail_close_with is not None:
            raise self.fail_close_with
        self.orders.append(("close", symbol, reason, price))
        return "close-order"

    async def get_position(self, symbol: str) -> Position | None:
        return None

    async def get_balance(self) -> float:
        return self.account_available if self.account_available is not None else self.account_total

    async def get_account_summary(self) -> dict:
        return {
            "total_equity_usdt": self.account_total,
            "available_balance_usdt": (
                self.account_available if self.account_available is not None else self.account_total
            ),
        }


class FakeMexcError(RuntimeError):
    def __init__(self, message: str, *, code: int) -> None:
        super().__init__(message)
        self.code = code


def _book(*, bid: float = 100.0, ask: float = 101.0) -> BookUpdate:
    return BookUpdate(
        exchange=ExchangeName.MEXC,
        symbol="BTCUSDT",
        bid=bid,
        ask=ask,
        bid_size=1.0,
        ask_size=1.0,
        depth_bid_notional=bid,
        depth_ask_notional=ask,
        exchange_ts_ms=None,
        received_ts_ms=1,
    )


def _signal(side: Side) -> TradeSignal:
    return TradeSignal(
        symbol="BTCUSDT",
        target_exchange=ExchangeName.MEXC,
        side=side,
        diff_percent=0.5,
        threshold_percent=0.0,
        binance_mid=102.0 if side == Side.LONG else 99.0,
        target_mid=100.5,
        lag_ms=1,
        created_ts_ms=1,
    )
