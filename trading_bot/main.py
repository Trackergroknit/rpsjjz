# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import argparse
import asyncio
import json
import signal
from contextlib import suppress
from pathlib import Path

from loguru import logger

from trading_bot.core.config import AppConfig, load_config
from trading_bot.core.logger import configure_logger
from trading_bot.core.models import BookUpdate, ExchangeName, Mode, PaperTrade, Side, TradeSignal
from trading_bot.dashboard.server import DashboardServer
from trading_bot.dashboard.state import DashboardState
from trading_bot.engine.live_signal_trader import LiveSignalTrader
from trading_bot.engine.position_manager import PositionManager
from trading_bot.engine.signal_engine import SignalEngine
from trading_bot.engine.spread_engine import SpreadEngine
from trading_bot.exchanges.bingx_ws import BingXDepthClient
from trading_bot.exchanges.binance_ws import BinanceDepthClient
from trading_bot.exchanges.mexc_web_executor import MexcWebTokenExecutor
from trading_bot.exchanges.mexc_ws import MexcDepthClient
from trading_bot.storage.db import SQLiteStorage
from trading_bot.storage.recorder import TickRecorder
from trading_bot.telegram.notifier import TelegramNotifier


class PhaseNotImplemented(RuntimeError):
    pass


async def run_app(
    config: AppConfig,
    duration_seconds: float | None = None,
    config_path: str | Path | None = None,
) -> dict[str, dict[str, float | int | None]]:
    _validate_runtime_mode(config)

    configure_logger(config.logging)
    stop_event = asyncio.Event()
    _install_signal_handlers(stop_event)

    notifier = TelegramNotifier(config.telegram)
    await notifier.start()
    await notifier.send(f"bot started in {config.mode.value} mode")

    storage = SQLiteStorage(config.storage.sqlite_path)
    await storage.open()

    recorder = TickRecorder(
        storage=storage,
        flush_batch_size=config.storage.flush_batch_size,
        flush_interval_ms=config.storage.flush_interval_ms,
        queue_maxsize=config.market_data.queue_maxsize,
    )
    if config.storage.record_ticks:
        await recorder.start()

    tick_queue: asyncio.Queue[BookUpdate] = asyncio.Queue(maxsize=config.market_data.queue_maxsize)
    spread_engine = SpreadEngine(
        max_data_delay_ms=config.filters.max_data_delay_ms,
        target_exchange=config.target_exchange,
    )
    signal_engine = SignalEngine(
        {
            symbol: (symbol_config.long_threshold, symbol_config.short_threshold)
            for symbol, symbol_config in config.symbols.items()
        },
        target_exchange=config.target_exchange,
        min_signal_hold_ms=config.filters.min_signal_hold_ms,
        min_signal_updates=config.filters.min_signal_updates,
        signal_cooldown_ms=config.filters.signal_cooldown_ms,
        signal_hysteresis_percent=config.filters.signal_hysteresis_percent,
        min_diff_change_percent=config.filters.min_diff_change_percent,
        max_signal_flips_per_window=config.filters.max_signal_flips_per_window,
        signal_flip_window_ms=config.filters.signal_flip_window_ms,
        min_binance_move_percent=config.filters.min_binance_move_percent,
        binance_move_window_ms=config.filters.binance_move_window_ms,
        min_orderbook_imbalance_ratio=config.filters.min_orderbook_imbalance_ratio,
    )
    position_manager = PositionManager(
        margin_usdt=config.paper_trading.margin_usdt,
        leverage=config.paper_trading.leverage,
        fee_rate=config.paper_trading.fee_rate,
        min_expected_net_usdt=config.paper_trading.min_expected_net_usdt,
        min_close_net_usdt=config.paper_trading.min_close_net_usdt,
        take_profit_price_percent=config.paper_trading.take_profit_price_percent,
        stop_loss_price_percent=config.paper_trading.stop_loss_price_percent,
        min_reentry_price_move_percent=config.paper_trading.min_reentry_price_move_percent,
        close_on_no_signal=config.paper_trading.close_on_no_signal,
    )
    dashboard_state = DashboardState(
        symbols=config.symbol_list,
        poll_interval_ms=config.dashboard.poll_interval_ms,
        target_exchange=config.target_exchange,
    )
    dashboard_state.update_paper_trading(
        positions=position_manager.positions,
        trades=[],
        summary=position_manager.summary(),
    )

    async def notify(message: str) -> None:
        await notifier.send(message)

    live_trader = _build_live_trader(config, notify)
    dashboard_state.update_live_trading(live_trader.dashboard_payload() if live_trader is not None else None)

    dashboard_server: DashboardServer | None = None
    if config.dashboard.enabled:
        dashboard_server = DashboardServer(
            config=config.dashboard,
            state=dashboard_state,
            trading_control=live_trader,
            config_path=config_path,
        )
        await dashboard_server.start()

    if live_trader is not None:
        await live_trader.start()
        dashboard_state.update_live_trading(live_trader.dashboard_payload())

    clients = [
        BinanceDepthClient(
            symbols=config.symbol_list,
            market_data_config=config.market_data,
            output_queue=tick_queue,
            notify=notify,
        ),
        _build_target_client(config, tick_queue, notify),
    ]

    tasks: list[asyncio.Task[None]] = [
        asyncio.create_task(client.run(stop_event), name=f"{client.exchange.value}-ws")
        for client in clients
    ]
    tasks.append(
        asyncio.create_task(
            _consume_ticks(
                tick_queue,
                recorder,
                storage,
                spread_engine,
                signal_engine,
                position_manager,
                dashboard_state,
                config.storage.record_ticks,
                config.mode == Mode.PAPER and config.paper_trading.enabled,
                live_trader,
                config.target_exchange,
            ),
            name="tick-consumer",
        )
    )
    tasks.append(asyncio.create_task(_log_metrics(spread_engine, stop_event), name="metrics"))
    if live_trader is not None:
        tasks.append(
            asyncio.create_task(
                _refresh_live_account(live_trader, dashboard_state, stop_event),
                name="live-account-refresh",
            )
        )
    if duration_seconds is not None:
        tasks.append(asyncio.create_task(_stop_after(duration_seconds, stop_event), name="duration-stop"))

    logger.info(
        "phase1 market-data collector started mode={} target={} symbols={}",
        config.mode.value,
        config.target_exchange.value,
        ",".join(config.symbol_list),
    )
    if live_trader is not None:
        logger.warning(
            "LIVE TRADING ENABLED target={} backend={} symbols={}",
            config.target_exchange.value,
            config.live_trading.backend,
            ",".join(config.symbol_list),
        )
    if config.target_exchange == ExchangeName.MEXC:
        logger.info(
            "mexc credentials configured official={} web_token={}",
            config.mexc_credentials.official_configured,
            config.mexc_credentials.web_configured,
        )

    try:
        await stop_event.wait()
    finally:
        logger.info("shutdown requested")
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        await recorder.stop()
        if live_trader is not None:
            await live_trader.close()
        await storage.close()
        if dashboard_server is not None:
            await dashboard_server.stop()
        await notifier.send("bot stopped")
        await notifier.close()

    summary = spread_engine.summary()
    logger.info("final metrics {}", json.dumps(summary, sort_keys=True))
    return summary


