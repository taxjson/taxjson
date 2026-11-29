"""US share quantities shared by trade normalization and dividend entitlement."""
from __future__ import annotations

from typing import Any, Dict, Tuple

from taxjson.lib.row_types import (OPENING_TYPE, REORG_356_TYPE, SPINOFF_355_TYPE,
    TRANSFER_BOOK_VALUE_TYPE, TRANSFER_CUSTODY_TYPE, is_stock_dividend)
from taxjson.lib.unbacked_close import CloseWalk
from taxjson.lib.futures_prefixes import FUTURES_PREFIXES

_CARRIED_TYPES = (OPENING_TYPE, TRANSFER_BOOK_VALUE_TYPE, TRANSFER_CUSTODY_TYPE,
                  SPINOFF_355_TYPE, REORG_356_TYPE)


def _f(row: Any, name: str, default: Any = '') -> Any:
    """A row's field, dict or TaxTransaction."""
    v = row.get(name) if isinstance(row, dict) else getattr(row, name, None)
    return default if v is None else v


def _units(row: Any) -> float:
    try:
        return float(_f(row, 'quantity', 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


class NetPositions:
    """US quantities: trades net, while a carried opening may hold both sides.

    The lot walk can keep an incoming unknown long beside an existing
    short in an isolated account view. Both normalization and entitlement
    must retain those sides until an actual trade closes them.
    """

    def __init__(self, honor_close: bool = True) -> None:
        self._units: Dict[str, Tuple[float, float]] = {}
        self._own: Dict[Tuple[str, str], Tuple[float, float]] = {}
        self._closes = CloseWalk() if honor_close else None

    def before(self, row: Any) -> Tuple[float, float]:
        return self._units.get(str(_f(row, 'symbol')), (0.0, 0.0))

    def before_split(self, row: Any) -> Tuple[float, float]:
        symbol = str(_f(row, 'symbol'))
        target = str(_f(row, 'symbol_new') or '').strip() or symbol
        short, held = self.before(row)
        if target != symbol:
            other_short, other_held = self._units.get(target, (0.0, 0.0))
            short, held = short + other_short, held + other_held
        return short, held

    @staticmethod
    def _advance(before: Tuple[float, float], q: float, separate: bool,
                 owed: bool) -> Tuple[float, float]:
        short, held = before
        if owed:
            short += q
        elif separate:
            held += max(q, 0.0)
            short += max(-q, 0.0)
        elif q > 0:
            cover = min(short, q)
            short, held = short - cover, held + q - cover
        else:
            sold = min(held, -q)
            held, short = held - sold, short - q - sold
        return short, held

    def walk(self, row: Any, owed: bool = False) -> None:
        symbol = str(_f(row, 'symbol'))
        if _f(row, 'action') == 'SPLIT':
            ratio = _units(row) or 1.0
            target = str(_f(row, 'symbol_new') or '').strip() or symbol
            short, held = self._units.pop(symbol, (0.0, 0.0))
            prior_short, prior_held = self._units.get(target, (0.0, 0.0))
            self._units[target] = (prior_short + short * ratio, prior_held + held * ratio)
            for key in list(self._own):
                if key[1] == symbol:
                    short, held = self._own.pop(key)
                    dest = (key[0], target)
                    prior_short, prior_held = self._own.get(dest, (0.0, 0.0))
                    self._own[dest] = (prior_short + short * ratio, prior_held + held * ratio)
            return
        key = (str(_f(row, 'account')), symbol)
        own = self._own.get(key, (0.0, 0.0))
        q = _units(row)
        if (self._closes is not None and _f(row, 'action') == 'BUYSELL'
                and not is_stock_dividend(row) and not symbol.startswith(FUTURES_PREFIXES)
                and _f(row, 'type') not in _CARRIED_TYPES):
            unbacked = self._closes.read(key, row, own[1] if q < 0 else -own[0]).unbacked
            q -= unbacked if q > 0 else -unbacked
        separate = _f(row, 'action') == 'OPENING_BALANCE' or is_stock_dividend(row)
        self._own[key] = self._advance(own, q, separate, owed)
        self._units[symbol] = self._advance(self.before(row), q, separate, owed)

