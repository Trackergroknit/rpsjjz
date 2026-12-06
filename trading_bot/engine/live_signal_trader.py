from __future__ import annotations

from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from loguru import logger

from trading_bot.core.config import LiveTradingConfig, SymbolConfig
from trading_bot.core.models import BookUpdate, ExchangeName, Side, TradeSignal, utc_ms
from trading_bot.engine.execution_engine import ExchangeExecutor, Position

Notify = Callable[[str], Awaitable[None]]


@dataclass(slots=True)
class LivePositionState:
    symbol: str
    side: Side
    notional_usdt: float
    leverage: int
    quantity: float
    entry_price: float
    entry_ts_ms: int
    order_id: str | None = None
    take_profit_price: float | None = None
    stop_loss_price: float | None = None


@dataclass(slots=True)
class LiveClosedTrade:
    closed_ts_ms: int
    pnl_usdt: float


@dataclass(slots=True)
class LiveOrderSizing:
    notional_usdt: float
    margin_usdt: float
    leverage: int
    dynamic: bool
    balance_usdt: float | None
    reserve_usdt: float
    static_margin_usdt: float
    static_notional_usdt: float


class LiveSignalTrader:
    def __init__(
        self,
        *,
        executor: ExchangeExecutor,
        symbol_configs: dict[str, SymbolConfig],
        config: LiveTradingConfig,
        target_exchange: ExchangeName,
        notify: Notify | None = None,
    ) -> None:
        self.executor = executor
        self.symbol_configs = symbol_configs
        self.config = config
        self.target_exchange = target_exchange
        self.notify = notify
        self.positions: dict[str, LivePositionState] = {}
        self.disabled = False
        self.trading_enabled = False
        self.paused_until_ms = 0
        self.account: dict[str, Any] = {}
        self.last_account_error: str | None = None
        self.last_execution_error: str | None = None
        self.events: list[dict[str, Any]] = []
        self.balance_stop_usdt = config.balance_stop_usdt
        self.dynamic_balance_stop_enabled = config.dynamic_balance_stop_enabled
        self.dynamic_balance_stop_drawdown_percent = config.dynamic_balance_stop_drawdown_percent
        self.dynamic_margin_enabled = config.dynamic_margin_enabled
        self.dynamic_margin_reserve_usdt = config.dynamic_margin_reserve_usdt
        self.balance_peak_usdt: float | None = None
        self.dynamic_balance_stop_usdt: float | None = None
        self.auto_reset_enabled = config.auto_reset_enabled
        self.auto_reset_cooldown_ms = config.auto_reset_cooldown_ms
        self.auto_reset_due_ms = 0
        self.balance_stop_triggered = False
        self.loss_burst_enabled = config.loss_burst_enabled
        self.loss_burst_window_ms = config.loss_burst_window_ms
        self.loss_burst_min_loss_trades = config.loss_burst_min_loss_trades
        self.loss_burst_min_avg_loss_usdt = config.loss_burst_min_avg_loss_usdt
        self.loss_burst_max_avg_interval_ms = config.loss_burst_max_avg_interval_ms
        self.loss_burst_cooldown_ms = config.loss_burst_cooldown_ms
        self.closed_trades: deque[LiveClosedTrade] = deque(maxlen=200)
        self.loss_burst_last_stats: dict[str, Any] = {}
        self.loss_burst_last_trigger_ms = 0
        self.last_entry_price_by_symbol: dict[str, float] = {}

    async def start(self) -> None:
        account = await self.refresh_account()
        logger.warning(
            "live trading connected target={} backend={} status=stopped total_usdt={} available_usdt={}",
            self.target_exchange.value,
            self.config.backend,
            _fmt_optional(account.get("total_equity_usdt")),
            _fmt_optional(account.get("available_balance_usdt")),
        )
        self._record_event(
            "info",
            "connected",
            total_usdt=account.get("total_equity_usdt"),
            available_usdt=account.get("available_balance_usdt"),
        )
        await self._sync_positions_from_exchange()

    async def close(self) -> None:
        close = getattr(self.executor, "close", None)
        if close is not None:
            await close()

    async def refresh_account(self) -> dict[str, Any]:
        try:
            get_account_summary = getattr(self.executor, "get_account_summary", None)
            if get_account_summary is not None:
                account = await get_account_summary()
            else:
                account = {"available_balance_usdt": await self.executor.get_balance()}
            account["updated_ts_ms"] = utc_ms()
            self.account = account
            self.last_account_error = None
            await self._apply_balance_stop(account)
            await self._maybe_auto_reset()
        except Exception as exc:
            self.last_account_error = f"{type(exc).__name__}: {exc}"
            logger.warning("live account refresh failed: {}", exc)
        return self.account

    async def start_trading(self) -> dict[str, Any]:
        await self.refresh_account()
        if self.disabled:
            raise RuntimeError(self.last_execution_error or "live trading is disabled")
        self.trading_enabled = True
        self.paused_until_ms = 0
        self.last_execution_error = None
        logger.warning("live trading started")
        self._record_event("warning", "trading started")
        await self._notify("live trading started")
        return self.dashboard_payload()

    async def stop_trading(self) -> dict[str, Any]:
        self.trading_enabled = False
        self.paused_until_ms = 0
        logger.warning("live trading stopped")
        self._record_event("warning", "trading stopped")
        await self._notify("live trading stopped")
        return self.dashboard_payload()

    async def reset_disabled(self) -> dict[str, Any]:
        await self._reset_disabled_state(fetch_account=True, source="manual")
        return self.dashboard_payload()

    async def reset_balance_peak(self) -> dict[str, Any]:
        if not self.account:
            await self.refresh_account()
        balance = _account_total_usdt(self.account)
        if balance is None or balance <= 0:
            raise RuntimeError("cannot reset dynamic balance peak without positive account total")
        self.balance_peak_usdt = balance
        self._refresh_dynamic_balance_stop(balance)
        logger.warning(
            "live dynamic balance peak reset peak_usdt={} dynamic_limit_usdt={}",
            _fmt_optional(self.balance_peak_usdt),
            _fmt_optional(self.dynamic_balance_stop_usdt),
        )
        self._record_event(
            "warning",
            "dynamic peak reset",
            peak_usdt=self.balance_peak_usdt,
            dynamic_limit_usdt=self.dynamic_balance_stop_usdt,
        )
        await self._notify(f"live dynamic balance peak reset to {balance:.4f} USDT")
        return self.dashboard_payload()

    async def update_runtime_settings(
        self,
        *,
        balance_stop_usdt: float | None | object = ...,
        dynamic_balance_stop_enabled: bool | None = None,
        dynamic_balance_stop_drawdown_percent: float | None = None,
        dynamic_margin_enabled: bool | None = None,
        dynamic_margin_reserve_usdt: float | None = None,
        auto_reset_enabled: bool | None = None,
        auto_reset_cooldown_ms: int | None = None,
        loss_burst_enabled: bool | None = None,
        loss_burst_window_ms: int | None = None,
        loss_burst_min_loss_trades: int | None = None,
        loss_burst_min_avg_loss_usdt: float | None = None,
        loss_burst_max_avg_interval_ms: int | None = None,
        loss_burst_cooldown_ms: int | None = None,
    ) -> dict[str, Any]:
        if balance_stop_usdt is not ...:
            if balance_stop_usdt is not None and balance_stop_usdt < 0:
                raise ValueError("balance_stop_usdt must be non-negative")
            self.balance_stop_usdt = balance_stop_usdt
            if balance_stop_usdt is None:
                self.balance_stop_triggered = False
        if dynamic_balance_stop_enabled is not None:
            self.dynamic_balance_stop_enabled = bool(dynamic_balance_stop_enabled)
            if not self.dynamic_balance_stop_enabled:
                self.dynamic_balance_stop_usdt = None
        if dynamic_balance_stop_drawdown_percent is not None:
            if dynamic_balance_stop_drawdown_percent < 0 or dynamic_balance_stop_drawdown_percent >= 100:
                raise ValueError("dynamic_balance_stop_drawdown_percent must be in [0, 100)")
            self.dynamic_balance_stop_drawdown_percent = float(dynamic_balance_stop_drawdown_percent)
            self._refresh_dynamic_balance_stop(_account_total_usdt(self.account))
        if dynamic_margin_enabled is not None:
            self.dynamic_margin_enabled = bool(dynamic_margin_enabled)
        if dynamic_margin_reserve_usdt is not None:
            if dynamic_margin_reserve_usdt < 0:
                raise ValueError("dynamic_margin_reserve_usdt must be non-negative")
            self.dynamic_margin_reserve_usdt = float(dynamic_margin_reserve_usdt)
        if auto_reset_enabled is not None:
            self.auto_reset_enabled = bool(auto_reset_enabled)
            if not self.auto_reset_enabled:
                self.auto_reset_due_ms = 0
        if auto_reset_cooldown_ms is not None:
            if auto_reset_cooldown_ms < 0:
                raise ValueError("auto_reset_cooldown_ms must be non-negative")
            self.auto_reset_cooldown_ms = int(auto_reset_cooldown_ms)
        if loss_burst_enabled is not None:
            self.loss_burst_enabled = bool(loss_burst_enabled)
        if loss_burst_window_ms is not None:
            if loss_burst_window_ms < 0:
                raise ValueError("loss_burst_window_ms must be non-negative")
            self.loss_burst_window_ms = int(loss_burst_window_ms)
        if loss_burst_min_loss_trades is not None:
            if loss_burst_min_loss_trades < 1:
                raise ValueError("loss_burst_min_loss_trades must be positive")
            self.loss_burst_min_loss_trades = int(loss_burst_min_loss_trades)
        if loss_burst_min_avg_loss_usdt is not None:
            self.loss_burst_min_avg_loss_usdt = abs(float(loss_burst_min_avg_loss_usdt))
        if loss_burst_max_avg_interval_ms is not None:
            if loss_burst_max_avg_interval_ms < 0:
                raise ValueError("loss_burst_max_avg_interval_ms must be non-negative")
            self.loss_burst_max_avg_interval_ms = int(loss_burst_max_avg_interval_ms)
        if loss_burst_cooldown_ms is not None:
            if loss_burst_cooldown_ms < 0:
                raise ValueError("loss_burst_cooldown_ms must be non-negative")
            self.loss_burst_cooldown_ms = int(loss_burst_cooldown_ms)
        logger.warning(
            "live runtime settings updated balance_stop_usdt={} dynamic_balance_stop_enabled={} "
            "dynamic_drawdown_percent={} dynamic_margin_enabled={} dynamic_margin_reserve_usdt={} "
            "auto_reset_enabled={} auto_reset_cooldown_ms={} "
            "loss_burst_enabled={} loss_burst_window_ms={} loss_burst_min_loss_trades={} "
            "loss_burst_min_avg_loss_usdt={} loss_burst_max_avg_interval_ms={} loss_burst_cooldown_ms={}",
            _fmt_optional(self.balance_stop_usdt),
            self.dynamic_balance_stop_enabled,
            self.dynamic_balance_stop_drawdown_percent,
            self.dynamic_margin_enabled,
            self.dynamic_margin_reserve_usdt,
            self.auto_reset_enabled,
            self.auto_reset_cooldown_ms,
            self.loss_burst_enabled,
            self.loss_burst_window_ms,
            self.loss_burst_min_loss_trades,
            self.loss_burst_min_avg_loss_usdt,
            self.loss_burst_max_avg_interval_ms,
            self.loss_burst_cooldown_ms,
        )
        self._record_event(
            "warning",
            "settings updated",
            balance_stop_usdt=self.balance_stop_usdt,
            dynamic_balance_stop_enabled=self.dynamic_balance_stop_enabled,
            dynamic_balance_stop_drawdown_percent=self.dynamic_balance_stop_drawdown_percent,
            dynamic_margin_enabled=self.dynamic_margin_enabled,
            dynamic_margin_reserve_usdt=self.dynamic_margin_reserve_usdt,
            auto_reset_enabled=self.auto_reset_enabled,
            auto_reset_cooldown_ms=self.auto_reset_cooldown_ms,
            loss_burst_enabled=self.loss_burst_enabled,
            loss_burst_window_ms=self.loss_burst_window_ms,
            loss_burst_min_loss_trades=self.loss_burst_min_loss_trades,
            loss_burst_min_avg_loss_usdt=self.loss_burst_min_avg_loss_usdt,
            loss_burst_max_avg_interval_ms=self.loss_burst_max_avg_interval_ms,
            loss_burst_cooldown_ms=self.loss_burst_cooldown_ms,
        )
        await self.refresh_account()
        return self.dashboard_payload()

    async def _reset_disabled_state(self, *, fetch_account: bool, source: str) -> None:
        self.trading_enabled = False
        self.disabled = False
        self.paused_until_ms = 0
        self.last_execution_error = None
        self.auto_reset_due_ms = 0
        if fetch_account:
            await self.refresh_account()
        await self._sync_positions_from_exchange()
        if self.account:
            await self._apply_balance_stop(self.account)
        logger.warning("live trading disabled state reset source={} positions={}", source, len(self.positions))
        self._record_event("warning", "disabled reset", source=source, positions=len(self.positions))
        await self._notify(f"live trading disabled state reset ({source})")

    def dashboard_payload(self) -> dict[str, Any]:
        status = (
            "disabled"
            if self.disabled
            else "paused"
            if self._is_paused()
            else "running"
            if self.trading_enabled
            else "stopped"
        )
        return {
            "available": True,
            "status": status,
            "trading_enabled": self.trading_enabled,
            "disabled": self.disabled,
            "paused_until_ms": self.paused_until_ms if self._is_paused() else None,
            "backend": self.config.backend,
            "account": self.account,
            "last_account_error": self.last_account_error,
            "last_execution_error": self.last_execution_error,
            "events": list(reversed(self.events[-30:])),
            "risk": {
                "balance_stop_usdt": self.balance_stop_usdt,
                "dynamic_balance_stop_enabled": self.dynamic_balance_stop_enabled,
                "dynamic_balance_stop_drawdown_percent": self.dynamic_balance_stop_drawdown_percent,
                "balance_peak_usdt": self.balance_peak_usdt,
                "dynamic_balance_stop_usdt": self.dynamic_balance_stop_usdt,
                "effective_balance_stop_usdt": self._effective_balance_stop_usdt(),
                "balance_stop_triggered": self.balance_stop_triggered,
                "dynamic_margin_enabled": self.dynamic_margin_enabled,
                "dynamic_margin_reserve_usdt": self.dynamic_margin_reserve_usdt,
                "dynamic_margin_sizing": self._dashboard_sizing_payload(),
                "auto_reset_enabled": self.auto_reset_enabled,
                "auto_reset_cooldown_ms": self.auto_reset_cooldown_ms,
                "auto_reset_due_ms": self.auto_reset_due_ms or None,
                "loss_burst_enabled": self.loss_burst_enabled,
                "loss_burst_window_ms": self.loss_burst_window_ms,
                "loss_burst_min_loss_trades": self.loss_burst_min_loss_trades,
                "loss_burst_min_avg_loss_usdt": self.loss_burst_min_avg_loss_usdt,
                "loss_burst_max_avg_interval_ms": self.loss_burst_max_avg_interval_ms,
                "loss_burst_cooldown_ms": self.loss_burst_cooldown_ms,
                "loss_burst_last_trigger_ms": self.loss_burst_last_trigger_ms or None,
                "loss_burst_stats": self.loss_burst_last_stats,
            },
            "positions": {
                symbol: _position_payload(position)
                for symbol, position in self.positions.items()
            },
        }

    async def on_book_update(self, target_book: BookUpdate) -> None:
        if not self._accepts_work():
            return
        position = self.positions.get(target_book.symbol)
        if position is None:
            return
        mark_price = _close_price(position.side, target_book)
        reason = _exit_reason(position.side, mark_price, position.take_profit_price, position.stop_loss_price)
        if reason is None:
            return
        await self._guard(self._close_position(target_book.symbol, target_book, reason))

    async def on_signal(self, signal: TradeSignal, target_book: BookUpdate | None) -> None:
        if not self._accepts_work() or target_book is None or signal.target_exchange != self.target_exchange:
            return
        await self._guard(self._on_signal(signal, target_book))

    async def on_no_signal(self, symbol: str, target_book: BookUpdate | None) -> None:
        if not self._accepts_work() or not self.config.close_on_no_signal or target_book is None:
            return
        position = self.positions.get(symbol)
        if position is None:
            return
        mark_price = _close_price(position.side, target_book)
        if _pnl(position.side, position.entry_price, mark_price, position.quantity) < self.config.min_close_net_usdt:
            return
        await self._guard(self._close_position(symbol, target_book, "no_signal"))

    async def _on_signal(self, signal: TradeSignal, target_book: BookUpdate) -> None:
        current = self.positions.get(signal.symbol)
        if current is not None and current.side == signal.side:
            return
        entry_price = _open_price(signal.side, target_book)
        if self._near_last_entry(signal.symbol, entry_price):
            return

        sizing = self._resolve_order_sizing(self.symbol_configs[signal.symbol])
        if sizing is None:
            self._record_dynamic_margin_block(signal.symbol)
            return

        expected_edge = self._expected_edge(signal, target_book, sizing)
        if current is not None:
            close_price = _close_price(current.side, target_book)
            current_pnl = _pnl(current.side, current.entry_price, close_price, current.quantity)
            if current_pnl < self.config.min_close_net_usdt:
                return
            await self._close_position(signal.symbol, target_book, f"flip_to_{signal.side.value}")
            if not self._accepts_work():
                return
            if expected_edge < self.config.min_expected_net_usdt:
                return
        elif expected_edge < self.config.min_expected_net_usdt:
            return

        await self._open_position(signal, target_book, sizing)

    async def _open_position(self, signal: TradeSignal, target_book: BookUpdate, sizing: LiveOrderSizing) -> None:
        price = _open_price(signal.side, target_book)
        take_profit_price = _take_profit_price(signal.side, price, self.config.take_profit_price_percent)
        stop_loss_price = _stop_loss_price(signal.side, price, self.config.stop_loss_price_percent)
        if signal.side == Side.LONG:
            order_id = await self.executor.open_long(
                signal.symbol,
                sizing.notional_usdt,
                sizing.leverage,
                price=price,
                stop_loss_price=stop_loss_price,
            )
        else:
            order_id = await self.executor.open_short(
                signal.symbol,
                sizing.notional_usdt,
                sizing.leverage,
                price=price,
                stop_loss_price=stop_loss_price,
            )

        position = LivePositionState(
            symbol=signal.symbol,
            side=signal.side,
            notional_usdt=sizing.notional_usdt,
            leverage=sizing.leverage,
            quantity=sizing.notional_usdt / price,
            entry_price=price,
            entry_ts_ms=utc_ms(),
            order_id=order_id,
            take_profit_price=take_profit_price,
            stop_loss_price=stop_loss_price,
        )
        self.positions[signal.symbol] = position
        self.last_entry_price_by_symbol[signal.symbol] = price
        logger.warning(
            "live_order action=open symbol={} side={} price={} notional_usdt={:.2f} "
            "estimated_margin_usdt={:.2f} leverage={} dynamic_margin={} balance_usdt={} "
            "reserve_usdt={} take_profit_price={} stop_loss_price={} order_id={}",
            signal.symbol,
            signal.side.value,
            _fmt(price),
            sizing.notional_usdt,
            sizing.margin_usdt,
            sizing.leverage,
            sizing.dynamic,
            _fmt_optional(sizing.balance_usdt),
            _fmt_optional(sizing.reserve_usdt),
            _fmt_optional(take_profit_price),
            _fmt_optional(stop_loss_price),
            order_id,
        )
        self._record_event(
            "warning",
            "opened",
            symbol=signal.symbol,
            side=signal.side.value,
            price=price,
            notional_usdt=sizing.notional_usdt,
            estimated_margin_usdt=sizing.margin_usdt,
            leverage=sizing.leverage,
            dynamic_margin=sizing.dynamic,
            balance_usdt=sizing.balance_usdt,
            reserve_usdt=sizing.reserve_usdt,
            take_profit_price=take_profit_price,
            stop_loss_price=stop_loss_price,
            order_id=order_id,
        )
        await self._notify(f"live open {signal.side.value} {signal.symbol} order={order_id}")

    async def _close_position(self, symbol: str, target_book: BookUpdate, reason: str) -> None:
        position = self.positions.get(symbol)
        if position is None:
            return
        price = _close_price(position.side, target_book)
        try:
            order_id = await self.executor.close_position(symbol, reason, price=price)
        except Exception as exc:
            if _is_missing_position_error(exc):
                self.positions.pop(symbol, None)
                self.last_execution_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "live_order action=close_skipped symbol={} side={} reason={} detail={}",
                    symbol,
                    position.side.value,
                    reason,
                    exc,
                )
                self._record_event(
                    "warning",
                    "close skipped; position already closed",
                    symbol=symbol,
                    side=position.side.value,
                    reason=reason,
                    detail=str(exc),
                )
                await self._notify(f"live close skipped {position.side.value} {symbol}: already closed")
                return
            raise
        pnl = _pnl(position.side, position.entry_price, price, position.quantity)
        self.positions.pop(symbol, None)
        self._record_closed_trade(pnl)
        logger.warning(
            "live_order action=close symbol={} side={} price={} pnl_usdt={:.6f} reason={} order_id={}",
            symbol,
            position.side.value,
            _fmt(price),
            pnl,
            reason,
            order_id,
        )
        self._record_event(
            "warning",
            "closed",
            symbol=symbol,
            side=position.side.value,
            price=price,
            reason=reason,
            order_id=order_id,
            pnl_usdt=pnl,
        )
        await self._apply_loss_burst_control()
        await self._notify(f"live close {position.side.value} {symbol} reason={reason} order={order_id}")

    def _expected_edge(self, signal: TradeSignal, target_book: BookUpdate, sizing: LiveOrderSizing) -> float:
        entry_price = _open_price(signal.side, target_book)
        quantity = sizing.notional_usdt / entry_price
        return _pnl(signal.side, entry_price, signal.binance_mid, quantity)

    def _state_from_exchange_position(self, position: Position) -> LivePositionState:
        symbol_config = self.symbol_configs[position.symbol]
        leverage = position.leverage or symbol_config.leverage
        quantity = position.size * symbol_config.mexc_contract_size
        notional_usdt = quantity * position.entry_price
        if notional_usdt <= 0:
            notional_usdt = symbol_config.max_position_usdt
            quantity = notional_usdt / position.entry_price
        return LivePositionState(
            symbol=position.symbol,
            side=position.side,
            notional_usdt=notional_usdt,
            leverage=leverage,
            quantity=quantity,
            entry_price=position.entry_price,
            entry_ts_ms=utc_ms(),
            take_profit_price=_take_profit_price(
                position.side,
                position.entry_price,
                self.config.take_profit_price_percent,
            ),
            stop_loss_price=_stop_loss_price(position.side, position.entry_price, self.config.stop_loss_price_percent),
        )

    def _resolve_order_sizing(self, symbol_config: SymbolConfig) -> LiveOrderSizing | None:
        leverage = symbol_config.leverage
        static_notional = symbol_config.max_position_usdt
        static_margin = static_notional / leverage
        balance = _account_sizing_balance_usdt(self.account)
        if not self.dynamic_margin_enabled:
            return LiveOrderSizing(
                notional_usdt=static_notional,
                margin_usdt=static_margin,
                leverage=leverage,
                dynamic=False,
                balance_usdt=balance,
                reserve_usdt=self.dynamic_margin_reserve_usdt,
                static_margin_usdt=static_margin,
                static_notional_usdt=static_notional,
            )
        if balance is None:
            return LiveOrderSizing(
                notional_usdt=static_notional,
                margin_usdt=static_margin,
                leverage=leverage,
                dynamic=False,
                balance_usdt=None,
                reserve_usdt=self.dynamic_margin_reserve_usdt,
                static_margin_usdt=static_margin,
                static_notional_usdt=static_notional,
            )
        margin = balance - self.dynamic_margin_reserve_usdt
        if margin <= 0:
            return None
        return LiveOrderSizing(
            notional_usdt=margin * leverage,
            margin_usdt=margin,
            leverage=leverage,
            dynamic=True,
            balance_usdt=balance,
            reserve_usdt=self.dynamic_margin_reserve_usdt,
            static_margin_usdt=static_margin,
            static_notional_usdt=static_notional,
        )

    def _dashboard_sizing_payload(self) -> dict[str, Any]:
        symbol_config = next(iter(self.symbol_configs.values()), None)
        if symbol_config is None:
            return {}
        sizing = self._resolve_order_sizing(symbol_config)
        balance = _account_sizing_balance_usdt(self.account)
        static_margin = symbol_config.max_position_usdt / symbol_config.leverage
        if sizing is None:
            return {
                "blocked": True,
                "enabled": self.dynamic_margin_enabled,
                "total_equity_usdt": _account_total_usdt(self.account),
                "balance_usdt": balance,
                "reserve_usdt": self.dynamic_margin_reserve_usdt,
                "margin_usdt": None,
                "notional_usdt": None,
                "leverage": symbol_config.leverage,
                "static_margin_usdt": static_margin,
                "static_notional_usdt": symbol_config.max_position_usdt,
            }
        return {
            "blocked": False,
            "enabled": self.dynamic_margin_enabled,
            "active": sizing.dynamic,
            "total_equity_usdt": _account_total_usdt(self.account),
            "balance_usdt": sizing.balance_usdt,
            "reserve_usdt": sizing.reserve_usdt,
            "margin_usdt": sizing.margin_usdt,
            "notional_usdt": sizing.notional_usdt,
            "leverage": sizing.leverage,
            "static_margin_usdt": sizing.static_margin_usdt,
            "static_notional_usdt": sizing.static_notional_usdt,
        }

    def _record_dynamic_margin_block(self, symbol: str) -> None:
        balance = _account_sizing_balance_usdt(self.account)
        logger.warning(
            "live_order blocked by dynamic margin symbol={} balance_usdt={} reserve_usdt={}",
            symbol,
            _fmt_optional(balance),
            _fmt_optional(self.dynamic_margin_reserve_usdt),
        )
        self._record_event(
            "warning",
            "dynamic margin blocked",
            symbol=symbol,
            balance_usdt=balance,
            reserve_usdt=self.dynamic_margin_reserve_usdt,
        )

    def _near_last_entry(self, symbol: str, entry_price: float) -> bool:
        if self.config.min_reentry_price_move_percent <= 0:
            return False
        last_entry_price = self.last_entry_price_by_symbol.get(symbol)
        if last_entry_price is None or last_entry_price <= 0:
            return False
        move_percent = abs(entry_price - last_entry_price) / last_entry_price * 100
        return move_percent < self.config.min_reentry_price_move_percent

    async def _guard(self, operation: Awaitable[None]) -> None:
        try:
            await operation
        except Exception as exc:
            self.last_execution_error = f"{type(exc).__name__}: {exc}"
            if _is_rate_limit_error(exc):
                self.paused_until_ms = utc_ms() + self.config.mexc_rate_limit_cooldown_ms
                logger.warning(
                    "live trading paused after rate limit for {}ms: {}",
                    self.config.mexc_rate_limit_cooldown_ms,
                    exc,
                )
                self._record_event("warning", "paused after rate limit", detail=str(exc))
                await self._notify(f"live trading paused after rate limit: {exc}")
                return
            self.disabled = True
            self.trading_enabled = False
            self.paused_until_ms = 0
            self.auto_reset_due_ms = 0
            if self.auto_reset_enabled and not _is_insufficient_balance_error(exc):
                self.auto_reset_due_ms = utc_ms() + self.auto_reset_cooldown_ms
            logger.exception("live trading disabled after execution error: {}", exc)
            self._record_event(
                "error",
                "disabled after execution error",
                detail=str(exc),
                auto_reset_due_ms=self.auto_reset_due_ms or None,
            )
            await self._notify(f"live trading disabled after {type(exc).__name__}: {exc}")

    async def _notify(self, message: str) -> None:
        if self.notify is not None:
            await self.notify(message)

    async def _sync_positions_from_exchange(self) -> None:
        synced: dict[str, LivePositionState] = {}
        for symbol in self.symbol_configs:
            position = await self.executor.get_position(symbol)
            if position is None:
                continue
            synced[symbol] = self._state_from_exchange_position(position)
            logger.warning(
                "live_position_synced symbol={} side={} entry_price={} size={}",
                symbol,
                position.side.value,
                _fmt(position.entry_price),
                position.size,
            )
            self._record_event(
                "warning",
                "position synced",
                symbol=symbol,
                side=position.side.value,
                entry_price=position.entry_price,
                size=position.size,
            )
        if self.positions and not synced:
            logger.warning("live_positions_cleared count={}", len(self.positions))
            self._record_event("warning", "local positions cleared", count=len(self.positions))
        self.positions = synced

    def _record_event(self, level: str, message: str, **fields: Any) -> None:
        event = {
            "created_ts_ms": utc_ms(),
            "level": level,
            "message": message,
            **fields,
        }
        self.events.append(event)
        if len(self.events) > 100:
            self.events = self.events[-100:]

    async def _apply_balance_stop(self, account: dict[str, Any]) -> None:
        balance = _account_total_usdt(account)
        self._refresh_dynamic_balance_stop(balance)
        effective_stop = self._effective_balance_stop_usdt()
        if effective_stop is None:
            return
        if balance is None or balance > effective_stop:
            return
        first_trigger = not self.balance_stop_triggered
        self.balance_stop_triggered = True
        self.disabled = True
        self.trading_enabled = False
        self.paused_until_ms = 0
        self.auto_reset_due_ms = 0
        self.last_execution_error = (
            f"Balance stop: total equity {balance:.4f} USDT <= limit {effective_stop:.4f} USDT"
        )
        if first_trigger:
            logger.error(
                "live trading balance stop triggered total_usdt={} limit_usdt={} fixed_limit_usdt={} "
                "dynamic_limit_usdt={} peak_usdt={}",
                _fmt_optional(balance),
                _fmt_optional(effective_stop),
                _fmt_optional(self.balance_stop_usdt),
                _fmt_optional(self.dynamic_balance_stop_usdt),
                _fmt_optional(self.balance_peak_usdt),
            )
            self._record_event(
                "error",
                "balance stop triggered",
                total_usdt=balance,
                limit_usdt=effective_stop,
                fixed_limit_usdt=self.balance_stop_usdt,
                dynamic_limit_usdt=self.dynamic_balance_stop_usdt,
                peak_usdt=self.balance_peak_usdt,
            )
            await self._notify(self.last_execution_error)

    async def _apply_loss_burst_control(self) -> None:
        now_ms = utc_ms()
        stats = self._loss_burst_stats(now_ms)
        self.loss_burst_last_stats = stats
        if not self.loss_burst_enabled or not stats["triggered"]:
            return
        pause_until_ms = now_ms + self.loss_burst_cooldown_ms
        if pause_until_ms <= self.paused_until_ms:
            return
        self.paused_until_ms = pause_until_ms
        self.loss_burst_last_trigger_ms = now_ms
        logger.warning(
            "live trading paused by loss burst rolling_pnl_usdt={:.6f} consecutive_losses={} "
            "avg_loss_usdt={:.6f} avg_interval_ms={} cooldown_ms={}",
            stats["rolling_pnl_usdt"],
            stats["consecutive_losses"],
            stats["avg_loss_usdt"],
            _fmt_optional(stats["avg_interval_ms"]),
            self.loss_burst_cooldown_ms,
        )
        self._record_event(
            "warning",
            "loss burst pause",
            rolling_pnl_usdt=stats["rolling_pnl_usdt"],
            consecutive_losses=stats["consecutive_losses"],
            avg_loss_usdt=stats["avg_loss_usdt"],
            avg_interval_ms=stats["avg_interval_ms"],
            paused_until_ms=self.paused_until_ms,
        )
        await self._notify(
            "live trading paused by loss burst "
            f"pnl={stats['rolling_pnl_usdt']:.4f} losses={stats['consecutive_losses']}"
        )

    async def _maybe_auto_reset(self) -> None:
        if (
            not self.auto_reset_enabled
            or not self.disabled
            or self.balance_stop_triggered
            or self.auto_reset_due_ms <= 0
            or utc_ms() < self.auto_reset_due_ms
        ):
            return
        await self._reset_disabled_state(fetch_account=False, source="auto")

    def _accepts_work(self) -> bool:
        return not self.disabled and self.trading_enabled and not self._is_paused()

    def _is_paused(self) -> bool:
        return self.trading_enabled and self.paused_until_ms > utc_ms()

    def _refresh_dynamic_balance_stop(self, balance: float | None) -> None:
        if not self.dynamic_balance_stop_enabled:
            self.dynamic_balance_stop_usdt = None
            return
        if balance is not None and (self.balance_peak_usdt is None or balance > self.balance_peak_usdt):
            self.balance_peak_usdt = balance
        if self.balance_peak_usdt is None:
            self.dynamic_balance_stop_usdt = None
            return
        keep_ratio = 1 - (self.dynamic_balance_stop_drawdown_percent / 100)
        self.dynamic_balance_stop_usdt = self.balance_peak_usdt * keep_ratio

    def _effective_balance_stop_usdt(self) -> float | None:
        values = [
            value
            for value in (self.balance_stop_usdt, self.dynamic_balance_stop_usdt)
            if value is not None
        ]
        if not values:
            return None
        return max(values)

    def _record_closed_trade(self, pnl_usdt: float) -> None:
        now_ms = utc_ms()
        self.closed_trades.append(LiveClosedTrade(closed_ts_ms=now_ms, pnl_usdt=pnl_usdt))

    def _loss_burst_stats(self, now_ms: int) -> dict[str, Any]:
        window_start_ms = now_ms - self.loss_burst_window_ms
        trades = [trade for trade in self.closed_trades if trade.closed_ts_ms >= window_start_ms]
        rolling_pnl_usdt = sum(trade.pnl_usdt for trade in trades)
        consecutive_losses: list[LiveClosedTrade] = []
        for trade in reversed(trades):
            if trade.pnl_usdt >= 0:
                break
            consecutive_losses.append(trade)
        consecutive_losses.reverse()
        avg_loss_usdt = (
            sum(-trade.pnl_usdt for trade in consecutive_losses) / len(consecutive_losses)
            if consecutive_losses
            else 0.0
        )
        if len(consecutive_losses) >= 2:
            avg_interval_ms: float | None = (
                consecutive_losses[-1].closed_ts_ms - consecutive_losses[0].closed_ts_ms
            ) / (len(consecutive_losses) - 1)
        else:
            avg_interval_ms = None
        fast_enough = (
            avg_interval_ms is not None
            and self.loss_burst_max_avg_interval_ms > 0
            and avg_interval_ms <= self.loss_burst_max_avg_interval_ms
        )
        triggered = (
            len(consecutive_losses) >= self.loss_burst_min_loss_trades
            and avg_loss_usdt >= self.loss_burst_min_avg_loss_usdt
            and fast_enough
            and rolling_pnl_usdt < 0
        )
        return {
            "window_ms": self.loss_burst_window_ms,
            "closed_trades": len(trades),
            "rolling_pnl_usdt": rolling_pnl_usdt,
            "consecutive_losses": len(consecutive_losses),
            "avg_loss_usdt": avg_loss_usdt,
            "avg_interval_ms": avg_interval_ms,
            "triggered": triggered,
        }


