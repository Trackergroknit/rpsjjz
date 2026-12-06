# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import hashlib

import pytest

from trading_bot.exchanges import mexc_web_executor
from trading_bot.exchanges.mexc_web_executor import MexcWebTokenError, MexcWebTokenExecutor, _json_body, _mexc_web_signature


def test_mexc_web_signature_matches_sdk_formula(monkeypatch) -> None:
    monkeypatch.setattr(mexc_web_executor, "utc_ms", lambda: 1_700_000_000_000)
    body = _json_body({"symbol": "BTC_USDT", "price": 50000, "vol": 1, "side": 1})

    signature = _mexc_web_signature("WEB-token", body)

    g = hashlib.md5("WEB-token1700000000000".encode("utf-8")).hexdigest()[7:]
    expected = hashlib.md5(f"1700000000000{body}{g}".encode("utf-8")).hexdigest()
    assert signature == {"time": "1700000000000", "sign": expected}


@pytest.mark.asyncio
async def test_mexc_web_executor_submits_market_order_payload() -> None:
    client = FakeMexcWebTokenClient()
    executor = MexcWebTokenExecutor(
        auth_token="WEB-token",
        symbol_map={"BTCUSDT": "BTC_USDT"},
        contract_sizes={"BTCUSDT": 0.0001},
        client=client,
    )

    order_id = await executor.open_long("BTCUSDT", 100, 10, price=50_000, stop_loss_price=49_500)

    assert order_id == "order-1"
    assert client.last_payload is not None
    assert client.last_payload["externalOid"].startswith("hft-l-")
    assert client.last_payload == {
        "symbol": "BTC_USDT",
        "price": 50000,
        "vol": 20,
        "leverage": 10,
        "side": 1,
        "type": 5,
        "openType": 1,
        "externalOid": client.last_payload["externalOid"],
        "stopLossPrice": 49500,
    }


@pytest.mark.asyncio
async def test_mexc_web_executor_account_summary_uses_total_equity() -> None:
    client = FakeMexcWebTokenClient()
    executor = MexcWebTokenExecutor(
        auth_token="WEB-token",
        symbol_map={"BTCUSDT": "BTC_USDT"},
        contract_sizes={"BTCUSDT": 0.0001},
        client=client,
    )

    summary = await executor.get_account_summary()

    assert summary["total_equity_usdt"] == 1234.5
    assert summary["available_balance_usdt"] == 1000.0
    assert summary["cash_balance_usdt"] == 1200.0
    assert summary["unrealized_pnl_usdt"] == 34.5


@pytest.mark.asyncio
async def test_mexc_web_executor_rounds_contract_volume_up_to_target_notional() -> None:
    client = FakeMexcWebTokenClient()
    executor = MexcWebTokenExecutor(
        auth_token="WEB-token",
        symbol_map={"SKHYNIXUSDT": "SKHYNIXSTOCK_USDT"},
        contract_sizes={"SKHYNIXUSDT": 0.001},
        client=client,
    )

    await executor.open_short("SKHYNIXUSDT", 500, 50, price=1593.0, stop_loss_price=1594.0)

    assert client.last_payload is not None
    assert client.last_payload["vol"] == 314
    assert client.last_payload["leverage"] == 50
    assert client.last_payload["stopLossPrice"] == 1594


@pytest.mark.asyncio
async def test_mexc_web_executor_retries_rate_limit_once() -> None:
    client = FakeMexcWebTokenClient(rate_limit_once=True)
    executor = MexcWebTokenExecutor(
        auth_token="WEB-token",
        symbol_map={"BTCUSDT": "BTC_USDT"},
        contract_sizes={"BTCUSDT": 0.0001},
        min_order_interval_ms=0,
        rate_limit_retry_delay_ms=0,
        client=client,
    )

    order_id = await executor.open_long("BTCUSDT", 100, 10, price=50_000)

    assert order_id == "order-1"
    assert client.submit_count == 2


class FakeMexcWebTokenClient:
    def __init__(self, *, rate_limit_once: bool = False) -> None:
        self.last_payload: dict | None = None
        self.rate_limit_once = rate_limit_once
        self.submit_count = 0

    async def close(self) -> None:
        return None

    async def submit_order(self, payload: dict) -> str:
        self.submit_count += 1
        if self.rate_limit_once and self.submit_count == 1:
            raise MexcWebTokenError(
                "MEXC error 510: Requests are too frequent, please try again later",
                code=510,
            )
        self.last_payload = payload
        return "order-1"

    async def get_open_positions(self, symbol: str | None = None) -> list[dict]:
        return []

    async def get_usdt_asset(self) -> dict:
        return {
            "currency": "USDT",
            "equity": 1234.5,
            "availableBalance": 1000,
            "cashBalance": 1200,
            "positionMargin": 200,
            "frozenBalance": 10,
            "unrealized": 34.5,
        }
