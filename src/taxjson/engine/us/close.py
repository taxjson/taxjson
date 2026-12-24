"""Prepare broker-marked closes once for the US scan and FIFO walk."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from taxjson.engine.rows import RowId, not_a_purchase
from taxjson.engine.splits import _RenameKey
from taxjson.engine.us.terms import _US_EPSILON, _us_taxable_events
from taxjson.engine.us.moves import accepted_units, external_peer, move_pairs, balance_rows
from taxjson.lib.futures_prefixes import FUTURES_PREFIXES
from taxjson.lib.row_types import LOT_MOVE_TYPE, is_stock_dividend
from taxjson.lib.stock_dividend_positions import NetPositions
from taxjson.lib.unbacked_close import CloseWalk, _row_part, _unbacked_opening, close_marks
from taxjson.model.transaction import TaxTransaction


def _us_move_rows_for_reader(rows: List[TaxTransaction], pooled: bool,
                             split_accounts: Dict[RowId, Optional[Callable[[str], bool]]],
                             classify: Callable[..., Any]
                             ) -> List[TaxTransaction]:
    """Raw entitlement readers use the same accepted moves as engine preparation.

    The predicates mark this as a prepared prefix when normalization asks
    no_share_rows about a dividend, so that inner call never prepares twice.
    """
    from taxjson.engine.us.wash import _us_non_capital
    effects: Dict[RowId, TaxTransaction] = {}
    _us_close_rows(rows, set(), set(), per_account_basis=not pooled, registered_book=False,
        split_covers=lambda row, groups: split_accounts.get(row.id),
        non_capital=_us_non_capital, move_effects=effects, opening_units={}, classify=classify)
    return balance_rows(rows, effects)


def _us_close_rows(events: List[TaxTransaction], sheltered_ids: Set[RowId],
                   affiliated_ids: Set[RowId], *, per_account_basis: bool,
                   registered_book: bool,
                   split_covers: Callable[[TaxTransaction, Set[_RenameKey]], Optional[Callable[[str], bool]]],
                   non_capital: Callable[[str, str], bool],
                   move_effects: Dict[RowId, TaxTransaction],
                   opening_units: Dict[RowId, float], classify: Callable[..., Any]) -> List[TaxTransaction]:
    """Add unknown openings immediately before unbacked CLOSE units.

    Both US passes consume this same prepared stream. The broker account's
    own position backs a close, even when a caller asks for symbol-wide FIFO.
    A partial close retains its known chunk and allocates cash once across
    the two chunks; only the unbacked chunk closes an unknown opening.
    """
    if not any((t.action == 'BUYSELL' and 'C' in close_marks(t))
               or (t.action == 'TRANSFER' and t.type == LOT_MOVE_TYPE) for t in events):
        return events
    groups: Set[_RenameKey] = set()
    covers = {t.id: split_covers(t, groups) for t in events if t.action == 'SPLIT'}
    taxable = _us_taxable_events(events, sheltered_ids, affiliated_ids)
    pairs = move_pairs(taxable)
    accounts = {t.account for t in taxable}
    positions: Dict[str, NetPositions] = {}
    closes = CloseWalk()
    result = []
    effective: List[TaxTransaction] = []
    for t in events:
        if t.action == 'SPLIT':
            predicate = covers[t.id]
            for account, pos in positions.items():
                if predicate is None or predicate(account):
                    pos.walk(t)
            result.append(t)
            effective.append(t)
            continue
        pos = positions.setdefault(t.account, NetPositions(honor_close=False))
        if t.action == 'TRANSFER' and t.type == LOT_MOVE_TYPE and t.id not in sheltered_ids | affiliated_ids:
            if t.id not in move_effects:
                other = pairs.get(t.id)
                if other is None:
                    peer = external_peer(t, accounts)
                    q = (min(-t.quantity, pos.before(t)[1]) * -1 if t.quantity < 0 else t.quantity)
                    effect = replace(t, quantity=q if peer is not None else 0.0,
                        action='OPENING_BALANCE' if peer is not None and q > 0 else t.action)
                    move_effects[t.id] = effect
                    pos.walk(effect)
                    effective.append(effect)
                else:
                    out, arrived = (t, other) if t.quantity < 0 else (other, t)
                    source = positions.setdefault(out.account, NetPositions(honor_close=False))
                    target = positions.setdefault(arrived.account, NetPositions(honor_close=False))
                    units = accepted_units(-out.quantity, source.before(out)[1], target.before(arrived)[0])
                    move_effects[out.id] = replace(out, quantity=-units.accepted)
                    move_effects[arrived.id] = replace(arrived, quantity=units.accepted)
                    source.walk(move_effects[out.id])
                    target.walk(move_effects[arrived.id])
                    effective.extend(balance_rows([out, arrived], move_effects))
            result.append(t)
            continue
        short, held = pos.before(t)
        if is_stock_dividend(t):
            prefix = _us_taxable_events(balance_rows(effective + [t], move_effects), sheltered_ids, affiliated_ids)
            gone, _ = classify(prefix, entitled_lots=True, positions=NetPositions, pooled=not per_account_basis,
                registered=registered_book, split_accounts=covers)
            if t.id in gone:
                result.append(t)
                effective.append(t)
                continue
        chunks: Tuple[TaxTransaction, ...] = (t,)
        accepted = t.quantity
        if (t.action == 'BUYSELL' and not not_a_purchase(t)
                and not t.symbol.startswith(FUTURES_PREFIXES)
                and t.type != 'futures_settlement'):
            backing = closes.read((t.account, t.symbol), t, held if t.quantity < 0 else -short)
            if 'C' in close_marks(t):
                opening_units[t.id] = max(0.0, abs(t.quantity) - backing.backed - backing.unbacked)
            accepted -= backing.unbacked if t.quantity > 0 else -backing.unbacked
            if backing.unbacked > _US_EPSILON:
                if backing.backed > _US_EPSILON:
                    first = _row_part(t, backing.backed, 'C', t.id)
                    rest = _row_part(t, backing.unbacked, 'C', f'{t.id}#2', rest_of=first)
                    chunks = (first, _unbacked_opening(rest), rest)
                else:
                    rest = t if close_marks(t) == ('C',) else replace(t, open_close='C')
                    chunks = (_unbacked_opening(rest), rest)
        result.extend(chunks)
        effective.append(t)
        for ids in (sheltered_ids, affiliated_ids):
            if t.id in ids:
                ids.update(part.id for part in chunks)
        if (t.action in ('BUYSELL', 'ASSIGN', 'OPENING_BALANCE')
                and not non_capital(t.action, t.type)) or (
                t.action == 'TRANSFER' and (t.type == LOT_MOVE_TYPE
                    or t.id in sheltered_ids or t.id in affiliated_ids
                    or t.journal_pair)):
            pos.walk(replace(t, quantity=accepted), owed=is_stock_dividend(t) and short > _US_EPSILON and not held)
    return result
