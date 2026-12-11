"""FastAPI app: POST /webhook and GET /health. Paper-only."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from receiver.config import Config
from receiver.ledger import Ledger
from receiver.pipeline import process_webhook
from receiver.telegram import TelegramNotifier


def create_app(
    config: Config,
    *,
    clock: Callable[[], datetime] | None = None,
    seq_source: Callable[[], int] | None = None,
    telegram_sender: Callable | None = None,
) -> FastAPI:
    ledger = Ledger(config.db_path)
    ledger.init()
    notifier = TelegramNotifier(
        config.output_dir,
        config.dry_run,
        sender=telegram_sender,
    )
    app = FastAPI(
        title="TradingView Webhook Alert Receiver + Paper Ledger & Dashboard",
        description="Paper-only receiver. It places no live orders.",
    )
    app.state.config = config
    app.state.ledger = ledger
    app.state.notifier = notifier
    app.state.clock = clock or (lambda: datetime.now(timezone.utc))
    app.state.seq_source = seq_source

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "paper_only": True}

    @app.post("/webhook")
    async def webhook(request: Request) -> JSONResponse:
        raw = await request.body()
        if app.state.seq_source is not None:
            seq = int(app.state.seq_source())
        else:
            seq = app.state.ledger.next_seq()
        received_at = format_received(app.state.clock())
        http_status, body = process_webhook(
            config=app.state.config,
            ledger=app.state.ledger,
            notifier=app.state.notifier,
            raw=raw,
            received_at=received_at,
            seq=seq,
        )
        return JSONResponse(body, status_code=http_status)

    return app


def format_received(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    else:
        moment = moment.astimezone(timezone.utc)
    moment = moment.replace(microsecond=0)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
