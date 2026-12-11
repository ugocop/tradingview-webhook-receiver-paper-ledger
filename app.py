"""Read-only Streamlit dashboard for the paper ledger.

Loading this app never writes, replays, or modifies outputs/ or data/.
The SQLite file is opened with mode=ro.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "outputs" / "demo_ledger.db"
LOG_PATH = ROOT / "outputs" / "telegram_dry_run.log"
CONFIG_PATH = ROOT / "config.yaml"

DISCLAIMER = (
    "This is a coding showcase of a TradingView webhook alert receiver with a "
    "paper order ledger and a Streamlit dashboard. It is paper-only: it connects "
    "to no broker or exchange and places no live orders. It does not guarantee "
    "profit, win rate, or success in any funded-account evaluation, and it is "
    "not trading advice."
)

EVENT_COLUMNS = [
    "seq",
    "bar_time",
    "strategy",
    "tv_symbol",
    "symbol",
    "side",
    "price",
    "stop_loss",
    "event_status",
    "http_status",
    "reason",
]
POSITION_COLUMNS = [
    "id",
    "symbol",
    "side",
    "qty",
    "entry_price",
    "stop_loss",
    "risk_usd",
    "opened_at",
    "status",
    "exit_price",
    "closed_at",
    "realized_pnl",
]
ORDER_COLUMNS = [
    "id",
    "symbol",
    "side",
    "order_kind",
    "qty",
    "fill_price",
    "risk_usd",
    "equity_before",
    "filled_at",
]

ACCEPTED = {"ACCEPTED_OPEN", "ACCEPTED_CLOSE"}


def open_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def read_table(query: str) -> pd.DataFrame:
    conn = open_readonly(DB_PATH)
    try:
        return pd.read_sql_query(query, conn)
    finally:
        conn.close()


def starting_equity() -> float:
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    return float(loaded["starting_equity"])


def fmt_usd(value: float) -> str:
    return f"{value:,.2f} USD"


def _missing(value: object) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except TypeError:
        return False


def fmt_price(value: object) -> str:
    if _missing(value):
        return ""
    number = float(value)
    if abs(number) >= 100:
        return f"{number:,.2f}"
    return f"{number:.5f}"


def fmt_qty(value: object) -> str:
    if _missing(value):
        return ""
    number = float(value)
    text = f"{number:.3f}"
    if text.endswith("0"):
        text = f"{number:.2f}"
    return text


def fmt_money_cell(value: object) -> str:
    if _missing(value):
        return ""
    return f"{float(value):,.2f}"


def status_group(status: object) -> str:
    text = "" if status is None else str(status)
    if text in ACCEPTED:
        return "accepted"
    if text == "DUPLICATE_IGNORED":
        return "duplicate"
    if text.startswith("IGNORED"):
        return "ignored"
    if text.startswith("REJECTED"):
        return "rejected"
    return "other"


def style_status(value: object) -> str:
    text = "" if value is None else str(value)
    if text in ACCEPTED:
        return "background-color: #157347; color: #ffffff; font-weight: 600"
    if text.startswith("REJECTED"):
        return "background-color: #b42318; color: #ffffff; font-weight: 600"
    if text == "DUPLICATE_IGNORED":
        return "background-color: #b54708; color: #ffffff; font-weight: 600"
    if text.startswith("IGNORED"):
        return "background-color: #667085; color: #ffffff; font-weight: 600"
    return ""


def present_events(frame: pd.DataFrame) -> pd.DataFrame:
    show = frame.copy()
    for column in ("price", "stop_loss"):
        show[column] = show[column].map(fmt_price)
    for column in show.columns:
        show[column] = show[column].map(lambda value: "" if _missing(value) else value)
    return show


def present_positions(frame: pd.DataFrame) -> pd.DataFrame:
    show = frame.copy()
    for column in ("entry_price", "stop_loss", "exit_price"):
        show[column] = show[column].map(fmt_price)
    show["qty"] = show["qty"].map(fmt_qty)
    for column in ("risk_usd", "realized_pnl"):
        show[column] = show[column].map(fmt_money_cell)
    for column in show.columns:
        show[column] = show[column].map(lambda value: "" if _missing(value) else value)
    return show


def present_orders(frame: pd.DataFrame) -> pd.DataFrame:
    show = frame.copy()
    show["fill_price"] = show["fill_price"].map(fmt_price)
    show["qty"] = show["qty"].map(fmt_qty)
    for column in ("risk_usd", "equity_before"):
        show[column] = show[column].map(fmt_money_cell)
    for column in show.columns:
        show[column] = show[column].map(lambda value: "" if _missing(value) else value)
    return show


def apply_status_style(frame: pd.DataFrame):
    styler = frame.style
    if hasattr(styler, "map"):
        return styler.map(style_status, subset=["event_status"])
    return styler.applymap(style_status, subset=["event_status"])


st.set_page_config(
    page_title="TradingView Webhook Alert Receiver + Paper Ledger & Dashboard",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
    #MainMenu, footer, header {visibility: hidden;}
    .stDeployButton {display: none;}
    .block-container {
        max-width: 1540px;
        padding: 1.1rem 1.4rem 2.2rem 1.4rem;
    }
    .header-row {
        display: flex;
        align-items: center;
        gap: 0.85rem;
        flex-wrap: wrap;
        margin: 0 0 0.35rem 0;
    }
    h1.app-title {
        font-size: 1.7rem;
        line-height: 1.3;
        margin: 0;
        font-weight: 700;
        color: #0f172a;
    }
    .badge {
        display: inline-block;
        background: #0f766e;
        color: #ffffff;
        font-weight: 700;
        font-size: 0.92rem;
        padding: 0.32rem 0.75rem;
        border-radius: 999px;
        white-space: nowrap;
    }
    div[data-testid="stMetric"] {
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 0.45rem 0.7rem 0.55rem 0.7rem;
    }
    div[data-testid="stMetricLabel"],
    div[data-testid="stMetricLabel"] p,
    div[data-testid="stMetricLabel"] label {
        white-space: normal !important;
        overflow: visible !important;
        text-overflow: unset !important;
        color: #334155;
    }
    div[data-testid="stMetricValue"] {
        overflow: visible !important;
        font-size: 1.45rem;
        color: #0f172a;
    }
    .legend {display: flex; flex-wrap: wrap; gap: 0.45rem; margin: 0.15rem 0 0.55rem 0;}
    .chip {
        display: inline-block;
        color: #ffffff;
        font-weight: 650;
        font-size: 0.82rem;
        padding: 0.18rem 0.55rem;
        border-radius: 999px;
        white-space: nowrap;
    }
    .chip.accepted {background: #157347;}
    .chip.rejected {background: #b42318;}
    .chip.duplicate {background: #b54708;}
    .chip.ignored {background: #667085;}
    .footer-note {
        font-size: 0.95rem;
        line-height: 1.45;
        color: #1e293b;
        margin-top: 0.4rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.markdown(
    """
    <div class="header-row">
      <h1 class="app-title">TradingView Webhook Alert Receiver + Paper Ledger &amp; Dashboard</h1>
      <span class="badge">Paper-only</span>
    </div>
    """,
    unsafe_allow_html=True,
)

if not DB_PATH.is_file():
    st.error("Ledger not found. From the repo root run: python -m receiver replay")
    st.stop()

events = read_table(
    """
    SELECT seq, bar_time, strategy, tv_symbol, symbol, side, price, stop_loss,
           event_status, http_status, reason
      FROM webhook_events
     ORDER BY seq ASC
    """
)
positions = read_table(
    """
    SELECT id, symbol, side, qty, entry_price, stop_loss, risk_usd, opened_at,
           status, exit_price, closed_at, realized_pnl
      FROM paper_positions
     ORDER BY id ASC
    """
)
orders = read_table(
    """
    SELECT id, symbol, side, order_kind, qty, fill_price, risk_usd,
           equity_before, filled_at
      FROM paper_orders
     ORDER BY id ASC
    """
)

equity0 = starting_equity()
closed_pnl = positions.loc[positions["status"] == "CLOSED", "realized_pnl"]
realized = float(closed_pnl.fillna(0).sum()) if len(closed_pnl) else 0.0
equity = equity0 + realized
open_count = int((positions["status"] == "OPEN").sum()) if len(positions) else 0
accepted_opens = int((events["event_status"] == "ACCEPTED_OPEN").sum())
accepted_closes = int((events["event_status"] == "ACCEPTED_CLOSE").sum())
rejected = int(events["event_status"].astype(str).str.startswith("REJECTED").sum())
duplicates = int((events["event_status"] == "DUPLICATE_IGNORED").sum())

row1 = st.columns(4)
row1[0].metric("Events received", f"{len(events)}")
row1[1].metric("Accepted opens", f"{accepted_opens}")
row1[2].metric("Accepted closes", f"{accepted_closes}")
row1[3].metric("Rejected", f"{rejected}")
row2 = st.columns(4)
row2[0].metric("Duplicates ignored", f"{duplicates}")
row2[1].metric("Open positions", f"{open_count}")
row2[2].metric("Realized paper PnL", fmt_usd(realized))
row2[3].metric("Current paper equity", fmt_usd(equity))

st.markdown('<div id="decision-log"></div>', unsafe_allow_html=True)
st.subheader("Webhook Event & Decision Log")
st.markdown(
    """
    <div class="legend">
      <span class="chip accepted">Accepted</span>
      <span class="chip rejected">Rejected</span>
      <span class="chip duplicate">Duplicate</span>
      <span class="chip ignored">Ignored</span>
    </div>
    """,
    unsafe_allow_html=True,
)

symbol_values = sorted(
    {str(value) for value in events["symbol"].dropna().tolist() if str(value).strip()}
)
filter_cols = st.columns(2)
group = filter_cols[0].selectbox(
    "Status group",
    ["all", "accepted", "rejected", "duplicate", "ignored"],
)
symbol_choice = filter_cols[1].selectbox("Symbol", ["all", *symbol_values])

filtered = events.copy()
if group != "all":
    filtered = filtered[filtered["event_status"].map(status_group) == group]
if symbol_choice != "all":
    filtered = filtered[filtered["symbol"] == symbol_choice]
filtered = filtered[EVENT_COLUMNS]
event_view = present_events(filtered)
event_height = min(560, 38 + 36 * max(len(event_view), 1))
st.dataframe(
    apply_status_style(event_view),
    width="stretch",
    hide_index=True,
    height=event_height,
)

st.markdown('<div id="ledger"></div>', unsafe_allow_html=True)
st.subheader("Paper Positions & Orders Ledger")
st.markdown("**Positions**")
position_view = present_positions(positions[POSITION_COLUMNS])
st.dataframe(
    position_view,
    width="stretch",
    hide_index=True,
    height=min(420, 38 + 36 * max(len(position_view), 1)),
)
st.markdown("**Orders**")
order_view = present_orders(orders[ORDER_COLUMNS])
st.dataframe(
    order_view,
    width="stretch",
    hide_index=True,
    height=min(480, 38 + 36 * max(len(order_view), 1)),
)

st.markdown('<div id="telegram"></div>', unsafe_allow_html=True)
st.subheader("Telegram Dry-Run Notification preview")
if LOG_PATH.is_file():
    log_text = LOG_PATH.read_text(encoding="utf-8")
else:
    log_text = ""
st.code(log_text if log_text else "(no notifications)", language="text")

st.markdown('<div id="footer"></div>', unsafe_allow_html=True)
st.markdown(f'<p class="footer-note">{DISCLAIMER}</p>', unsafe_allow_html=True)
