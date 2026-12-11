"""SQLite paper ledger: webhook events, orders, and positions."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS webhook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seq INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    bar_time TEXT,
    alert_id TEXT,
    idempotency_key TEXT,
    strategy TEXT,
    tv_symbol TEXT,
    symbol TEXT,
    timeframe TEXT,
    side TEXT,
    price REAL,
    stop_loss REAL,
    take_profit REAL,
    event_status TEXT NOT NULL,
    http_status INTEGER NOT NULL,
    reason TEXT NOT NULL,
    payload_redacted TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    position_id INTEGER,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    order_kind TEXT NOT NULL,
    qty REAL NOT NULL,
    fill_price REAL NOT NULL,
    stop_loss REAL,
    take_profit REAL,
    risk_usd REAL,
    equity_before REAL NOT NULL,
    filled_at TEXT NOT NULL,
    FOREIGN KEY (event_id) REFERENCES webhook_events(id)
);

CREATE TABLE IF NOT EXISTS paper_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    entry_price REAL NOT NULL,
    stop_loss REAL,
    take_profit REAL,
    risk_usd REAL,
    opened_at TEXT NOT NULL,
    open_event_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    exit_price REAL,
    closed_at TEXT,
    close_event_id INTEGER,
    realized_pnl REAL,
    FOREIGN KEY (open_event_id) REFERENCES webhook_events(id)
);
"""

EVENT_COLUMNS = (
    "seq",
    "received_at",
    "bar_time",
    "alert_id",
    "idempotency_key",
    "strategy",
    "tv_symbol",
    "symbol",
    "timeframe",
    "side",
    "price",
    "stop_loss",
    "take_profit",
    "event_status",
    "http_status",
    "reason",
    "payload_redacted",
)

ORDER_COLUMNS = (
    "event_id",
    "position_id",
    "symbol",
    "side",
    "order_kind",
    "qty",
    "fill_price",
    "stop_loss",
    "take_profit",
    "risk_usd",
    "equity_before",
    "filled_at",
)

POSITION_COLUMNS = (
    "symbol",
    "side",
    "qty",
    "entry_price",
    "stop_loss",
    "take_profit",
    "risk_usd",
    "opened_at",
    "open_event_id",
    "status",
    "exit_price",
    "closed_at",
    "close_event_id",
    "realized_pnl",
)


class Ledger:
    def __init__(self, path: str):
        self.path = str(path)

    def connect(self) -> sqlite3.Connection:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def next_seq(self) -> int:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM webhook_events"
            ).fetchone()
            return int(row["n"])
        finally:
            conn.close()

    def has_idempotency(self, conn: sqlite3.Connection, key: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM webhook_events WHERE idempotency_key = ? LIMIT 1",
            (key,),
        ).fetchone()
        return row is not None

    def insert_event(self, conn: sqlite3.Connection, row: dict) -> int:
        return _insert(conn, "webhook_events", EVENT_COLUMNS, row)

    def insert_order(self, conn: sqlite3.Connection, row: dict) -> int:
        return _insert(conn, "paper_orders", ORDER_COLUMNS, row)

    def insert_position(self, conn: sqlite3.Connection, row: dict) -> int:
        return _insert(conn, "paper_positions", POSITION_COLUMNS, row)

    def close_position(
        self,
        conn: sqlite3.Connection,
        position_id: int,
        exit_price: float,
        closed_at: str,
        close_event_id: int,
        realized: float,
    ) -> None:
        conn.execute(
            """
            UPDATE paper_positions
               SET status = 'CLOSED',
                   exit_price = ?,
                   closed_at = ?,
                   close_event_id = ?,
                   realized_pnl = ?
             WHERE id = ?
            """,
            (exit_price, closed_at, close_event_id, realized, position_id),
        )

    def open_positions(self, conn: sqlite3.Connection) -> list[dict]:
        rows = conn.execute(
            "SELECT * FROM paper_positions WHERE status = 'OPEN' ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]

    def closed_pnls(self, conn: sqlite3.Connection) -> list[tuple[str, float]]:
        rows = conn.execute(
            """
            SELECT closed_at, realized_pnl
              FROM paper_positions
             WHERE status = 'CLOSED'
             ORDER BY id
            """
        ).fetchall()
        return [(str(row["closed_at"])[:10], float(row["realized_pnl"])) for row in rows]

    def fetch_all(self, table: str) -> list[dict]:
        if table not in ("webhook_events", "paper_orders", "paper_positions"):
            raise ValueError(table)
        conn = self.connect()
        try:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()


def _insert(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], row: dict) -> int:
    placeholders = ", ".join("?" for _ in columns)
    names = ", ".join(columns)
    values = [row.get(column) for column in columns]
    cur = conn.execute(
        f"INSERT INTO {table} ({names}) VALUES ({placeholders})",
        values,
    )
    return int(cur.lastrowid)
