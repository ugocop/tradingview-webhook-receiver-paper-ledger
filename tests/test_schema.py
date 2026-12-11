"""Schema validation, including text/plain and numeric strings."""

from __future__ import annotations

from tests.helpers import make_payload, send


def _assert_schema(response, reason_part: str):
    assert response.status_code == 422
    body = response.json()
    assert body["status"] == "rejected_schema"
    assert body["event_status"] == "REJECTED_SCHEMA"
    assert reason_part in body["reason"]


def test_malformed_json_is_422(client):
    response = send(client, raw='{"secret": "demo-webhook-secret", not json')
    _assert_schema(response, "malformed JSON")


def test_missing_required_field_is_422(client):
    body = make_payload()
    del body["strategy"]
    _assert_schema(send(client, body), "strategy")


def test_non_positive_price_is_422(client):
    _assert_schema(send(client, make_payload(price=0, alert_id="p0")), "price")
    _assert_schema(send(client, make_payload(price=-1, alert_id="pneg")), "price")


def test_stop_loss_side_rules(client):
    buy = make_payload(stop_loss=1.06, alert_id="buy-sl-above")
    _assert_schema(send(client, buy), "below price")
    sell = make_payload(
        side="SELL",
        price=1.0523,
        stop_loss=1.0498,
        take_profit=1.04,
        alert_id="sell-sl-below",
    )
    _assert_schema(send(client, sell), "above price")


def test_invalid_side_is_422(client):
    _assert_schema(send(client, make_payload(side="buy", alert_id="side")), "invalid side")


def test_text_plain_and_numeric_strings_are_accepted(client):
    body = make_payload(alert_id="plain-numbers", drop=("take_profit",))
    body["price"] = "1.0523"
    body["stop_loss"] = "1.0498"
    body["take_profit"] = "1.0573"
    response = send(client, body, content_type="text/plain")
    assert response.status_code == 200
    assert response.json()["event_status"] == "ACCEPTED_OPEN"
    assert response.json()["qty"] == 0.4


def test_extra_fields_are_ignored(client):
    body = make_payload(alert_id="extra", note="ignore me", nested={"secret": "nope"})
    response = send(client, body)
    assert response.status_code == 200
    assert response.json()["event_status"] == "ACCEPTED_OPEN"


def test_flat_does_not_require_stop_loss(client):
    body = make_payload(
        side="FLAT",
        alert_id="flat-no-sl",
        price=1.05,
        drop=("stop_loss", "take_profit"),
    )
    response = send(client, body)
    assert response.status_code == 200
    assert response.json()["event_status"] == "IGNORED_NO_POSITION"


def test_bad_bar_time_is_422(client):
    _assert_schema(
        send(client, make_payload(bar_time="2026-12-08 08:00:00", alert_id="bar")),
        "bar_time",
    )
