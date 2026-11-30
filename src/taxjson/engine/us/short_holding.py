"""Taxpayer-wide §1233 quantities and the affected lots' holding periods.

The reservations live on FIFO lots, so a custody move carries them and a
lot split shares them. Quantities in a short record use its opening units;
each reserved long keeps its conversion into those units.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Set, Tuple

from taxjson.engine.us.terms import held_more_than_one_year
from taxjson.lib.numeric import D
from taxjson.lib.option_symbols import is_option_symbol

if TYPE_CHECKING:
    from taxjson.engine.us.run import _USRun
    from taxjson.model.transaction import TaxTransaction

_Held = Tuple[Dict[str, Any], List[Dict[str, Any]], str]


@dataclass
class ShortHolding:
    symbol: str
    date: str
    total: float
    remaining: float
    old: float = 0.0
    young: float = 0.0
    allocated: float = 0.0
    closed: float = 0.0
    reset: float = 0.0
    scale: float = 1.0
    deliveries: List[Tuple[str, float]] = dc_field(default_factory=list)
    cover_lots: List[Dict[str, Any]] = dc_field(default_factory=list)


def _head(run: _USRun, pool: List[Dict[str, Any]], lot: Dict[str, Any],
          quantity: float, symbol: str, day: str) -> Dict[str, Any]:
    """Separate the first units, including basis and wash replacement links."""
    if quantity >= lot['qty'] - run.epsilon:
        return lot
    from taxjson.engine.us.wash import _us_split_rep_refs
    rest = dict(lot)
    fraction = D(quantity) / D(lot['qty'])
    rest['qty'], lot['qty'] = lot['qty'] - quantity, quantity
    for field in ('cost_basis', 'wash_deferred'):
        if field in lot:
            lot[field] *= fraction
            rest[field] -= lot[field]
    pool.insert(next(i for i, row in enumerate(pool) if row is lot) + 1, rest)
    _us_split_rep_refs(run, symbol, day, lot, rest, 'lot_ref')
    return lot


def _longs(run: _USRun, symbol: str, day: str) -> List[_Held]:
    from taxjson.engine.us.wash import _us_rkey_on
    identity = _us_rkey_on(run, symbol, day)
    out: List[_Held] = []
    for key, pool in run.inventory_long.items():
        sym = key[1] if isinstance(key, tuple) else key
        if _us_rkey_on(run, sym, day) == identity:
            out.extend((lot, pool, sym) for lot in pool if not lot.get('tainted'))
    return sorted(out, key=lambda item: (item[0]['date'],
        run._lot_time.get(item[0].get('id'), '')))


def _reserve(run: _USRun, key: int, candidates: List[_Held], day: str) -> None:
    record = run.short_holding[key]
    left = min(record.total - record.allocated, record.remaining)
    for lot, pool, symbol in candidates:
        if left <= run.epsilon:
            break
        marks = dict(lot.get('_1233_pending', ()))
        if key in marks:
            continue
        take = min(lot['qty'], left * record.scale)
        lot = _head(run, pool, lot, take, symbol, day)
        units = take / record.scale
        marks[key] = 1 / record.scale
        lot['_1233_pending'] = tuple(marks.items())
        record.allocated += units
        record.young += units
        left -= units


def open_short(run: _USRun, tx: TaxTransaction, lot: Dict[str, Any]) -> None:
    """Snapshot taxable holdings when an actual short lot is opened."""
    from taxjson.engine.us.wash import _us_outside_1091
    if is_option_symbol(tx.symbol) or _us_outside_1091(run, tx.symbol) or lot.get('tainted'):
        return
    key = len(run.short_holding)
    record = ShortHolding(tx.symbol, tx.date, lot['qty'], lot['qty'])
    run.short_holding[key] = record
    run.short_holding_active.add(key)
    lot['_1233_short'] = key
    candidates = _longs(run, tx.symbol, tx.date)
    young = []
    for held, pool, symbol in candidates:
        if held_more_than_one_year(str(held.get('effective_acq_date') or held['date']), tx.date):
            record.old += held['qty']
        else:
            young.append((held, pool, symbol))
    record.old = min(record.old, record.total)
    _reserve(run, key, young, tx.date)


def acquire(run: _USRun, tx: TaxTransaction) -> None:
    """A genuine purchase while shorts are open can reserve further long units."""
    from taxjson.engine.us.wash import _us_rkey_on
    for key in sorted(run.short_holding_active):
        record = run.short_holding[key]
        if record.remaining <= run.epsilon or _us_rkey_on(run, record.symbol, record.date) != _us_rkey_on(run, tx.symbol, tx.date):
            continue
        candidates = [item for item in _longs(run, tx.symbol, tx.date)
                      if item[0].get('id') == tx.id]
        _reserve(run, key, candidates, tx.date)


def cover_quantity(run: _USRun, lot: Dict[str, Any], quantity: float) -> float:
    """Stop a FIFO cover chunk at each §1233 quantity boundary."""
    key = lot.get('_1233_short')
    if key is None:
        return quantity
    record = run.short_holding[key]
    return min([quantity] + [q * record.scale for q in (record.old, record.young)
                             if q > run.epsilon])


def _reset_held(run: _USRun, key: int, day: str) -> None:
    record = run.short_holding[key]
    left = max(0.0, min(record.closed, record.allocated) - record.reset)
    held = [(lot, pool, sym) for k, pool in run.inventory_long.items()
        for sym in (k[1] if isinstance(k, tuple) else k,)
        for lot in pool if key in dict(lot.get('_1233_pending', ()))]
    # Consumed cover purchases are earlier acquisitions too. They occupy
    # quantity slots but are never inventory or extra wash replacements.
    held += [(lot, record.cover_lots, record.symbol) for lot in record.cover_lots
             if key in dict(lot.get('_1233_pending', ()))]
    candidates = sorted(held,
        key=lambda item: (item[0]['date'], run._lot_time.get(item[0].get('id'), '')))
    for lot, pool, symbol in candidates:
        if left <= run.epsilon:
            break
        marks = dict(lot['_1233_pending'])
        factor = marks[key]
        take = min(lot['qty'], left / factor)
        lot = _head(run, pool, lot, take, symbol, day)
        marks.pop(key)
        lot['_1233_pending'] = tuple(marks.items())
        lot['_1233_reset'] = max(day, str(lot.get('_1233_reset') or ''))
        lot['effective_acq_date'] = max(day, str(lot.get('effective_acq_date') or lot['date']))
        record.reset += take * factor
        left -= take * factor


def advance(run: _USRun, day: str) -> None:
    """Discharge covered quantities on delivery, keeping earlier restrictions live."""
    for key in sorted(run.short_holding_pending):
        record = run.short_holding[key]
        pending = []
        for closed, units in sorted(record.deliveries):
            if closed > day:
                pending.append((closed, units))
                continue
            record.remaining = max(0.0, record.remaining - units)
            record.closed += units
            _reset_held(run, key, closed)
        record.deliveries = pending
        if not pending:
            run.short_holding_pending.discard(key)
        if record.remaining <= run.epsilon:
            run.short_holding_active.discard(key)


def finish(run: _USRun) -> None:
    """After the last row and the dated snapshots: a cover whose recorded
    delivery is later than every row is still a closed short, so the lots the
    run ends with show its restart (the inventory's holding_start_date)."""
    advance(run, '9999-12-31')


def cover_terms(run: _USRun, lot: Dict[str, Any], quantity: float,
                day: str, default_long: bool, *, delivery_day: str = '',
                purchase: Optional[TaxTransaction] = None) -> Tuple[bool, bool]:
    key = lot.get('_1233_short')
    if key is None:
        return default_long, default_long
    record = run.short_holding[key]
    units = quantity / record.scale
    if purchase is not None:
        # The cover purchase is itself an earlier acquisition. Its consumed
        # shares occupy any unreserved §1233(b)(2) quantity before later buys
        # or this purchase's excess long shares (Reg. 1.1233-1(c)(6), Ex. 4).
        take = min(record.total - record.allocated, units)
        if take > run.epsilon:
            record.cover_lots.append({'qty': take, 'date': day, 'id': purchase.id,
                                     '_1233_pending': ((key, 1.0),)})
            record.allocated += take
    old, young = record.old > run.epsilon, record.young > run.epsilon
    record.old = max(0.0, record.old - units)
    record.young = max(0.0, record.young - units)
    record.deliveries.append((delivery_day or day, units))
    run.short_holding_pending.add(key)
    advance(run, day)
    return False if young else default_long, True if old else default_long


def dispose(run: _USRun, lot: Dict[str, Any], day: str) -> None:
    """A reserved long disposed before the cover starts its period today."""
    marks = lot.get('_1233_pending', ())
    if not marks:
        return
    for key, factor in marks:
        run.short_holding[key].reset += lot['qty'] * factor
    lot['_1233_pending'] = ()
    lot['_1233_reset'] = max(day, str(lot.get('_1233_reset') or ''))
    lot['effective_acq_date'] = max(day, str(lot.get('effective_acq_date') or lot['date']))


def before_long_sale(run: _USRun, pool: List[Dict[str, Any]], quantity: float,
                     symbol: str, day: str) -> None:
    if pool and pool[0].get('_1233_pending'):
        dispose(run, _head(run, pool, pool[0], min(quantity, pool[0]['qty']), symbol, day), day)


def scale_lot(lot: Dict[str, Any], ratio: float) -> None:
    if lot.get('_1233_pending'):
        lot['_1233_pending'] = tuple((key, factor / ratio)
                                     for key, factor in lot['_1233_pending'])


def scale_lots(run: _USRun, lots: List[Dict[str, Any]], ratio: float, seen: Set[int]) -> None:
    """A corporate quantity change preserves each reservation's original units."""
    for lot in lots:
        scale_lot(lot, ratio)
        key = lot.get('_1233_short')
        if key is not None and key not in seen:
            run.short_holding[key].scale *= ratio
            seen.add(key)


def note_row(entry: Dict[str, Any], lot: Dict[str, Any], terms: Tuple[bool, ...] = ()) -> None:
    """Keep enough evidence for a later wash add to re-evaluate the term."""
    if '_1233_short' in lot and len(set(terms)) > 1:
        entry['short_holding_terms'] = {key: 'LONG_TERM' if value else 'SHORT_TERM'
            for key, value in zip(('gain', 'loss'), terms)}
    if lot.get('_1233_reset'):
        entry['holding_period_reset'] = lot['_1233_reset']
