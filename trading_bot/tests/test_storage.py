# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import aiosqlite
import pytest

from trading_bot.core.models import BookUpdate, ExchangeName, PaperTrade, PaperTradeAction, Side, utc_ms
from trading_bot.storage.db import SQLiteStorage


@pytest.mark.asyncio
async def test_sqlite_storage_inserts_ticks(tmp_path) -> None:
    db_path = tmp_path / "ticks.sqlite3"
    storage = SQLiteStorage(db_path)
    await storage.open()
    now = utc_ms()
    await storage.insert_ticks(
        [
            BookUpdate(
                exchange=ExchangeName.BINANCE,
                symbol="BTCUSDT",
                bid=100.0,
                ask=101.0,
                bid_size=1.0,
                ask_size=2.0,
                depth_bid_notional=100.0,
                depth_ask_notional=202.0,
                exchange_ts_ms=now - 2,
                received_ts_ms=now,
            )
        ]
    )
    await storage.close()

    async with aiosqlite.connect(db_path) as connection:
        cursor = await connection.execute("SELECT exchange, symbol, mid FROM ticks")
        row = await cursor.fetchone()

    assert row == ("binance", "BTCUSDT", 100.5)


@pytest.mark.asyncio
async def test_sqlite_storage_inserts_paper_trades(tmp_path) -> None:
    db_path = tmp_path / "paper.sqlite3"
    storage = SQLiteStorage(db_path)
    await storage.open()
    await storage.insert_paper_trades(
        [
            PaperTrade(
                action=PaperTradeAction.OPEN,
                symbol="XAUUSDT",
                side=Side.LONG,
                price=100.0,
                quantity=20.0,
                margin_usdt=10.0,
                leverage=200,
                notional_usdt=2_000.0,
                reason="signal",
                created_ts_ms=utc_ms(),
                entry_price=100.0,
                signal_diff_percent=0.01,
                fee_rate=0.0005,
                fee_usdt=1.0,
                total_fee_usdt=1.0,
            )
        ]
    )
    await storage.close()

    async with aiosqlite.connect(db_path) as connection:
        cursor = await connection.execute(
            "SELECT action, symbol, side, leverage, notional_usdt, fee_rate, fee_usdt FROM paper_trades"
        )
        row = await cursor.fetchone()

    assert row == ("open", "XAUUSDT", "long", 200, 2_000.0, 0.0005, 1.0)