async def _consume_ticks(
    tick_queue: asyncio.Queue[BookUpdate],
    recorder: TickRecorder,
    storage: SQLiteStorage,
    spread_engine: SpreadEngine,
    signal_engine: SignalEngine,
    position_manager: PositionManager,
    dashboard_state: DashboardState,
    record_ticks: bool,
    paper_trading_enabled: bool,
    live_trader: LiveSignalTrader | None,
    target_exchange: ExchangeName,
) -> None:
    logged_signal_sides: dict[str, Side] = {}
    while True:
        update = await tick_queue.get()
        if record_ticks:
            await recorder.record(update)
        dashboard_state.update_book(update)
        snapshot = spread_engine.on_book_update(update)
        signal = signal_engine.on_spread_snapshot(snapshot) if snapshot is not None else None
        target_book = spread_engine.latest.get(update.symbol, {}).get(target_exchange)

        paper_trades: list[PaperTrade] = []
        if live_trader is not None and update.exchange == target_exchange:
            await live_trader.on_book_update(update)
            dashboard_state.update_live_trading(live_trader.dashboard_payload())

        if paper_trading_enabled and update.exchange == target_exchange:
            paper_trades.extend(position_manager.on_book_update(update))

        if paper_trading_enabled:
            if signal is not None:
                paper_trades.extend(position_manager.on_signal(signal, target_book))
            elif snapshot is not None:
                paper_trades.extend(position_manager.on_no_signal(update.symbol, target_book))
            if paper_trades:
                await storage.insert_paper_trades(paper_trades)
                for trade in paper_trades:
                    _log_paper_trade(trade)

        if live_trader is not None:
            if signal is not None:
                await live_trader.on_signal(signal, target_book)
            elif snapshot is not None:
                await live_trader.on_no_signal(update.symbol, target_book)
            dashboard_state.update_live_trading(live_trader.dashboard_payload())

        if snapshot is not None:
            dashboard_state.update_snapshot(snapshot, signal)
        dashboard_state.update_summary(spread_engine.summary())
        dashboard_state.update_paper_trading(
            positions=position_manager.positions,
            trades=paper_trades,
            summary=position_manager.summary(),
        )
        _log_tick(
            update,
            spread_engine,
            target_exchange,
            snapshot_diff=snapshot.diff_percent if snapshot else None,
        )
        if signal is not None and logged_signal_sides.get(signal.symbol) != signal.side:
            _log_signal(signal)
            logged_signal_sides[signal.symbol] = signal.side


