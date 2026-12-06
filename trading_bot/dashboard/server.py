# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from aiohttp import web
from loguru import logger

from trading_bot.core.config import DashboardConfig
from trading_bot.dashboard.state import DashboardState


LIVE_SETTINGS_KEYS = (
    "balance_stop_usdt",
    "dynamic_balance_stop_enabled",
    "dynamic_balance_stop_drawdown_percent",
    "dynamic_margin_enabled",
    "dynamic_margin_reserve_usdt",
    "auto_reset_enabled",
    "auto_reset_cooldown_ms",
    "loss_burst_enabled",
    "loss_burst_window_ms",
    "loss_burst_min_loss_trades",
    "loss_burst_min_avg_loss_usdt",
    "loss_burst_max_avg_interval_ms",
    "loss_burst_cooldown_ms",
)


class DashboardServer:
    def __init__(
        self,
        *,
        config: DashboardConfig,
        state: DashboardState,
        trading_control: Any = None,
        config_path: str | Path | None = None,
    ) -> None:
        self.config = config
        self.state = state
        self.trading_control = trading_control
        self.config_path = Path(config_path) if config_path is not None else None
        self.runner: web.AppRunner | None = None
        self.site: web.TCPSite | None = None
        self.port = config.port

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_get("/api/state", self._state)
        app.router.add_post("/api/trading/start", self._trading_start)
        app.router.add_post("/api/trading/stop", self._trading_stop)
        app.router.add_post("/api/trading/reset", self._trading_reset)
        app.router.add_post("/api/trading/reset-peak", self._trading_reset_peak)
        app.router.add_post("/api/trading/settings", self._trading_settings)
        app.router.add_get("/health", self._health)

        self.runner = web.AppRunner(app)
        await self.runner.setup()

        last_error: OSError | None = None
        for offset in range(10):
            port = self.config.port + offset
            try:
                self.site = web.TCPSite(self.runner, self.config.host, port)
                await self.site.start()
            except OSError as exc:
                last_error = exc
                continue
            self.port = port
            logger.info("dashboard listening on http://{}:{}", self.config.host, self.port)
            return

        await self.stop()
        raise RuntimeError(f"dashboard port range unavailable: {last_error}")

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None
            self.site = None

    async def _index(self, request: web.Request) -> web.Response:
        return web.Response(text=DASHBOARD_HTML, content_type="text/html")

    async def _state(self, request: web.Request) -> web.Response:
        return web.json_response(self.state.to_dict())

    async def _trading_start(self, request: web.Request) -> web.Response:
        if self.trading_control is None:
            return web.json_response({"ok": False, "error": "live trading is not available"}, status=409)
        try:
            payload = await self.trading_control.start_trading()
        except Exception as exc:
            logger.warning("dashboard start trading failed: {}", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        self.state.update_live_trading(payload)
        return web.json_response({"ok": True, "live_trading": payload})

    async def _trading_stop(self, request: web.Request) -> web.Response:
        if self.trading_control is None:
            return web.json_response({"ok": False, "error": "live trading is not available"}, status=409)
        try:
            payload = await self.trading_control.stop_trading()
        except Exception as exc:
            logger.warning("dashboard stop trading failed: {}", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        self.state.update_live_trading(payload)
        return web.json_response({"ok": True, "live_trading": payload})

    async def _trading_reset(self, request: web.Request) -> web.Response:
        if self.trading_control is None:
            return web.json_response({"ok": False, "error": "live trading is not available"}, status=409)
        reset_disabled = getattr(self.trading_control, "reset_disabled", None)
        if reset_disabled is None:
            return web.json_response({"ok": False, "error": "live trading reset is not available"}, status=409)
        try:
            payload = await reset_disabled()
        except Exception as exc:
            logger.warning("dashboard reset trading failed: {}", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        self.state.update_live_trading(payload)
        return web.json_response({"ok": True, "live_trading": payload})

    async def _trading_reset_peak(self, request: web.Request) -> web.Response:
        if self.trading_control is None:
            return web.json_response({"ok": False, "error": "live trading is not available"}, status=409)
        reset_balance_peak = getattr(self.trading_control, "reset_balance_peak", None)
        if reset_balance_peak is None:
            return web.json_response({"ok": False, "error": "dynamic peak reset is not available"}, status=409)
        try:
            payload = await reset_balance_peak()
        except Exception as exc:
            logger.warning("dashboard reset peak failed: {}", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        self.state.update_live_trading(payload)
        return web.json_response({"ok": True, "live_trading": payload})

    async def _trading_settings(self, request: web.Request) -> web.Response:
        if self.trading_control is None:
            return web.json_response({"ok": False, "error": "live trading is not available"}, status=409)
        update_runtime_settings = getattr(self.trading_control, "update_runtime_settings", None)
        if update_runtime_settings is None:
            return web.json_response({"ok": False, "error": "live trading settings are not available"}, status=409)
        try:
            body = await request.json()
            balance_stop: float | None | object = ...
            if "balance_stop_usdt" in body:
                raw_balance_stop = body["balance_stop_usdt"]
                if raw_balance_stop == "":
                    balance_stop = None
                elif raw_balance_stop is None:
                    balance_stop = None
                else:
                    balance_stop = float(raw_balance_stop)
            cooldown = body.get("auto_reset_cooldown_ms", None)
            if cooldown in ("", None):
                cooldown = None
            else:
                cooldown = int(cooldown)
            dynamic_drawdown = body.get("dynamic_balance_stop_drawdown_percent", None)
            if dynamic_drawdown in ("", None):
                dynamic_drawdown = None
            else:
                dynamic_drawdown = float(dynamic_drawdown)
            dynamic_margin_reserve = body.get("dynamic_margin_reserve_usdt", None)
            if dynamic_margin_reserve in ("", None):
                dynamic_margin_reserve = None
            else:
                dynamic_margin_reserve = float(dynamic_margin_reserve)
            loss_window = body.get("loss_burst_window_ms", None)
            if loss_window in ("", None):
                loss_window = None
            else:
                loss_window = int(loss_window)
            loss_min_trades = body.get("loss_burst_min_loss_trades", None)
            if loss_min_trades in ("", None):
                loss_min_trades = None
            else:
                loss_min_trades = int(loss_min_trades)
            loss_min_avg = body.get("loss_burst_min_avg_loss_usdt", None)
            if loss_min_avg in ("", None):
                loss_min_avg = None
            else:
                loss_min_avg = float(loss_min_avg)
            loss_interval = body.get("loss_burst_max_avg_interval_ms", None)
            if loss_interval in ("", None):
                loss_interval = None
            else:
                loss_interval = int(loss_interval)
            loss_cooldown = body.get("loss_burst_cooldown_ms", None)
            if loss_cooldown in ("", None):
                loss_cooldown = None
            else:
                loss_cooldown = int(loss_cooldown)
            payload = await update_runtime_settings(
                balance_stop_usdt=balance_stop,
                dynamic_balance_stop_enabled=(
                    bool(body["dynamic_balance_stop_enabled"])
                    if "dynamic_balance_stop_enabled" in body
                    else None
                ),
                dynamic_balance_stop_drawdown_percent=dynamic_drawdown,
                dynamic_margin_enabled=(
                    bool(body["dynamic_margin_enabled"])
                    if "dynamic_margin_enabled" in body
                    else None
                ),
                dynamic_margin_reserve_usdt=dynamic_margin_reserve,
                auto_reset_enabled=bool(body["auto_reset_enabled"]) if "auto_reset_enabled" in body else None,
                auto_reset_cooldown_ms=cooldown,
                loss_burst_enabled=bool(body["loss_burst_enabled"]) if "loss_burst_enabled" in body else None,
                loss_burst_window_ms=loss_window,
                loss_burst_min_loss_trades=loss_min_trades,
                loss_burst_min_avg_loss_usdt=loss_min_avg,
                loss_burst_max_avg_interval_ms=loss_interval,
                loss_burst_cooldown_ms=loss_cooldown,
            )
            persisted = False
            if self.config_path is not None:
                _persist_live_trading_settings(self.config_path, payload.get("risk", {}))
                persisted = True
        except Exception as exc:
            logger.warning("dashboard live settings failed: {}", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        self.state.update_live_trading(payload)
        return web.json_response({"ok": True, "persisted": persisted, "live_trading": payload})

    async def _health(self, request: web.Request) -> web.Response:
        return web.json_response({"ok": True})


def _persist_live_trading_settings(config_path: str | Path, risk: dict[str, Any]) -> None:
    path = Path(config_path)
    raw = yaml.safe_load(path.read_text()) or {}
    live_trading = raw.setdefault("live_trading", {})
    for key in LIVE_SETTINGS_KEYS:
        if key in risk:
            live_trading[key] = risk[key]
    path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
    logger.warning("live trading settings persisted config_path={}", path)


DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Binance -> MEXC TSLAUSDT</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0d1011;
      --panel: #171b1d;
      --panel-soft: #1d2325;
      --panel-strong: #222a2c;
      --ink: #eef4f1;
      --muted: #9ba7a4;
      --muted-2: #6f7b78;
      --line: #2a3335;
      --line-strong: #3a4648;
      --bid: #38d39f;
      --bid-soft: rgba(56, 211, 159, 0.18);
      --bid-tint: #102920;
      --ask: #ff6f66;
      --ask-soft: rgba(255, 111, 102, 0.17);
      --ask-tint: #301819;
      --warn: #f1b456;
      --warn-soft: #2d2414;
      --accent: #74c7ec;
      --accent-soft: #142938;
      --on-accent: #07100e;
      --shadow: 0 1px 2px rgba(0, 0, 0, 0.42), 0 16px 34px rgba(0, 0, 0, 0.26);
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      color: var(--ink);
      background: var(--bg);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      font-size: 14px;
      letter-spacing: 0;
      text-rendering: optimizeLegibility;
    }

    main {
      width: min(1360px, calc(100% - 32px));
      margin: 0 auto;
      padding: 20px 0 32px;
    }

    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      margin-bottom: 14px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--line);
    }

    h1 {
      margin: 0;
      font-size: 26px;
      line-height: 1.1;
      font-weight: 760;
    }

    .subline {
      margin-top: 7px;
      color: var(--muted);
      font-size: 13px;
    }

    .status {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      min-height: 32px;
      padding: 7px 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel);
      box-shadow: var(--shadow);
      color: var(--muted);
      white-space: nowrap;
      backdrop-filter: blur(10px);
    }

    .dot {
      width: 9px;
      height: 9px;
      border-radius: 999px;
      background: var(--warn);
      box-shadow: 0 0 0 3px rgba(241, 180, 86, 0.17);
    }

    .dot.live {
      background: var(--bid);
      box-shadow: 0 0 0 3px rgba(56, 211, 159, 0.17);
    }

    .grid {
      display: grid;
      gap: 14px;
    }

    .metrics {
      grid-template-columns: repeat(4, minmax(0, 1fr));
      margin-bottom: 14px;
    }

    .metric,
    .book,
    .signal-panel,
    .history {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel);
      box-shadow: var(--shadow);
      transition: border-color 140ms ease, background-color 140ms ease, box-shadow 140ms ease;
    }

    .metric {
      position: relative;
      min-height: 86px;
      padding: 13px 14px 13px 16px;
      overflow: hidden;
    }

    .metric::before {
      content: "";
      position: absolute;
      inset: 0 auto 0 0;
      width: 3px;
      background: var(--accent);
    }

    .metric:nth-child(1)::before { background: var(--warn); }
    .metric:nth-child(2)::before { background: var(--muted-2); }
    .metric:nth-child(3)::before { background: var(--bid); }
    .metric:nth-child(4)::before { background: var(--ask); }

    .metric:hover,
    .book:hover,
    .history:hover,
    .paper-card:hover {
      border-color: var(--line-strong);
    }

    .label {
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0;
    }

    .value {
      margin-top: 8px;
      font-size: 22px;
      line-height: 1.15;
      font-weight: 760;
      overflow-wrap: anywhere;
    }

    .signal-panel {
      display: grid;
      grid-template-columns: 190px minmax(0, 1fr) 160px;
      align-items: center;
      gap: 12px;
      padding: 12px;
      margin-bottom: 14px;
    }

    .signal-side {
      width: 100%;
      min-height: 74px;
      display: grid;
      place-items: center;
      border-radius: 8px;
      border: 1px solid var(--line);
      color: var(--muted);
      background: var(--panel-strong);
      font-size: 28px;
      font-weight: 800;
      font-variant-numeric: tabular-nums;
    }

    .signal-side.long {
      border-color: rgba(56, 211, 159, 0.48);
      color: var(--on-accent);
      background: var(--bid);
    }

    .signal-side.short {
      border-color: rgba(255, 111, 102, 0.48);
      color: var(--on-accent);
      background: var(--ask);
    }

    .signal-details {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
    }

    .mini {
      min-height: 62px;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel-soft);
      min-width: 0;
      transition: border-color 140ms ease, background-color 140ms ease;
    }

    .mini strong {
      display: block;
      margin-top: 5px;
      font-size: 16px;
      line-height: 1.2;
      color: var(--ink);
      overflow-wrap: anywhere;
    }

    .money-pos { color: var(--bid); }
    .money-neg { color: var(--ask); }
    .money-muted { color: var(--muted); }

    .books {
      grid-template-columns: repeat(2, minmax(0, 1fr));
      align-items: start;
      margin-bottom: 14px;
    }

    .book {
      overflow: hidden;
    }

    .book-head {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      padding: 12px 14px;
      border-bottom: 1px solid var(--line);
      background: var(--panel-soft);
    }

    .book-title {
      font-size: 17px;
      font-weight: 760;
    }

    .book-mid {
      text-align: right;
      color: var(--muted);
    }

    .ladder {
      display: grid;
      grid-template-columns: 1fr;
      gap: 1px;
      padding: 8px 10px 10px;
    }

    .book-columns {
      display: grid;
      grid-template-columns: minmax(96px, 1fr) minmax(78px, 0.8fr) minmax(104px, 0.9fr);
      align-items: center;
      min-height: 26px;
      padding: 0 8px;
      color: var(--muted);
      font-size: 11px;
      text-transform: uppercase;
      font-variant-numeric: tabular-nums;
    }

    .book-columns .qty,
    .book-columns .notional { text-align: right; }

    .row {
      position: relative;
      display: grid;
      grid-template-columns: minmax(96px, 1fr) minmax(78px, 0.8fr) minmax(104px, 0.9fr);
      align-items: center;
      min-height: 28px;
      padding: 0 8px;
      overflow: hidden;
      border-radius: 6px;
      font-variant-numeric: tabular-nums;
      transition: background-color 120ms ease;
    }

    .row:hover { background: var(--panel-soft); }

    .row span {
      position: relative;
      z-index: 1;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .row .bar {
      position: absolute;
      inset: 0 0 0 auto;
      width: var(--w);
      opacity: 1;
      filter: saturate(1.15);
    }

    .row.ask .bar { background: var(--ask-soft); }
    .row.bid .bar { background: var(--bid-soft); }
    .row.ask .price { color: var(--ask); }
    .row.bid .price { color: var(--bid); }
    .row .qty,
    .row .notional { text-align: right; color: var(--muted); }

    .spread-line {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      margin: 4px 8px;
      padding: 8px;
      border-top: 1px solid var(--line);
      border-bottom: 1px solid var(--line);
      background: var(--panel-soft);
      color: var(--muted);
      font-size: 12px;
    }

    .history {
      margin-top: 14px;
      overflow: hidden;
    }

    .paper-panel {
      display: grid;
      grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
      gap: 14px;
      margin-bottom: 14px;
    }

    .live-panel {
      display: grid;
      grid-template-columns: minmax(500px, 0.92fr) minmax(0, 1.08fr);
      align-items: start;
      gap: 14px;
      margin-bottom: 14px;
    }

    .live-stack {
      display: grid;
      gap: 14px;
      min-width: 0;
      align-content: start;
    }

    .live-events-panel {
      margin-top: 0;
    }

    .live-events-panel .history-list {
      min-height: 320px;
      max-height: 430px;
    }

    .paper-card {
      position: relative;
      min-height: 124px;
      padding: 14px 14px 15px 16px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel);
      box-shadow: var(--shadow);
      overflow: hidden;
      transition: border-color 140ms ease, background-color 140ms ease, box-shadow 140ms ease;
    }

    .paper-card::before {
      content: "";
      position: absolute;
      inset: 0 auto 0 0;
      width: 3px;
      background: var(--accent);
    }

    .paper-side {
      margin-top: 9px;
      font-size: 26px;
      line-height: 1.1;
      font-weight: 800;
      font-variant-numeric: tabular-nums;
      overflow-wrap: anywhere;
    }

    .paper-side.long { color: var(--bid); }
    .paper-side.short { color: var(--ask); }

    .paper-side.running { color: var(--bid); }
    .paper-side.stopped,
    .paper-side.paused { color: var(--warn); }
    .paper-side.disabled,
    .paper-side.unavailable { color: var(--ask); }

    .control-row {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 8px;
      margin-top: 12px;
    }

    .trade-button {
      min-height: 36px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel-soft);
      color: var(--ink);
      font: inherit;
      font-weight: 760;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 0;
      padding: 0 10px;
      transition: border-color 140ms ease, background-color 140ms ease, color 140ms ease, opacity 140ms ease;
    }

    .trade-button.start {
      border-color: rgba(56, 211, 159, 0.38);
      background: var(--bid-tint);
      color: var(--bid);
    }

    .trade-button.stop {
      border-color: rgba(255, 111, 102, 0.38);
      background: var(--ask-tint);
      color: var(--ask);
    }

    .trade-button.reset {
      border-color: rgba(241, 180, 86, 0.38);
      background: var(--warn-soft);
      color: var(--warn);
    }

    .trade-button:hover:not(:disabled) {
      border-color: var(--accent);
      background: var(--accent-soft);
      color: var(--ink);
    }

    .trade-button:focus-visible,
    .risk-input:focus-visible {
      outline: 2px solid rgba(116, 199, 236, 0.28);
      outline-offset: 1px;
      border-color: var(--accent);
    }

    .risk-controls {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 8px 10px;
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px solid var(--line);
    }

    .risk-field {
      display: grid;
      gap: 5px;
      min-width: 0;
    }

    .risk-input {
      width: 100%;
      min-height: 36px;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 7px 9px;
      background: var(--panel-soft);
      color: var(--ink);
      font: inherit;
      font-variant-numeric: tabular-nums;
      transition: border-color 140ms ease, background-color 140ms ease;
    }

    .risk-input::placeholder {
      color: var(--muted-2);
    }

    .risk-toggle {
      display: flex;
      align-items: center;
      gap: 8px;
      min-height: 36px;
      padding: 7px 9px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel-soft);
      color: var(--ink);
      font-size: 13px;
      font-weight: 700;
      min-width: 0;
      transition: border-color 140ms ease, background-color 140ms ease, color 140ms ease;
    }

    .risk-toggle:has(input:checked) {
      border-color: rgba(116, 199, 236, 0.42);
      background: var(--accent-soft);
      color: var(--ink);
    }

    .risk-toggle span {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .risk-toggle input {
      width: 16px;
      height: 16px;
      margin: 0;
      accent-color: var(--accent);
    }

    .risk-readout {
      display: grid;
      gap: 4px;
      min-height: 38px;
      padding: 8px 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--panel-strong);
      color: var(--muted);
      font-size: 12px;
      line-height: 1.35;
      overflow-wrap: anywhere;
    }

    #dynamicBalanceStopReadout {
      grid-column: span 2;
    }

    #lossBurstReadout,
    #saveRiskBtn {
      grid-column: 1 / -1;
    }

    #resetPeakBtn {
      grid-column: span 1;
      align-self: end;
      min-height: 38px;
    }

    #saveRiskBtn {
      border-color: rgba(116, 199, 236, 0.42);
      background: var(--accent-soft);
      color: var(--accent);
    }

    .trade-button:disabled {
      cursor: not-allowed;
      opacity: 0.45;
      background: var(--panel);
      color: var(--muted-2);
    }

    .paper-stats {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
      gap: 10px;
      align-content: start;
    }

    .account-stats {
      grid-template-columns: repeat(auto-fit, minmax(138px, 1fr));
    }

    .trade-row {
      display: grid;
      grid-template-columns: 72px 74px minmax(0, 1fr) 88px 112px 88px;
      align-items: center;
      gap: 10px;
      padding: 10px 14px;
      background: var(--panel);
      font-variant-numeric: tabular-nums;
    }

    .action-open { color: var(--accent); font-weight: 760; }
    .action-close { color: var(--muted); font-weight: 760; }

    .history h2 {
      margin: 0;
      padding: 11px 14px;
      border-bottom: 1px solid var(--line);
      background: var(--panel-soft);
      font-size: 15px;
      font-weight: 760;
    }

    .history-list {
      display: grid;
      gap: 1px;
      background: var(--line);
      max-height: 360px;
      overflow: auto;
      scrollbar-color: var(--line-strong) var(--panel-soft);
    }

    .history-list::-webkit-scrollbar {
      width: 10px;
      height: 10px;
    }

    .history-list::-webkit-scrollbar-thumb {
      border: 2px solid var(--panel-soft);
      border-radius: 999px;
      background: var(--line-strong);
    }

    .history-row {
      display: grid;
      grid-template-columns: 82px minmax(0, 1fr) 110px 84px;
      align-items: center;
      gap: 10px;
      padding: 10px 14px;
      background: var(--panel);
      font-variant-numeric: tabular-nums;
    }

    .live-event-row {
      display: grid;
      grid-template-columns: 82px 92px minmax(0, 1fr);
      align-items: center;
      gap: 10px;
      padding: 10px 14px 10px 11px;
      border-left: 3px solid var(--line);
      background: var(--panel);
      font-variant-numeric: tabular-nums;
      transition: background-color 120ms ease;
    }

    .trade-row:hover,
    .history-row:hover,
    .live-event-row:hover {
      background: var(--panel-soft);
    }

    .trade-row span,
    .history-row span,
    .live-event-row span {
      min-width: 0;
      overflow-wrap: anywhere;
    }

    .live-event-row.event-error {
      border-left-color: var(--ask);
      background: rgba(255, 111, 102, 0.04);
    }

    .live-event-row.event-warning {
      border-left-color: var(--warn);
      background: rgba(241, 180, 86, 0.04);
    }

    .live-event-row.event-info { border-left-color: var(--muted-2); }

    .live-event-row .level-error { color: var(--ask); font-weight: 760; }
    .live-event-row .level-warning { color: var(--warn); font-weight: 760; }
    .live-event-row .level-info { color: var(--muted); font-weight: 760; }

    .side-long { color: var(--bid); font-weight: 760; }
    .side-short { color: var(--ask); font-weight: 760; }

    @media (max-width: 900px) {
      main { width: min(100% - 20px, 1360px); padding-top: 14px; }
      header { align-items: flex-start; flex-direction: column; }
      .status { width: 100%; justify-content: center; }
      .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .signal-panel { grid-template-columns: 1fr; }
      .signal-details { grid-template-columns: 1fr; }
      .live-panel { grid-template-columns: 1fr; }
      .paper-panel { grid-template-columns: 1fr; }
      .risk-controls { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      #dynamicBalanceStopReadout,
      #dynamicMarginReadout,
      #resetPeakBtn { grid-column: 1 / -1; }
      .paper-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .books { grid-template-columns: 1fr; }
      .history-row { grid-template-columns: 76px 1fr 96px; }
      .live-event-row { grid-template-columns: 76px 1fr; }
      .live-event-row .event-time { display: none; }
      .trade-row { grid-template-columns: 70px 70px 1fr 90px; }
      .history-list { max-height: 320px; }
      .live-events-panel .history-list { min-height: 220px; }
      .history-row .lag-cell { display: none; }
      .trade-row .fee-cell { display: none; }
      .trade-row .roi-cell { display: none; }
    }

    @media (max-width: 520px) {
      .metrics { grid-template-columns: 1fr; }
      .paper-stats { grid-template-columns: 1fr; }
      .risk-controls { grid-template-columns: 1fr; }
      #dynamicBalanceStopReadout,
      #dynamicMarginReadout,
      #resetPeakBtn { grid-column: 1 / -1; }
      .control-row { grid-template-columns: 1fr; }
      .row { grid-template-columns: minmax(84px, 1fr) minmax(64px, 0.8fr) minmax(84px, 0.8fr); }
      h1 { font-size: 22px; }
      .value { font-size: 20px; }
      .paper-side { font-size: 24px; }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1 id="title">TSLAUSDT Binance -> MEXC</h1>
        <div class="subline" id="subtitle">waiting for market data</div>
      </div>
      <div class="status"><span class="dot" id="statusDot"></span><span id="statusText">connecting</span></div>
    </header>

    <section class="grid metrics">
      <div class="metric"><div class="label">Diff</div><div class="value" id="metricDiff">--</div></div>
      <div class="metric"><div class="label">Lag</div><div class="value" id="metricLag">--</div></div>
      <div class="metric"><div class="label">Binance mid</div><div class="value" id="metricBinance">--</div></div>
      <div class="metric"><div class="label">Target mid</div><div class="value" id="metricTarget">--</div></div>
    </section>

    <section class="signal-panel">
      <div class="signal-side" id="signalSide">WAIT</div>
      <div class="signal-details">
        <div class="mini"><div class="label">Target</div><strong id="signalTarget">MEXC</strong></div>
        <div class="mini"><div class="label">Threshold</div><strong id="signalThreshold">--</strong></div>
        <div class="mini"><div class="label">Updated</div><strong id="signalTime">--</strong></div>
      </div>
      <div class="mini"><div class="label">Ticks</div><strong id="metricTicks">--</strong></div>
    </section>

    <section class="live-panel">
      <div class="paper-card live-card">
        <div class="label">Live trading</div>
        <div class="paper-side stopped" id="liveStatus">STOPPED</div>
        <div class="subline" id="liveBackend">mexc_web_token</div>
        <div class="control-row">
          <button class="trade-button start" id="startTradingBtn" type="button">Start</button>
          <button class="trade-button stop" id="stopTradingBtn" type="button">Stop</button>
          <button class="trade-button reset" id="resetTradingBtn" type="button">Reset</button>
        </div>
        <div class="risk-controls">
          <label class="risk-field">
            <span class="label">Stop below USDT</span>
            <input class="risk-input" id="balanceStopInput" type="number" min="0" step="0.01" placeholder="off">
          </label>
          <label class="risk-toggle">
            <input id="dynamicBalanceStopToggle" type="checkbox">
            <span>Dynamic stop</span>
          </label>
          <label class="risk-field">
            <span class="label">Max drawdown %</span>
            <input class="risk-input" id="dynamicBalanceStopDrawdownInput" type="number" min="0" max="99.9" step="0.1" value="15">
          </label>
          <div class="risk-readout" id="dynamicBalanceStopReadout">Peak -- / effective stop --</div>
          <button class="trade-button reset" id="resetPeakBtn" type="button">Reset peak</button>
          <label class="risk-toggle">
            <input id="dynamicMarginToggle" type="checkbox">
            <span>Dynamic margin</span>
          </label>
          <label class="risk-field">
            <span class="label">Margin reserve USDT</span>
            <input class="risk-input" id="dynamicMarginReserveInput" type="number" min="0" step="0.01" value="6">
          </label>
          <div class="risk-readout" id="dynamicMarginReadout">Margin -- / notional --</div>
          <label class="risk-toggle">
            <input id="autoResetToggle" type="checkbox">
            <span>Auto reset</span>
          </label>
          <label class="risk-field">
            <span class="label">Reset cooldown ms</span>
            <input class="risk-input" id="autoResetCooldownInput" type="number" min="0" step="500" value="5000">
          </label>
          <label class="risk-toggle">
            <input id="lossBurstToggle" type="checkbox">
            <span>Loss burst</span>
          </label>
          <label class="risk-field">
            <span class="label">Burst window ms</span>
            <input class="risk-input" id="lossBurstWindowInput" type="number" min="0" step="1000" value="30000">
          </label>
          <label class="risk-field">
            <span class="label">Min loss trades</span>
            <input class="risk-input" id="lossBurstTradesInput" type="number" min="1" step="1" value="2">
          </label>
          <label class="risk-field">
            <span class="label">Avg loss >= USDT</span>
            <input class="risk-input" id="lossBurstAvgLossInput" type="number" min="0" step="0.01" value="0.5">
          </label>
          <label class="risk-field">
            <span class="label">Max interval ms</span>
            <input class="risk-input" id="lossBurstIntervalInput" type="number" min="0" step="100" value="1500">
          </label>
          <label class="risk-field">
            <span class="label">Burst cooldown ms</span>
            <input class="risk-input" id="lossBurstCooldownInput" type="number" min="0" step="1000" value="30000">
          </label>
          <div class="risk-readout" id="lossBurstReadout">Rolling PnL -- / losses --</div>
          <button class="trade-button" id="saveRiskBtn" type="button">Save</button>
        </div>
      </div>
      <div class="live-stack">
        <div class="paper-stats account-stats">
          <div class="mini"><div class="label">MEXC deposit</div><strong id="mexcDeposit">--</strong></div>
          <div class="mini"><div class="label">Available</div><strong id="mexcAvailable">--</strong></div>
          <div class="mini"><div class="label">Cash</div><strong id="mexcCash">--</strong></div>
          <div class="mini"><div class="label">Margin</div><strong id="mexcMargin">--</strong></div>
          <div class="mini"><div class="label">Unrealized</div><strong id="mexcUnrealized">--</strong></div>
          <div class="mini"><div class="label">Updated</div><strong id="mexcUpdated">--</strong></div>
          <div class="mini"><div class="label">Account</div><strong id="mexcAccountStatus">--</strong></div>
        </div>
        <section class="history live-events-panel">
          <h2>Live events</h2>
          <div class="history-list" id="liveEventList"></div>
        </section>
      </div>
    </section>

    <section class="grid books">
      <div class="book" id="binanceBook"></div>
      <div class="book" id="targetBook"></div>
    </section>

    <section class="paper-panel">
      <div class="paper-card">
        <div class="label">Paper position</div>
        <div class="paper-side" id="paperSide">FLAT</div>
        <div class="subline" id="paperSize">24 USDT margin / 50x / 1200 notional / 0% fee</div>
      </div>
      <div class="paper-stats">
        <div class="mini"><div class="label">Entry</div><strong id="paperEntry">--</strong></div>
        <div class="mini"><div class="label">Mark</div><strong id="paperMark">--</strong></div>
        <div class="mini"><div class="label">Gross now</div><strong id="paperGross">--</strong></div>
        <div class="mini"><div class="label">Est fees</div><strong id="paperEstFees">--</strong></div>
        <div class="mini"><div class="label">Unrealized net</div><strong id="paperUnrealized">--</strong></div>
        <div class="mini"><div class="label">Realized net</div><strong id="paperRealized">--</strong></div>
        <div class="mini"><div class="label">Fees paid</div><strong id="paperFees">--</strong></div>
      </div>
    </section>

    <section class="history">
      <h2>Paper trade log</h2>
      <div class="history-list" id="tradeList"></div>
    </section>

    <section class="history">
      <h2>Signal history</h2>
      <div class="history-list" id="historyList"></div>
    </section>
  </main>

  <script>
    const state = { pollMs: 500, symbol: "TSLAUSDT", targetExchange: "mexc", controlBusy: false };

    function fmt(value, digits = 4) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "--";
      return Number(value).toLocaleString(undefined, {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
      });
    }

    function fmtPct(value) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "--";
      return `${Number(value).toFixed(6)}%`;
    }

    function fmtMs(value) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "--";
      return `${Math.round(Number(value))} ms`;
    }

    function fmtTime(ms) {
      if (!ms) return "--";
      return new Date(ms).toLocaleTimeString();
    }

    function fmtMoney(value) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "--";
      const sign = Number(value) > 0 ? "+" : "";
      return `${sign}${Number(value).toFixed(4)} USDT`;
    }

    function fmtCost(value) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "--";
      return `${Number(value).toFixed(4)} USDT`;
    }

    function esc(value) {
      return String(value ?? "--")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
    }

    function exchangeLabel(value) {
      if (!value) return "Target";
      return String(value).toUpperCase();
    }

    function moneyClass(value) {
      if (value === null || value === undefined || Number.isNaN(Number(value))) return "money-muted";
      if (Number(value) > 0) return "money-pos";
      if (Number(value) < 0) return "money-neg";
      return "money-muted";
    }

    function tradingStatusClass(status) {
      if (status === "running") return "running";
      if (status === "paused") return "paused";
      if (status === "disabled") return "disabled";
      if (status === "unavailable") return "unavailable";
      return "stopped";
    }

    function setText(id, text, className = "") {
      const el = document.getElementById(id);
      el.textContent = text;
      el.className = className;
    }

    function maxNotional(book) {
      const levels = [...(book?.asks || []), ...(book?.bids || [])];
      return levels.reduce((max, level) => Math.max(max, Number(level.notional || 0)), 0) || 1;
    }

    function levelRows(levels, side, maxValue) {
      if (!levels || levels.length === 0) {
        return `<div class="row ${side}"><span class="price">--</span><span class="qty">--</span><span class="notional">--</span></div>`;
      }
      return levels.map((level) => {
        const width = Math.max(4, Math.min(100, Number(level.notional || 0) / maxValue * 100));
        return `
          <div class="row ${side}" style="--w: ${width}%">
            <div class="bar"></div>
            <span class="price">${fmt(level.price, 2)}</span>
            <span class="qty">${fmt(level.quantity, 3)}</span>
            <span class="notional">${fmt(level.notional, 0)}</span>
          </div>
        `;
      }).join("");
    }

    function renderBook(el, title, book) {
      const maxValue = maxNotional(book);
      const asks = [...(book?.asks || [])].reverse();
      const bids = book?.bids || [];
      el.innerHTML = `
        <div class="book-head">
          <div>
            <div class="book-title">${title}</div>
            <div class="label">${book ? fmtMs(book.age_ms) : "offline"}</div>
          </div>
          <div class="book-mid">
            <div class="label">Mid</div>
            <strong>${fmt(book?.mid, 3)}</strong>
          </div>
        </div>
        <div class="ladder">
          <div class="book-columns"><span>Price</span><span class="qty">Qty</span><span class="notional">USDT</span></div>
          ${levelRows(asks, "ask", maxValue)}
          <div class="spread-line"><span>Spread</span><span>${fmt(book?.spread, 3)} / ${fmtPct(book?.spread_percent)}</span></div>
          ${levelRows(bids, "bid", maxValue)}
        </div>
      `;
    }

    function renderHistory(items) {
      const list = document.getElementById("historyList");
      if (!items || items.length === 0) {
        list.innerHTML = `<div class="history-row"><span>--</span><span>no signals</span><span>--</span><span class="lag-cell">--</span></div>`;
        return;
      }
      list.innerHTML = items.slice(0, 12).map((item) => `
        <div class="history-row">
          <span class="side-${item.side}">${item.side.toUpperCase()}</span>
          <span>${fmtPct(item.diff_percent)}</span>
          <span>${fmtTime(item.created_ts_ms)}</span>
          <span class="lag-cell">${fmtMs(item.lag_ms)}</span>
        </div>
      `).join("");
    }

    function renderPaper(payload) {
      const paper = payload.paper_trading || {};
      const position = (paper.positions && paper.positions[state.symbol]) || null;
      const summary = paper.summary || {};
      const sideEl = document.getElementById("paperSide");
      sideEl.className = "paper-side";
      if (position) {
        sideEl.textContent = position.side.toUpperCase();
        sideEl.classList.add(position.side);
        document.getElementById("paperSize").textContent = `${fmt(position.margin_usdt, 2)} USDT margin / ${position.leverage}x / ${fmt(position.notional_usdt, 0)} notional / ${fmtPct(position.fee_rate * 100)} fee each side`;
        setText("paperEntry", fmt(position.entry_price, 3));
        setText("paperMark", `${fmt(position.mark_price, 3)} / TP ${fmt(position.take_profit_price, 3)} / SL ${fmt(position.stop_loss_price, 3)}`);
        setText("paperGross", fmtMoney(position.unrealized_gross_pnl_usdt), moneyClass(position.unrealized_gross_pnl_usdt));
        setText("paperEstFees", fmtCost(position.total_fee_usdt), "money-neg");
        setText("paperUnrealized", `${fmtMoney(position.unrealized_pnl_usdt)} / ${fmtPct(position.unrealized_roi_percent)}`, moneyClass(position.unrealized_pnl_usdt));
      } else {
        sideEl.textContent = "FLAT";
        document.getElementById("paperSize").textContent = `${fmt(summary.margin_usdt, 2)} USDT margin / ${summary.leverage ?? "--"}x / ${fmt(summary.notional_usdt, 0)} notional / ${fmtPct(summary.fee_per_side_percent)} fee each side / TP ${fmtPct(summary.take_profit_price_percent)} / SL ${fmtPct(summary.stop_loss_price_percent)}`;
        if (summary.last_edge_side) {
          setText("paperEntry", `next ${String(summary.last_edge_side).toUpperCase()}`, "money-muted");
          setText("paperMark", `${fmtPct(summary.last_edge_gross_percent)} gross`, "money-muted");
          setText("paperGross", fmtMoney(summary.last_edge_gross_pnl_usdt), moneyClass(summary.last_edge_gross_pnl_usdt));
          setText("paperEstFees", fmtCost(summary.last_edge_fee_usdt), "money-neg");
          const verdict = summary.last_edge_passed ? "allowed" : "blocked";
          setText("paperUnrealized", `${fmtMoney(summary.last_edge_net_pnl_usdt)} / ${verdict}`, moneyClass(summary.last_edge_net_pnl_usdt));
        } else {
          setText("paperEntry", "--", "money-muted");
          setText("paperMark", "--", "money-muted");
          setText("paperGross", "--", "money-muted");
          setText("paperEstFees", "--", "money-muted");
          setText("paperUnrealized", "--", "money-muted");
        }
      }
      setText("paperRealized", fmtMoney(summary.realized_pnl_usdt), moneyClass(summary.realized_pnl_usdt));
      setText("paperFees", fmtCost(summary.total_fees_usdt), "money-neg");
      renderTradeLog(paper.trade_history || []);
    }

    function liveEventDetail(item) {
      const parts = [];
      if (item.symbol) parts.push(item.symbol);
      if (item.side) parts.push(String(item.side).toUpperCase());
      if (item.reason) parts.push(item.reason);
      if (item.price !== undefined && item.price !== null) parts.push(`price ${fmt(item.price, 3)}`);
      if (item.total_usdt !== undefined && item.total_usdt !== null) parts.push(`total ${fmtCost(item.total_usdt)}`);
      if (item.available_usdt !== undefined && item.available_usdt !== null) parts.push(`available ${fmtCost(item.available_usdt)}`);
      if (item.limit_usdt !== undefined && item.limit_usdt !== null) parts.push(`limit ${fmtCost(item.limit_usdt)}`);
      if (item.peak_usdt !== undefined && item.peak_usdt !== null) parts.push(`peak ${fmtCost(item.peak_usdt)}`);
      if (item.dynamic_limit_usdt !== undefined && item.dynamic_limit_usdt !== null) parts.push(`dynamic ${fmtCost(item.dynamic_limit_usdt)}`);
      if (item.notional_usdt !== undefined && item.notional_usdt !== null) parts.push(`notional ${fmtCost(item.notional_usdt)}`);
      if (item.estimated_margin_usdt !== undefined && item.estimated_margin_usdt !== null) parts.push(`margin ${fmtCost(item.estimated_margin_usdt)}`);
      if (item.dynamic_margin !== undefined && item.dynamic_margin !== null) parts.push(`dyn margin ${item.dynamic_margin ? "on" : "off"}`);
      if (item.balance_usdt !== undefined && item.balance_usdt !== null) parts.push(`balance ${fmtCost(item.balance_usdt)}`);
      if (item.reserve_usdt !== undefined && item.reserve_usdt !== null) parts.push(`reserve ${fmtCost(item.reserve_usdt)}`);
      if (item.leverage !== undefined && item.leverage !== null) parts.push(`${item.leverage}x`);
      if (item.pnl_usdt !== undefined && item.pnl_usdt !== null) parts.push(`pnl ${fmtMoney(item.pnl_usdt)}`);
      if (item.rolling_pnl_usdt !== undefined && item.rolling_pnl_usdt !== null) parts.push(`rolling ${fmtMoney(item.rolling_pnl_usdt)}`);
      if (item.avg_loss_usdt !== undefined && item.avg_loss_usdt !== null) parts.push(`avg loss ${fmtCost(item.avg_loss_usdt)}`);
      if (item.consecutive_losses !== undefined && item.consecutive_losses !== null) parts.push(`losses ${item.consecutive_losses}`);
      if (item.paused_until_ms) parts.push(`until ${fmtTime(item.paused_until_ms)}`);
      if (item.detail) parts.push(item.detail);
      if (item.order_id) parts.push(`order ${item.order_id}`);
      return parts.length ? `${item.message}: ${parts.join(" / ")}` : item.message;
    }

    function renderLiveEvents(items) {
      const list = document.getElementById("liveEventList");
      if (!items || items.length === 0) {
        list.innerHTML = `<div class="live-event-row"><span>--</span><span class="event-time">--</span><span>no live events</span></div>`;
        return;
      }
      list.innerHTML = items.slice(0, 20).map((item) => {
        const level = String(item.level || "info");
        const levelClass = level.replace(/[^a-z0-9_-]/gi, "").toLowerCase() || "info";
        return `
          <div class="live-event-row event-${levelClass}">
            <span class="level-${levelClass}">${esc(level.toUpperCase())}</span>
            <span class="event-time">${fmtTime(item.created_ts_ms)}</span>
            <span>${esc(liveEventDetail(item))}</span>
          </div>
        `;
      }).join("");
    }

    function renderRiskControls(risk) {
      const balanceInput = document.getElementById("balanceStopInput");
      const dynamicToggle = document.getElementById("dynamicBalanceStopToggle");
      const dynamicDrawdownInput = document.getElementById("dynamicBalanceStopDrawdownInput");
      const dynamicMarginToggle = document.getElementById("dynamicMarginToggle");
      const dynamicMarginReserveInput = document.getElementById("dynamicMarginReserveInput");
      const autoResetToggle = document.getElementById("autoResetToggle");
      const cooldownInput = document.getElementById("autoResetCooldownInput");
      const lossBurstToggle = document.getElementById("lossBurstToggle");
      const lossBurstWindowInput = document.getElementById("lossBurstWindowInput");
      const lossBurstTradesInput = document.getElementById("lossBurstTradesInput");
      const lossBurstAvgLossInput = document.getElementById("lossBurstAvgLossInput");
      const lossBurstIntervalInput = document.getElementById("lossBurstIntervalInput");
      const lossBurstCooldownInput = document.getElementById("lossBurstCooldownInput");
      if (document.activeElement !== balanceInput) {
        balanceInput.value = risk?.balance_stop_usdt === null || risk?.balance_stop_usdt === undefined ? "" : Number(risk.balance_stop_usdt).toFixed(2);
      }
      if (document.activeElement !== dynamicToggle) {
        dynamicToggle.checked = Boolean(risk?.dynamic_balance_stop_enabled);
      }
      if (document.activeElement !== dynamicDrawdownInput) {
        dynamicDrawdownInput.value = risk?.dynamic_balance_stop_drawdown_percent ?? 15;
      }
      if (document.activeElement !== dynamicMarginToggle) {
        dynamicMarginToggle.checked = Boolean(risk?.dynamic_margin_enabled);
      }
      if (document.activeElement !== dynamicMarginReserveInput) {
        dynamicMarginReserveInput.value = risk?.dynamic_margin_reserve_usdt ?? 6;
      }
      if (document.activeElement !== autoResetToggle) {
        autoResetToggle.checked = Boolean(risk?.auto_reset_enabled);
      }
      if (document.activeElement !== cooldownInput) {
        cooldownInput.value = risk?.auto_reset_cooldown_ms ?? 5000;
      }
      if (document.activeElement !== lossBurstToggle) {
        lossBurstToggle.checked = Boolean(risk?.loss_burst_enabled);
      }
      if (document.activeElement !== lossBurstWindowInput) {
        lossBurstWindowInput.value = risk?.loss_burst_window_ms ?? 30000;
      }
      if (document.activeElement !== lossBurstTradesInput) {
        lossBurstTradesInput.value = risk?.loss_burst_min_loss_trades ?? 2;
      }
      if (document.activeElement !== lossBurstAvgLossInput) {
        lossBurstAvgLossInput.value = risk?.loss_burst_min_avg_loss_usdt ?? 0.5;
      }
      if (document.activeElement !== lossBurstIntervalInput) {
        lossBurstIntervalInput.value = risk?.loss_burst_max_avg_interval_ms ?? 1500;
      }
      if (document.activeElement !== lossBurstCooldownInput) {
        lossBurstCooldownInput.value = risk?.loss_burst_cooldown_ms ?? 30000;
      }
      document.getElementById("dynamicBalanceStopReadout").textContent =
        `Peak ${fmtCost(risk?.balance_peak_usdt)} / dynamic ${fmtCost(risk?.dynamic_balance_stop_usdt)} / effective ${fmtCost(risk?.effective_balance_stop_usdt)}`;
      const sizing = risk?.dynamic_margin_sizing || {};
      const sizingPrefix = sizing.blocked ? "Blocked" : (sizing.active ? "Dynamic" : "Static");
      document.getElementById("dynamicMarginReadout").textContent =
        `${sizingPrefix} / balance ${fmtCost(sizing.balance_usdt)} / reserve ${fmtCost(sizing.reserve_usdt)} / margin ${fmtCost(sizing.margin_usdt)} / notional ${fmtCost(sizing.notional_usdt)} / ${sizing.leverage ?? "--"}x`;
      const stats = risk?.loss_burst_stats || {};
      document.getElementById("lossBurstReadout").textContent =
        `Rolling ${fmtMoney(stats.rolling_pnl_usdt)} / losses ${stats.consecutive_losses ?? 0} / avg loss ${fmtCost(stats.avg_loss_usdt)} / pause ${fmtTime(risk?.loss_burst_last_trigger_ms)}`;
    }

    function renderLiveTrading(payload) {
      const live = payload.live_trading || {};
      const account = live.account || {};
      const status = live.status || "unavailable";
      const statusEl = document.getElementById("liveStatus");
      statusEl.className = `paper-side ${tradingStatusClass(status)}`;
      statusEl.textContent = String(status).toUpperCase();
      document.getElementById("liveBackend").textContent = live.available ? (live.backend || "mexc_web_token") : "not armed";

      setText("mexcDeposit", fmtCost(account.total_equity_usdt), moneyClass(account.total_equity_usdt));
      setText("mexcAvailable", fmtCost(account.available_balance_usdt), moneyClass(account.available_balance_usdt));
      setText("mexcCash", fmtCost(account.cash_balance_usdt), moneyClass(account.cash_balance_usdt));
      setText("mexcMargin", fmtCost(account.position_margin_usdt), "money-muted");
      setText("mexcUnrealized", fmtMoney(account.unrealized_pnl_usdt), moneyClass(account.unrealized_pnl_usdt));
      setText("mexcUpdated", fmtTime(account.updated_ts_ms), "money-muted");
      const execError = live.last_execution_error ? "exec error" : null;
      setText("mexcAccountStatus", live.last_account_error ? "account error" : execError || (live.available ? "ok" : "--"), live.last_account_error || execError ? "money-neg" : "money-muted");

      const startBtn = document.getElementById("startTradingBtn");
      const stopBtn = document.getElementById("stopTradingBtn");
      const resetBtn = document.getElementById("resetTradingBtn");
      const saveRiskBtn = document.getElementById("saveRiskBtn");
      const resetPeakBtn = document.getElementById("resetPeakBtn");
      const available = Boolean(live.available) && !Boolean(live.disabled);
      startBtn.disabled = state.controlBusy || !available || Boolean(live.trading_enabled);
      stopBtn.disabled = state.controlBusy || !available || !Boolean(live.trading_enabled);
      resetBtn.disabled = state.controlBusy || !Boolean(live.available) || (!Boolean(live.disabled) && !live.last_execution_error);
      saveRiskBtn.disabled = state.controlBusy || !Boolean(live.available);
      resetPeakBtn.disabled = state.controlBusy || !Boolean(live.available) || !Boolean(live.risk?.dynamic_balance_stop_enabled);
      renderRiskControls(live.risk || {});
      renderLiveEvents(live.events || []);
    }

    function renderTradeLog(items) {
      const list = document.getElementById("tradeList");
      if (!items || items.length === 0) {
        list.innerHTML = `<div class="trade-row"><span>--</span><span>--</span><span>no trades</span><span class="fee-cell">--</span><span>--</span><span class="roi-cell">--</span></div>`;
        return;
      }
      list.innerHTML = items.slice(0, 14).map((item) => `
        <div class="trade-row">
          <span class="action-${item.action}">${item.action.toUpperCase()}</span>
          <span class="side-${item.side}">${item.side.toUpperCase()}</span>
          <span>${fmt(item.price, 3)} / ${item.reason}</span>
          <span class="fee-cell money-neg">${fmtCost(item.fee_usdt)}</span>
          <span class="${item.action === "close" ? moneyClass(item.realized_pnl_usdt) : ""}">${item.action === "close" ? fmtMoney(item.realized_pnl_usdt) : fmtTime(item.created_ts_ms)}</span>
          <span class="roi-cell">${item.realized_roi_percent === null || item.realized_roi_percent === undefined ? "--" : fmtPct(item.realized_roi_percent)}</span>
        </div>
      `).join("");
    }

    function render(payload) {
      state.pollMs = payload.poll_interval_ms || state.pollMs;
      state.symbol = (payload.symbols && payload.symbols[0]) || state.symbol;
      state.targetExchange = payload.target_exchange || state.targetExchange;

      const books = payload.books[state.symbol] || {};
      const spread = payload.spreads[state.symbol];
      const signal = payload.signals[state.symbol];
      const summary = payload.summary[state.symbol] || {};
      const targetBook = books[state.targetExchange];
      const targetLabel = exchangeLabel(state.targetExchange);
      const targetMid = spread?.target_mid ?? spread?.bingx_mid;
      const live = Boolean(books.binance && targetBook && Math.max(books.binance.age_ms, targetBook.age_ms) < 2500);

      document.getElementById("title").textContent = `${state.symbol} Binance -> ${targetLabel}`;
      document.getElementById("subtitle").textContent = spread ? `last spread ${fmtTime(spread.received_ts_ms)}` : "waiting for market data";
      document.getElementById("statusDot").classList.toggle("live", live);
      document.getElementById("statusText").textContent = live ? "live" : "waiting";

      document.getElementById("metricDiff").textContent = fmtPct(spread?.diff_percent);
      document.getElementById("metricLag").textContent = fmtMs(spread?.lag_ms);
      document.getElementById("metricBinance").textContent = fmt(spread?.binance_mid, 3);
      document.getElementById("metricTarget").textContent = fmt(targetMid, 3);
      document.getElementById("metricTicks").textContent = summary.ticks ?? "--";

      const sideEl = document.getElementById("signalSide");
      sideEl.className = "signal-side";
      if (signal) {
        sideEl.textContent = signal.side.toUpperCase();
        sideEl.classList.add(signal.side);
      } else {
        sideEl.textContent = "WAIT";
      }
      document.getElementById("signalTarget").textContent = signal?.target_exchange ? exchangeLabel(signal.target_exchange) : targetLabel;
      document.getElementById("signalThreshold").textContent = fmtPct(signal?.threshold_percent);
      document.getElementById("signalTime").textContent = fmtTime(signal?.created_ts_ms);

      renderBook(document.getElementById("binanceBook"), "Binance", books.binance);
      renderBook(document.getElementById("targetBook"), targetLabel, targetBook);
      renderLiveTrading(payload);
      renderPaper(payload);
      renderHistory(payload.signal_history);
    }

    async function setTrading(action) {
      state.controlBusy = true;
      document.getElementById("startTradingBtn").disabled = true;
      document.getElementById("stopTradingBtn").disabled = true;
      document.getElementById("resetTradingBtn").disabled = true;
      document.getElementById("saveRiskBtn").disabled = true;
      document.getElementById("resetPeakBtn").disabled = true;
      try {
        const response = await fetch(`/api/trading/${action}`, {
          method: "POST",
          cache: "no-store"
        });
        const payload = await response.json();
        if (!response.ok || !payload.ok) {
          throw new Error(payload.error || "request failed");
        }
        const nextState = await fetch("/api/state", { cache: "no-store" });
        state.controlBusy = false;
        render(await nextState.json());
      } catch (error) {
        setText("mexcAccountStatus", "error", "money-neg");
        state.controlBusy = false;
      } finally {
        state.controlBusy = false;
      }
    }

    async function saveRiskSettings() {
      state.controlBusy = true;
      document.getElementById("startTradingBtn").disabled = true;
      document.getElementById("stopTradingBtn").disabled = true;
      document.getElementById("resetTradingBtn").disabled = true;
      document.getElementById("saveRiskBtn").disabled = true;
      document.getElementById("resetPeakBtn").disabled = true;
      const balanceRaw = document.getElementById("balanceStopInput").value.trim();
      const dynamicDrawdownRaw = document.getElementById("dynamicBalanceStopDrawdownInput").value.trim();
      const dynamicMarginReserveRaw = document.getElementById("dynamicMarginReserveInput").value.trim();
      const cooldownRaw = document.getElementById("autoResetCooldownInput").value.trim();
      const lossWindowRaw = document.getElementById("lossBurstWindowInput").value.trim();
      const lossTradesRaw = document.getElementById("lossBurstTradesInput").value.trim();
      const lossAvgRaw = document.getElementById("lossBurstAvgLossInput").value.trim();
      const lossIntervalRaw = document.getElementById("lossBurstIntervalInput").value.trim();
      const lossCooldownRaw = document.getElementById("lossBurstCooldownInput").value.trim();
      const body = {
        balance_stop_usdt: balanceRaw === "" ? null : Number(balanceRaw),
        dynamic_balance_stop_enabled: document.getElementById("dynamicBalanceStopToggle").checked,
        dynamic_balance_stop_drawdown_percent: dynamicDrawdownRaw === "" ? null : Number(dynamicDrawdownRaw),
        dynamic_margin_enabled: document.getElementById("dynamicMarginToggle").checked,
        dynamic_margin_reserve_usdt: dynamicMarginReserveRaw === "" ? null : Number(dynamicMarginReserveRaw),
        auto_reset_enabled: document.getElementById("autoResetToggle").checked,
        auto_reset_cooldown_ms: cooldownRaw === "" ? null : Number(cooldownRaw),
        loss_burst_enabled: document.getElementById("lossBurstToggle").checked,
        loss_burst_window_ms: lossWindowRaw === "" ? null : Number(lossWindowRaw),
        loss_burst_min_loss_trades: lossTradesRaw === "" ? null : Number(lossTradesRaw),
        loss_burst_min_avg_loss_usdt: lossAvgRaw === "" ? null : Number(lossAvgRaw),
        loss_burst_max_avg_interval_ms: lossIntervalRaw === "" ? null : Number(lossIntervalRaw),
        loss_burst_cooldown_ms: lossCooldownRaw === "" ? null : Number(lossCooldownRaw)
      };
      try {
        const response = await fetch("/api/trading/settings", {
          method: "POST",
          cache: "no-store",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(body)
        });
        const payload = await response.json();
        if (!response.ok || !payload.ok) {
          throw new Error(payload.error || "request failed");
        }
        const nextState = await fetch("/api/state", { cache: "no-store" });
        state.controlBusy = false;
        render(await nextState.json());
        setText("mexcAccountStatus", payload.persisted ? "saved to config" : "saved", "money-muted");
      } catch (error) {
        setText("mexcAccountStatus", "settings error", "money-neg");
        state.controlBusy = false;
      } finally {
        state.controlBusy = false;
      }
    }

    async function resetPeak() {
      state.controlBusy = true;
      document.getElementById("startTradingBtn").disabled = true;
      document.getElementById("stopTradingBtn").disabled = true;
      document.getElementById("resetTradingBtn").disabled = true;
      document.getElementById("saveRiskBtn").disabled = true;
      document.getElementById("resetPeakBtn").disabled = true;
      try {
        const response = await fetch("/api/trading/reset-peak", {
          method: "POST",
          cache: "no-store"
        });
        const payload = await response.json();
        if (!response.ok || !payload.ok) {
          throw new Error(payload.error || "request failed");
        }
        const nextState = await fetch("/api/state", { cache: "no-store" });
        state.controlBusy = false;
        render(await nextState.json());
      } catch (error) {
        setText("mexcAccountStatus", "peak reset error", "money-neg");
        state.controlBusy = false;
      } finally {
        state.controlBusy = false;
      }
    }

    async function refresh() {
      try {
        const response = await fetch("/api/state", { cache: "no-store" });
        render(await response.json());
      } catch (error) {
        document.getElementById("statusDot").classList.remove("live");
        document.getElementById("statusText").textContent = "offline";
      } finally {
        window.setTimeout(refresh, state.pollMs);
      }
    }

    document.getElementById("startTradingBtn").addEventListener("click", () => setTrading("start"));
    document.getElementById("stopTradingBtn").addEventListener("click", () => setTrading("stop"));
    document.getElementById("resetTradingBtn").addEventListener("click", () => setTrading("reset"));
    document.getElementById("saveRiskBtn").addEventListener("click", () => saveRiskSettings());
    document.getElementById("resetPeakBtn").addEventListener("click", () => resetPeak());

    refresh();
  </script>
</body>
</html>
"""
