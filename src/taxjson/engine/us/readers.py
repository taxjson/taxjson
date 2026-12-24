"""The US engine's reader surface: what code outside the engine may take
from engine/us (backlog TJ-5622; engine/readers.py says why, and how a
name is read: from the engine, when it is asked for).

The book a stock dividend's reader walks, prepared as the US engine
prepares it (lib/stock_dividend_cover `no_share_rows`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from taxjson.engine.readers import Names, surface
from taxjson.engine.us import close as _close
from taxjson.engine.us import terms as _terms

if TYPE_CHECKING:
    from taxjson.engine.us.close import _us_move_rows_for_reader as us_move_rows_for_reader
    from taxjson.engine.us.terms import _us_stock_dividend_book as us_stock_dividend_book

_US_NAMES: Names = {
    "us_move_rows_for_reader": (_close, "_us_move_rows_for_reader"),
    "us_stock_dividend_book": (_terms, "_us_stock_dividend_book"),
}

__getattr__ = surface(__name__, _US_NAMES)

__all__ = ["us_move_rows_for_reader", "us_stock_dividend_book"]