def _open_price(side: Side, book: BookUpdate) -> float:
    return book.ask if side == Side.LONG else book.bid


def _close_price(side: Side, book: BookUpdate) -> float:
    return book.bid if side == Side.LONG else book.ask


def _take_profit_price(side: Side, entry_price: float, take_profit_price_percent: float) -> float | None:
    if take_profit_price_percent <= 0:
        return None
    distance = take_profit_price_percent / 100
    if side == Side.LONG:
        return entry_price * (1 + distance)
    return entry_price * (1 - distance)


def _stop_loss_price(side: Side, entry_price: float, stop_loss_price_percent: float) -> float | None:
    if stop_loss_price_percent <= 0:
        return None
    distance = stop_loss_price_percent / 100
    if side == Side.LONG:
        return entry_price * (1 - distance)
    return entry_price * (1 + distance)


def _is_rate_limit_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    code = getattr(exc, "code", None)
    http_status = getattr(exc, "http_status", None)
    return (
        code in {429, 510, 10014}
        or http_status == 429
        or "too frequent" in text
        or "rate limit" in text
        or "temporarily limited" in text
        or "frequency" in text
    )


def _is_insufficient_balance_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    code = getattr(exc, "code", None)
    return code == 2005 or "balance insufficient" in text or "insufficient balance" in text


