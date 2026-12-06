# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import os

import aiohttp
from loguru import logger

from trading_bot.core.config import TelegramConfig


class TelegramNotifier:
    def __init__(self, config: TelegramConfig) -> None:
        self.enabled = config.enabled
        self.token = os.getenv("TELEGRAM_BOT_TOKEN")
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID")
        self.session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if not self.enabled:
            return
        if not self.token or not self.chat_id:
            logger.warning("telegram enabled but TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is missing")
            self.enabled = False
            return
        self.session = aiohttp.ClientSession()

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
            self.session = None

    async def send(self, message: str) -> None:
        if not self.enabled or self.session is None or not self.token or not self.chat_id:
            return
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            async with self.session.post(
                url,
                json={"chat_id": self.chat_id, "text": message, "disable_web_page_preview": True},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as response:
                if response.status >= 400:
                    logger.warning("telegram notification failed with status {}", response.status)
        except Exception as exc:
            logger.warning("telegram notification error: {}", type(exc).__name__)

