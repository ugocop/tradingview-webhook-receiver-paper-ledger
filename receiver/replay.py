"""Deterministic replay of the committed webhook fixture through the FastAPI app."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from receiver.api import create_app
from receiver.config import Config, load_config
from receiver.pipeline import STATUS_ORDER
from receiver.risk import money
from receiver.schemas import parse_bar_time

_FALLBACK_BAR = datetime(2026, 12, 8, tzinfo=timezone.utc)


class _ReplayClock:
    def __init__(self) -> None:
        self.now = _FALLBACK_BAR
        self.seq_value = 1

    def clock(self) -> datetime:
        return self.now

    def seq(self) -> int:
        return self.seq_value


def load_fixture(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_number} is not valid JSON") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path}:{line_number} must be an object")
        rows.append(row)
    return rows


def received_at_for(seq: int, body: object) -> datetime:
    """Replay time is bar_time plus the fixture offset (seq seconds)."""
    base = None
    if isinstance(body, dict):
        bar_time = body.get("bar_time")
        if isinstance(bar_time, str):
            base = parse_bar_time(bar_time)
    if base is None:
        base = _FALLBACK_BAR
    return base + timedelta(seconds=int(seq))


def run_replay(
    fixture: str = "data/sample_webhooks.jsonl",
    out: str = "outputs",
    config: Config | None = None,
) -> dict:
    """Delete and recreate the demo ledger, then send every fixture line in order."""
    base = config or load_config()
    fixture_path = Path(fixture)
    if not fixture_path.is_absolute():
        fixture_path = Path.cwd() / fixture_path
    out_dir = Path(out)
    if not out_dir.is_absolute():
        out_dir = Path.cwd() / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    db_path = out_dir / "demo_ledger.db"
    for extra in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
        if extra.exists():
            extra.unlink()
    for name in ("telegram_dry_run.log", "telegram_dry_run.jsonl"):
        path = out_dir / name
        if path.exists():
            path.unlink()

    cfg = replace(base, db_path=str(db_path), output_dir=str(out_dir))
    clock = _ReplayClock()
    app = create_app(cfg, clock=clock.clock, seq_source=clock.seq)
    app.state.notifier.reset()
    rows = load_fixture(fixture_path)

    with TestClient(app) as client:
        for row in rows:
            body = row["body"]
            content_type = row.get("content_type") or "application/json"
            seq = int(row["seq"])
            if isinstance(body, str):
                raw = body.encode("utf-8")
            else:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            clock.seq_value = seq
            clock.now = received_at_for(seq, body)
            client.post(
                "/webhook",
                content=raw,
                headers={"Content-Type": content_type},
            )

    summary = build_summary(cfg, fixture, app.state.ledger, app.state.notifier.jsonl_path)
    summary_path = out_dir / "replay_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return summary


def build_summary(config: Config, fixture: str, ledger, jsonl_path: Path) -> dict:
    events = ledger.fetch_all("webhook_events")
    orders = ledger.fetch_all("paper_orders")
    positions = ledger.fetch_all("paper_positions")
    counts = Counter(event["event_status"] for event in events)
    counts_by_status = {
        status: counts[status] for status in STATUS_ORDER if counts[status]
    }
    http_counter = Counter(int(event["http_status"]) for event in events)
    http_counts = {str(code): http_counter[code] for code in sorted(http_counter)}

    realized_total = money(0)
    day_totals: dict[str, object] = {}
    for position in positions:
        if position["status"] != "CLOSED":
            continue
        pnl = money(position["realized_pnl"])
        realized_total += pnl
        day = str(position["closed_at"])[:10]
        day_totals[day] = day_totals.get(day, money(0)) + pnl
    realized_by_day = {
        day: float(day_totals[day]) for day in sorted(day_totals)
    }
    starting = money(config.starting_equity)
    ending = starting + realized_total
    telegram_messages = 0
    if jsonl_path.exists():
        with jsonl_path.open(encoding="utf-8") as handle:
            telegram_messages = sum(1 for line in handle if line.strip())

    opened = len(positions)
    closed = sum(1 for position in positions if position["status"] == "CLOSED")
    still_open = sum(1 for position in positions if position["status"] == "OPEN")
    return {
        "fixture": fixture,
        "events_total": len(events),
        "counts_by_status": counts_by_status,
        "http_counts": http_counts,
        "orders_total": len(orders),
        "positions_opened": opened,
        "positions_closed": closed,
        "positions_open": still_open,
        "starting_equity": float(starting),
        "ending_equity": float(ending),
        "realized_pnl_total": float(realized_total),
        "realized_pnl_by_day": realized_by_day,
        "telegram_messages": telegram_messages,
    }
