# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class RiskState:
    """Phase 1 risk placeholder.

    Trading is intentionally absent from Phase 1. Later phases should make all
    order-entry paths depend on this state before any executor is called.
    """

    daily_realized_pnl_usdt: float = 0.0
    daily_max_loss_usdt: float = 50.0

    @property
    def daily_loss_reached(self) -> bool:
        return self.daily_realized_pnl_usdt <= -abs(self.daily_max_loss_usdt)

