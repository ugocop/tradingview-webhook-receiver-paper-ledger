"""Shared webhook fixtures for the test suite. Tests never touch outputs/."""

from __future__ import annotations

import json

SECRET = "demo-webhook-secret"


def make_payload(**overrides) -> dict:
    drop = overrides.pop("drop", ())
    body = {
        "secret": SECRET,
        "alert_id": "test-alert",
        "strategy": "EMA Cross Demo",
        "symbol": "OANDA:EURUSD",
        "timeframe": "60",
        "side": "BUY",
        "bar_time": "2026-12-08T08:00:00Z",
        "price": 1.0523,
        "stop_loss": 1.0498,
        "take_profit": 1.0573,
    }
    body.update(overrides)
    for key in drop:
        body.pop(key, None)
    return body


def send(client, body=None, *, raw=None, content_type="application/json"):
    if raw is None:
        raw = json.dumps(body)
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": content_type},
    )
