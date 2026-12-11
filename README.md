# TradingView Webhook Alert Receiver + Paper Ledger & Dashboard

## What this is

A FastAPI service receives TradingView webhook alerts, checks a shared secret, validates the JSON, ignores duplicates, maps the ticker, sizes a paper order from the stop distance, and applies guardrails before anything is recorded. Accepted alerts become rows in a SQLite paper ledger. Every decision is written as a Telegram-format notification and shown in a read-only Streamlit dashboard. A Pine v6 indicator emits the same JSON. This is a coding showcase for the Python offer, with a bridge to the TradingView offer. It is paper-only.

## Features

- Receive TradingView alerts on your own server: `POST /webhook` accepts `application/json` and `text/plain`, and `pine/tv_webhook_sender.pine` emits the same payload.
- Secure the endpoint: the shared secret is compared with `hmac.compare_digest`. A wrong, missing, or non-string secret returns HTTP 401. The received secret is never stored.
- No double orders from repeated alerts: the same `alert_id` (or a deterministic hash when it is missing) returns HTTP 200 `duplicate_ignored` and does not create another order.
- Risk-based sizing and guardrails: quantity is 1% of paper equity divided by the stop distance, rounded down to the quantity step, with a kill switch, one open position per symbol, a max open-position count, a daily loss limit, and a minimum size.
- An audit trail of every decision: each request, including 401 and 422, is one row in `webhook_events` with a status and a short reason, shown in the dashboard decision log.
- Telegram notifications: dry-run messages are appended to `outputs/telegram_dry_run.log`. A live send is optional and off by default.
- Tested and reproducible: `data/sample_webhooks.jsonl` is replayed deterministically with `python -m receiver replay`, and `pytest -q` covers the pipeline offline.

## Setup guide

Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m receiver replay
streamlit run app.py
pytest -q
```

`python -m receiver replay` rebuilds `outputs/demo_ledger.db`, `outputs/telegram_dry_run.log`, `outputs/telegram_dry_run.jsonl`, and `outputs/replay_summary.json` from the committed fixture. The dashboard only reads those files.

Optional local server:

```bash
python -m receiver serve --port 8000
```

That process keeps a separate ledger at `outputs/live_ledger.db` (not part of the demo replay, and not committed). `GET /health` returns `{"status": "ok", "paper_only": true}`.

Set a secret other than the demo value:

```bash
export WEBHOOK_SECRET="your-secret"
```

`WEBHOOK_SECRET` overrides `webhook_secret` in `config.yaml`. The demo value used by the replay and the tests is `demo-webhook-secret`.

Live Telegram is off unless all three of these are true: `dry_run: false` in `config.yaml`, and both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set. The receiver then `POST`s `https://api.telegram.org/bot<token>/sendMessage`. The token is never written to the database, the logs, or the notification text. If the send fails, the webhook response does not change and the JSONL row is stored with `sent: false`.

Pine sender: open `pine/tv_webhook_sender.pine` in TradingView, replace the placeholder secret input, and create an alert with condition **Any alert() function call**. This repository does not deploy a host and does not open a tunnel. To let TradingView reach the receiver, put `python -m receiver serve` behind a public HTTPS URL that you control and set the alert webhook URL to `https://<your-host>/webhook`. TradingView cannot set custom headers, so the secret is a field in the JSON body.

## Webhook payload

The body is JSON, sent as `application/json` or `text/plain`. Both are parsed as JSON. Unknown fields are ignored. Numbers may be sent as numeric strings (`"1.0523"`) and are converted; anything else non-numeric is a schema error.

```json
{
  "secret": "demo-webhook-secret",
  "alert_id": "ema-cross-demo-EURUSD-60-BUY-2026-12-08T08:00:00Z",
  "strategy": "EMA Cross Demo",
  "symbol": "OANDA:EURUSD",
  "timeframe": "60",
  "side": "BUY",
  "bar_time": "2026-12-08T08:00:00Z",
  "price": 1.0523,
  "stop_loss": 1.0498,
  "take_profit": 1.0573
}
```

