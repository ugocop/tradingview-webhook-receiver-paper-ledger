"""Temporary ledgers for every test. Nothing here writes to outputs/ or data/."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from receiver.api import create_app
from receiver.config import load_config


@pytest.fixture(autouse=True)
def _clear_secrets(monkeypatch):
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)


@pytest.fixture
def config(tmp_path):
    cfg = load_config()
    out = tmp_path / "out"
    out.mkdir()
    return replace(cfg, db_path=str(tmp_path / "ledger.db"), output_dir=str(out))


@pytest.fixture
def client(config):
    app = create_app(config)
    with TestClient(app) as test_client:
        yield test_client
