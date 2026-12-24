"""The Canadian engine's reader surface: what code outside the engine may
take from engine/ca (backlog TJ-5622; engine/readers.py says why, and how
a name is read: from the engine, when it is asked for).

The walk's marked-short router and its reading of a move between a
person's accounts, for the reports that replay a Canadian book.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from taxjson.engine.ca import own_moves as _own_moves
from taxjson.engine.ca import router as _router
from taxjson.engine.readers import Names, surface

if TYPE_CHECKING:
    from taxjson.engine.ca.own_moves import _is_lot_move as is_lot_move
    from taxjson.engine.ca.router import (
        _MarkedShortRouter as MarkedShortRouter,
        _drain_move_legs as drain_move_legs,
    )
    from taxjson.lib.unbacked_close import _row_part as row_part

_CA_NAMES: Names = {
    # (lib/edge_cases: the marked shorts a Canadian book would close unbacked)
    "MarkedShortRouter": (_router, "_MarkedShortRouter"),
    "drain_move_legs": (_router, "_drain_move_legs"),
    "is_lot_move": (_own_moves, "_is_lot_move"),
    # (the part of a crossing row the router books on one side: the cut the
    # router makes, lib/unbacked_close's, as the router binds it)
    "row_part": (_router, "_row_part"),
}

__getattr__ = surface(__name__, _CA_NAMES)

__all__ = ["MarkedShortRouter", "drain_move_legs", "is_lot_move", "row_part"]
