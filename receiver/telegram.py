"""Telegram-format notifications. Dry-run is the default; live send is optional."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

import httpx

from receiver.config import SymbolSpec
from receiver.schemas import parse_bar_time


def step_decimals(step: float) -> int:
    exponent = Decimal(str(step)).normalize().as_tuple().exponent
    return max(0, -int(exponent))


def format_number(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}"


def format_price(value: float, spec: SymbolSpec) -> str:
    return format_number(value, step_decimals(spec.price_step))


def format_qty(value: float, spec: SymbolSpec) -> str:
    return format_number(value, step_decimals(spec.qty_step))


def format_pct(risk_pct: float) -> str:
    quantized = Decimal(str(risk_pct))
    if quantized == quantized.quantize(Decimal("0.1")):
        return f"{risk_pct:.1f}%"
    return f"{risk_pct:.2f}%"


def format_bar(bar_time: str) -> str:
    parsed = parse_bar_time(bar_time)
    if parsed is None:
        return bar_time
    return parsed.strftime("%Y-%m-%d %H:%M UTC")


def _footer() -> str:
    return "Paper-only coding sample. Not trading advice."


def _strategy_line(strategy: str, timeframe: str, bar_time: str) -> str:
    return f"Strategy {strategy} | {timeframe} | bar {format_bar(bar_time)}"


def format_open_message(
    spec: SymbolSpec,
    side: str,
    qty: float,
    price: float,
    stop_loss: float,
    take_profit: float | None,
    risk_usd: float,
    risk_pct: float,
    strategy: str,
    timeframe: str,
    bar_time: str,
) -> str:
    take = format_price(take_profit, spec) if take_profit is not None else "—"
    lines = [
        (
            f"[Paper Ledger] OPEN {spec.symbol} {side} "
            f"{format_qty(qty, spec)} {spec.quantity_unit} @ {format_price(price, spec)}"
        ),
        (
            f"SL {format_price(stop_loss, spec)} | TP {take} | "
            f"risk {risk_usd:.2f} USD ({format_pct(risk_pct)})"
        ),
        _strategy_line(strategy, timeframe, bar_time),
        _footer(),
    ]
    return "\n".join(lines)


def format_close_message(
    spec: SymbolSpec,
    side: str,
    qty: float,
    exit_price: float,
    realized_pnl: float,
    equity: float,
    strategy: str,
    timeframe: str,
    bar_time: str,
) -> str:
    lines = [
        (
            f"[Paper Ledger] CLOSE {spec.symbol} {side} "
            f"{format_qty(qty, spec)} {spec.quantity_unit} @ "
            f"{format_price(exit_price, spec)}"
        ),
        f"Realized PnL {realized_pnl:.2f} USD | equity {equity:.2f} USD",
        _strategy_line(strategy, timeframe, bar_time),
        _footer(),
    ]
    return "\n".join(lines)


def format_notice(
    event_status: str,
    reason: str,
    *,
    symbol: str | None = None,
    side: str | None = None,
    strategy: str | None = None,
    timeframe: str | None = None,
    bar_time: str | None = None,
) -> str:
    """Rejections, ignored closes, and auth failures.

    Auth failures carry no payload content beyond "invalid secret".
    """
    if event_status == "REJECTED_AUTH":
        return "\n".join(
            [
                "[Paper Ledger] REJECTED - REJECTED_AUTH",
                "Reason: invalid secret",
                _footer(),
            ]
        )
    label = "IGNORED" if event_status.startswith("IGNORED") else "REJECTED"
    if symbol and side:
        head = f"[Paper Ledger] {label} {symbol} {side} - {event_status}"
    else:
        head = f"[Paper Ledger] {label} - {event_status}"
    lines = [head, f"Reason: {reason}"]
    if strategy and timeframe and bar_time and parse_bar_time(bar_time) is not None:
        lines.append(_strategy_line(strategy, timeframe, bar_time))
    lines.append(_footer())
    return "\n".join(lines)


def default_send(token: str, chat_id: str, text: str) -> None:
    """POST a Telegram sendMessage. The token is not logged by this function."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    response = httpx.post(
        url,
        json={"chat_id": chat_id, "text": text},
        timeout=10.0,
    )
    response.raise_for_status()


class TelegramNotifier:
    """Append every non-duplicate decision to the dry-run log and JSONL file."""

    def __init__(self, output_dir: str, dry_run: bool, sender=None):
        self.output_dir = Path(output_dir)
        self.log_path = self.output_dir / "telegram_dry_run.log"
        self.jsonl_path = self.output_dir / "telegram_dry_run.jsonl"
        self.dry_run = dry_run
        self.sender = sender or default_send

    def reset(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.log_path.write_text("", encoding="utf-8")
        self.jsonl_path.write_text("", encoding="utf-8")

    def emit(
        self,
        seq: int,
        event_status: str,
        symbol: str | None,
        text: str,
    ) -> bool:
        if event_status == "DUPLICATE_IGNORED":
            return False
        sent = self._deliver(text)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "seq": seq,
            "event_status": event_status,
            "symbol": symbol,
            "text": text,
            "sent": sent,
        }
        with self.jsonl_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._rewrite_log()
        return sent

    def _deliver(self, text: str) -> bool:
        if self.dry_run:
            return True
        token = os.environ.get("TELEGRAM_BOT_TOKEN") or ""
        chat_id = os.environ.get("TELEGRAM_CHAT_ID") or ""
        if not token or not chat_id:
            return False
        try:
            self.sender(token, chat_id, text)
        except Exception:
            return False
        return True

    def _rewrite_log(self) -> None:
        texts: list[str] = []
        if self.jsonl_path.exists():
            with self.jsonl_path.open(encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    texts.append(json.loads(line)["text"])
        body = ("\n\n".join(texts) + "\n") if texts else ""
        self.log_path.write_text(body, encoding="utf-8")