| Field | Type | Required | Rule |
| --- | --- | --- | --- |
| secret | string | yes | compared with the configured secret |
| alert_id | string | no | 1–128 characters; if missing or empty, computed (see Idempotency) |
| strategy | string | yes | 1–64 characters |
| symbol | string | yes | TradingView ticker, for example `OANDA:EURUSD` |
| timeframe | string | yes | TradingView interval text, for example `15`, `60`, `240`, `D` |
| side | string | yes | exactly `BUY`, `SELL`, or `FLAT` (case-sensitive) |
| bar_time | string | yes | ISO 8601 UTC ending in `Z`; this is the event time used for the trading day and for ordering |
| price | number | yes | > 0; entry price for `BUY` / `SELL`, exit price for `FLAT` |
| stop_loss | number | for BUY / SELL | > 0; `BUY`: `stop_loss < price`; `SELL`: `stop_loss > price`; ignored for `FLAT` |
| take_profit | number | no | > 0 if present; stored only, never simulated |

## Decision pipeline

Every request gets exactly one status. Checks run in this order and stop at the first failure.

| Step | Check | Failure status | HTTP | Response `status` |
| --- | --- | --- | --- | --- |
| 1 | Secret: `hmac.compare_digest` on UTF-8 bytes. Missing, non-string, or wrong secret fails | `REJECTED_AUTH` | 401 | `rejected_auth` |
| 2 | Body is valid JSON and passes the schema, including the stop-loss side rule | `REJECTED_SCHEMA` | 422 | `rejected_schema` |
| 3 | Idempotency key not seen before among events that passed steps 1–2 | `DUPLICATE_IGNORED` | 200 | `duplicate_ignored` |
| 4 | Symbol maps through `symbol_map` in `config.yaml` | `REJECTED_UNMAPPED_SYMBOL` | 200 | `rejected` |
| 5a | `BUY` / `SELL`: kill switch `trading_enabled` is true | `REJECTED_KILL_SWITCH` | 200 | `rejected` |
| 5b | `BUY` / `SELL`: no open position on that symbol | `REJECTED_SYMBOL_OPEN` | 200 | `rejected` |
| 5c | `BUY` / `SELL`: open positions < `max_open_positions` | `REJECTED_MAX_POSITIONS` | 200 | `rejected` |
| 5d | `BUY` / `SELL`: today's realized PnL > −`daily_loss_limit_pct` % of day-start equity | `REJECTED_DAILY_LOSS` | 200 | `rejected` |
| 5e | `BUY` / `SELL`: sized quantity ≥ minimum size | `REJECTED_MIN_SIZE` | 200 | `rejected` |
| 6a | `BUY` / `SELL`: open paper position | `ACCEPTED_OPEN` | 200 | `accepted` |
| 6b | `FLAT`: an open position exists on that symbol → close it | `ACCEPTED_CLOSE` | 200 | `accepted` |
| 6c | `FLAT`: no open position on that symbol | `IGNORED_NO_POSITION` | 200 | `ignored` |

Rules:

- Every request, including 401 and 422, writes one row to `webhook_events` with its status and a short reason.
- The configured secret comes from `WEBHOOK_SECRET` if that variable is set, otherwise from `webhook_secret` in `config.yaml`. The received secret is never written to the database, logs, outputs, or notifications. Stored payloads replace it with `"***"`. If the body is not valid JSON, step 1 cannot read a secret, so the event is `REJECTED_SCHEMA` (422).
- `FLAT` ignores the guardrails in steps 5a–5e. Closing a position reduces risk, so it is allowed when the kill switch is off or the daily loss limit is hit.
- A `BUY` or `SELL` on a symbol that already has an open position is rejected, never reversed. To reverse, the strategy sends `FLAT` first.
- Business rejections return HTTP 200 with `status: "rejected"` so TradingView does not treat them as delivery failures. Only auth (401) and schema (422) return error codes.
- Response body, all cases: `{"status", "event_status", "alert_id", "reason"}`. Accepted opens also return `symbol`, `side`, `qty`, and `risk_usd`. Accepted closes also return `symbol`, `exit_price`, and `realized_pnl`.
- `GET /health` returns `{"status": "ok", "paper_only": true}`.

