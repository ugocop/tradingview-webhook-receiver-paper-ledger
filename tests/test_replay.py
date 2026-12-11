"""The committed fixture replays deterministically and hits every sample status."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from receiver.replay import run_replay

EXPECTED = [
    "ACCEPTED_OPEN",
    "REJECTED_MAX_POSITIONS",
    "REJECTED_SYMBOL_OPEN",
    "DUPLICATE_IGNORED",
    "REJECTED_AUTH",
    "REJECTED_SCHEMA",
    "REJECTED_UNMAPPED_SYMBOL",
    "IGNORED_NO_POSITION",
    "ACCEPTED_CLOSE",
    "REJECTED_DAILY_LOSS",
]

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

LINE_STATUS = [
    "ACCEPTED_OPEN",
    "ACCEPTED_OPEN",
    "ACCEPTED_OPEN",
    "REJECTED_MAX_POSITIONS",
    "REJECTED_SYMBOL_OPEN",
    "DUPLICATE_IGNORED",
    "REJECTED_AUTH",
    "REJECTED_SCHEMA",
    "REJECTED_UNMAPPED_SYMBOL",
    "REJECTED_SCHEMA",
    "IGNORED_NO_POSITION",
    "DUPLICATE_IGNORED",
    "ACCEPTED_CLOSE",
    "ACCEPTED_CLOSE",
    "ACCEPTED_CLOSE",
    "REJECTED_DAILY_LOSS",
    "ACCEPTED_OPEN",
    "ACCEPTED_OPEN",
    "ACCEPTED_OPEN",
    "ACCEPTED_CLOSE",
    "IGNORED_NO_POSITION",
]


def _dump(path: Path) -> dict:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    tables = {}
    for name in ("webhook_events", "paper_orders", "paper_positions"):
        rows = conn.execute(f"SELECT * FROM {name} ORDER BY id").fetchall()
        tables[name] = [dict(row) for row in rows]
    conn.close()
    return tables


def test_fixture_statuses_and_summary(tmp_path):
    out = tmp_path / "replay"
    summary = run_replay("data/sample_webhooks.jsonl", str(out))
    tables = _dump(out / "demo_ledger.db")
    statuses = [row["event_status"] for row in tables["webhook_events"]]
    assert statuses == LINE_STATUS
    for status in EXPECTED:
        assert status in statuses
    assert summary["events_total"] == 21
    assert summary["orders_total"] == 10
    assert summary["positions_opened"] == 6
    assert summary["positions_closed"] == 4
    assert summary["positions_open"] == 2
    assert summary["starting_equity"] == 10000.0
    assert summary["ending_equity"] == 9791.2
    assert summary["realized_pnl_total"] == -208.8
    assert summary["realized_pnl_by_day"]["2026-12-08"] == -322.8
    assert summary["realized_pnl_by_day"]["2026-12-09"] == 114.0
    assert summary["telegram_messages"] == 19
    assert summary["http_counts"]["200"] == 18
    assert summary["http_counts"]["401"] == 1
    assert summary["http_counts"]["422"] == 2
    assert summary["counts_by_status"]["ACCEPTED_OPEN"] == 6
    assert summary["counts_by_status"]["ACCEPTED_CLOSE"] == 4
    assert summary["counts_by_status"]["DUPLICATE_IGNORED"] == 2

    log = (out / "telegram_dry_run.log").read_text(encoding="utf-8")
    assert OPEN_MESSAGE in log
    assert CLOSE_MESSAGE in log
    assert REJECT_MESSAGE in log
    assert "demo-webhook-secret" not in log
    for path in out.iterdir():
        assert b"demo-webhook-secret" not in path.read_bytes()

    open_positions = [
        row for row in tables["paper_positions"] if row["status"] == "OPEN"
    ]
    closed_positions = [
        row for row in tables["paper_positions"] if row["status"] == "CLOSED"
    ]
    assert sorted(row["symbol"] + " " + row["side"] for row in open_positions) == [
        "GBPUSD SELL",
        "XAUUSD BUY",
    ]
    assert len(closed_positions) == 4


def test_two_replays_are_byte_identical(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    run_replay("data/sample_webhooks.jsonl", str(first))
    run_replay("data/sample_webhooks.jsonl", str(second))
    for name in (
        "telegram_dry_run.log",
        "telegram_dry_run.jsonl",
        "replay_summary.json",
    ):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert _dump(first / "demo_ledger.db") == _dump(second / "demo_ledger.db")


def test_committed_outputs_match_a_fresh_replay(tmp_path):
    fresh = tmp_path / "fresh"
    run_replay("data/sample_webhooks.jsonl", str(fresh))
    committed = Path("outputs")
    for name in (
        "telegram_dry_run.log",
        "telegram_dry_run.jsonl",
        "replay_summary.json",
    ):
        assert (committed / name).read_bytes() == (fresh / name).read_bytes()
    assert _dump(committed / "demo_ledger.db") == _dump(fresh / "demo_ledger.db")
