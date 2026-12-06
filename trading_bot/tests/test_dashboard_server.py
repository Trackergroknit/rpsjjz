# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import yaml

from trading_bot.dashboard.server import _persist_live_trading_settings


def test_persist_live_trading_settings_updates_config_yaml(tmp_path) -> None:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "mode": "paper",
                "live_trading": {
                    "backend": "mexc_web_token",
                    "balance_stop_usdt": 104,
                    "dynamic_balance_stop_enabled": False,
                },
            },
            sort_keys=False,
        )
    )

    _persist_live_trading_settings(
        config_path,
        {
            "balance_stop_usdt": 20.0,
            "dynamic_balance_stop_enabled": True,
            "dynamic_balance_stop_drawdown_percent": 15.0,
            "dynamic_margin_enabled": True,
            "dynamic_margin_reserve_usdt": 6.0,
            "auto_reset_enabled": True,
            "auto_reset_cooldown_ms": 5000,
            "loss_burst_enabled": True,
            "loss_burst_window_ms": 30000,
            "loss_burst_min_loss_trades": 2,
            "loss_burst_min_avg_loss_usdt": 0.5,
            "loss_burst_max_avg_interval_ms": 1500,
            "loss_burst_cooldown_ms": 30000,
            "balance_peak_usdt": 999.0,
        },
    )

    saved = yaml.safe_load(config_path.read_text())

    assert saved["mode"] == "paper"
    assert saved["live_trading"]["backend"] == "mexc_web_token"
    assert saved["live_trading"]["balance_stop_usdt"] == 20.0
    assert saved["live_trading"]["dynamic_balance_stop_enabled"] is True
    assert saved["live_trading"]["dynamic_margin_enabled"] is True
    assert saved["live_trading"]["dynamic_margin_reserve_usdt"] == 6.0
    assert saved["live_trading"]["auto_reset_enabled"] is True
    assert "balance_peak_usdt" not in saved["live_trading"]