## Idempotency

The key is `alert_id` when that field is present and non-empty. Otherwise it is `sha256("<strategy>|<symbol>|<timeframe>|<side>|<bar_time>")` in hex, computed from the raw field values as sent (the ticker before mapping).

The key is stored on `webhook_events.idempotency_key` for every event that passed auth and schema, whatever its later status. A rejected event consumes its key: a resent rejected alert is a duplicate, not a second attempt. Events rejected for auth or schema do not consume a key.

A duplicate returns HTTP 200 with `status: "duplicate_ignored"`, logs `DUPLICATE_IGNORED`, creates no order, changes no position, and sends no Telegram notification.

## Symbol mapping and risk sizing

The mapping is an exact string match on the ticker as sent. Any other ticker is `REJECTED_UNMAPPED_SYMBOL`. Adding a symbol means adding a row in `config.yaml`. Only USD-quoted symbols are in the demo, so no currency conversion is needed. `quote_currency` must be `USD` or `USDT`.

| TradingView ticker | Symbol | Quantity unit | Contract size (units per 1 qty) | Price step | Qty step | Min qty | Max qty | PnL currency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| OANDA:EURUSD | EURUSD | lots | 100,000 EUR | 0.00001 | 0.01 | 0.01 | 50 | USD (quote) |
| FX:GBPUSD | GBPUSD | lots | 100,000 GBP | 0.00001 | 0.01 | 0.01 | 50 | USD (quote) |
| OANDA:XAUUSD | XAUUSD | lots | 100 oz | 0.01 | 0.01 | 0.01 | 100 | USD |
| BINANCE:BTCUSDT | BTCUSDT | BTC | 1 BTC | 0.01 | 0.001 | 0.001 | 10 | USDT ≈ USD |

The paper account starts at `starting_equity` (10,000 USD). Current equity is starting equity plus the sum of realized PnL of all closed positions. The risk amount is `risk_pct` percent of current equity (default `1.0`). Stop distance is `abs(price − stop_loss)`. For a USD-quoted symbol, the loss for one quantity unit if the stop is hit is `stop_distance × contract_size`.

Raw quantity is the risk amount divided by that loss. Quantity is raw quantity rounded **down** to `qty_step`, with an epsilon of `1e-9` so float noise does not drop a step. If quantity is above `max_qty`, it is capped at `max_qty`. If it is below `min_qty`, the event is `REJECTED_MIN_SIZE`. Stored `risk_usd` is `quantity × stop distance × contract size`, rounded to 2 decimals.

Worked example at 10,000 USD equity and 100 USD risk:

- EURUSD BUY at 1.05230, stop 1.04980 → distance 0.00250 → loss per lot 250 USD → 0.40 lots → risk 100.00 USD.
- XAUUSD BUY at 2648.50, stop 2636.50 → distance 12.00 → loss per lot 1,200 USD → 0.08 lots → risk 96.00 USD.
- BTCUSDT BUY at 96500, stop 95200 → distance 1300 → 0.076 BTC → risk 98.80 USD.

## Guardrails

| Guardrail | Config key | Default | Status |
| --- | --- | --- | --- |
| Kill switch | trading_enabled | true | `REJECTED_KILL_SWITCH` when false |
| One open position per symbol | (fixed) | 1 | `REJECTED_SYMBOL_OPEN` |
| Max open positions | max_open_positions | 3 | `REJECTED_MAX_POSITIONS` |
| Daily realized loss limit | daily_loss_limit_pct | 3.0 | `REJECTED_DAILY_LOSS` |
| Minimum size | per symbol min qty | see the mapping table | `REJECTED_MIN_SIZE` |

