# Security Policy

## Reporting a Vulnerability

If you discover a security issue in this project, please report it privately.
Do not open a public GitHub issue for credential leaks or exploitable bugs.

Contact: open a GitHub Security Advisory on the repository, or reach out to the
maintainer via GitHub (`santoridev` / `sssaturX`).

## Secrets and Credentials

This bot can connect to live exchanges. **Never commit real credentials.**

Keep these files local only:

| File | Contains |
|------|----------|
| `trading_bot/.env` | API keys, WEB session tokens, Telegram tokens |
| `trading_bot/config.yaml` | Runtime trading parameters (copied from example) |
| `data/*.sqlite3` | Local tick and trade history |
| `logs/*.log` | Runtime logs (may include balances and order IDs) |
| `exports/*.csv` | Exported trade data |

Safe to commit:

- `trading_bot/.env.example`
- `trading_bot/config.yaml.example`

## Before Pushing to GitHub

Run these checks from the repository root:

```bash
# Ensure .env is ignored and not tracked
git check-ignore -v trading_bot/.env

# Scan tracked files for common secret patterns
git grep -iE '(MEXC_WEB_TOKEN=WEB|MEXC_API_KEY=mx|TELEGRAM_BOT_TOKEN=[0-9])' || echo "OK: no obvious secrets in tracked files"

# Confirm config is the example, not your local copy
git ls-files trading_bot/config.yaml && echo "WARNING: config.yaml is tracked — use config.yaml.example instead" || echo "OK"
```

## If You Accidentally Committed a Secret

1. **Rotate the credential immediately** on the exchange (revoke API key / log out web session).
2. Remove the secret from git history (`git filter-repo` or BFG Repo-Cleaner).
3. Force-push only after confirming the old secret is revoked.

Git history scans in this repo (2026-08-19) did not find committed MEXC keys or WEB tokens,
but always rotate if you are unsure.

## Live Trading Safety

Live mode requires all of these explicitly set in `.env`:

- `TRADING_MODE=live`
- `TRADING_LIVE_ENABLED=true`
- `TRADING_LIVE_CONFIRM=MEXC_REAL_MONEY`

Default repository configuration is **paper trading only**.


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
