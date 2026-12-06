# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

from trading_bot.core.config import LoggingConfig


def configure_logger(config: LoggingConfig) -> None:
    logger.remove()
    logger.add(
        sys.stderr,
        level=config.level.upper(),
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    if config.file_path:
        path = Path(config.file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        logger.add(
            path,
            level=config.level.upper(),
            rotation="100 MB",
            retention="14 days",
            enqueue=True,
            backtrace=False,
            diagnose=False,
        )

