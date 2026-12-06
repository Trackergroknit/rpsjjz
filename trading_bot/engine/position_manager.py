# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace

from trading_bot.core.models import BookUpdate, PaperPosition, PaperTrade, PaperTradeAction, Side, TradeSignal, utc_ms


@dataclass(slots=True, frozen=True)
class ExpectedEdge:
    symbol: str
    side: Side
    entry_price: float
    expected_exit_price: float
    quantity: float
    gross_pnl_usdt: float
    fee_usdt: float
    net_pnl_usdt: float
    gross_edge_percent: float
    min_expected_net_usdt: float
    passed: bool


class PositionManager:
    """Instant paper execution on target exchange top-of-book prices."""

    enabled = True

    def __init__(
        self,
        *,
        margin_usdt: float,
        leverage: int,
        fee_rate: float = 0.0,
        min_expected_net_usdt: float = 0.0,
        min_close_net_usdt: float = 0.0,
        take_profit_price_percent: float = 0.0,
        stop_loss_price_percent: float = 0.0,
        min_reentry_price_move_percent: float = 0.0,
        close_on_no_signal: bool = False,
        history_size: int = 100,
    ) -> None:
        self.margin_usdt = margin_usdt
        self.leverage = leverage
        self.notional_usdt = margin_usdt * leverage
        self.fee_rate = fee_rate
        self.min_expected_net_usdt = min_expected_net_usdt
        self.min_close_net_usdt = min_close_net_usdt
        self.take_profit_price_percent = take_profit_price_percent
        self.stop_loss_price_percent = stop_loss_price_percent
        self.min_reentry_price_move_percent = min_reentry_price_move_percent
        self.close_on_no_signal = close_on_no_signal
        self.positions: dict[str, PaperPosition] = {}
        self.last_entry_price_by_symbol: dict[str, float] = {}
        self.trade_history: deque[PaperTrade] = deque(maxlen=history_size)
        self.realized_pnl_usdt = 0.0
        self.realized_gross_pnl_usdt = 0.0
        self.total_fees_usdt = 0.0
        self.trade_count = 0
        self.last_edge: ExpectedEdge | None = None

    def on_book_update(self, target_book: BookUpdate) -> list[PaperTrade]:
        self.mark_to_market(target_book)
        position = self.positions.get(target_book.symbol)
        if position is None:
            return []
        reason = _exit_reason(position.side, position.mark_price, position.take_profit_price, position.stop_loss_price)
        if reason is None:
            return []

        trade = self._close_position(
            position,
            target_book,
            reason=reason,
            signal_diff_percent=None,
        )
        self.trade_history.appendleft(trade)
        return [trade]

    def on_signal(self, signal: TradeSignal, target_book: BookUpdate | None) -> list[PaperTrade]:
        if target_book is None:
            return []

        self.mark_to_market(target_book)
        current = self.positions.get(signal.symbol)
        if current is not None and current.side == signal.side:
            return []
        entry_price = _open_price(signal.side, target_book)
        if self._near_last_entry(signal.symbol, entry_price):
            return []

        edge = self._expected_edge(signal, target_book)
        self.last_edge = edge

        trades: list[PaperTrade] = []
        if current is not None:
            current = self.positions[signal.symbol]
            if current.unrealized_pnl_usdt < self.min_close_net_usdt:
                return []
            trades.append(
                self._close_position(
                    current,
                    target_book,
                    reason=f"flip_to_{signal.side.value}",
                    signal_diff_percent=signal.diff_percent,
                )
            )
            if not edge.passed:
                for trade in trades:
                    self.trade_history.appendleft(trade)
                return trades
        elif not edge.passed:
            return []

        trades.append(self._open_position(signal, target_book))
        for trade in trades:
            self.trade_history.appendleft(trade)
        return trades

    def on_no_signal(self, symbol: str, target_book: BookUpdate | None) -> list[PaperTrade]:
        current = self.positions.get(symbol)
        if not self.close_on_no_signal or current is None or target_book is None:
            return []

        self.mark_to_market(target_book)
        current = self.positions.get(symbol)
        if current is None or current.unrealized_pnl_usdt < self.min_close_net_usdt:
            return []
        trade = self._close_position(
            current,
            target_book,
            reason="no_signal",
            signal_diff_percent=None,
        )
        self.trade_history.appendleft(trade)
        return [trade]

    def mark_to_market(self, target_book: BookUpdate) -> None:
        position = self.positions.get(target_book.symbol)
        if position is None:
            return

        mark_price = _close_price(position.side, target_book)
        unrealized_gross_pnl = _pnl(position.side, position.entry_price, mark_price, position.quantity)
        estimated_exit_fee = _fee(position.quantity, mark_price, position.fee_rate)
        total_fee = position.entry_fee_usdt + estimated_exit_fee
        unrealized_pnl = unrealized_gross_pnl - total_fee
        self.positions[target_book.symbol] = replace(
            position,
            mark_price=mark_price,
            estimated_exit_fee_usdt=estimated_exit_fee,
            total_fee_usdt=total_fee,
            unrealized_gross_pnl_usdt=unrealized_gross_pnl,
            unrealized_pnl_usdt=unrealized_pnl,
            unrealized_roi_percent=_roi(unrealized_pnl, position.margin_usdt),
        )

    def summary(self) -> dict[str, float | int | str | bool | None]:
        summary: dict[str, float | int | str | bool | None] = {
            "margin_usdt": self.margin_usdt,
            "leverage": self.leverage,
            "notional_usdt": self.notional_usdt,
            "fee_rate": self.fee_rate,
            "fee_per_side_percent": self.fee_rate * 100,
            "fee_break_even_percent": self.fee_rate * 2 * 100,
            "min_expected_net_usdt": self.min_expected_net_usdt,
            "min_close_net_usdt": self.min_close_net_usdt,
            "take_profit_price_percent": self.take_profit_price_percent,
            "stop_loss_price_percent": self.stop_loss_price_percent,
            "min_reentry_price_move_percent": self.min_reentry_price_move_percent,
            "total_fees_usdt": round(self.total_fees_usdt, 6),
            "realized_gross_pnl_usdt": round(self.realized_gross_pnl_usdt, 6),
            "realized_pnl_usdt": round(self.realized_pnl_usdt, 6),
            "trade_count": self.trade_count,
            "open_positions": len(self.positions),
        }
        if self.last_edge is not None:
            summary.update(
                {
                    "last_edge_side": self.last_edge.side.value,
                    "last_edge_gross_pnl_usdt": round(self.last_edge.gross_pnl_usdt, 6),
                    "last_edge_fee_usdt": round(self.last_edge.fee_usdt, 6),
                    "last_edge_net_pnl_usdt": round(self.last_edge.net_pnl_usdt, 6),
                    "last_edge_gross_percent": round(self.last_edge.gross_edge_percent, 6),
                    "last_edge_passed": self.last_edge.passed,
                }
            )
        return summary

    def _expected_edge(self, signal: TradeSignal, target_book: BookUpdate) -> ExpectedEdge:
        entry_price = _open_price(signal.side, target_book)
        expected_exit_price = signal.binance_mid
        quantity = self.notional_usdt / entry_price
        gross_pnl = _pnl(signal.side, entry_price, expected_exit_price, quantity)
        entry_fee = _fee(quantity, entry_price, self.fee_rate)
        exit_fee = _fee(quantity, expected_exit_price, self.fee_rate)
        total_fee = entry_fee + exit_fee
        net_pnl = gross_pnl - total_fee
        return ExpectedEdge(
            symbol=signal.symbol,
            side=signal.side,
            entry_price=entry_price,
            expected_exit_price=expected_exit_price,
            quantity=quantity,
            gross_pnl_usdt=gross_pnl,
            fee_usdt=total_fee,
            net_pnl_usdt=net_pnl,
            gross_edge_percent=gross_pnl / self.notional_usdt * 100,
            min_expected_net_usdt=self.min_expected_net_usdt,
            passed=net_pnl >= self.min_expected_net_usdt,
        )

    def _open_position(self, signal: TradeSignal, target_book: BookUpdate) -> PaperTrade:
        price = _open_price(signal.side, target_book)
        quantity = self.notional_usdt / price
        take_profit_price = _take_profit_price(signal.side, price, self.take_profit_price_percent)
        stop_loss_price = _stop_loss_price(signal.side, price, self.stop_loss_price_percent)
        entry_fee = _fee(quantity, price, self.fee_rate)
        mark_price = _close_price(signal.side, target_book)
        unrealized_gross_pnl = _pnl(signal.side, price, mark_price, quantity)
        estimated_exit_fee = _fee(quantity, mark_price, self.fee_rate)
        total_fee = entry_fee + estimated_exit_fee
        unrealized_pnl = unrealized_gross_pnl - total_fee
        created_ts_ms = utc_ms()
        position = PaperPosition(
            symbol=signal.symbol,
            side=signal.side,
            margin_usdt=self.margin_usdt,
            leverage=self.leverage,
            notional_usdt=self.notional_usdt,
            quantity=quantity,
            entry_price=price,
            entry_ts_ms=created_ts_ms,
            mark_price=mark_price,
            unrealized_pnl_usdt=unrealized_pnl,
            unrealized_roi_percent=_roi(unrealized_pnl, self.margin_usdt),
            fee_rate=self.fee_rate,
            take_profit_price=take_profit_price,
            take_profit_price_percent=self.take_profit_price_percent,
            stop_loss_price=stop_loss_price,
            stop_loss_price_percent=self.stop_loss_price_percent,
            entry_fee_usdt=entry_fee,
            estimated_exit_fee_usdt=estimated_exit_fee,
            total_fee_usdt=total_fee,
            unrealized_gross_pnl_usdt=unrealized_gross_pnl,
        )
        self.positions[signal.symbol] = position
        self.last_entry_price_by_symbol[signal.symbol] = price
        self.total_fees_usdt += entry_fee
        self.trade_count += 1
        return PaperTrade(
            action=PaperTradeAction.OPEN,
            symbol=signal.symbol,
            side=signal.side,
            price=price,
            quantity=quantity,
            margin_usdt=self.margin_usdt,
            leverage=self.leverage,
            notional_usdt=self.notional_usdt,
            reason="signal",
            created_ts_ms=created_ts_ms,
            entry_price=price,
            signal_diff_percent=signal.diff_percent,
            fee_rate=self.fee_rate,
            fee_usdt=entry_fee,
            total_fee_usdt=entry_fee,
        )

    def _close_position(
        self,
        position: PaperPosition,
        target_book: BookUpdate,
        *,
        reason: str,
        signal_diff_percent: float | None,
    ) -> PaperTrade:
        price = _close_price(position.side, target_book)
        gross_pnl = _pnl(position.side, position.entry_price, price, position.quantity)
        exit_fee = _fee(position.quantity, price, position.fee_rate)
        total_fee = position.entry_fee_usdt + exit_fee
        realized_pnl = gross_pnl - total_fee
        self.realized_gross_pnl_usdt += gross_pnl
        self.realized_pnl_usdt += realized_pnl
        self.total_fees_usdt += exit_fee
        self.trade_count += 1
        self.positions.pop(position.symbol, None)
        return PaperTrade(
            action=PaperTradeAction.CLOSE,
            symbol=position.symbol,
            side=position.side,
            price=price,
            quantity=position.quantity,
            margin_usdt=position.margin_usdt,
            leverage=position.leverage,
            notional_usdt=position.notional_usdt,
            reason=reason,
            created_ts_ms=utc_ms(),
            realized_pnl_usdt=realized_pnl,
            realized_roi_percent=_roi(realized_pnl, position.margin_usdt),
            entry_price=position.entry_price,
            exit_price=price,
            signal_diff_percent=signal_diff_percent,
            fee_rate=position.fee_rate,
            fee_usdt=exit_fee,
            total_fee_usdt=total_fee,
            gross_pnl_usdt=gross_pnl,
        )

    def _near_last_entry(self, symbol: str, entry_price: float) -> bool:
        if self.min_reentry_price_move_percent <= 0:
            return False
        last_entry_price = self.last_entry_price_by_symbol.get(symbol)
        if last_entry_price is None or last_entry_price <= 0:
            return False
        move_percent = abs(entry_price - last_entry_price) / last_entry_price * 100
        return move_percent < self.min_reentry_price_move_percent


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


def _take_profit_hit(side: Side, mark_price: float, take_profit_price: float) -> bool:
    if side == Side.LONG:
        return mark_price >= take_profit_price
    return mark_price <= take_profit_price


def _stop_loss_hit(side: Side, mark_price: float, stop_loss_price: float) -> bool:
    if side == Side.LONG:
        return mark_price <= stop_loss_price
    return mark_price >= stop_loss_price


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


def _fee(quantity: float, price: float, fee_rate: float) -> float:
    return quantity * price * fee_rate


def _roi(pnl_usdt: float, margin_usdt: float) -> float:
    return pnl_usdt / margin_usdt * 100 if margin_usdt else 0.0
