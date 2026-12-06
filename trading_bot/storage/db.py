# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import aiosqlite

from trading_bot.core.models import BookUpdate, PaperTrade, utc_ms


class SQLiteStorage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.connection: aiosqlite.Connection | None = None

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        await self.connection.execute("PRAGMA journal_mode=WAL")
        await self.connection.execute("PRAGMA synchronous=NORMAL")
        await self._create_schema()
        await self.connection.commit()

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None

    async def insert_ticks(self, ticks: Iterable[BookUpdate]) -> None:
        connection = self._connection()
        rows = [
            (
                tick.exchange.value,
                tick.symbol,
                tick.bid,
                tick.ask,
                tick.bid_size,
                tick.ask_size,
                tick.mid_price,
                tick.spread,
                tick.spread_percent,
                tick.depth_bid_notional,
                tick.depth_ask_notional,
                tick.exchange_ts_ms,
                tick.received_ts_ms,
                tick.latency_ms,
                tick.sequence,
                json.dumps(tick.raw, separators=(",", ":"), ensure_ascii=False) if tick.raw else None,
                utc_ms(),
            )
            for tick in ticks
        ]
        if not rows:
            return
        await connection.executemany(
            """
            INSERT INTO ticks (
                exchange, symbol, bid, ask, bid_size, ask_size, mid,
                spread, spread_percent, depth_bid_notional, depth_ask_notional,
                exchange_ts_ms, received_ts_ms, latency_ms, sequence, raw_json, created_at_ms
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        await connection.commit()

    async def insert_connection_event(self, exchange: str, event: str, details: str | None = None) -> None:
        connection = self._connection()
        await connection.execute(
            """
            INSERT INTO connection_events (exchange, event, details, created_at_ms)
            VALUES (?, ?, ?, ?)
            """,
            (exchange, event, details, utc_ms()),
        )
        await connection.commit()

    async def insert_paper_trades(self, trades: Iterable[PaperTrade]) -> None:
        connection = self._connection()
        rows = [
            (
                trade.action.value,
                trade.symbol,
                trade.side.value,
                trade.price,
                trade.quantity,
                trade.margin_usdt,
                trade.leverage,
                trade.notional_usdt,
                trade.fee_rate,
                trade.fee_usdt,
                trade.total_fee_usdt,
                trade.gross_pnl_usdt,
                trade.reason,
                trade.realized_pnl_usdt,
                trade.realized_roi_percent,
                trade.entry_price,
                trade.exit_price,
                trade.signal_diff_percent,
                trade.created_ts_ms,
            )
            for trade in trades
        ]
        if not rows:
            return
        await connection.executemany(
            """
            INSERT INTO paper_trades (
                action, symbol, side, price, quantity, margin_usdt, leverage,
                notional_usdt, fee_rate, fee_usdt, total_fee_usdt, gross_pnl_usdt,
                reason, realized_pnl_usdt, realized_roi_percent, entry_price,
                exit_price, signal_diff_percent, created_ts_ms
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        await connection.commit()

    async def _create_schema(self) -> None:
        connection = self._connection()
        await connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS ticks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange TEXT NOT NULL,
                symbol TEXT NOT NULL,
                bid REAL NOT NULL,
                ask REAL NOT NULL,
                bid_size REAL NOT NULL,
                ask_size REAL NOT NULL,
                mid REAL NOT NULL,
                spread REAL NOT NULL,
                spread_percent REAL NOT NULL,
                depth_bid_notional REAL NOT NULL,
                depth_ask_notional REAL NOT NULL,
                exchange_ts_ms INTEGER,
                received_ts_ms INTEGER NOT NULL,
                latency_ms INTEGER,
                sequence INTEGER,
                raw_json TEXT,
                created_at_ms INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_ticks_symbol_exchange_time
                ON ticks(symbol, exchange, received_ts_ms);

            CREATE TABLE IF NOT EXISTS connection_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                exchange TEXT NOT NULL,
                event TEXT NOT NULL,
                details TEXT,
                created_at_ms INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                price REAL NOT NULL,
                quantity REAL NOT NULL,
                margin_usdt REAL NOT NULL,
                leverage INTEGER NOT NULL,
                notional_usdt REAL NOT NULL,
                fee_rate REAL NOT NULL DEFAULT 0,
                fee_usdt REAL NOT NULL DEFAULT 0,
                total_fee_usdt REAL NOT NULL DEFAULT 0,
                gross_pnl_usdt REAL,
                reason TEXT NOT NULL,
                realized_pnl_usdt REAL,
                realized_roi_percent REAL,
                entry_price REAL,
                exit_price REAL,
                signal_diff_percent REAL,
                created_ts_ms INTEGER NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_paper_trades_symbol_time
                ON paper_trades(symbol, created_ts_ms);
            """
        )
        await self._migrate_schema()

    async def _migrate_schema(self) -> None:
        connection = self._connection()
        cursor = await connection.execute("PRAGMA table_info(paper_trades)")
        columns = {row[1] for row in await cursor.fetchall()}
        migrations = {
            "fee_rate": "fee_rate REAL NOT NULL DEFAULT 0",
            "fee_usdt": "fee_usdt REAL NOT NULL DEFAULT 0",
            "total_fee_usdt": "total_fee_usdt REAL NOT NULL DEFAULT 0",
            "gross_pnl_usdt": "gross_pnl_usdt REAL",
        }
        for column, ddl in migrations.items():
            if column not in columns:
                await connection.execute(f"ALTER TABLE paper_trades ADD COLUMN {ddl}")

    def _connection(self) -> aiosqlite.Connection:
        if self.connection is None:
            raise RuntimeError("SQLiteStorage is not open")
        return self.connection
