"""Exact TradingView ticker mapping. Adding a symbol is a config.yaml row."""

from __future__ import annotations

from receiver.config import Config, SymbolSpec


def map_ticker(config: Config, ticker: str) -> SymbolSpec | None:
    """Return the contract spec for an exact ticker match, or None."""
    return config.symbol_map.get(ticker)


def spec_for_symbol(config: Config, symbol: str) -> SymbolSpec:
    """Look up a spec by the mapped symbol name (EURUSD, not OANDA:EURUSD)."""
    for spec in config.symbol_map.values():
        if spec.symbol == symbol:
            return spec
    raise KeyError(symbol)
