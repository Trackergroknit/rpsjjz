# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import asyncio
import hashlib
import json
from decimal import Decimal, ROUND_UP
from typing import Any
from urllib.parse import quote

import aiohttp

from trading_bot.core.models import Side, utc_ms
from trading_bot.engine.execution_engine import ExchangeExecutor, Position


DEFAULT_WEB_HEADERS = {
    "accept": "*/*",
    "accept-language": "en-US,en;q=0.9,ru;q=0.8",
    "cache-control": "no-cache",
    "content-type": "application/json",
    "dnt": "1",
    "language": "English",
    "origin": "https://www.mexc.com",
    "pragma": "no-cache",
    "referer": "https://www.mexc.com/",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/136.0.0.0 Safari/537.36"
    ),
    "x-language": "en-US",
}


class MexcWebTokenError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class MexcWebTokenClient:
    """MEXC futures web-session REST client.

    This mirrors oboshto/mexc-futures-sdk's browser-token flow:
    authorization: WEB..., x-mxc-nonce, and x-mxc-sign for POST bodies.
    """

    def __init__(
        self,
        *,
        auth_token: str,
        base_url: str = "https://futures.mexc.com/api/v1",
        timeout_seconds: float = 10.0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.auth_token = auth_token
        self.base_url = base_url.rstrip("/")
        self.timeout = aiohttp.ClientTimeout(total=timeout_seconds)
        self.headers = {**DEFAULT_WEB_HEADERS, **(headers or {})}
        self._session: aiohttp.ClientSession | None = None

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def get_contract_detail(self, symbol: str) -> dict[str, Any]:
        response = await self._request("GET", "/contract/detail", params={"symbol": symbol}, private=False)
        data = response.get("data")
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("symbol") == symbol:
                    return item
            raise MexcWebTokenError(f"MEXC contract detail not found for {symbol}")
        if isinstance(data, dict):
            return data
        raise MexcWebTokenError(f"MEXC contract detail returned invalid data for {symbol}")

    async def get_open_positions(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params = {"symbol": symbol} if symbol else None
        response = await self._request("GET", "/private/position/open_positions", params=params)
        data = response.get("data")
        if data is None:
            return []
        if not isinstance(data, list):
            raise MexcWebTokenError("MEXC open positions response was not a list")
        return [item for item in data if isinstance(item, dict)]

    async def get_usdt_asset(self) -> dict[str, Any]:
        response = await self._request("GET", "/private/account/asset/USDT")
        data = response.get("data")
        if not isinstance(data, dict):
            raise MexcWebTokenError("MEXC USDT asset response was not an object")
        return data

    async def submit_order(self, payload: dict[str, Any]) -> str:
        response = await self._request("POST", "/private/order/submit", json_body=payload)
        order_id = response.get("data")
        if order_id is None:
            raise MexcWebTokenError("MEXC order response did not include order id")
        return str(order_id)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        private: bool = True,
    ) -> dict[str, Any]:
        method = method.upper()
        params = {key: value for key, value in (params or {}).items() if value is not None}
        body_text = _json_body(json_body) if json_body is not None else None
        query = _request_param_string(params) if params else ""
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{query}"

        headers = dict(self.headers)
        if private:
            headers["authorization"] = self.auth_token
        if private and method == "POST" and body_text is not None:
            signature = _mexc_web_signature(self.auth_token, body_text)
            headers["x-mxc-nonce"] = signature["time"]
            headers["x-mxc-sign"] = signature["sign"]

        session = self._get_session()
        async with session.request(
            method,
            url,
            data=body_text,
            headers=headers,
            timeout=self.timeout,
        ) as response:
            text = await response.text()
            try:
                payload = json.loads(text) if text else {}
            except json.JSONDecodeError as exc:
                raise MexcWebTokenError(f"MEXC returned non-JSON response: HTTP {response.status}") from exc

            if response.status >= 400:
                message = payload.get("message") if isinstance(payload, dict) else None
                raise MexcWebTokenError(
                    f"MEXC HTTP {response.status}: {message or 'request failed'}",
                    http_status=response.status,
                )
            if not isinstance(payload, dict):
                raise MexcWebTokenError("MEXC returned invalid response payload")
            if payload.get("success") is False:
                code = payload.get("code")
                message = payload.get("message") or "request failed"
                raise MexcWebTokenError(f"MEXC error {code}: {message}", code=_optional_int(code))
            return payload

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session


class MexcWebTokenExecutor(ExchangeExecutor):
    def __init__(
        self,
        *,
        auth_token: str,
        symbol_map: dict[str, str],
        contract_sizes: dict[str, float],
        base_url: str = "https://futures.mexc.com/api/v1",
        open_type: str = "isolated",
        position_mode: str = "exchange_default",
        volume_unit: float = 1.0,
        min_volume: float = 1.0,
        min_order_interval_ms: int = 750,
        rate_limit_retry_delay_ms: int = 1000,
        client: MexcWebTokenClient | None = None,
    ) -> None:
        self.symbol_map = symbol_map
        self.contract_sizes = contract_sizes
        self.open_type = _open_type_value(open_type)
        self.position_mode = _position_mode_value(position_mode)
        self.volume_unit = Decimal(str(volume_unit))
        self.min_volume = Decimal(str(min_volume))
        self.min_order_interval_ms = max(0, int(min_order_interval_ms))
        self.rate_limit_retry_delay_ms = max(0, int(rate_limit_retry_delay_ms))
        self._last_order_submit_ts_ms = 0
        self._order_lock = asyncio.Lock()
        self.client = client or MexcWebTokenClient(auth_token=auth_token, base_url=base_url)

    async def close(self) -> None:
        await self.client.close()

    async def open_long(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        return await self._open(
            symbol=symbol,
            side=Side.LONG,
            size_usdt=size_usdt,
            leverage=leverage,
            price=price,
            stop_loss_price=stop_loss_price,
        )

    async def open_short(
        self,
        symbol: str,
        size_usdt: float,
        leverage: int,
        *,
        price: float | None = None,
        stop_loss_price: float | None = None,
    ) -> str:
        return await self._open(
            symbol=symbol,
            side=Side.SHORT,
            size_usdt=size_usdt,
            leverage=leverage,
            price=price,
            stop_loss_price=stop_loss_price,
        )

    async def close_position(self, symbol: str, reason: str, *, price: float | None = None) -> str:
        position = await self.get_position(symbol)
        if position is None:
            raise MexcWebTokenError(f"cannot close {symbol}: no open MEXC position")
        if price is None:
            price = position.entry_price

        payload = _strip_none(
            {
                "symbol": self._remote_symbol(symbol),
                "price": _json_decimal(price),
                "vol": _json_decimal(position.size),
                "side": 4 if position.side == Side.LONG else 2,
                "type": 5,
                "openType": self.open_type,
                "positionId": position.position_id,
                "externalOid": _external_oid("c"),
                "positionMode": self.position_mode,
            }
        )
        return await self._submit_order(payload)

    async def get_position(self, symbol: str) -> Position | None:
        remote_symbol = self._remote_symbol(symbol)
        positions = [
            position
            for position in await self.client.get_open_positions(remote_symbol)
            if position.get("symbol") == remote_symbol and float(position.get("holdVol") or 0) > 0
        ]
        if not positions:
            return None
        if len(positions) > 1:
            raise MexcWebTokenError(f"multiple open MEXC positions found for {remote_symbol}")

        position = positions[0]
        position_type = int(position.get("positionType") or 0)
        if position_type not in {1, 2}:
            raise MexcWebTokenError(f"unknown MEXC position type for {remote_symbol}: {position_type}")
        entry_price = float(position.get("openAvgPrice") or position.get("holdAvgPrice") or 0)
        if entry_price <= 0:
            raise MexcWebTokenError(f"MEXC position for {remote_symbol} has no entry price")
        return Position(
            symbol=symbol,
            side=Side.LONG if position_type == 1 else Side.SHORT,
            size=float(position.get("holdVol") or 0),
            entry_price=entry_price,
            position_id=_optional_int(position.get("positionId")),
            leverage=_optional_int(position.get("leverage")),
        )

    async def get_balance(self) -> float:
        summary = await self.get_account_summary()
        return summary.get("available_balance_usdt") or 0.0

    async def get_account_summary(self) -> dict[str, float | str | None]:
        asset = await self.client.get_usdt_asset()
        cash_balance = _optional_float(asset.get("cashBalance"))
        unrealized_pnl = _optional_float(asset.get("unrealized"))
        total_equity = _first_float(
            asset,
            "equity",
            "totalEquity",
            "totalBalance",
            "balance",
        )
        if total_equity is None and cash_balance is not None:
            total_equity = cash_balance + (unrealized_pnl or 0.0)
        return {
            "currency": str(asset.get("currency") or "USDT"),
            "total_equity_usdt": total_equity,
            "available_balance_usdt": _optional_float(asset.get("availableBalance")),
            "cash_balance_usdt": cash_balance,
            "position_margin_usdt": _optional_float(asset.get("positionMargin")),
            "frozen_balance_usdt": _optional_float(asset.get("frozenBalance")),
            "unrealized_pnl_usdt": unrealized_pnl,
            "bonus_usdt": _optional_float(asset.get("bonus")),
        }

    async def _open(
        self,
        *,
        symbol: str,
        side: Side,
        size_usdt: float,
        leverage: int,
        price: float | None,
        stop_loss_price: float | None,
    ) -> str:
        if price is None or price <= 0:
            raise MexcWebTokenError("MEXC live order requires a positive reference price")
        volume = self._notional_to_volume(symbol, size_usdt, price)
        payload = _strip_none(
            {
                "symbol": self._remote_symbol(symbol),
                "price": _json_decimal(price),
                "vol": _json_decimal(volume),
                "leverage": leverage,
                "side": 1 if side == Side.LONG else 3,
                "type": 5,
                "openType": self.open_type,
                "externalOid": _external_oid("l" if side == Side.LONG else "s"),
                "positionMode": self.position_mode,
                "stopLossPrice": _json_decimal(stop_loss_price) if stop_loss_price is not None else None,
            }
        )
        return await self._submit_order(payload)

    async def _submit_order(self, payload: dict[str, Any]) -> str:
        async with self._order_lock:
            try:
                return await self._submit_order_once(payload)
            except MexcWebTokenError as exc:
                if not _is_rate_limit_error(exc):
                    raise
                if self.rate_limit_retry_delay_ms > 0:
                    await asyncio.sleep(self.rate_limit_retry_delay_ms / 1000)
                return await self._submit_order_once(payload)

    async def _submit_order_once(self, payload: dict[str, Any]) -> str:
        wait_ms = self._last_order_submit_ts_ms + self.min_order_interval_ms - utc_ms()
        if wait_ms > 0:
            await asyncio.sleep(wait_ms / 1000)
        try:
            return await self.client.submit_order(payload)
        finally:
            self._last_order_submit_ts_ms = utc_ms()

    def _notional_to_volume(self, symbol: str, size_usdt: float, price: float) -> Decimal:
        contract_size = Decimal(str(self.contract_sizes.get(symbol, 1.0)))
        raw_volume = Decimal(str(size_usdt)) / (Decimal(str(price)) * contract_size)
        steps = (raw_volume / self.volume_unit).to_integral_value(rounding=ROUND_UP)
        volume = steps * self.volume_unit
        if volume < self.min_volume:
            raise MexcWebTokenError(
                f"MEXC order volume for {symbol} is below minimum: "
                f"raw={raw_volume.normalize()} min={self.min_volume.normalize()}"
            )
        return volume

    def _remote_symbol(self, symbol: str) -> str:
        try:
            return self.symbol_map[symbol]
        except KeyError as exc:
            raise MexcWebTokenError(f"no MEXC symbol mapping for {symbol}") from exc


def _mexc_web_signature(auth_token: str, body_text: str) -> dict[str, str]:
    now = str(utc_ms())
    g = hashlib.md5(f"{auth_token}{now}".encode("utf-8")).hexdigest()[7:]
    sign = hashlib.md5(f"{now}{body_text}{g}".encode("utf-8")).hexdigest()
    return {"time": now, "sign": sign}


def _request_param_string(params: dict[str, Any]) -> str:
    return "&".join(
        f"{quote(str(key), safe='')}={quote(str(value), safe='')}"
        for key, value in sorted(params.items())
        if value is not None
    )


def _json_body(body: dict[str, Any]) -> str:
    return json.dumps(_strip_none(body), separators=(",", ":"), ensure_ascii=True)


def _strip_none(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if value is not None}


def _open_type_value(value: str) -> int:
    if value == "isolated":
        return 1
    if value == "cross":
        return 2
    raise ValueError(f"unsupported MEXC open_type: {value}")


def _position_mode_value(value: str) -> int | None:
    if value == "exchange_default":
        return None
    if value == "hedge":
        return 1
    if value == "one_way":
        return 2
    raise ValueError(f"unsupported MEXC position_mode: {value}")


def _external_oid(prefix: str) -> str:
    return f"hft-{prefix}-{utc_ms() % 10_000_000_000}"


def _is_rate_limit_error(exc: MexcWebTokenError) -> bool:
    text = str(exc).lower()
    return exc.code in {429, 510} or exc.http_status == 429 or "too frequent" in text or "rate limit" in text


def _json_decimal(value: float | Decimal) -> int | float:
    decimal = value if isinstance(value, Decimal) else Decimal(str(value))
    if decimal == decimal.to_integral_value():
        return int(decimal)
    return float(decimal)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_float(payload: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _optional_float(payload.get(key))
        if value is not None:
            return value
    return None
