"""Paper fills, long and short PnL, and equity after closes."""

from __future__ import annotations

import sqlite3

from tests.helpers import make_payload, send


def test_long_close_books_the_hand_pnl(client, config):
    opened = send(client, make_payload(alert_id="long-open"))
    assert opened.json()["event_status"] == "ACCEPTED_OPEN"
    assert opened.json()["qty"] == 0.4
    closed = send(
        client,
        make_payload(
            side="FLAT",
            alert_id="long-close",
            bar_time="2026-12-08T14:00:00Z",
            price=1.0491,
            drop=("stop_loss", "take_profit"),
        ),
    )
    body = closed.json()
    assert body["status"] == "accepted"
    assert body["event_status"] == "ACCEPTED_CLOSE"
    assert body["symbol"] == "EURUSD"
    assert body["exit_price"] == 1.0491
    # +1 * (1.0491 - 1.0523) * 0.40 * 100000 = -128.00
    assert body["realized_pnl"] == -128.0

    conn = sqlite3.connect(config.db_path)
    conn.row_factory = sqlite3.Row
    position = dict(
        conn.execute("SELECT * FROM paper_positions").fetchone()
    )
    orders = conn.execute("SELECT order_kind FROM paper_orders ORDER BY id").fetchall()
    conn.close()
    assert position["status"] == "CLOSED"
    assert position["side"] == "BUY"
    assert position["realized_pnl"] == -128.0
    assert [row[0] for row in orders] == ["OPEN", "CLOSE"]

    log = open(config.output_dir + "/telegram_dry_run.log", encoding="utf-8").read()
    assert "Realized PnL -128.00 USD | equity 9872.00 USD" in log


def test_short_close_books_the_opposite_sign(client, config):
    opened = send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            side="SELL",
            alert_id="short-open",
            price=1.27,
            stop_loss=1.275,
            take_profit=1.26,
            bar_time="2026-12-08T08:00:00Z",
        ),
    )
    assert opened.json()["event_status"] == "ACCEPTED_OPEN"
    assert opened.json()["side"] == "SELL"
    assert opened.json()["qty"] == 0.2
    closed = send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            side="FLAT",
            alert_id="short-close",
            bar_time="2026-12-08T12:00:00Z",
            price=1.26,
            drop=("stop_loss", "take_profit"),
        ),
    )
    # -1 * (1.26 - 1.27) * 0.20 * 100000 = 200.00
    assert closed.json()["realized_pnl"] == 200.0
    loss = send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            side="SELL",
            alert_id="short-open-2",
            price=1.27,
            stop_loss=1.275,
            take_profit=1.26,
            bar_time="2026-12-09T08:00:00Z",
        ),
    )
    assert loss.json()["event_status"] == "ACCEPTED_OPEN"
    # Equity is now 10200, so size is no longer the original 0.20.
    closed_loss = send(
        client,
        make_payload(
            symbol="FX:GBPUSD",
            side="FLAT",
            alert_id="short-close-2",
            bar_time="2026-12-09T12:00:00Z",
            price=1.28,
            drop=("stop_loss", "take_profit"),
        ),
    )
    qty = loss.json()["qty"]
    # -1 * (1.28 - 1.27) * qty * 100000 = -1000 * qty
    assert closed_loss.json()["realized_pnl"] == round(-1000 * qty, 2)
    conn = sqlite3.connect(config.db_path)
    equity_pnl = conn.execute(
        "SELECT COALESCE(SUM(realized_pnl), 0) FROM paper_positions WHERE status = 'CLOSED'"
    ).fetchone()[0]
    conn.close()
    assert round(equity_pnl, 2) == round(200.0 + closed_loss.json()["realized_pnl"], 2)


def test_flat_without_a_position_is_ignored(client, config):
    response = send(
        client,
        make_payload(
            side="FLAT",
            symbol="FX:GBPUSD",
            alert_id="no-pos",
            price=1.27,
            drop=("stop_loss", "take_profit"),
        ),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ignored"
    assert body["event_status"] == "IGNORED_NO_POSITION"
    conn = sqlite3.connect(config.db_path)
    orders = conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0]
    conn.close()
    assert orders == 0


def test_sell_does_not_reverse_an_open_long(client):
    send(client, make_payload(alert_id="long"))
    sell = send(
        client,
        make_payload(
            side="SELL",
            alert_id="reverse",
            price=1.05,
            stop_loss=1.06,
            take_profit=1.03,
            bar_time="2026-12-08T09:00:00Z",
        ),
    )
    assert sell.json()["event_status"] == "REJECTED_SYMBOL_OPEN"
