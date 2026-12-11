"""Kill switch, one position per symbol, max positions, and the daily loss limit."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from receiver.api import create_app
from tests.helpers import make_payload, send


def _open(client, symbol, alert_id, bar_time, price, stop, side="BUY"):
    return send(
        client,
        make_payload(
            symbol=symbol,
            side=side,
            alert_id=alert_id,
            bar_time=bar_time,
            price=price,
            stop_loss=stop,
            take_profit=price * (1.01 if side == "BUY" else 0.99),
        ),
    )


def test_kill_switch_blocks_entries_but_not_flats(config):
    app = create_app(config)
    with TestClient(app) as client:
        opened = _open(
            client, "OANDA:EURUSD", "ks-open", "2026-12-08T08:00:00Z", 1.0523, 1.0498
        )
        assert opened.json()["event_status"] == "ACCEPTED_OPEN"
    disabled = replace(config, trading_enabled=False)
    app_off = create_app(disabled)
    with TestClient(app_off) as client:
        blocked = _open(
            client, "OANDA:EURUSD", "ks-again", "2026-12-08T09:00:00Z", 1.0523, 1.0498
        )
        assert blocked.json()["event_status"] == "REJECTED_KILL_SWITCH"
        other = _open(
            client, "FX:GBPUSD", "ks-other", "2026-12-08T09:30:00Z", 1.27, 1.265
        )
        assert other.json()["event_status"] == "REJECTED_KILL_SWITCH"
        closed = send(
            client,
            make_payload(
                side="FLAT",
                symbol="OANDA:EURUSD",
                alert_id="ks-flat",
                bar_time="2026-12-08T10:00:00Z",
                price=1.0491,
                drop=("stop_loss", "take_profit"),
            ),
        )
        assert closed.status_code == 200
        assert closed.json()["event_status"] == "ACCEPTED_CLOSE"


def test_symbol_already_open_beats_max_positions(client):
    assert _open(
        client, "OANDA:EURUSD", "g-eur", "2026-12-08T08:00:00Z", 1.0523, 1.0498
    ).json()["event_status"] == "ACCEPTED_OPEN"
    assert _open(
        client, "OANDA:XAUUSD", "g-xau", "2026-12-08T09:00:00Z", 2648.5, 2636.5
    ).json()["event_status"] == "ACCEPTED_OPEN"
    assert _open(
        client, "BINANCE:BTCUSDT", "g-btc", "2026-12-08T10:00:00Z", 96500, 95200
    ).json()["event_status"] == "ACCEPTED_OPEN"
    same = _open(
        client, "OANDA:EURUSD", "g-eur-2", "2026-12-08T10:30:00Z", 1.053, 1.05
    )
    assert same.json()["event_status"] == "REJECTED_SYMBOL_OPEN"
    fourth = _open(
        client, "FX:GBPUSD", "g-gbp", "2026-12-08T11:00:00Z", 1.271, 1.266
    )
    body = fourth.json()
    assert body["status"] == "rejected"
    assert body["event_status"] == "REJECTED_MAX_POSITIONS"
    assert body["reason"] == "3 open positions (limit 3)"


def test_daily_loss_triggers_only_at_the_limit_and_resets(client):
    opened = _open(
        client, "OANDA:EURUSD", "dl-open", "2026-12-08T08:00:00Z", 1.0523, 1.0498
    )
    assert opened.json()["qty"] == 0.4
    small = send(
        client,
        make_payload(
            side="FLAT",
            symbol="OANDA:EURUSD",
            alert_id="dl-small",
            bar_time="2026-12-08T09:00:00Z",
            price=1.0491,
            drop=("stop_loss", "take_profit"),
        ),
    )
    assert small.json()["event_status"] == "ACCEPTED_CLOSE"
    assert small.json()["realized_pnl"] == -128.0
    still_ok = _open(
        client, "FX:GBPUSD", "dl-still", "2026-12-08T10:00:00Z", 1.27, 1.265
    )
    assert still_ok.json()["event_status"] == "ACCEPTED_OPEN"

    # A fresh ledger proves the limit itself: one close of exactly -300 blocks
    # the rest of that UTC day and allows the next day. FLAT stays allowed.


def test_daily_loss_limit_and_flat_still_allowed(config):
    app = create_app(config)
    with TestClient(app) as client:
        assert _open(
            client, "OANDA:EURUSD", "lim-eur", "2026-12-08T08:00:00Z", 1.0523, 1.0498
        ).json()["event_status"] == "ACCEPTED_OPEN"
        assert _open(
            client, "OANDA:XAUUSD", "lim-xau", "2026-12-08T08:30:00Z", 2648.5, 2636.5
        ).json()["event_status"] == "ACCEPTED_OPEN"
        # 0.40 lots * 0.0075 * 100000 = 300.00 USD loss, exactly the 3% limit.
        closed = send(
            client,
            make_payload(
                side="FLAT",
                symbol="OANDA:EURUSD",
                alert_id="lim-flat-eur",
                bar_time="2026-12-08T12:00:00Z",
                price=1.0448,
                drop=("stop_loss", "take_profit"),
            ),
        )
        assert closed.json()["event_status"] == "ACCEPTED_CLOSE"
        assert closed.json()["realized_pnl"] == -300.0
        blocked = _open(
            client, "FX:GBPUSD", "lim-gbp", "2026-12-08T13:00:00Z", 1.27, 1.265
        )
        assert blocked.json()["event_status"] == "REJECTED_DAILY_LOSS"
        # Closing the remaining position is still allowed once the limit is hit.
        flat_xau = send(
            client,
            make_payload(
                side="FLAT",
                symbol="OANDA:XAUUSD",
                alert_id="lim-flat-xau",
                bar_time="2026-12-08T14:00:00Z",
                price=2636.5,
                drop=("stop_loss", "take_profit"),
            ),
        )
        assert flat_xau.json()["event_status"] == "ACCEPTED_CLOSE"
        next_day = _open(
            client, "FX:GBPUSD", "lim-next", "2026-12-09T08:00:00Z", 1.27, 1.265
        )
        assert next_day.json()["event_status"] == "ACCEPTED_OPEN"


def test_check_order_keeps_the_earlier_failure(config):
    """Wrong secret wins over a bad schema. Mapping wins over the kill switch."""
    app = create_app(config)
    with TestClient(app) as client:
        both = send(
            client,
            {"secret": "not-the-secret", "side": "NOPE", "price": -1},
        )
        assert both.status_code == 401
        assert both.json()["event_status"] == "REJECTED_AUTH"
        assert send(client, raw="not-json").status_code == 422

    out = Path(config.output_dir) / "other"
    out.mkdir()
    disabled = replace(
        config,
        trading_enabled=False,
        db_path=str(Path(config.output_dir) / "kill.db"),
        output_dir=str(out),
    )
    app_off = create_app(disabled)
    with TestClient(app_off) as client:
        unmapped = send(
            client,
            make_payload(
                symbol="OANDA:USDJPY",
                alert_id="order-unmapped",
                price=150.2,
                stop_loss=149.2,
            ),
        )
        assert unmapped.json()["event_status"] == "REJECTED_UNMAPPED_SYMBOL"
