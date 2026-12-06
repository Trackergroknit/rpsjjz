# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from trading_bot.core.models import LocalOrderBook
from trading_bot.exchanges.bingx_ws import parse_bingx_depth_message
from trading_bot.exchanges.binance_ws import parse_binance_depth_message
from trading_bot.exchanges.mexc_ws import parse_mexc_depth_message


def test_parse_binance_depth_message() -> None:
    books: dict[str, LocalOrderBook] = {}
    message = {
        "stream": "btcusdt@depth5@100ms",
        "data": {
            "e": "depthUpdate",
            "E": 1_700_000_000_000,
            "s": "BTCUSDT",
            "u": 123,
            "b": [["70000.0", "0.2"], ["69999.0", "0.1"]],
            "a": [["70001.0", "0.3"], ["70002.0", "0.4"]],
        },
    }

    update = parse_binance_depth_message(message, books, depth=5)

    assert update is not None
    assert update.symbol == "BTCUSDT"
    assert update.bid == 70000.0
    assert update.ask == 70001.0
    assert update.sequence == 123
    assert update.mid_price == 70000.5


def test_parse_mexc_full_depth_message() -> None:
    books: dict[str, LocalOrderBook] = {}
    message = {
        "channel": "push.depth.full",
        "symbol": "BTC_USDT",
        "ts": 1_700_000_000_000,
        "data": {
            "version": 77,
            "bids": [[69999.5, 5, 2], [69999.0, 3, 1]],
            "asks": [[70000.5, 4, 1], [70001.0, 2, 1]],
        },
    }

    update = parse_mexc_depth_message(message, books, depth=5)

    assert update is not None
    assert update.symbol == "BTCUSDT"
    assert update.bid == 69999.5
    assert update.ask == 70000.5
    assert update.bid_size == 5
    assert update.bids[0].count == 2
    assert update.sequence == 77


def test_parse_mexc_depth_message_uses_symbol_alias() -> None:
    books: dict[str, LocalOrderBook] = {}
    message = {
        "channel": "push.depth.full",
        "symbol": "SKHYNIXSTOCK_USDT",
        "ts": 1_700_000_000_000,
        "data": {
            "version": 77,
            "bids": [[1588.5, 5, 2]],
            "asks": [[1589.5, 4, 1]],
        },
    }

    update = parse_mexc_depth_message(
        message,
        books,
        depth=5,
        symbol_aliases={"SKHYNIXSTOCK_USDT": "SKHYNIXUSDT"},
    )

    assert update is not None
    assert update.symbol == "SKHYNIXUSDT"
    assert "SKHYNIXUSDT" in books


def test_parse_mexc_incremental_depth_message_maintains_book() -> None:
    books: dict[str, LocalOrderBook] = {}
    parse_mexc_depth_message(
        {
            "channel": "push.depth.full",
            "symbol": "SOL_USDT",
            "ts": 1_700_000_000_000,
            "data": {
                "version": 1,
                "bids": [[150.0, 10, 1], [149.9, 10, 1]],
                "asks": [[150.1, 10, 1], [150.2, 10, 1]],
            },
        },
        books,
        depth=5,
    )

    update = parse_mexc_depth_message(
        {
            "channel": "push.depth",
            "symbol": "SOL_USDT",
            "ts": 1_700_000_000_010,
            "data": {
                "version": 2,
                "bids": [[150.05, 6, 1]],
                "asks": [],
            },
        },
        books,
        depth=5,
    )

    assert update is not None
    assert update.bid == 150.05
    assert update.ask == 150.1


def test_parse_bingx_depth_message() -> None:
    books: dict[str, LocalOrderBook] = {}
    message = {
        "code": 0,
        "dataType": "NCCOGOLD2USD-USDT@depth5@500ms",
        "data": {
            "E": 1_700_000_000_000,
            "u": 456,
            "bids": [["2330.10", "3.5"], ["2330.00", "2.0"]],
            "asks": [["2330.20", "4.5"], ["2330.30", "1.5"]],
        },
    }

    update = parse_bingx_depth_message(
        message,
        books,
        depth=5,
        symbol_aliases={"NCCOGOLD2USD-USDT": "XAUUSDT"},
    )

    assert update is not None
    assert update.symbol == "XAUUSDT"
    assert update.bid == 2330.10
    assert update.ask == 2330.20
    assert update.bid_size == 3.5
    assert update.sequence == 456
    assert len(update.bids) == 2
