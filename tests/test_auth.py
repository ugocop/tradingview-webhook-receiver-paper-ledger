"""Auth: constant-time secret check, 401s, env override, secret never stored."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from receiver.api import create_app
from receiver.config import load_config
from tests.helpers import SECRET, make_payload, send


def test_correct_secret_is_accepted(client):
    response = send(client, make_payload())
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted"
    assert body["event_status"] == "ACCEPTED_OPEN"
    assert body["symbol"] == "EURUSD"
    assert body["side"] == "BUY"


def test_wrong_missing_and_non_string_secrets_are_401(client, config):
    cases = [
        make_payload(secret="wrong-secret-value", alert_id="auth-wrong"),
        make_payload(drop=("secret",), alert_id="auth-missing"),
        make_payload(secret=12345, alert_id="auth-number"),
        make_payload(secret=None, alert_id="auth-null"),
        make_payload(secret=["demo-webhook-secret"], alert_id="auth-list"),
        make_payload(secret=True, alert_id="auth-bool"),
    ]
    for body in cases:
        response = send(client, body)
        assert response.status_code == 401
        payload = response.json()
        assert payload["status"] == "rejected_auth"
        assert payload["event_status"] == "REJECTED_AUTH"
        assert payload["reason"] == "invalid secret"

    conn = sqlite3.connect(config.db_path)
    rows = conn.execute(
        "SELECT event_status, reason, payload_redacted FROM webhook_events"
    ).fetchall()
    conn.close()
    assert len(rows) == len(cases)
    assert all(row[0] == "REJECTED_AUTH" for row in rows)
    blob = Path(config.db_path).read_bytes()
    assert SECRET.encode() not in blob
    assert b"wrong-secret-value" not in blob
    log = (Path(config.output_dir) / "telegram_dry_run.log").read_text(encoding="utf-8")
    assert SECRET not in log
    assert "wrong-secret-value" not in log
    assert "invalid secret" in log
    assert "Strategy" not in log.split("REJECTED_AUTH")[1].split("Paper-only")[0]


def test_env_secret_overrides_config(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "env-only-secret")
    cfg = load_config()
    assert cfg.webhook_secret == "env-only-secret"
    out = tmp_path / "out"
    out.mkdir()
    cfg = replace(cfg, db_path=str(tmp_path / "ledger.db"), output_dir=str(out))
    app = create_app(cfg)
    with TestClient(app) as client:
        ok = send(client, make_payload(secret="env-only-secret", alert_id="env-ok"))
        assert ok.status_code == 200
        rejected = send(
            client, make_payload(secret=SECRET, alert_id="env-yaml-secret")
        )
        assert rejected.status_code == 401
        assert rejected.json()["event_status"] == "REJECTED_AUTH"
    blob = Path(cfg.db_path).read_bytes()
    assert b"env-only-secret" not in blob
    assert SECRET.encode() not in blob
    log_blob = (out / "telegram_dry_run.log").read_bytes()
    assert b"env-only-secret" not in log_blob
    jsonl = (out / "telegram_dry_run.jsonl").read_bytes()
    assert b"env-only-secret" not in jsonl


def test_non_object_json_is_rejected_auth(client):
    response = send(client, raw="[]")
    assert response.status_code == 401
    assert response.json()["event_status"] == "REJECTED_AUTH"
    response = send(client, raw='"just-a-string"')
    assert response.status_code == 401