The trading day is the UTC date of `bar_time`. Day-start equity is starting equity plus realized PnL of positions closed on earlier UTC days. Today's realized PnL is the sum of realized PnL of positions closed on that UTC day. A new `BUY` or `SELL` is rejected when today's realized PnL is less than or equal to −`daily_loss_limit_pct` percent of day-start equity. The limit resets on the next UTC day. `FLAT` is not subject to this check.

## Paper ledger

`python -m receiver replay` writes `outputs/demo_ledger.db`.

`webhook_events`: `id`, `seq`, `received_at`, `bar_time`, `alert_id`, `idempotency_key`, `strategy`, `tv_symbol`, `symbol`, `timeframe`, `side`, `price`, `stop_loss`, `take_profit`, `event_status`, `http_status`, `reason`, `payload_redacted`.

`paper_orders`: `id`, `event_id`, `position_id`, `symbol`, `side`, `order_kind` (`OPEN` or `CLOSE`), `qty`, `fill_price`, `stop_loss`, `take_profit`, `risk_usd`, `equity_before`, `filled_at`. Paper fills happen at the alert `price`.

`paper_positions`: `id`, `symbol`, `side`, `qty`, `entry_price`, `stop_loss`, `take_profit`, `risk_usd`, `opened_at`, `open_event_id`, `status` (`OPEN` or `CLOSED`), `exit_price`, `closed_at`, `close_event_id`, `realized_pnl`.

Realized PnL on `FLAT` is `direction × (exit_price − entry_price) × qty × contract_size`, with `direction = +1` for a long opened by `BUY` and `−1` for a short opened by `SELL`, rounded to 2 decimals. There is no spread, slippage, commission, or swap.

`received_at` for a replayed event is `bar_time` plus a fixture offset of `seq` seconds, so two replays match. For a live request it is the server UTC time. All ledger times are UTC.

## Telegram notifications

One plain-text message is written per event except `DUPLICATE_IGNORED`.

Accepted open:

```text
[Paper Ledger] OPEN EURUSD BUY 0.40 lots @ 1.05230
SL 1.04980 | TP 1.05730 | risk 100.00 USD (1.0%)
Strategy EMA Cross Demo | 60 | bar 2026-12-08 08:00 UTC
Paper-only coding sample. Not trading advice.
```

Accepted close:

```text
[Paper Ledger] CLOSE EURUSD BUY 0.40 lots @ 1.04910
Realized PnL -128.00 USD | equity 9872.00 USD
Strategy EMA Cross Demo | 60 | bar 2026-12-08 14:00 UTC
Paper-only coding sample. Not trading advice.
```

Rejections and ignored closes:

```text
[Paper Ledger] REJECTED GBPUSD BUY - REJECTED_MAX_POSITIONS
Reason: 3 open positions (limit 3)
Strategy EMA Cross Demo | 60 | bar 2026-12-08 11:00 UTC
Paper-only coding sample. Not trading advice.
```

Auth failures are notified without any payload content beyond "invalid secret".

