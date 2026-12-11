"""Health check and config validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from receiver.config import ConfigError, load_config


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "paper_only": True}


def test_invalid_config_stops_with_a_clear_message(tmp_path):
    source = Path("config.yaml").read_text(encoding="utf-8")
    bad = tmp_path / "config.yaml"
    bad.write_text(source.replace("risk_pct: 1.0", "risk_pct: 25"), encoding="utf-8")
    with pytest.raises(ConfigError, match="risk_pct"):
        load_config(bad)

    bad.write_text(source.replace("quote_currency: USD", "quote_currency: EUR", 1), encoding="utf-8")
    with pytest.raises(ConfigError, match="quote_currency"):
        load_config(bad)

    bad.write_text(
        source.replace("starting_equity: 10000", "starting_equity: 0"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="starting_equity"):
        load_config(bad)
