# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from collections import deque
from typing import Any

from trading_bot.core.models import (
    BookUpdate,
    ExchangeName,
    OrderBookLevel,
    PaperPosition,
    PaperTrade,
    SpreadSnapshot,
    TradeSignal,
    utc_ms,
)


class DashboardState:
    def __init__(
        self,
        *,
        symbols: list[str],
        poll_interval_ms: int,
        target_exchange: ExchangeName = ExchangeName.BINGX,
    ) -> None:
        self.symbols = symbols
        self.poll_interval_ms = poll_interval_ms
        self.target_exchange = target_exchange
        self.books: dict[str, dict[ExchangeName, BookUpdate]] = {}
        self.snapshots: dict[str, SpreadSnapshot] = {}
        self.signals: dict[str, TradeSignal] = {}
        self.signal_history: deque[dict[str, Any]] = deque(maxlen=50)
        self.paper_positions: dict[str, PaperPosition] = {}
        self.paper_trade_history: deque[dict[str, Any]] = deque(maxlen=100)
        self.paper_summary: dict[str, float | int | str | bool | None] = {}
        self.live_trading: dict[str, Any] = {
            "available": False,
            "status": "unavailable",
            "trading_enabled": False,
            "disabled": False,
            "account": {},
            "positions": {},
        }
        self.summary: dict[str, dict[str, float | int | None]] = {}

    def update_book(self, update: BookUpdate) -> None:
        self.books.setdefault(update.symbol, {})[update.exchange] = update

    def update_snapshot(self, snapshot: SpreadSnapshot, signal: TradeSignal | None) -> None:
        self.snapshots[snapshot.symbol] = snapshot
        previous = self.signals.get(snapshot.symbol)
        if signal is None:
            self.signals.pop(snapshot.symbol, None)
            return

        self.signals[snapshot.symbol] = signal
        if previous is None or previous.side != signal.side:
            self.signal_history.appendleft(_signal_payload(signal))

    def update_summary(self, summary: dict[str, dict[str, float | int | None]]) -> None:
        self.summary = summary

    def update_paper_trading(
        self,
        *,
        positions: dict[str, PaperPosition],
        trades: list[PaperTrade],
        summary: dict[str, float | int | str | bool | None],
    ) -> None:
        self.paper_positions = dict(positions)
        self.paper_summary = summary
        for trade in trades:
            self.paper_trade_history.appendleft(_paper_trade_payload(trade))

    def update_live_trading(self, payload: dict[str, Any] | None) -> None:
        if payload is None:
            self.live_trading = {
                "available": False,
                "status": "unavailable",
                "trading_enabled": False,
                "disabled": False,
                "account": {},
                "positions": {},
            }
            return
        self.live_trading = dict(payload)

    def to_dict(self) -> dict[str, Any]:
        now = utc_ms()
        return {
            "now_ms": now,
            "symbols": self.symbols,
            "poll_interval_ms": self.poll_interval_ms,
            "target_exchange": self.target_exchange.value,
            "books": {
                symbol: {
                    exchange.value: _book_payload(book, now)
                    for exchange, book in exchange_books.items()
                }
                for symbol, exchange_books in self.books.items()
            },
            "spreads": {
                symbol: _snapshot_payload(snapshot)
                for symbol, snapshot in self.snapshots.items()
            },
            "signals": {
                symbol: _signal_payload(signal)
                for symbol, signal in self.signals.items()
            },
            "signal_history": list(self.signal_history),
            "paper_trading": {
                "positions": {
                    symbol: _paper_position_payload(position)
                    for symbol, position in self.paper_positions.items()
                },
                "trade_history": list(self.paper_trade_history),
                "summary": self.paper_summary,
            },
            "live_trading": self.live_trading,
            "summary": self.summary,
        }


def _book_payload(book: BookUpdate, now_ms: int) -> dict[str, Any]:
    return {
        "exchange": book.exchange.value,
        "symbol": book.symbol,
        "bid": book.bid,
        "ask": book.ask,
        "bid_size": book.bid_size,
        "ask_size": book.ask_size,
        "mid": book.mid_price,
        "spread": book.spread,
        "spread_percent": book.spread_percent,
        "depth_bid_notional": book.depth_bid_notional,
        "depth_ask_notional": book.depth_ask_notional,
        "contract_size": book.contract_size,
        "latency_ms": book.latency_ms,
        "received_ts_ms": book.received_ts_ms,
        "age_ms": max(0, now_ms - book.received_ts_ms),
        "bids": [_level_payload(level, book.contract_size) for level in book.bids],
        "asks": [_level_payload(level, book.contract_size) for level in book.asks],
    }