def _build_target_client(
    config: AppConfig,
    tick_queue: asyncio.Queue[BookUpdate],
    notify,
) -> BingXDepthClient | MexcDepthClient:
    if config.target_exchange == ExchangeName.BINGX:
        bingx_symbol_map = {
            symbol: symbol_config.bingx_symbol or symbol
            for symbol, symbol_config in config.symbols.items()
        }
        return BingXDepthClient(
            symbol_map=bingx_symbol_map,
            market_data_config=config.market_data,
            output_queue=tick_queue,
            notify=notify,
        )
    if config.target_exchange == ExchangeName.MEXC:
        mexc_symbol_map = {
            symbol: symbol_config.mexc_symbol or symbol
            for symbol, symbol_config in config.symbols.items()
        }
        mexc_contract_sizes = {
            symbol: symbol_config.mexc_contract_size
            for symbol, symbol_config in config.symbols.items()
        }
        return MexcDepthClient(
            symbol_map=mexc_symbol_map,
            contract_sizes=mexc_contract_sizes,
            market_data_config=config.market_data,
            output_queue=tick_queue,
            notify=notify,
        )
    raise ValueError(f"unsupported target_exchange: {config.target_exchange}")


def _build_live_trader(config: AppConfig, notify) -> LiveSignalTrader | None:
    if config.mode != Mode.LIVE:
        return None
    if config.target_exchange != ExchangeName.MEXC:
        raise ValueError("live trading currently supports MEXC only")

    symbol_map = {
        symbol: symbol_config.mexc_symbol or symbol
        for symbol, symbol_config in config.symbols.items()
    }
    contract_sizes = {
        symbol: symbol_config.mexc_contract_size
        for symbol, symbol_config in config.symbols.items()
    }
    if config.mexc_credentials.web_token is None:
        raise ValueError("MEXC_WEB_TOKEN is required for mexc_web_token live trading")
    executor = MexcWebTokenExecutor(
        auth_token=config.mexc_credentials.web_token.get_secret_value(),
        symbol_map=symbol_map,
        contract_sizes=contract_sizes,
        base_url=config.live_trading.mexc_futures_base_url,
        open_type=config.live_trading.open_type,
        position_mode=config.live_trading.position_mode,
        min_order_interval_ms=config.live_trading.mexc_min_order_interval_ms,
        rate_limit_retry_delay_ms=config.live_trading.mexc_rate_limit_retry_delay_ms,
    )
    return LiveSignalTrader(
        executor=executor,
        symbol_configs=config.symbols,
        config=config.live_trading,
        target_exchange=config.target_exchange,
        notify=notify,
    )


