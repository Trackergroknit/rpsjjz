# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from trading_bot.core.models import Side


class LiveTradingDisabled(RuntimeError):
    pass


@dataclass(slots=True, frozen=True)
class Position:
    symbol: str
    side: Side
    size: float
    entry_price: float
    position_id: int | None = None
    leverage: int | None = None


class ExchangeExecutor(ABC):
    @abstractmethod
    async def open_long(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        raise NotImplementedError

    @abstractmethod
    async def open_short(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        raise NotImplementedError

    @abstractmethod
    async def close_position(self, symbol: str, reason: str, *, price: float | None = None) -> str:
        raise NotImplementedError

    @abstractmethod
    async def get_position(self, symbol: str) -> Position | None:
        raise NotImplementedError

    @abstractmethod
    async def get_balance(self) -> float:
        raise NotImplementedError
