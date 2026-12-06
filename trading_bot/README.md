# Binance -> Target Lead-Lag Futures Bot

Binance Futures to target-exchange lead-lag system.

The default profile collects `SKHYNIXUSDT` orderbook data, treats Binance as the lead book, compares it with MEXC, and publishes `long`/`short` signals for MEXC when the mid prices differ. The default mode is paper trading; live MEXC futures execution must be armed explicitly.

## Current Phase

Implemented:

- Binance USD-M Futures partial depth WebSocket collector.
- BingX swap market depth WebSocket collector.
- MEXC contract depth WebSocket collector.
- Async reconnect loop with stale stream detection.
- Local top-of-book/depth state per symbol and exchange.
- Read-only spread, lag, and latency calculation.
- Read-only Binance-to-target signal generation.
- Instant paper trading simulator for the strategy.
- Basic local dashboard served by the Python app.
- SQLite tick storage with batched async writes.
- Telegram notification adapter for lifecycle and disconnect events.
- MEXC live futures execution through a WEB-token backend modelled after `oboshto/mexc-futures-sdk`.
- Tests for config loading, parsers, spread math, signals, and SQLite persistence.

Not implemented yet:

- Replay mode.

## Exchange Sources

- Binance USD-M Futures WebSocket connection and partial book depth stream docs: `https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Connect` and `https://developers.binance.com/docs/derivatives/usds-margined-futures/websocket-market-streams/Partial-Book-Depth-Streams`
- BingX swap V2 WebSocket docs: `https://bingx-api.github.io/docs/#/en-us/swapV2/socket/market.html`

## Install

Use Python 3.11+.

```bash
cd trading_bot
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
cp config.yaml.example config.yaml
```

## Run Phase 1

From the repository root:

```bash
python -m trading_bot.main
```

Then open:

```text
http://127.0.0.1:8080
```

For a finite smoke run:

```bash
python -m trading_bot.main --duration-seconds 30
```

Default mode is `paper`. `live` is available only for MEXC and only when all live-safety switches are set. `replay` is intentionally rejected by the runner.

## Configuration

Copy `trading_bot/config.yaml.example` to `trading_bot/config.yaml` and edit locally.
Do not commit `config.yaml` — it is gitignored.

The default target exchange is:

- `mexc`

The default symbol is:

- `SKHYNIXUSDT`

MEXC exposes this stock contract as API symbol `SKHYNIXSTOCK_USDT`, even though
the display name is `SKHYNIX_USDT`, so the default config maps local
`SKHYNIXUSDT` to `SKHYNIXSTOCK_USDT`.

Signal direction:

- Binance mid > target mid: `long` signal on the target exchange.
- Binance mid < target mid: `short` signal on the target exchange.
- Equal mids: no signal.
- Default signal thresholds are `0.015%` per side, with an additional
  `0.003%` diff buffer, `200ms` / 3-update confirmation, a `10s` signal
  cooldown, and at most 3 signal flips per minute. Signals also require
  Binance to move at least `0.01%` over `500ms` and the Binance book to show a
  `1.05x` bid/ask imbalance in the signal direction. This keeps the bot out of
  the near-zero dead zone and favors stronger lead-book moves.

Paper trading defaults:

- `margin_usdt: 24`
- `leverage: 50`
- position notional: `1200 USDT`
- `fee_rate: 0` (fees are ignored in current mock mode)
- `min_expected_net_usdt: 0` (block entries with negative expected net)
- `min_close_net_usdt: 0` (block flips while the current close is negative net)
- `take_profit_price_percent: 0.02` (paper take-profit closes positions locally)
- `stop_loss_price_percent: 0.01` (paper stop-loss is attached immediately after opening)
- `min_reentry_price_move_percent: 0.02` (block entries too close to the last entry price)
- Notional per position: about `2500 USDT` target exposure.
- Approximate round-trip fees: `0 USDT` in current mock mode.
- Long opens at target best ask and closes at target best bid.
- Short opens at target best bid and closes at target best ask.
- Confirmed opposite signal closes the current paper position and opens the opposite side when re-entry filters pass.
- Dashboard PnL is shown net of paper fees; gross PnL is stored with each close trade.

Paper trades are stored in the `paper_trades` SQLite table and shown in the dashboard trade log.

## Live MEXC Futures

Live execution uses the browser-session WEB-token approach from `oboshto/mexc-futures-sdk`: REST calls go to `https://futures.mexc.com/api/v1`, include `authorization: WEB...`, and POST orders include `x-mxc-nonce` plus `x-mxc-sign`. This is an unofficial, reverse-engineered MEXC web endpoint, so tokens can expire and behavior can change without notice.

To arm real-money trading, set all of these in `trading_bot/.env`:

```bash
TRADING_MODE=live
TRADING_LIVE_ENABLED=true
TRADING_LIVE_CONFIRM=MEXC_REAL_MONEY
TRADING_LIVE_BACKEND=mexc_web_token
MEXC_WEB_TOKEN=WEB...
```

Then run from the repository root:

```bash
python -m trading_bot.main
```

Open the dashboard and use the Live trading Start/Stop controls. The app connects in `stopped` state first; market data and account balance are visible before automatic orders are enabled.

Live orders are market orders on the configured MEXC contract symbol. Position notional comes from each symbol's `max_position_usdt`; leverage comes from each symbol's `leverage`; MEXC contract volume is calculated from `max_position_usdt / (price * mexc_contract_size)`.

## Data

SQLite defaults to:

```text
data/trading_bot.sqlite3
```

The `ticks` table stores:

- exchange
- symbol
- best bid and ask
- top-level sizes
- mid
- spread
- depth notional
- exchange timestamp
- local receive timestamp
- latency
- raw message JSON

## Tests

```bash
pytest
```

The tests do not require live exchange connectivity.

## Safety

The app is fail-closed:

- Default mode is paper.
- Live mode requires `TRADING_MODE=live`, `TRADING_LIVE_ENABLED=true`, and `TRADING_LIVE_CONFIRM=MEXC_REAL_MONEY`.
- API credentials are not required for market data.
- MEXC WEB tokens are read from `.env` as `MEXC_WEB_TOKEN`. They are not logged.
