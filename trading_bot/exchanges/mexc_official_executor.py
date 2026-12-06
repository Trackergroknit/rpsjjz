from __future__ import annotations

from trading_bot.engine.execution_engine import ExchangeExecutor, LiveTradingDisabled, Position


class MexcOfficialExecutor(ExchangeExecutor):
    """Official API backend placeholder.

    Live MEXC futures execution currently uses the WEB-token backend instead.
    This class fails closed so it cannot accidentally place orders.
    """

    async def open_long(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        raise LiveTradingDisabled("MEXC official execution is disabled")

    async def open_short(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        raise LiveTradingDisabled("MEXC official execution is disabled")

    async def close_position(self, symbol: str, reason: str, *, price: float | None = None) -> str:
        raise LiveTradingDisabled("MEXC official execution is disabled")

    async def get_position(self, symbol: str) -> Position | None:
        return None

    async def get_balance(self) -> float:
        raise LiveTradingDisabled("MEXC official execution is disabled")