def _log_tick(
    update: BookUpdate,
    spread_engine: SpreadEngine,
    target_exchange: ExchangeName,
    snapshot_diff: float | None,
) -> None:
    books = spread_engine.latest.get(update.symbol, {})
    binance = books.get(ExchangeName.BINANCE)
    target = books.get(target_exchange)
    logger.debug(
        (
            "tick symbol={} exchange={} target={} "
            "binance_bid={} binance_ask={} target_bid={} target_ask={} "
            "diff_percent={} timestamp_ms={} latency_ms={}"
        ),
        update.symbol,
        update.exchange.value,
        target_exchange.value,
        _fmt_price(binance.bid if binance else None),
        _fmt_price(binance.ask if binance else None),
        _fmt_price(target.bid if target else None),
        _fmt_price(target.ask if target else None),
        f"{snapshot_diff:.6f}" if snapshot_diff is not None else "n/a",
        update.received_ts_ms,
        update.latency_ms if update.latency_ms is not None else "n/a",
    )


def _log_signal(signal: TradeSignal) -> None:
    logger.warning(
        (
            "signal symbol={} target={} side={} diff_percent={:.6f} "
            "threshold_percent={:.6f} binance_mid={} target_mid={} lag_ms={}"
        ),
        signal.symbol,
        signal.target_exchange.value,
        signal.side.value,
        signal.diff_percent,
        signal.threshold_percent,
        _fmt_price(signal.binance_mid),
        _fmt_price(signal.target_mid),
        signal.lag_ms,
    )


def _log_paper_trade(trade: PaperTrade) -> None:
    logger.warning(
        (
            "paper_trade action={} symbol={} side={} price={} qty={:.8f} "
            "margin_usdt={:.2f} leverage={} notional_usdt={:.2f} "
            "fee_usdt={:.6f} total_fee_usdt={:.6f} gross_pnl_usdt={} "
            "net_pnl_usdt={} roi_percent={} reason={}"
        ),
        trade.action.value,
        trade.symbol,
        trade.side.value,
        _fmt_price(trade.price),
        trade.quantity,
        trade.margin_usdt,
        trade.leverage,
        trade.notional_usdt,
        trade.fee_usdt,
        trade.total_fee_usdt,
        f"{trade.gross_pnl_usdt:.6f}" if trade.gross_pnl_usdt is not None else "n/a",
        f"{trade.realized_pnl_usdt:.6f}" if trade.realized_pnl_usdt is not None else "n/a",
        f"{trade.realized_roi_percent:.4f}" if trade.realized_roi_percent is not None else "n/a",
        trade.reason,
    )


async def _log_metrics(spread_engine: SpreadEngine, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=10)
        except TimeoutError:
            logger.info("metrics {}", json.dumps(spread_engine.summary(), sort_keys=True))


async def _refresh_live_account(
    live_trader: LiveSignalTrader,
    dashboard_state: DashboardState,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        try:
            await live_trader.refresh_account()
            dashboard_state.update_live_trading(live_trader.dashboard_payload())
        except Exception as exc:
            logger.warning("live account refresh loop failed: {}", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5)
        except TimeoutError:
            continue


async def _stop_after(duration_seconds: float, stop_event: asyncio.Event) -> None:
    await asyncio.sleep(duration_seconds)
    stop_event.set()


def _fmt_price(value: float | None) -> str:
    return f"{value:.8f}" if value is not None else "n/a"


def _install_signal_handlers(stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)


def _validate_runtime_mode(config: AppConfig) -> None:
    if config.mode == Mode.REPLAY:
        raise PhaseNotImplemented("replay mode is scheduled for a later phase")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 1 lead-lag market-data collector")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).with_name("config.yaml")),
        help="Path to config.yaml",
    )
    parser.add_argument(
        "--duration-seconds",
        type=float,
        default=None,
        help="Optional finite run duration for smoke tests",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    config = load_config(args.config)
    await run_app(config, duration_seconds=args.duration_seconds, config_path=args.config)


if __name__ == "__main__":
    asyncio.run(main())
