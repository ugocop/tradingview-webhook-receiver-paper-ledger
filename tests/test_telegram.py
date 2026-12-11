"""Telegram formatting, dry-run, and the optional live send."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from receiver.api import create_app
from tests.helpers import make_payload, send

OPEN_MESSAGE = """[Paper Ledger] OPEN EURUSD BUY 0.40 lots @ 1.05230
SL 1.04980 | TP 1.05730 | risk 100.00 USD (1.0%)
Strategy EMA Cross Demo | 60 | bar 2026-12-08 08:00 UTC
Paper-only coding sample. Not trading advice."""

CLOSE_MESSAGE = """[Paper Ledger] CLOSE EURUSD BUY 0.40 lots @ 1.04910
Realized PnL -128.00 USD | equity 9872.00 USD
Strategy EMA Cross Demo | 60 | bar 2026-12-08 14:00 UTC
Paper-only coding sample. Not trading advice."""

REJECT_MESSAGE = """[Paper Ledger] REJECTED GBPUSD BUY - REJECTED_MAX_POSITIONS
Reason: 3 open positions (limit 3)
Strategy EMA Cross Demo | 60 | bar 2026-12-08 11:00 UTC
Paper-only coding sample. Not trading advice."""


def _log(config) -> str:
    return Path(config.output_dir, "telegram_dry_run.log").read_text(encoding="utf-8")


def _jsonl(config) -> list[dict]:
    path = Path(config.output_dir, "telegram_dry_run.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_message_formats_match_the_spec(client, config):
    send(client, make_payload(alert_id="fmt-eur"))
    send(
        client,
        make_payload(
            symbol="OANDA:XAUUSD",
            alert_id="fmt-xau",
            price=2648.5,
            stop_loss=2636.5,
            take_profit=2672.5,
            bar_time="2026-12-08T09:00:00Z",
        ),
    )
    send(
        client,
        make_payload(
            symbol="BINANCE:BTCUSDT",
            alert_id="fmt-btc",
            price=96500,
            stop_loss=95200,
            take_profit=99100,
            bar_time="2026-12-08T10:00:00Z",
        ),
    )
    send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            alert_id="fmt-gbp",
            price=1.271,
            stop_loss=1.266,
            take_profit=1.281,
            bar_time="2026-12-08T11:00:00Z",
        ),
    )
    send(
        client,
        make_payload(
            side="FLAT",
            alert_id="fmt-close",
            bar_time="2026-12-08T14:00:00Z",
            price=1.0491,
            drop=("stop_loss", "take_profit"),
        ),
    )
    log = _log(config)
    assert OPEN_MESSAGE in log
    assert CLOSE_MESSAGE in log
    assert REJECT_MESSAGE in log
    rows = _jsonl(config)
    assert all(row["sent"] is True for row in rows)
    assert rows[0]["event_status"] == "ACCEPTED_OPEN"
    assert rows[0]["symbol"] == "EURUSD"


def test_duplicate_sends_no_notification(client, config):
    send(client, make_payload(alert_id="dup-note"))
    send(client, make_payload(alert_id="dup-note"))
    rows = _jsonl(config)
    assert len(rows) == 1
    assert "DUPLICATE_IGNORED" not in _log(config)


def test_dry_run_makes_no_http_call(config, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999:SHOULD-NOT-SEND")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    calls = []

    def sender(*args):
        calls.append(args)

    app = create_app(config, telegram_sender=sender)
    with TestClient(app) as client:
        response = send(client, make_payload(alert_id="dry"))
    assert response.status_code == 200
    assert calls == []
    assert _jsonl(config)[0]["sent"] is True
    blob = Path(config.db_path).read_bytes() + _log(config).encode()
    assert b"SHOULD-NOT-SEND" not in blob


def test_live_send_requires_both_env_vars_and_dry_run_false(config, monkeypatch):
    calls = []

    def sender(token, chat_id, text):
        calls.append((token, chat_id, text))

    cfg = replace(config, dry_run=False)
    app = create_app(cfg, telegram_sender=sender)
    with TestClient(app) as client:
        response = send(client, make_payload(alert_id="live-missing-env"))
    assert response.status_code == 200
    assert calls == []
    assert _jsonl(cfg)[0]["sent"] is False

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "555:LIVE-TOKEN-VALUE")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "777")
    out = Path(config.output_dir) / "live"
    out.mkdir()
    live = replace(
        config,
        dry_run=False,
        db_path=str(Path(config.output_dir) / "live.db"),
        output_dir=str(out),
    )
    app = create_app(live, telegram_sender=sender)
    with TestClient(app) as client:
        response = send(client, make_payload(alert_id="live-ok"))
    assert response.status_code == 200
    assert response.json()["event_status"] == "ACCEPTED_OPEN"
    assert len(calls) == 1
    assert calls[0][0] == "555:LIVE-TOKEN-VALUE"
    assert calls[0][1] == "777"
    stored = Path(live.db_path).read_bytes()
    stored += Path(out, "telegram_dry_run.log").read_bytes()
    stored += Path(out, "telegram_dry_run.jsonl").read_bytes()
    assert b"LIVE-TOKEN-VALUE" not in stored
    assert json.loads(Path(out, "telegram_dry_run.jsonl").read_text().splitlines()[0])["sent"] is True


def test_failed_live_send_does_not_change_the_webhook_response(config, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "777:FAIL-TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")

    def sender(token, chat_id, text):
        raise RuntimeError(f"network down {token}")

    cfg = replace(config, dry_run=False)
    app = create_app(cfg, telegram_sender=sender)
    with TestClient(app) as client:
        response = send(client, make_payload(alert_id="live-fail"))
    assert response.status_code == 200
    assert response.json()["event_status"] == "ACCEPTED_OPEN"
    row = _jsonl(cfg)[0]
    assert row["sent"] is False
    blob = Path(cfg.db_path).read_bytes() + _log(cfg).encode()
    assert b"FAIL-TOKEN" not in blob
    assert "network down" not in _log(cfg)
