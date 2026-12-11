"""Load and validate config.yaml, with the WEBHOOK_SECRET environment override."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "config.yaml"

ALLOWED_QUOTES = ("USD", "USDT")


class ConfigError(Exception):
    """Raised when config.yaml (or an environment override) is invalid."""


@dataclass
class SymbolSpec:
    ticker: str
    symbol: str
    quantity_unit: str
    contract_size: float
    price_step: float
    qty_step: float
    min_qty: float
    max_qty: float
    quote_currency: str


@dataclass
class Config:
    webhook_secret: str
    db_path: str
    output_dir: str
    starting_equity: float
    risk_pct: float
    max_open_positions: int
    daily_loss_limit_pct: float
    trading_enabled: bool
    dry_run: bool
    symbol_map: dict[str, SymbolSpec]
    config_path: str = ""


def load_config(path: str | Path | None = None) -> Config:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"config file is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config file must be a YAML mapping")

    base = config_path.resolve().parent
    secret = _secret(raw)
    starting_equity = _number(raw, "starting_equity")
    risk_pct = _number(raw, "risk_pct")
    daily_loss_limit_pct = _number(raw, "daily_loss_limit_pct")
    max_open_positions = _int(raw, "max_open_positions")
    trading_enabled = _bool(raw, "trading_enabled")
    dry_run = _bool(raw, "dry_run")
    db_path = _path(base, _string(raw, "db_path"))
    output_dir = _path(base, _string(raw, "output_dir"))
    symbol_map = _symbols(raw.get("symbol_map"))

    if not secret:
        raise ConfigError("webhook_secret must be a non-empty string")
    if starting_equity <= 0:
        raise ConfigError(
            f"starting_equity must be > 0, got {starting_equity}"
        )
    if not (0 < risk_pct <= 10):
        raise ConfigError(f"risk_pct must be > 0 and <= 10, got {risk_pct}")
    if max_open_positions < 1:
        raise ConfigError(
            f"max_open_positions must be >= 1, got {max_open_positions}"
        )
    if not (0 < daily_loss_limit_pct <= 100):
        raise ConfigError(
            "daily_loss_limit_pct must be > 0 and <= 100, "
            f"got {daily_loss_limit_pct}"
        )
    if not symbol_map:
        raise ConfigError("symbol_map must contain at least one ticker")

    return Config(
        webhook_secret=secret,
        db_path=db_path,
        output_dir=output_dir,
        starting_equity=float(starting_equity),
        risk_pct=float(risk_pct),
        max_open_positions=max_open_positions,
        daily_loss_limit_pct=float(daily_loss_limit_pct),
        trading_enabled=trading_enabled,
        dry_run=dry_run,
        symbol_map=symbol_map,
        config_path=str(config_path.resolve()),
    )


def _secret(raw: dict) -> str:
    if "WEBHOOK_SECRET" in os.environ:
        value = os.environ["WEBHOOK_SECRET"]
    else:
        value = raw.get("webhook_secret")
    if not isinstance(value, str):
        raise ConfigError("webhook_secret must be a string")
    return value


def _string(raw: dict, key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a non-empty string")
    return value


def _number(raw: dict, key: str) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} must be a number")
    return float(value)


def _int(raw: dict, key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} must be an integer")
    return value


def _bool(raw: dict, key: str) -> bool:
    value = raw.get(key)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} must be true or false")
    return value


def _path(base: Path, value: str) -> str:
    path = Path(value)
    if not path.is_absolute():
        path = base / path
    return str(path)


def _symbols(raw: object) -> dict[str, SymbolSpec]:
    if not isinstance(raw, dict):
        raise ConfigError("symbol_map must be a mapping of ticker to contract spec")
    specs: dict[str, SymbolSpec] = {}
    for ticker, row in raw.items():
        if not isinstance(ticker, str) or not ticker:
            raise ConfigError("symbol_map ticker must be a non-empty string")
        if not isinstance(row, dict):
            raise ConfigError(f"symbol_map.{ticker} must be a mapping")
        symbol = row.get("symbol")
        unit = row.get("quantity_unit")
        quote = row.get("quote_currency")
        if not isinstance(symbol, str) or not symbol:
            raise ConfigError(f"{ticker}: symbol must be a non-empty string")
        if not isinstance(unit, str) or not unit:
            raise ConfigError(f"{ticker}: quantity_unit must be a non-empty string")
        if quote not in ALLOWED_QUOTES:
            raise ConfigError(
                f"{ticker}: quote_currency must be USD or USDT, got {quote!r}"
            )
        contract_size = _pos(row, "contract_size", ticker)
        price_step = _pos(row, "price_step", ticker)
        qty_step = _pos(row, "qty_step", ticker)
        min_qty = _pos(row, "min_qty", ticker)
        max_qty = _pos(row, "max_qty", ticker)
        if min_qty > max_qty:
            raise ConfigError(
                f"{ticker}: min_qty must be <= max_qty, got {min_qty} > {max_qty}"
            )
        specs[ticker] = SymbolSpec(
            ticker=ticker,
            symbol=symbol,
            quantity_unit=unit,
            contract_size=contract_size,
            price_step=price_step,
            qty_step=qty_step,
            min_qty=min_qty,
            max_qty=max_qty,
            quote_currency=quote,
        )
    return specs


def _pos(row: dict, key: str, ticker: str) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{ticker}: {key} must be a number")
    number = float(value)
    if number <= 0:
        raise ConfigError(f"{ticker}: {key} must be > 0, got {number}")
    return number
