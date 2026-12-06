from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from trading_bot.core.models import ExchangeName, Mode


class SymbolConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    long_threshold: float
    short_threshold: float
    max_position_usdt: float
    leverage: int
    mexc_symbol: str | None = None
    mexc_contract_size: float = 1.0
    bingx_symbol: str | None = None

    @field_validator("long_threshold")
    @classmethod
    def non_negative_long_threshold(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("short_threshold")
    @classmethod
    def short_threshold_magnitude(cls, value: float) -> float:
        return abs(value)

    @field_validator("max_position_usdt", "mexc_contract_size")
    @classmethod
    def positive_float(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("leverage")
    @classmethod
    def positive_leverage(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be positive")
        return value


class FilterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_signal_hold_ms: int = 100
    min_signal_updates: int = 1
    signal_cooldown_ms: int = 0
    signal_hysteresis_percent: float = 0.0
    min_diff_change_percent: float = 0.0
    max_signal_flips_per_window: int = 0
    signal_flip_window_ms: int = 60000
    min_binance_move_percent: float = 0.0
    binance_move_window_ms: int = 500
    min_orderbook_imbalance_ratio: float = 0.0
    max_data_delay_ms: int = 500
    max_hold_ms: int = 3000
    max_mexc_spread_percent: float = 0.05
    min_orderbook_liquidity_usdt: float = 5000
    daily_max_loss_usdt: float = 50
    max_trades_per_symbol_per_hour: int = 30

    @field_validator(
        "min_signal_hold_ms",
        "signal_cooldown_ms",
        "signal_flip_window_ms",
        "binance_move_window_ms",
        "max_data_delay_ms",
        "max_hold_ms",
    )
    @classmethod
    def non_negative_filter_timing(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("min_signal_updates")
    @classmethod
    def positive_min_signal_updates(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be positive")
        return value

    @field_validator("max_signal_flips_per_window")
    @classmethod
    def non_negative_flip_limit(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator(
        "signal_hysteresis_percent",
        "min_diff_change_percent",
        "min_binance_move_percent",
        "min_orderbook_imbalance_ratio",
    )
    @classmethod
    def non_negative_filter_percent(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value


class MarketDataConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    binance_ws_base_url: str = "wss://fstream.binance.com/public"
    bingx_ws_url: str = "wss://open-api-swap.bingx.com/swap-market"
    mexc_ws_url: str = "wss://contract.mexc.com/edge"
    depth_levels: Literal[5, 10, 20] = 5
    binance_update_speed_ms: Literal[100, 250, 500] = 100
    bingx_depth_interval_ms: Literal[100, 200, 500, 1000] = 500
    stale_connection_ms: int = 5000
    reconnect_initial_delay_ms: int = 500
    reconnect_max_delay_ms: int = 15000
    queue_maxsize: int = 10000
    mexc_ping_interval_ms: int = 15000

    @model_validator(mode="after")
    def validate_reconnect(self) -> "MarketDataConfig":
        if self.reconnect_initial_delay_ms <= 0:
            raise ValueError("reconnect_initial_delay_ms must be positive")
        if self.reconnect_max_delay_ms < self.reconnect_initial_delay_ms:
            raise ValueError("reconnect_max_delay_ms must be >= reconnect_initial_delay_ms")
        return self


class StorageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sqlite_path: str = "data/trading_bot.sqlite3"
    flush_batch_size: int = 100
    flush_interval_ms: int = 500
    record_ticks: bool = True


class LoggingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str = "INFO"
    file_path: str | None = "logs/trading_bot.log"


class TelegramConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False


class MexcCredentialConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr | None = None
    api_secret: SecretStr | None = None
    web_token: SecretStr | None = None

    @property
    def official_configured(self) -> bool:
        return self.api_key is not None and self.api_secret is not None

    @property
    def web_configured(self) -> bool:
        return self.web_token is not None


class DashboardConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    poll_interval_ms: int = 500

    @field_validator("port")
    @classmethod
    def valid_port(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("port must be between 1 and 65535")
        return value

    @field_validator("poll_interval_ms")
    @classmethod
    def positive_poll_interval(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be positive")
        return value


class PaperTradingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    margin_usdt: float = 10.0
    leverage: int = 200
    fee_rate: float = 0.0
    min_expected_net_usdt: float = 0.0
    min_close_net_usdt: float = 0.0
    take_profit_price_percent: float = 0.0
    stop_loss_price_percent: float = 0.0
    min_reentry_price_move_percent: float = 0.0
    close_on_no_signal: bool = False

    @field_validator("margin_usdt")
    @classmethod
    def positive_margin(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("leverage")
    @classmethod
    def positive_paper_leverage(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("fee_rate")
    @classmethod
    def non_negative_fee_rate(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("take_profit_price_percent", "stop_loss_price_percent", "min_reentry_price_move_percent")
    @classmethod
    def non_negative_exit_percent(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value


class LiveTradingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend: Literal["mexc_web_token"] = "mexc_web_token"
    confirm: str | None = None
    order_type: Literal["market"] = "market"
    open_type: Literal["isolated", "cross"] = "isolated"
    position_mode: Literal["exchange_default", "hedge", "one_way"] = "exchange_default"
    min_expected_net_usdt: float = 0.0
    min_close_net_usdt: float = 0.0
    take_profit_price_percent: float = 0.0
    stop_loss_price_percent: float = 0.0
    min_reentry_price_move_percent: float = 0.0
    close_on_no_signal: bool = False
    mexc_futures_base_url: str = "https://futures.mexc.com/api/v1"
    mexc_min_order_interval_ms: int = 750
    mexc_rate_limit_retry_delay_ms: int = 1000
    mexc_rate_limit_cooldown_ms: int = 2000
    balance_stop_usdt: float | None = None
    dynamic_balance_stop_enabled: bool = True
    dynamic_balance_stop_drawdown_percent: float = 15.0
    dynamic_margin_enabled: bool = False
    dynamic_margin_reserve_usdt: float = 6.0
    auto_reset_enabled: bool = False
    auto_reset_cooldown_ms: int = 5000
    loss_burst_enabled: bool = True
    loss_burst_window_ms: int = 30000
    loss_burst_min_loss_trades: int = 2
    loss_burst_min_avg_loss_usdt: float = 0.5
    loss_burst_max_avg_interval_ms: int = 1500
    loss_burst_cooldown_ms: int = 30000

    @field_validator(
        "take_profit_price_percent",
        "stop_loss_price_percent",
        "min_reentry_price_move_percent",
        "dynamic_balance_stop_drawdown_percent",
    )
    @classmethod
    def non_negative_percent(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("dynamic_balance_stop_drawdown_percent")
    @classmethod
    def valid_dynamic_balance_stop_drawdown(cls, value: float) -> float:
        if value >= 100:
            raise ValueError("must be below 100")
        return value

    @field_validator("balance_stop_usdt")
    @classmethod
    def non_negative_optional_live_amount(cls, value: float | None) -> float | None:
        if value is not None and value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("dynamic_margin_reserve_usdt")
    @classmethod
    def non_negative_dynamic_margin_reserve(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("loss_burst_min_avg_loss_usdt")
    @classmethod
    def loss_burst_min_avg_loss_magnitude(cls, value: float) -> float:
        return abs(value)

    @field_validator(
        "mexc_min_order_interval_ms",
        "mexc_rate_limit_retry_delay_ms",
        "mexc_rate_limit_cooldown_ms",
        "auto_reset_cooldown_ms",
        "loss_burst_window_ms",
        "loss_burst_max_avg_interval_ms",
        "loss_burst_cooldown_ms",
    )
    @classmethod
    def non_negative_live_timing(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be non-negative")
        return value

    @field_validator("loss_burst_min_loss_trades")
    @classmethod
    def positive_loss_burst_min_trades(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be positive")
        return value

    @field_validator("mexc_futures_base_url")
    @classmethod
    def valid_base_url(cls, value: str) -> str:
        clean = value.rstrip("/")
        if not clean.startswith(("https://", "http://")):
            raise ValueError("base url must start with http:// or https://")
        return clean


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode = Mode.PAPER
    live_enabled: bool = False
    target_exchange: ExchangeName = ExchangeName.BINGX
    symbols: dict[str, SymbolConfig]
    filters: FilterConfig = Field(default_factory=FilterConfig)
    market_data: MarketDataConfig = Field(default_factory=MarketDataConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)
    mexc_credentials: MexcCredentialConfig = Field(default_factory=MexcCredentialConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    paper_trading: PaperTradingConfig = Field(default_factory=PaperTradingConfig)
    live_trading: LiveTradingConfig = Field(default_factory=LiveTradingConfig)

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls, symbols: dict[str, SymbolConfig]) -> dict[str, SymbolConfig]:
        if not symbols:
            raise ValueError("at least one whitelisted symbol is required")
        normalized: dict[str, SymbolConfig] = {}
        for symbol, settings in symbols.items():
            clean = symbol.upper().replace("_", "")
            if clean != symbol:
                raise ValueError(f"symbol keys must be normalized, got {symbol!r}")
            if settings.mexc_symbol is None:
                settings.mexc_symbol = to_mexc_symbol(clean)
            if settings.bingx_symbol is None:
                settings.bingx_symbol = to_bingx_symbol(clean)
            normalized[clean] = settings
        return normalized

    @field_validator("target_exchange")
    @classmethod
    def validate_target_exchange(cls, exchange: ExchangeName) -> ExchangeName:
        if exchange == ExchangeName.BINANCE:
            raise ValueError("target_exchange must be a follower exchange, not binance")
        return exchange

    @model_validator(mode="after")
    def live_mode_is_explicit(self) -> "AppConfig":
        if self.mode != Mode.LIVE:
            return self
        if not self.live_enabled:
            raise ValueError("live mode requires live_enabled=true")
        if self.live_trading.confirm != "MEXC_REAL_MONEY":
            raise ValueError("live mode requires TRADING_LIVE_CONFIRM=MEXC_REAL_MONEY")
        if self.target_exchange != ExchangeName.MEXC:
            raise ValueError("live mode currently supports target_exchange=mexc only")
        if not self.mexc_credentials.web_configured:
            raise ValueError("live MEXC web-token trading requires MEXC_WEB_TOKEN")
        return self

    @property
    def symbol_list(self) -> list[str]:
        return list(self.symbols)


def to_mexc_symbol(symbol: str) -> str:
    if symbol.endswith("USDT"):
        return f"{symbol[:-4]}_USDT"
    return symbol


def to_bingx_symbol(symbol: str) -> str:
    clean = symbol.upper().replace("_", "").replace("-", "")
    if clean == "XAUUSDT":
        return "NCCOGOLD2USD-USDT"
    if clean.endswith("USDT"):
        return f"{clean[:-4]}-USDT"
    return symbol.upper()


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    load_dotenv(config_path.with_name(".env"))
    load_dotenv()
    raw = yaml.safe_load(config_path.read_text()) or {}

    mode_override = os.getenv("TRADING_MODE")
    if mode_override:
        raw["mode"] = mode_override

    live_override = os.getenv("TRADING_LIVE_ENABLED")
    if live_override is not None:
        raw["live_enabled"] = live_override.lower() in {"1", "true", "yes", "on"}

    live_trading = raw.setdefault("live_trading", {})
    live_confirm = _env_nonempty("TRADING_LIVE_CONFIRM")
    if live_confirm is not None:
        live_trading["confirm"] = live_confirm
    live_backend = _env_nonempty("TRADING_LIVE_BACKEND")
    if live_backend is not None:
        live_trading["backend"] = live_backend
    mexc_futures_base_url = _env_nonempty("MEXC_FUTURES_BASE_URL")
    if mexc_futures_base_url is not None:
        live_trading["mexc_futures_base_url"] = mexc_futures_base_url

    mexc_credentials = raw.setdefault("mexc_credentials", {})
    for env_name, field_name in (
        ("MEXC_API_KEY", "api_key"),
        ("MEXC_API_SECRET", "api_secret"),
        ("MEXC_WEB_TOKEN", "web_token"),
    ):
        value = _env_nonempty(env_name)
        if value is not None:
            mexc_credentials[field_name] = value

    return AppConfig.model_validate(raw)


def _env_nonempty(name: str) -> str | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    return value
