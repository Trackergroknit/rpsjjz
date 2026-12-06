> 📡 **free trading signals — daily picks** · [open →](https://194-242-56-10.sslip.io/m/gh)

# HFT — Binance → Target Lead-Lag Futures Bot

A cross-exchange lead-lag trading system. Binance USD-M Futures serves as the lead book, while the target exchange (MEXC by default) serves as the lag book. The bot generates `long`/`short` signals when mid prices diverge beyond the configured thresholds.

**Default mode: paper trading.** Live execution requires explicit multi-step arming.

## Repository Layout

```text
.
├── LICENSE                 MIT license
├── SECURITY.md             Secret handling and pre-push checklist
├── pyproject.toml          pytest configuration
├── trading_bot/            Main application
│   ├── .env.example        Copy to .env — never commit .env
│   ├── config.yaml.example Copy to config.yaml — never commit local config
│   ├── main.py             Entry point
│   ├── core/               Config, models, risk
│   ├── engine/             Signal, spread, execution engines
│   ├── exchanges/          WebSocket feeds and MEXC executors
│   ├── dashboard/          Local web UI
│   ├── storage/            SQLite tick recorder
│   ├── telegram/           Optional notifications
│   └── tests/              Unit tests
└── todo.md                 Strategy notes (optional reading)
```

## Quick Start

Requires **Python 3.11+**.

```bash
git clone git@github.com:sssaturX/hft.git
cd hft

python -m venv .venv
source .venv/bin/activate
pip install -r trading_bot/requirements.txt

cp trading_bot/.env.example trading_bot/.env
cp trading_bot/config.yaml.example trading_bot/config.yaml

python -m trading_bot.main
```

Dashboard: [http://127.0.0.1:8080](http://127.0.0.1:8080)

Smoke test (30 seconds):

```bash
python -m trading_bot.main --duration-seconds 30
```

## Configuration

| File | Purpose |
|------|---------|
| `trading_bot/config.yaml` | Symbols, filters, and paper/live settings (local, gitignored) |
| `trading_bot/.env` | Secrets and runtime mode overrides (local, gitignored) |

For full documentation on signal filters, paper trading, and live MEXC arming, see [trading_bot/README.md](trading_bot/README.md).

## Tests

```bash
pytest
```

Live exchange connectivity is not required.

## What NOT to Push

These files are gitignored but may still exist locally — **do not force-add them**:

- `trading_bot/.env` — MEXC API keys, WEB tokens, Telegram tokens
- `trading_bot/config.yaml` — your personal trading parameters
- `logs/`, `data/`, `exports/` — runtime artifacts
- `hft_project_no_db/` — local working copy
- `cross_exchange_paper/` — separate sub-project

Read [SECURITY.md](SECURITY.md) before your first push.

## License

MIT — see [LICENSE](LICENSE).

## Disclaimer

This software is intended for educational and research purposes. Cryptocurrency futures trading carries substantial risk. The MEXC WEB-token execution path relies on unofficial reverse-engineered endpoints. The authors are not responsible for financial losses, exchange bans, or API changes.

---

### 📡 Daily signals

- free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh
- [Get the picks →](https://194-242-56-10.sslip.io/m/gh)