def _level_payload(level: OrderBookLevel, contract_size: float) -> dict[str, float]:
    return {
        "price": level.price,
        "quantity": level.quantity,
        "notional": level.notional(contract_size),
    }


def _snapshot_payload(snapshot: SpreadSnapshot) -> dict[str, Any]:
    return {
        "symbol": snapshot.symbol,
        "target_exchange": snapshot.target_exchange.value,
        "binance_bid": snapshot.binance_bid,
        "binance_ask": snapshot.binance_ask,
        "target_bid": snapshot.target_bid,
        "target_ask": snapshot.target_ask,
        "bingx_bid": snapshot.target_bid,
        "bingx_ask": snapshot.target_ask,
        "binance_mid": snapshot.binance_mid,
        "target_mid": snapshot.target_mid,
        "bingx_mid": snapshot.target_mid,
        "diff_percent": snapshot.diff_percent,
        "target_spread_percent": snapshot.target_spread_percent,
        "bingx_spread_percent": snapshot.target_spread_percent,
        "binance_latency_ms": snapshot.binance_latency_ms,
        "target_latency_ms": snapshot.target_latency_ms,
        "bingx_latency_ms": snapshot.target_latency_ms,
        "lag_ms": snapshot.lag_ms,
        "received_ts_ms": snapshot.received_ts_ms,
    }


def _signal_payload(signal: TradeSignal) -> dict[str, Any]:
    return {
        "symbol": signal.symbol,
        "target_exchange": signal.target_exchange.value,
        "side": signal.side.value,
        "diff_percent": signal.diff_percent,
        "threshold_percent": signal.threshold_percent,
        "binance_mid": signal.binance_mid,
        "target_mid": signal.target_mid,
        "lag_ms": signal.lag_ms,
        "created_ts_ms": signal.created_ts_ms,
    }


def _paper_position_payload(position: PaperPosition) -> dict[str, Any]:
    return {
        "symbol": position.symbol,
        "side": position.side.value,
        "margin_usdt": position.margin_usdt,
        "leverage": position.leverage,
        "notional_usdt": position.notional_usdt,
        "quantity": position.quantity,
        "entry_price": position.entry_price,
        "entry_ts_ms": position.entry_ts_ms,
        "mark_price": position.mark_price,
        "fee_rate": position.fee_rate,
        "take_profit_price": position.take_profit_price,
        "take_profit_price_percent": position.take_profit_price_percent,
        "stop_loss_price": position.stop_loss_price,
        "stop_loss_price_percent": position.stop_loss_price_percent,
        "entry_fee_usdt": position.entry_fee_usdt,
        "estimated_exit_fee_usdt": position.estimated_exit_fee_usdt,
        "total_fee_usdt": position.total_fee_usdt,
        "unrealized_gross_pnl_usdt": position.unrealized_gross_pnl_usdt,
        "unrealized_pnl_usdt": position.unrealized_pnl_usdt,
        "unrealized_roi_percent": position.unrealized_roi_percent,
    }


def _paper_trade_payload(trade: PaperTrade) -> dict[str, Any]:
    return {
        "action": trade.action.value,
        "symbol": trade.symbol,
        "side": trade.side.value,
        "price": trade.price,
        "quantity": trade.quantity,
        "margin_usdt": trade.margin_usdt,
        "leverage": trade.leverage,
        "notional_usdt": trade.notional_usdt,
        "reason": trade.reason,
        "created_ts_ms": trade.created_ts_ms,
        "realized_pnl_usdt": trade.realized_pnl_usdt,
        "realized_roi_percent": trade.realized_roi_percent,
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "signal_diff_percent": trade.signal_diff_percent,
        "fee_rate": trade.fee_rate,
        "fee_usdt": trade.fee_usdt,
        "total_fee_usdt": trade.total_fee_usdt,
        "gross_pnl_usdt": trade.gross_pnl_usdt,
    }
