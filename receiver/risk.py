"""Fixed-percent position sizing and the daily-loss guardrail."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from receiver.config import Config, ConfigError, SymbolSpec

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class SizeResult:
    qty: float
    risk_usd: float
    risk_amount: float
    below_min: bool


def money(value: Decimal | float | int | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


def floor_to_step(raw: float, step: float) -> float:
    """Round down to `step`, with a 1e-9 epsilon so float noise does not drop a step."""
    steps = math.floor((raw + 1e-9) / step)
    if steps < 0:
        steps = 0
    qty = Decimal(steps) * Decimal(str(step))
    return float(qty)


def size_position(
    config: Config,
    spec: SymbolSpec,
    equity: Decimal,
    price: float,
    stop_loss: float,
) -> SizeResult:
    """Size a paper order at risk_pct of current equity from the stop distance.

    Quantity is rounded down to qty_step and capped at max_qty. A result below
    min_qty is rejected by the caller (REJECTED_MIN_SIZE).
    """
    if spec.quote_currency not in ("USD", "USDT"):
        raise ConfigError(
            f"{spec.ticker}: quote_currency must be USD or USDT "
            "(no currency conversion in this showcase)"
        )
    risk_amount = equity * Decimal(str(config.risk_pct)) / Decimal("100")
    distance = abs(Decimal(str(price)) - Decimal(str(stop_loss)))
    loss_per_unit = distance * Decimal(str(spec.contract_size))
    if loss_per_unit <= 0:
        return SizeResult(0.0, 0.0, float(money(risk_amount)), True)

    raw = float(risk_amount / loss_per_unit)
    qty = floor_to_step(raw, spec.qty_step)
    if qty > spec.max_qty:
        qty = float(spec.max_qty)
    if qty < spec.min_qty:
        return SizeResult(float(qty), 0.0, float(risk_amount), True)

    qty_d = Decimal(str(qty))
    risk_usd = money(qty_d * distance * Decimal(str(spec.contract_size)))
    return SizeResult(
        qty=float(qty_d),
        risk_usd=float(risk_usd),
        risk_amount=float(risk_amount),
        below_min=False,
    )


def current_equity(starting_equity: float, realized_pnls: list[float]) -> Decimal:
    total = Decimal(str(starting_equity))
    for pnl in realized_pnls:
        total += money(pnl)
    return total


def day_start_equity(
    starting_equity: float,
    closed: list[tuple[str, float]],
    today: str,
) -> Decimal:
    """Starting equity plus realized PnL from positions closed on earlier UTC days."""
    prior = [pnl for day, pnl in closed if day < today]
    return current_equity(starting_equity, prior)


def pnl_on_day(closed: list[tuple[str, float]], today: str) -> Decimal:
    return current_equity(0, [pnl for day, pnl in closed if day == today])


def daily_loss_hit(
    config: Config,
    day_start: Decimal,
    today_pnl: Decimal,
) -> bool:
    """True when today's realized PnL is at or past the daily loss limit."""
    limit = day_start * Decimal(str(config.daily_loss_limit_pct)) / Decimal("100")
    return today_pnl <= -limit


def realized_pnl(
    side: str,
    entry_price: float,
    exit_price: float,
    qty: float,
    contract_size: float,
) -> Decimal:
    """direction * (exit - entry) * qty * contract_size, rounded to cents.

    direction is +1 for a long opened by BUY and -1 for a short opened by SELL.
    """
    direction = Decimal(1) if side == "BUY" else Decimal(-1)
    pnl = (
        direction
        * (Decimal(str(exit_price)) - Decimal(str(entry_price)))
        * Decimal(str(qty))
        * Decimal(str(contract_size))
    )
    return money(pnl)
