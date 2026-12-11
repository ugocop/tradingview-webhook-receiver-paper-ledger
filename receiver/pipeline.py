"""Fixed-order webhook processing. Every request gets exactly one status."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from receiver.auth import secret_matches
from receiver.config import Config
from receiver.ledger import Ledger
from receiver.risk import (
    current_equity,
    daily_loss_hit,
    day_start_equity,
    pnl_on_day,
    realized_pnl,
    size_position,
)
from receiver.schemas import SchemaError, WebhookPayload, coerce_number, parse_bar_time, parse_payload
from receiver.symbols import map_ticker, spec_for_symbol
from receiver.telegram import (
    TelegramNotifier,
    format_close_message,
    format_notice,
    format_open_message,
)

# Statuses in pipeline order. Replay summaries iterate this list.
STATUS_ORDER = (
    "REJECTED_AUTH",
    "REJECTED_SCHEMA",
    "DUPLICATE_IGNORED",
    "REJECTED_UNMAPPED_SYMBOL",
    "REJECTED_KILL_SWITCH",
    "REJECTED_SYMBOL_OPEN",
    "REJECTED_MAX_POSITIONS",
    "REJECTED_DAILY_LOSS",
    "REJECTED_MIN_SIZE",
    "ACCEPTED_OPEN",
    "ACCEPTED_CLOSE",
    "IGNORED_NO_POSITION",
)

_RESPONSE_STATUS = {
    "REJECTED_AUTH": "rejected_auth",
    "REJECTED_SCHEMA": "rejected_schema",
    "DUPLICATE_IGNORED": "duplicate_ignored",
    "REJECTED_UNMAPPED_SYMBOL": "rejected",
    "REJECTED_KILL_SWITCH": "rejected",
    "REJECTED_SYMBOL_OPEN": "rejected",
    "REJECTED_MAX_POSITIONS": "rejected",
    "REJECTED_DAILY_LOSS": "rejected",
    "REJECTED_MIN_SIZE": "rejected",
    "ACCEPTED_OPEN": "accepted",
    "ACCEPTED_CLOSE": "accepted",
    "IGNORED_NO_POSITION": "ignored",
}

_HTTP = {
    "REJECTED_AUTH": 401,
    "REJECTED_SCHEMA": 422,
}


def idempotency_key(payload: WebhookPayload) -> str:
    """alert_id when present, otherwise sha256 of the raw identity fields.

    The hash uses the symbol as sent, before mapping.
    """
    if payload.alert_id:
        return payload.alert_id
    raw = (
        f"{payload.strategy}|{payload.symbol}|{payload.timeframe}|"
        f"{payload.side}|{payload.bar_time}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def process_webhook(
    *,
    config: Config,
    ledger: Ledger,
    notifier: TelegramNotifier,
    raw: bytes,
    received_at: str,
    seq: int,
) -> tuple[int, dict]:
    parsed, parse_failed = _load_json(raw)
    if parse_failed:
        return _finish(
            config,
            ledger,
            notifier,
            _event(seq, received_at),
            "REJECTED_SCHEMA",
            "malformed JSON",
            {"error": "malformed json"},
            alert_id=None,
        )

    if not isinstance(parsed, dict) or not secret_matches(
        parsed.get("secret"), config.webhook_secret
    ):
        event = _event(seq, received_at)
        if isinstance(parsed, dict):
            _peek(parsed, event)
            redacted = redact(parsed)
        else:
            redacted = {"error": "secret missing"}
        return _finish(
            config,
            ledger,
            notifier,
            event,
            "REJECTED_AUTH",
            "invalid secret",
            redacted,
            alert_id=event.get("alert_id"),
        )

    redacted = redact(parsed)
    try:
        payload = parse_payload(parsed)
    except SchemaError as exc:
        event = _event(seq, received_at)
        _peek(parsed, event)
        return _finish(
            config,
            ledger,
            notifier,
            event,
            "REJECTED_SCHEMA",
            exc.reason,
            redacted,
            alert_id=event.get("alert_id"),
        )

    key = idempotency_key(payload)
    with ledger.transaction() as conn:
        http, body, event = _decide(
            config, ledger, conn, payload, redacted, key, received_at, seq
        )
    _notify(config, notifier, event)
    return http, body


def _decide(
    config: Config,
    ledger: Ledger,
    conn: sqlite3.Connection,
    payload: WebhookPayload,
    redacted: dict,
    key: str,
    received_at: str,
    seq: int,
) -> tuple[int, dict, dict]:
    event = _event_from_payload(seq, received_at, payload, redacted)
    event["alert_id"] = key
    event["idempotency_key"] = key
    mapped = map_ticker(config, payload.symbol)
    if mapped is not None:
        event["symbol"] = mapped.symbol

    if ledger.has_idempotency(conn, key):
        return _store(
            ledger,
            conn,
            event,
            "DUPLICATE_IGNORED",
            "duplicate alert_id",
            notify=False,
        )

    if mapped is None:
        event["symbol"] = None
        return _store(
            ledger,
            conn,
            event,
            "REJECTED_UNMAPPED_SYMBOL",
            "ticker not in symbol_map",
        )

    if payload.side in ("BUY", "SELL"):
        return _open(config, ledger, conn, event, payload, mapped)
    return _flat(config, ledger, conn, event, payload, mapped)


def _open(config, ledger, conn, event, payload, spec) -> tuple[int, dict, dict]:
    open_rows = ledger.open_positions(conn)
    closed = ledger.closed_pnls(conn)
    today = payload.bar_time[:10]
    if not config.trading_enabled:
        return _store(ledger, conn, event, "REJECTED_KILL_SWITCH", "trading is disabled")
    if any(row["symbol"] == spec.symbol for row in open_rows):
        return _store(
            ledger,
            conn,
            event,
            "REJECTED_SYMBOL_OPEN",
            "symbol already has an open position",
        )
    if len(open_rows) >= config.max_open_positions:
        reason = (
            f"{len(open_rows)} open positions (limit {config.max_open_positions})"
        )
        return _store(ledger, conn, event, "REJECTED_MAX_POSITIONS", reason)
    start = day_start_equity(config.starting_equity, closed, today)
    today_pnl = pnl_on_day(closed, today)
    if daily_loss_hit(config, start, today_pnl):
        return _store(
            ledger,
            conn,
            event,
            "REJECTED_DAILY_LOSS",
            "daily realized loss limit reached",
        )

    equity = current_equity(config.starting_equity, [pnl for _, pnl in closed])
    sized = size_position(config, spec, equity, payload.price, payload.stop_loss)
    if sized.below_min:
        return _store(
            ledger,
            conn,
            event,
            "REJECTED_MIN_SIZE",
            "quantity below minimum size",
        )

    event["qty_opened"] = sized.qty
    event["risk_opened"] = sized.risk_usd
    event_id = _insert_status(
        ledger, conn, event, "ACCEPTED_OPEN", "paper position opened"
    )
    position_id = ledger.insert_position(
        conn,
        {
            "symbol": spec.symbol,
            "side": payload.side,
            "qty": sized.qty,
            "entry_price": payload.price,
            "stop_loss": payload.stop_loss,
            "take_profit": payload.take_profit,
            "risk_usd": sized.risk_usd,
            "opened_at": payload.bar_time,
            "open_event_id": event_id,
            "status": "OPEN",
            "exit_price": None,
            "closed_at": None,
            "close_event_id": None,
            "realized_pnl": None,
        },
    )
    ledger.insert_order(
        conn,
        {
            "event_id": event_id,
            "position_id": position_id,
            "symbol": spec.symbol,
            "side": payload.side,
            "order_kind": "OPEN",
            "qty": sized.qty,
            "fill_price": payload.price,
            "stop_loss": payload.stop_loss,
            "take_profit": payload.take_profit,
            "risk_usd": sized.risk_usd,
            "equity_before": float(equity),
            "filled_at": event["received_at"],
        },
    )
    body = _body(
        "ACCEPTED_OPEN",
        event["alert_id"],
        "paper position opened",
        symbol=spec.symbol,
        side=payload.side,
        qty=sized.qty,
        risk_usd=sized.risk_usd,
    )
    return 200, body, event


def _flat(config, ledger, conn, event, payload, spec) -> tuple[int, dict, dict]:
    open_rows = ledger.open_positions(conn)
    position = next((row for row in open_rows if row["symbol"] == spec.symbol), None)
    if position is None:
        return _store(
            ledger,
            conn,
            event,
            "IGNORED_NO_POSITION",
            "no open position",
        )

    closed = ledger.closed_pnls(conn)
    equity_before = current_equity(
        config.starting_equity, [pnl for _, pnl in closed]
    )
    contract = spec_for_symbol(config, position["symbol"])
    pnl = realized_pnl(
        position["side"],
        position["entry_price"],
        payload.price,
        position["qty"],
        contract.contract_size,
    )
    equity_after = equity_before + pnl
    event_id = _insert_status(
        ledger, conn, event, "ACCEPTED_CLOSE", "paper position closed"
    )
    ledger.close_position(
        conn,
        int(position["id"]),
        payload.price,
        payload.bar_time,
        event_id,
        float(pnl),
    )
    ledger.insert_order(
        conn,
        {
            "event_id": event_id,
            "position_id": int(position["id"]),
            "symbol": position["symbol"],
            "side": position["side"],
            "order_kind": "CLOSE",
            "qty": position["qty"],
            "fill_price": payload.price,
            "stop_loss": position["stop_loss"],
            "take_profit": position["take_profit"],
            "risk_usd": position["risk_usd"],
            "equity_before": float(equity_before),
            "filled_at": event["received_at"],
        },
    )
    event["realized_pnl"] = float(pnl)
    event["equity_after"] = float(equity_after)
    event["exit_price"] = payload.price
    event["close_side"] = position["side"]
    event["close_qty"] = position["qty"]
    body = _body(
        "ACCEPTED_CLOSE",
        event["alert_id"],
        "paper position closed",
        symbol=spec.symbol,
        exit_price=payload.price,
        realized_pnl=float(pnl),
    )
    return 200, body, event


def _store(
    ledger: Ledger,
    conn: sqlite3.Connection,
    event: dict,
    status: str,
    reason: str,
    *,
    notify: bool = True,
    extra: dict | None = None,
) -> tuple[int, dict, dict]:
    _insert_status(ledger, conn, event, status, reason)
    event["notify"] = notify
    body = _body(status, event.get("alert_id"), reason, **(extra or {}))
    return _HTTP.get(status, 200), body, event


def _insert_status(ledger, conn, event, status: str, reason: str) -> int:
    event["event_status"] = status
    event["http_status"] = _HTTP.get(status, 200)
    event["reason"] = reason
    event["notify"] = status != "DUPLICATE_IGNORED"
    return ledger.insert_event(conn, event)


def _finish(
    config: Config,
    ledger: Ledger,
    notifier: TelegramNotifier,
    event: dict,
    status: str,
    reason: str,
    redacted: dict,
    *,
    alert_id: str | None,
) -> tuple[int, dict]:
    event["event_status"] = status
    event["http_status"] = _HTTP.get(status, 200)
    event["reason"] = reason
    event["payload_redacted"] = _dump(redacted)
    event["alert_id"] = alert_id
    event["notify"] = True
    with ledger.transaction() as conn:
        ledger.insert_event(conn, event)
    _notify(config, notifier, event)
    return event["http_status"], _body(status, alert_id, reason)


def _notify(config: Config, notifier: TelegramNotifier, event: dict) -> None:
    if not event.get("notify", True):
        return
    status = event["event_status"]
    if status == "DUPLICATE_IGNORED":
        return
    text = _message(config, event)
    symbol = event.get("symbol")
    notifier.emit(int(event["seq"]), status, symbol, text)


def _message(config: Config, event: dict) -> str:
    status = event["event_status"]
    spec = None
    if event.get("symbol"):
        try:
            spec = spec_for_symbol(config, event["symbol"])
        except KeyError:
            spec = None
    if status == "ACCEPTED_OPEN" and spec is not None:
        return format_open_message(
            spec,
            event["side"],
            event["qty_opened"],
            event["price"],
            event["stop_loss"],
            event.get("take_profit"),
            event["risk_opened"],
            config.risk_pct,
            event["strategy"],
            event["timeframe"],
            event["bar_time"],
        )
    if status == "ACCEPTED_CLOSE" and spec is not None:
        return format_close_message(
            spec,
            event["close_side"],
            event["close_qty"],
            event["exit_price"],
            event["realized_pnl"],
            event["equity_after"],
            event["strategy"],
            event["timeframe"],
            event["bar_time"],
        )
    display_symbol = event.get("symbol")
    if status == "REJECTED_SCHEMA" and not display_symbol:
        display_symbol = event.get("tv_symbol")
    if status == "REJECTED_UNMAPPED_SYMBOL":
        display_symbol = event.get("tv_symbol")
    return format_notice(
        status,
        event["reason"],
        symbol=display_symbol,
        side=event.get("side"),
        strategy=event.get("strategy"),
        timeframe=event.get("timeframe"),
        bar_time=event.get("bar_time"),
    )


def _event(seq: int, received_at: str) -> dict:
    return {
        "seq": seq,
        "received_at": received_at,
        "bar_time": None,
        "alert_id": None,
        "idempotency_key": None,
        "strategy": None,
        "tv_symbol": None,
        "symbol": None,
        "timeframe": None,
        "side": None,
        "price": None,
        "stop_loss": None,
        "take_profit": None,
        "event_status": None,
        "http_status": None,
        "reason": None,
        "payload_redacted": None,
        "notify": True,
    }


def _event_from_payload(seq: int, received_at: str, payload: WebhookPayload, redacted: dict) -> dict:
    event = _event(seq, received_at)
    event.update(
        {
            "bar_time": payload.bar_time,
            "alert_id": payload.alert_id,
            "strategy": payload.strategy,
            "tv_symbol": payload.symbol,
            "timeframe": payload.timeframe,
            "side": payload.side,
            "price": payload.price,
            "stop_loss": payload.stop_loss,
            "take_profit": payload.take_profit,
            "payload_redacted": _dump(redacted),
        }
    )
    return event


def _peek(data: dict, event: dict) -> None:
    """Copy non-secret fields onto an auth or schema failure for the audit row."""
    strategy = data.get("strategy")
    if isinstance(strategy, str) and 1 <= len(strategy) <= 64:
        event["strategy"] = strategy
    symbol = data.get("symbol")
    if isinstance(symbol, str) and 1 <= len(symbol) <= 64:
        event["tv_symbol"] = symbol
    timeframe = data.get("timeframe")
    if isinstance(timeframe, str) and 1 <= len(timeframe) <= 16:
        event["timeframe"] = timeframe
    side = data.get("side")
    if isinstance(side, str) and side in ("BUY", "SELL", "FLAT"):
        event["side"] = side
    alert_id = data.get("alert_id")
    if isinstance(alert_id, str) and 1 <= len(alert_id) <= 128:
        event["alert_id"] = alert_id
    bar_time = data.get("bar_time")
    if isinstance(bar_time, str) and parse_bar_time(bar_time) is not None:
        event["bar_time"] = bar_time
    for source, dest in (
        ("price", "price"),
        ("stop_loss", "stop_loss"),
        ("take_profit", "take_profit"),
    ):
        if source in data:
            number = coerce_number(data.get(source))
            if number is not None:
                event[dest] = number


def _body(status: str, alert_id: str | None, reason: str, **extra: Any) -> dict:
    body: dict[str, Any] = {
        "status": _RESPONSE_STATUS[status],
        "event_status": status,
        "alert_id": alert_id,
        "reason": reason,
    }
    body.update(extra)
    return body


def _load_json(raw: bytes) -> tuple[Any, bool]:
    try:
        text = raw.decode("utf-8")
        return json.loads(text), False
    except Exception:
        return None, True


def redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: ("***" if key == "secret" else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
