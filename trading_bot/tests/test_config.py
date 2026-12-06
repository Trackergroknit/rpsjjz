# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from pathlib import Path

import pytest

from trading_bot.core.config import LiveTradingConfig, SymbolConfig, load_config, to_bingx_symbol, to_mexc_symbol
from trading_bot.core.models import ExchangeName, Mode


def test_load_default_config(monkeypatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "false")
    monkeypatch.setenv("TRADING_LIVE_CONFIRM", "")
    monkeypatch.setenv("TRADING_LIVE_BACKEND", "")
    monkeypatch.setenv("MEXC_FUTURES_BASE_URL", "")
    monkeypatch.setenv("MEXC_WEB_TOKEN", "")

    config = load_config(Path(__file__).parents[1] / "config.yaml.example")

    assert config.mode == Mode.PAPER
    assert config.live_enabled is False
    assert config.target_exchange == ExchangeName.MEXC
    assert config.symbol_list == ["SKHYNIXUSDT"]
    assert config.symbols["SKHYNIXUSDT"].long_threshold == 0.015
    assert config.symbols["SKHYNIXUSDT"].short_threshold == 0.015
    assert config.symbols["SKHYNIXUSDT"].max_position_usdt == 1200
    assert config.symbols["SKHYNIXUSDT"].leverage == 50
    assert config.symbols["SKHYNIXUSDT"].max_position_usdt / config.symbols["SKHYNIXUSDT"].leverage == 24
    assert config.symbols["SKHYNIXUSDT"].mexc_symbol == "SKHYNIXSTOCK_USDT"
    assert config.symbols["SKHYNIXUSDT"].mexc_contract_size == 0.001
    assert config.symbols["SKHYNIXUSDT"].bingx_symbol == "SKHYNIX-USDT"
    assert config.paper_trading.enabled is True
    assert config.paper_trading.margin_usdt == 24
    assert config.paper_trading.leverage == 50
    assert config.paper_trading.margin_usdt * config.paper_trading.leverage == 1200
    assert config.paper_trading.fee_rate == 0
    assert config.paper_trading.min_expected_net_usdt == 0
    assert config.paper_trading.min_close_net_usdt == 0
    assert config.filters.min_signal_hold_ms == 200
    assert config.filters.min_signal_updates == 3
    assert config.filters.signal_cooldown_ms == 10000
    assert config.filters.signal_hysteresis_percent == 0.005
    assert config.filters.min_diff_change_percent == 0.003
    assert config.filters.max_signal_flips_per_window == 3
    assert config.filters.signal_flip_window_ms == 60000
    assert config.filters.min_binance_move_percent == 0.01
    assert config.filters.binance_move_window_ms == 500
    assert config.filters.min_orderbook_imbalance_ratio == 1.05
    assert config.paper_trading.take_profit_price_percent == 0.02
    assert config.paper_trading.stop_loss_price_percent == 0.01
    assert config.paper_trading.min_reentry_price_move_percent == 0.02
    assert config.live_trading.backend == "mexc_web_token"
    assert config.live_trading.mexc_futures_base_url == "https://futures.mexc.com/api/v1"
    assert config.live_trading.mexc_min_order_interval_ms == 750
    assert config.live_trading.mexc_rate_limit_retry_delay_ms == 1000
    assert config.live_trading.mexc_rate_limit_cooldown_ms == 2000
    assert config.live_trading.take_profit_price_percent == 0.02
    assert config.live_trading.stop_loss_price_percent == 0.01
    assert config.live_trading.min_reentry_price_move_percent == 0.02
    assert config.live_trading.balance_stop_usdt == 20.0
    assert config.live_trading.dynamic_balance_stop_enabled is True
    assert config.live_trading.dynamic_balance_stop_drawdown_percent == 15
    assert config.live_trading.dynamic_margin_enabled is False
    assert config.live_trading.dynamic_margin_reserve_usdt == 20.0
    assert config.live_trading.auto_reset_enabled is True
    assert config.live_trading.auto_reset_cooldown_ms == 5000
    assert config.live_trading.loss_burst_enabled is True
    assert config.live_trading.loss_burst_window_ms == 30000
    assert config.live_trading.loss_burst_min_loss_trades == 2
    assert config.live_trading.loss_burst_min_avg_loss_usdt == 0.5
    assert config.live_trading.loss_burst_max_avg_interval_ms == 1500
    assert config.live_trading.loss_burst_cooldown_ms == 30000


def test_loads_mexc_credentials_from_env(monkeypatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "false")
    monkeypatch.setenv("TRADING_LIVE_CONFIRM", "")
    monkeypatch.setenv("MEXC_API_KEY", "key")
    monkeypatch.setenv("MEXC_API_SECRET", "secret")

    config = load_config(Path(__file__).parents[1] / "config.yaml.example")

    assert config.mexc_credentials.official_configured is True
    assert config.mexc_credentials.api_key is not None
    assert config.mexc_credentials.api_key.get_secret_value() == "key"


def test_live_mode_requires_real_money_confirmation(monkeypatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")
    monkeypatch.setenv("TRADING_LIVE_CONFIRM", "")
    monkeypatch.setenv("MEXC_WEB_TOKEN", "WEB-token")

    with pytest.raises(ValueError, match="TRADING_LIVE_CONFIRM=MEXC_REAL_MONEY"):
        load_config(Path(__file__).parents[1] / "config.yaml.example")


def test_live_mode_uses_mexc_web_token_backend(monkeypatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "live")
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")
    monkeypatch.setenv("TRADING_LIVE_CONFIRM", "MEXC_REAL_MONEY")
    monkeypatch.setenv("TRADING_LIVE_BACKEND", "mexc_web_token")
    monkeypatch.setenv("MEXC_WEB_TOKEN", "WEB-token")

    config = load_config(Path(__file__).parents[1] / "config.yaml.example")

    assert config.mode == Mode.LIVE
    assert config.live_trading.backend == "mexc_web_token"
    assert config.mexc_credentials.web_configured is True
    assert config.mexc_credentials.web_token is not None
    assert config.mexc_credentials.web_token.get_secret_value() == "WEB-token"


def test_loss_burst_threshold_accepts_negative_pnl_notation() -> None:
    config = LiveTradingConfig(loss_burst_min_avg_loss_usdt=-0.5)

    assert config.loss_burst_min_avg_loss_usdt == 0.5


def test_short_threshold_accepts_negative_notation() -> None:
    config = SymbolConfig(long_threshold=0.01, short_threshold=-0.02, max_position_usdt=100, leverage=10)

    assert config.short_threshold == 0.02


def test_to_mexc_symbol() -> None:
    assert to_mexc_symbol("BTCUSDT") == "BTC_USDT"
    assert to_mexc_symbol("ETHUSDT") == "ETH_USDT"


def test_to_bingx_symbol() -> None:
    assert to_bingx_symbol("XAUUSDT") == "NCCOGOLD2USD-USDT"
    assert to_bingx_symbol("BTC_USDT") == "BTC-USDT"
