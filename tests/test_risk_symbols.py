"""Symbol mapping and the worked sizing examples."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from fastapi.testclient import TestClient

from receiver.api import create_app
from receiver.risk import floor_to_step, size_position
from receiver.symbols import map_ticker
from tests.helpers import make_payload, send


def test_four_tickers_map_and_unknown_does_not(config):
    assert map_ticker(config, "OANDA:EURUSD").symbol == "EURUSD"
    assert map_ticker(config, "FX:GBPUSD").symbol == "GBPUSD"
    assert map_ticker(config, "OANDA:XAUUSD").symbol == "XAUUSD"
    assert map_ticker(config, "BINANCE:BTCUSDT").symbol == "BTCUSDT"
    assert map_ticker(config, "OANDA:EURUSD").contract_size == 100000
    assert map_ticker(config, "OANDA:XAUUSD").contract_size == 100
    assert map_ticker(config, "BINANCE:BTCUSDT").contract_size == 1
    assert map_ticker(config, "BINANCE:BTCUSDT").quote_currency == "USDT"
    assert map_ticker(config, "OANDA:USDJPY") is None


def test_unmapped_ticker_is_rejected(client):
    response = send(
        client,
        make_payload(
            symbol="OANDA:USDJPY",
            alert_id="usdjpy",
            price=150.25,
            stop_loss=149.5,
        ),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "rejected"
    assert body["event_status"] == "REJECTED_UNMAPPED_SYMBOL"


def test_worked_examples_match_hand_math(config):
    equity = Decimal("10000")
    eur = size_position(
        config, config.symbol_map["OANDA:EURUSD"], equity, 1.0523, 1.0498
    )
    assert eur.qty == 0.4
    assert eur.risk_usd == 100.0
    assert eur.risk_usd <= eur.risk_amount

    xau = size_position(
        config, config.symbol_map["OANDA:XAUUSD"], equity, 2648.5, 2636.5
    )
    assert xau.qty == 0.08
    assert xau.risk_usd == 96.0
    assert xau.risk_usd <= xau.risk_amount

    btc = size_position(
        config, config.symbol_map["BINANCE:BTCUSDT"], equity, 96500, 95200
    )
    assert btc.qty == 0.076
    assert btc.risk_usd == 98.8
    assert btc.risk_usd <= btc.risk_amount


def test_api_sizes_the_worked_examples(client):
    eur = send(client, make_payload(alert_id="size-eur"))
    assert eur.json()["qty"] == 0.4
    assert eur.json()["risk_usd"] == 100.0

    xau = send(
        client,
        make_payload(
            symbol="OANDA:XAUUSD",
            alert_id="size-xau",
            price=2648.5,
            stop_loss=2636.5,
            take_profit=2672.5,
            bar_time="2026-12-08T09:00:00Z",
        ),
    )
    assert xau.json()["symbol"] == "XAUUSD"
    assert xau.json()["qty"] == 0.08
    assert xau.json()["risk_usd"] == 96.0

    btc = send(
        client,
        make_payload(
            symbol="BINANCE:BTCUSDT",
            alert_id="size-btc",
            price=96500,
            stop_loss=95200,
            take_profit=99100,
            bar_time="2026-12-08T10:00:00Z",
        ),
    )
    assert btc.json()["symbol"] == "BTCUSDT"
    assert btc.json()["qty"] == 0.076
    assert btc.json()["risk_usd"] == 98.8


def test_rounds_down_to_the_step():
    assert floor_to_step(0.42, 0.01) == 0.42
    # 0.29 / 0.01 is a classic binary float just under 29.
    assert floor_to_step(0.29, 0.01) == 0.29
    assert floor_to_step(0.083333333333, 0.01) == 0.08
    assert floor_to_step(0.076923076923, 0.001) == 0.076


def test_below_min_size_is_rejected(client, config):
    response = send(
        client,
        make_payload(alert_id="tiny", price=1.2, stop_loss=1.05, take_profit=1.4),
    )
    assert response.status_code == 200
    assert response.json()["event_status"] == "REJECTED_MIN_SIZE"
    import sqlite3

    conn = sqlite3.connect(config.db_path)
    orders = conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0]
    conn.close()
    assert orders == 0


def test_above_max_is_capped(config):
    sized = size_position(
        config,
        config.symbol_map["OANDA:EURUSD"],
        Decimal("10000"),
        1.10001,
        1.1,
    )
    assert sized.below_min is False
    assert sized.qty == 50
    assert sized.risk_usd == 50.0
    assert sized.risk_usd <= sized.risk_amount


def test_all_four_symbols_open_when_the_cap_allows_it(config):
    cfg = replace(config, max_open_positions=4)
    app = create_app(cfg)
    specs = [
        ("OANDA:EURUSD", "EURUSD", 1.0523, 1.0498, "2026-12-08T08:00:00Z"),
        ("FX:GBPUSD", "GBPUSD", 1.27, 1.265, "2026-12-08T09:00:00Z"),
        ("OANDA:XAUUSD", "XAUUSD", 2648.5, 2636.5, "2026-12-08T10:00:00Z"),
        ("BINANCE:BTCUSDT", "BTCUSDT", 96500, 95200, "2026-12-08T11:00:00Z"),
    ]
    with TestClient(app) as client:
        for ticker, symbol, price, stop, bar in specs:
            response = send(
                client,
                make_payload(
                    symbol=ticker,
                    alert_id=f"map-{symbol}",
                    price=price,
                    stop_loss=stop,
                    take_profit=price * 1.01,
                    bar_time=bar,
                ),
            )
            assert response.status_code == 200, response.text
            assert response.json()["event_status"] == "ACCEPTED_OPEN"
            assert response.json()["symbol"] == symbol
