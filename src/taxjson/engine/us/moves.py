"""Shared pairing and accepted quantities for US own-account lot moves."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Set

from taxjson.engine.journal import _MOVE_DESC_RE
from taxjson.engine.rows import RowId
from taxjson.lib.row_types import LOT_MOVE_TYPE
from taxjson.model.transaction import TaxTransaction


def move_pairs(rows: List[TaxTransaction]) -> Dict[RowId, TaxTransaction]:
    pairs: Dict[RowId, TaxTransaction] = {}
    incoming = [t for t in rows if t.action == 'TRANSFER'
                and t.type == LOT_MOVE_TYPE and t.quantity > 0]
    for out in rows:
        if out.action != 'TRANSFER' or out.type != LOT_MOVE_TYPE or out.quantity >= 0:
            continue
        for arrived in incoming:
            if (arrived.id not in pairs and arrived.account != out.account
                    and arrived.symbol == out.symbol and arrived.date == out.date
                    and (arrived.time or '') == (out.time or '')
                    and arrived.description == out.description
                    and abs(arrived.quantity + out.quantity)
                    <= 1e-9 * max(1.0, abs(arrived.quantity))):
                pairs[out.id], pairs[arrived.id] = arrived, out
                break
    return pairs


def external_peer(row: TaxTransaction, accounts: Set[str]) -> Optional[str]:
    match = _MOVE_DESC_RE.match(row.description or '')
    peer = (match.group(2) if match and row.quantity < 0
            else match.group(1) if match else None)
    return peer if peer is not None and peer not in accounts else None


@dataclass(frozen=True)
class MoveUnits:
    cover: float
    moved: float
    unknown_cover: float

    @property
    def accepted(self) -> float:
        return self.cover + self.moved + self.unknown_cover


def accepted_units(requested: float, held: float, short: float) -> MoveUnits:
    known = min(requested, held)
    cover = min(known, short)
    return MoveUnits(cover, known - cover,
                     min(max(0.0, requested - known), max(0.0, short - cover)))


def balance_rows(rows: List[TaxTransaction], effects: Dict[RowId, TaxTransaction]) -> List[TaxTransaction]:
    """The rows the quantity readers see; the lot walk retains requested rows for diagnostics."""
    pairs, seen = move_pairs(rows), set()
    result = []
    for row in rows:
        if row.id in seen:
            continue
        pair = pairs.get(row.id) if row.id in effects else None
        for t in (row, pair) if pair is not None else (row,):
            seen.add(t.id)
            result.append(effects.get(t.id, t))
    return result
