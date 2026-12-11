"""Pydantic payload model and the ordered validation rules for a webhook body."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

_BAR_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")


class SchemaError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class WebhookPayload(BaseModel):
    """Validated alert after the secret check. `secret` is always redacted."""

    model_config = ConfigDict(extra="ignore")

    secret: str
    alert_id: Optional[str] = None
    strategy: str = Field(min_length=1, max_length=64)
    symbol: str = Field(min_length=1)
    timeframe: str = Field(min_length=1)
    side: str
    bar_time: str
    price: float = Field(gt=0)
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None

    @model_validator(mode="after")
    def _stop_rules(self) -> "WebhookPayload":
        if self.side not in ("BUY", "SELL", "FLAT"):
            raise ValueError("invalid side")
        if self.side in ("BUY", "SELL"):
            if self.stop_loss is None:
                raise ValueError("stop_loss is required")
            if self.stop_loss <= 0:
                raise ValueError("stop_loss must be > 0")
            if self.side == "BUY" and not self.stop_loss < self.price:
                raise ValueError("stop_loss must be below price for BUY")
            if self.side == "SELL" and not self.stop_loss > self.price:
                raise ValueError("stop_loss must be above price for SELL")
        elif self.stop_loss is not None and self.stop_loss <= 0:
            raise ValueError("stop_loss must be > 0")
        if self.take_profit is not None and self.take_profit <= 0:
            raise ValueError("take_profit must be > 0")
        parsed = parse_bar_time(self.bar_time)
        if parsed is None:
            raise ValueError("bar_time must be ISO 8601 UTC ending in Z")
        if self.alert_id is not None and not (1 <= len(self.alert_id) <= 128):
            raise ValueError("alert_id must be 1-128 characters")
        return self

    @property
    def bar_time_utc(self) -> datetime:
        parsed = parse_bar_time(self.bar_time)
        if parsed is None:
            raise SchemaError("bar_time must be ISO 8601 UTC ending in Z")
        return parsed


def parse_bar_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not _BAR_TIME.match(value):
        return None
    try:
        if "." in value:
            parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
        else:
            parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def coerce_number(value: object) -> float | None:
    """Accept JSON numbers and numeric strings. Reject anything else."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return number


def parse_payload(data: object) -> WebhookPayload:
    """Validate a JSON value that has already passed the secret check.

    Checks run in field order and stop at the first schema problem.
    """
    if not isinstance(data, dict):
        raise SchemaError("JSON body must be an object")

    if "alert_id" in data and data["alert_id"] is not None:
        alert_id = data["alert_id"]
        if not isinstance(alert_id, str):
            raise SchemaError("alert_id must be a string")
        if alert_id != "" and not (1 <= len(alert_id) <= 128):
            raise SchemaError("alert_id must be 1-128 characters")
        alert_id = alert_id or None
    else:
        alert_id = None

    strategy = _required_string(data, "strategy", "missing field: strategy")
    if not (1 <= len(strategy) <= 64):
        raise SchemaError("strategy must be 1-64 characters")

    symbol = _required_string(data, "symbol", "missing field: symbol")
    timeframe = _required_string(data, "timeframe", "missing field: timeframe")

    if "side" not in data or data["side"] is None:
        raise SchemaError("missing field: side")
    side = data["side"]
    if side not in ("BUY", "SELL", "FLAT"):
        raise SchemaError("invalid side")

    if "bar_time" not in data or data["bar_time"] is None:
        raise SchemaError("missing field: bar_time")
    bar_time = data["bar_time"]
    if not isinstance(bar_time, str) or parse_bar_time(bar_time) is None:
        raise SchemaError("bar_time must be ISO 8601 UTC ending in Z")

    if "price" not in data or data["price"] is None:
        raise SchemaError("missing field: price")
    price = coerce_number(data["price"])
    if price is None:
        raise SchemaError("price must be a number")
    if price <= 0:
        raise SchemaError("price must be > 0")

    stop_loss = _optional_number(data, "stop_loss")
    if side in ("BUY", "SELL"):
        if "stop_loss" not in data or data["stop_loss"] is None:
            raise SchemaError("stop_loss is required")
        if stop_loss is None:
            raise SchemaError("stop_loss must be a number")
        if stop_loss <= 0:
            raise SchemaError("stop_loss must be > 0")
        if side == "BUY" and not stop_loss < price:
            raise SchemaError("stop_loss must be below price for BUY")
        if side == "SELL" and not stop_loss > price:
            raise SchemaError("stop_loss must be above price for SELL")
    elif "stop_loss" in data and data["stop_loss"] is not None:
        if stop_loss is None:
            raise SchemaError("stop_loss must be a number")
        if stop_loss <= 0:
            raise SchemaError("stop_loss must be > 0")

    take_profit = None
    if "take_profit" in data and data["take_profit"] is not None:
        take_profit = coerce_number(data["take_profit"])
        if take_profit is None:
            raise SchemaError("take_profit must be a number")
        if take_profit <= 0:
            raise SchemaError("take_profit must be > 0")

    try:
        return WebhookPayload.model_validate(
            {
                "secret": "***",
                "alert_id": alert_id,
                "strategy": strategy,
                "symbol": symbol,
                "timeframe": timeframe,
                "side": side,
                "bar_time": bar_time,
                "price": price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
            }
        )
    except ValidationError as exc:
        raise SchemaError("payload failed validation") from exc


def _required_string(data: dict, key: str, missing: str) -> str:
    if key not in data or data[key] is None:
        raise SchemaError(missing)
    value = data[key]
    if not isinstance(value, str) or value == "":
        if key == "strategy":
            raise SchemaError("strategy must be 1-64 characters")
        raise SchemaError(f"{key} is required")
    return value


def _optional_number(data: dict, key: str) -> float | None:
    if key not in data or data[key] is None:
        return None
    return coerce_number(data[key])