Dry-run is the default (`dry_run: true`). Messages are appended to `outputs/telegram_dry_run.log`, separated by a blank line, and also to `outputs/telegram_dry_run.jsonl` (`seq`, `event_status`, `symbol`, `text`, `sent`). Live send runs only when `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set and `dry_run` is false.

## Sample replay

`data/sample_webhooks.jsonl` has 21 alerts. The sample is illustrative. In order, the statuses are:

| seq | Day (UTC) | Event | Status |
| --- | --- | --- | --- |
| 1 | 2026-12-08 | BUY OANDA:EURUSD 1.05230, SL 1.04980 | `ACCEPTED_OPEN` |
| 2 | 2026-12-08 | BUY OANDA:XAUUSD 2648.50, SL 2636.50 | `ACCEPTED_OPEN` |
| 3 | 2026-12-08 | BUY BINANCE:BTCUSDT 96500, SL 95200 | `ACCEPTED_OPEN` |
| 4 | 2026-12-08 | BUY FX:GBPUSD | `REJECTED_MAX_POSITIONS` |
| 5 | 2026-12-08 | SELL OANDA:EURUSD (EURUSD already open) | `REJECTED_SYMBOL_OPEN` |
| 6 | 2026-12-08 | Same `alert_id` as seq 1 | `DUPLICATE_IGNORED` |
| 7 | 2026-12-08 | Wrong secret | `REJECTED_AUTH` |
| 8 | 2026-12-08 | Malformed JSON body | `REJECTED_SCHEMA` |
| 9 | 2026-12-08 | BUY OANDA:USDJPY (not mapped) | `REJECTED_UNMAPPED_SYMBOL` |
| 10 | 2026-12-08 | BUY OANDA:EURUSD with SL above price | `REJECTED_SCHEMA` |
| 11 | 2026-12-08 | FLAT FX:GBPUSD with no open position, without `alert_id` | `IGNORED_NO_POSITION` |
| 12 | 2026-12-08 | Exact copy of seq 11, without `alert_id` | `DUPLICATE_IGNORED` |
| 13 | 2026-12-08 | FLAT OANDA:EURUSD at a loss | `ACCEPTED_CLOSE` |
| 14 | 2026-12-08 | FLAT OANDA:XAUUSD at a loss | `ACCEPTED_CLOSE` |
| 15 | 2026-12-08 | FLAT BINANCE:BTCUSDT at a loss, past the 3% day limit | `ACCEPTED_CLOSE` |
| 16 | 2026-12-08 | BUY FX:GBPUSD | `REJECTED_DAILY_LOSS` |
| 17 | 2026-12-09 | BUY OANDA:EURUSD | `ACCEPTED_OPEN` |
| 18 | 2026-12-09 | SELL FX:GBPUSD | `ACCEPTED_OPEN` |
| 19 | 2026-12-09 | BUY OANDA:XAUUSD | `ACCEPTED_OPEN` |
| 20 | 2026-12-09 | FLAT OANDA:EURUSD at a profit | `ACCEPTED_CLOSE` |
| 21 | 2026-12-09 | FLAT BINANCE:BTCUSDT with no open position | `IGNORED_NO_POSITION` |

`outputs/replay_summary.json` after `python -m receiver replay`:

| Field | Value |
| --- | --- |
| events_total | 21 |
| ACCEPTED_OPEN | 6 |
| ACCEPTED_CLOSE | 4 |
| REJECTED_AUTH | 1 |
| REJECTED_SCHEMA | 2 |
| DUPLICATE_IGNORED | 2 |
| REJECTED_UNMAPPED_SYMBOL | 1 |
| REJECTED_SYMBOL_OPEN | 1 |
| REJECTED_MAX_POSITIONS | 1 |
| REJECTED_DAILY_LOSS | 1 |
| IGNORED_NO_POSITION | 2 |
| HTTP 200 / 401 / 422 | 18 / 1 / 2 |
| orders_total | 10 |
| positions_opened / closed / open | 6 / 4 / 2 |
| starting_equity | 10000.00 USD |
| ending_equity | 9791.20 USD |
| realized_pnl_total | -208.80 USD |
| realized_pnl_by_day | 2026-12-08: -322.80 USD; 2026-12-09: 114.00 USD |
| telegram_messages | 19 |

At the end, GBPUSD short and XAUUSD long are open. The three day-1 losses (−128.00, −96.00, −98.80) sum to −322.80, which is past 3% of 10,000 only after the third close. Two replays produce byte-identical logs and summary, and identical table contents.

## How to customize

Edit `config.yaml`, then run `pytest -q`.

- Add a symbol by adding a ticker row under `symbol_map` with `contract_size > 0`, `qty_step > 0`, `0 < min_qty <= max_qty`, and `quote_currency` of `USD` or `USDT`.
- Change `risk_pct` (greater than 0 and at most 10), `max_open_positions` (at least 1), or `daily_loss_limit_pct` (greater than 0 and at most 100).
- Set `trading_enabled: false` to turn the kill switch on. `FLAT` alerts can still close an open paper position.
- Change `webhook_secret`, or set `WEBHOOK_SECRET` in the environment. Do not commit a real secret.
- Invalid config stops at startup with a clear message.

Replay the sample again with `python -m receiver replay` after you change sizing or guardrails if you want the committed demo outputs to match.

## Tests

`pytest.ini` sets `testpaths = tests` and `pythonpath = .`, so `pytest -q` from the repo root does not need an editable install. The suite runs offline from the fixture and from temporary databases. It does not modify the committed `outputs/` or `data/` files.

1. Auth: correct secret accepted; wrong, missing, and non-string secret → 401 `REJECTED_AUTH`; `WEBHOOK_SECRET` overrides config; the secret never appears in the database or outputs.
2. Schema: malformed JSON → 422; missing required field → 422; `price <= 0` → 422; `BUY` with stop above price and `SELL` with stop below price → 422; invalid `side` → 422; `text/plain` accepted; numeric strings accepted.
3. Idempotency: the same `alert_id` twice → the second is 200 `duplicate_ignored` and creates no second order; a missing `alert_id` uses the deterministic hash; a resent rejected alert is a duplicate.
4. Symbol mapping: the four demo tickers map; an unmapped ticker → `REJECTED_UNMAPPED_SYMBOL`.
5. Risk sizing: the EURUSD, XAUUSD, and BTCUSDT worked examples match; rounding is down to the step; stored risk is at most the risk amount; below minimum size → `REJECTED_MIN_SIZE`; above maximum is capped.
6. Guardrails: kill switch, symbol already open, max positions, daily loss limit (only after the day's realized loss reaches the limit, and it resets the next UTC day), and `FLAT` still allowed when the kill switch is off or the daily limit is hit.
7. Ledger and PnL: `BUY` opens a long, `SELL` opens a short, `FLAT` closes and books the PnL formula for both, `FLAT` with no position → `IGNORED_NO_POSITION`, and equity updates after closes.
8. Order of checks: a request that fails two checks gets the earlier status (wrong secret and bad schema → 401; unmapped ticker with the kill switch off → `REJECTED_UNMAPPED_SYMBOL`).
9. Telegram: message formats match the samples above; dry-run writes the log and makes no HTTP call; live send runs only with both environment variables and `dry_run: false`, using an injected sender in tests; the token is never written.
10. Replay: the fixture produces the status of every line above, and two replays into temporary folders match.
11. Dashboard read-only: hashes of `outputs/` and `data/` are identical before and after a `streamlit.testing.v1.AppTest` run. The app loads without an exception and the decision log is non-empty.
12. API: `GET /health` returns ok and `paper_only: true`.

## Assumptions and limitations

The paper ledger fills every accepted alert at the alert price, with no spread, slippage, commission or swap. Stop-loss and take-profit prices are stored but not simulated; a position closes only on a FLAT alert. The sample alerts are illustrative, and the ledger results are not a backtest or a performance record.

Paper fills use the alert price. Stop-loss and take-profit prices are stored and are not simulated. Only USD-quoted symbols are supported (`quote_currency` `USD` or `USDT`); there is no currency conversion. The SQLite file is a single-process demo. Nothing in this repo is deployed. The secret is in the JSON body because TradingView cannot set custom headers.

## Disclaimer

This is a coding showcase of a TradingView webhook alert receiver with a paper order ledger and a Streamlit dashboard. It is paper-only: it connects to no broker or exchange and places no live orders. It does not guarantee profit, win rate, or success in any funded-account evaluation, and it is not trading advice.

## License / reuse

The source is for Ugo Coppola's portfolio and for client conversations. It is not a licence to republish the project as a product without his say-so.
