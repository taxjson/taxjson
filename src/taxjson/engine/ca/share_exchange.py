"""Replacement facts from the denial pass's actual split transitions.

The accounting row remains a SPLIT. Its received shares are an acquisition
only when its corporate election declares an exchange (ITA s.85.1(5), s.54).
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Dict, Iterable, Tuple

from taxjson.lib.corporate_timeline import event_sort_key
from taxjson.rules.corporate import is_share_exchange
from taxjson.engine.ca.run_helpers import _ca_row_pool_key

if TYPE_CHECKING:
    from taxjson.engine.ca.holders import _CanadaIteration, _CanadaRun
    from taxjson.engine.rows import RowId
    from taxjson.model.transaction import TaxTransaction


_TAXABLE = '\x00taxable'


def _acquisition(run: _CanadaRun, source: TaxTransaction, holder: str,
                 old_units: float, units: float, destination_before: float,
                 scope: Dict[str, str]) -> None:
    """Keep the received opening units and their source, once per holder.

One corporate SPLIT is deduplicated across books before the walk. It can
therefore acquire shares for several holders. Facts have distinct IDs,
all placed after the actual event; none is an accounting purchase.
"""
    if not old_units:
        return
    if holder == _TAXABLE and source.id not in run.taxable_ids:
        raise ValueError(
            f"Share exchange {source.symbol} to {source.symbol_new} on {source.date}: "
            "the taxable books hold the old shares but contain no exchange row. "
            "Supply that account's corporate action before computing the loss; "
            "the registered or affiliated account's row cannot carry its taxable cost.")
    identity = f"{source.id}#received:{holder if holder != _TAXABLE else 'taxable'}"
    account = source.account if holder == _TAXABLE else holder
    fact = replace(source, symbol=source.symbol_new, symbol_new='', quantity=units,
                   account=account, id=identity, price=0.0)
    departed = replace(source, symbol_new='', quantity=-old_units,
                       account=account, id=identity + ':out', price=0.0)
    for row in (departed, fact):
        run._sl_idx.exchange_balances[row.id] = row
        run._sl_idx.exchange_sources[row.id] = source
        if holder != _TAXABLE:
            ids = run.sheltered_ids if scope[holder] == 'sheltered' else run.affiliated_ids
            ids.add(row.id)
    opening = max(0.0, units - max(0.0, -destination_before))
    if opening > 0:
        run._sl_idx.exchanges[identity] = fact
        run._sl_idx.exchange_opening[identity] = opening


def _sold_out_that_day(run: _CanadaRun, source: TaxTransaction, held: float,
                       later: Iterable[TaxTransaction]) -> bool:
    """Do the taxable books' own rows of the exchange's date, those after it in the
    walk (`later`), sell every old share the pool holds (`held`) at the exchange? A
    part sold leaves old shares with no exchange row: that stays refused."""
    sold = False
    for t in later:
        if t.date != source.date:
            break
        if (t.id in run.taxable_ids and _ca_row_pool_key(run, t) == source.symbol
                and t.action in ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE')):
            held += t.quantity
            sold = sold or (t.action == 'BUYSELL' and t.quantity < 0)
    return sold and abs(held) < 1e-9


def replacement_balances(run: _CanadaRun, it: _CanadaIteration) -> Dict[RowId, float]:
    """The pass's existing balance walk, also retaining exchange receipts.

Balance transitions are unchanged: taxable positions share one pool;
registered and affiliated holders stay separate; a SPLIT moves the source
units to its destination. The receipt is captured at that transition,
never by a second interpretation of the book or by counting a ratio.
"""
    before: Dict[RowId, float] = {}
    running: Dict[Tuple[str, str], float] = {}
    scope = {t.account: ('sheltered' if t.id in run.sheltered_ids else 'affiliated')
             for t in run.all_txs
             if t.id in run.sheltered_ids or t.id in run.affiliated_ids}
    ordered = sorted(it.current_tx_list, key=lambda t: event_sort_key(
        t, profile='ca_balance', date_of=run.get_sort_date))
    for at, row in enumerate(ordered):
        holder = row.account if (row.id in run.sheltered_ids
                                 or row.id in run.affiliated_ids) else _TAXABLE
        key = (holder, _ca_row_pool_key(run, row))
        before[row.id] = running.get(key, 0.0)
        if row.action in ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE'):
            running[key] = running.get(key, 0.0) + row.quantity
        elif row.action == 'SPLIT':
            target = (row.symbol_new or '').strip() or row.symbol
            for old in list(running):
                if old[1] != row.symbol:
                    continue
                if (old[0] == _TAXABLE and row.id not in run.taxable_ids
                        and is_share_exchange(row)
                        and _sold_out_that_day(run, row, running[old], ordered[at + 1:])):
                    # Another holder's exchange row, and the taxable books
                    # sell every old share that day themselves (a taxable
                    # disposition, or rows written by hand): their own sale
                    # and purchase move their units, this row only its holder's.
                    continue
                old_units = running.pop(old)
                moved = old_units * row.quantity
                new = (old[0], target)
                if run._sl_idx.trg is None and is_share_exchange(row):
                    _acquisition(run, row, old[0], old_units, moved,
                                 running.get(new, 0.0), scope)
                running[new] = running.get(new, 0.0) + moved
    return before


def place_acquisition_facts(run: _CanadaRun, it: _CanadaIteration) -> Dict[int, float]:
    """Share the source event's position and precomputed opening quantity."""
    opening: Dict[int, float] = {}
    for identity, fact in run._sl_idx.exchange_balances.items():
        source = run._sl_idx.exchange_sources[identity]
        it._pos[id(fact)] = it._pos[id(source)]
        opening[id(fact)] = run._sl_idx.exchange_opening.get(identity, 0.0)
    return opening


def acquisition_scope(run: _CanadaRun, identity: RowId) -> str:
    """Taxable receipt units are pooled; the account names its source event."""
    return ('sheltered' if identity in run.sheltered_ids else
            'affiliated' if identity in run.affiliated_ids else 'taxable_pool')
