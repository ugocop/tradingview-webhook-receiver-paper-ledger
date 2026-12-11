"""Duplicate alert_id and the deterministic hash both consume the key."""

from __future__ import annotations

import hashlib
import sqlite3

from tests.helpers import make_payload, send


def _orders(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0]
    conn.close()
    return int(count)


def test_same_alert_id_is_duplicate_and_creates_no_second_order(client, config):
    first = send(client, make_payload(alert_id="same-id"))
    second = send(client, make_payload(alert_id="same-id", price=1.06, stop_loss=1.05))
    assert first.status_code == 200
    assert first.json()["event_status"] == "ACCEPTED_OPEN"
    assert second.status_code == 200
    body = second.json()
    assert body["status"] == "duplicate_ignored"
    assert body["event_status"] == "DUPLICATE_IGNORED"
    assert body["alert_id"] == "same-id"
    assert _orders(config.db_path) == 1
    log = (config.output_dir + "/telegram_dry_run.log")
    text = open(log, encoding="utf-8").read()
    assert text.count("[Paper Ledger] OPEN") == 1
    assert "DUPLICATE_IGNORED" not in text


def test_missing_alert_id_uses_sha256_and_dedupes(client):
    body = make_payload(drop=("alert_id",))
    first = send(client, body)
    second = send(client, body)
    assert first.json()["event_status"] == "ACCEPTED_OPEN"
    assert second.json()["event_status"] == "DUPLICATE_IGNORED"
    raw = (
        f"{body['strategy']}|{body['symbol']}|{body['timeframe']}|"
        f"{body['side']}|{body['bar_time']}"
    )
    expected = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert first.json()["alert_id"] == expected
    assert second.json()["alert_id"] == expected


def test_resent_rejection_is_a_duplicate(client, config):
    body = make_payload(
        symbol="OANDA:USDJPY",
        alert_id="unmapped-once",
        price=150.25,
        stop_loss=149.5,
        take_profit=152.0,
    )
    first = send(client, body)
    second = send(client, body)
    assert first.status_code == 200
    assert first.json()["event_status"] == "REJECTED_UNMAPPED_SYMBOL"
    assert second.status_code == 200
    assert second.json()["event_status"] == "DUPLICATE_IGNORED"
    assert _orders(config.db_path) == 0


def test_auth_and_schema_failures_do_not_consume_the_key(client):
    rejected_auth = make_payload(secret="nope", alert_id="reuse-auth")
    assert send(client, rejected_auth).status_code == 401
    accepted = send(client, make_payload(alert_id="reuse-auth"))
    assert accepted.json()["event_status"] == "ACCEPTED_OPEN"

    bad_schema = make_payload(
        symbol="FX:GBPUSD",
        alert_id="reuse-schema",
        price=1.27,
        stop_loss=1.30,
        take_profit=1.2,
    )
    assert send(client, bad_schema).status_code == 422
    fixed = send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            alert_id="reuse-schema",
            price=1.27,
            stop_loss=1.265,
            take_profit=1.28,
            bar_time="2026-12-08T09:00:00Z",
        ),
    )
    assert fixed.json()["event_status"] == "ACCEPTED_OPEN"