def _is_missing_position_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    code = getattr(exc, "code", None)
    return code == 2009 or "position is nonexistent or closed" in text or "no open mexc position" in text


def _account_total_usdt(account: dict[str, Any]) -> float | None:
    for key in ("total_equity_usdt", "cash_balance_usdt", "available_balance_usdt"):
        value = account.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _account_sizing_balance_usdt(account: dict[str, Any]) -> float | None:
    for key in ("available_balance_usdt", "total_equity_usdt", "cash_balance_usdt"):
        value = account.get(key)
        if value is None:
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _stop_loss_hit(side: Side, mark_price: float, stop_loss_price: float) -> bool:
    if side == Side.LONG:
        return mark_price <= stop_loss_price
    return mark_price >= stop_loss_price


def _take_profit_hit(side: Side, mark_price: float, take_profit_price: float) -> bool:
    if side == Side.LONG:
        return mark_price >= take_profit_price
    return mark_price <= take_profit_price


def _exit_reason(
    side: Side,
    mark_price: float,
    take_profit_price: float | None,
    stop_loss_price: float | None,
) -> str | None:
    if stop_loss_price is not None and _stop_loss_hit(side, mark_price, stop_loss_price):
        return "stop_loss"
    if take_profit_price is not None and _take_profit_hit(side, mark_price, take_profit_price):
        return "take_profit"
    return None


def _pnl(side: Side, entry_price: float, exit_price: float, quantity: float) -> float:
    if side == Side.LONG:
        return (exit_price - entry_price) * quantity
    return (entry_price - exit_price) * quantity


def _fmt(value: float) -> str:
    return f"{value:.8f}"


def _fmt_optional(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return "n/a"


def _position_payload(position: LivePositionState) -> dict[str, Any]:
    return {
        "symbol": position.symbol,
        "side": position.side.value,
        "notional_usdt": position.notional_usdt,
        "leverage": position.leverage,
        "quantity": position.quantity,
        "entry_price": position.entry_price,
        "entry_ts_ms": position.entry_ts_ms,
        "order_id": position.order_id,
        "take_profit_price": position.take_profit_price,
        "stop_loss_price": position.stop_loss_price,
    }
