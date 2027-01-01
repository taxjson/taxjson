"""What the run says of the day-30 holding a loss's denial rests on: units a
transfer sent outside the files, and a call bought before the window."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import (
    TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, TypeAlias, cast,
)

from taxjson.lib.option_symbols import is_option_symbol, parse_option_expiry, parse_option_right
from taxjson.lib.pool_eps import pool_qty_eps
from taxjson.lib.row_types import HELD_OUTSIDE
from taxjson.model import money as M
from taxjson.engine.consts import _HALF_CENT

from taxjson.engine.ca.indexes import _Followed, _own_move_held
from taxjson.engine.ca.run_helpers import (
    _ca_opt_root, _sl_call_und, _sl_holder, _sl_opening_qty, _Holder,
)

if TYPE_CHECKING:
    from taxjson.engine.ca.holders import _CanadaRun, _SLHeld, _SLLoss, _SLPass
    from taxjson.engine.rows import RowId
    from taxjson.model.transaction import TaxTransaction


def held_outside(run: _CanadaRun, gains: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """{HELD_OUTSIDE: one record per transfer out of a registered account whose units a
    denied loss of `gains` counts as still held at day 30 (CA-SL-16)}, {} for none: the
    files cannot show a sale at the other broker, which would change the denial (backlog
    TJ-6492). Each carries the loss's row id, for the caller that keeps one year's."""
    away = run._sl_idx.away
    if not away:
        return {}
    rows = {t.id: t for t in run.all_txs}
    out = []
    for g in gains:
        if g.get('id') not in away or M.of(g.get('permanently_disallowed') or 0.0) <= _HALF_CENT:
            continue
        for leg in away[g['id']]:
            t = rows[leg]
            out.append({'kind': 'out', 'account': t.account, 'symbol': t.symbol,
                        'qty': -float(t.quantity), 'date': t.date,
                        'loss_date': g.get('date'), 'loss_account': g.get('account'),
                        'day_30': _day_30(run, rows[g['id']]), 'loss_id': g['id']})
    return {HELD_OUTSIDE: out} if out else {}


def _day_30(run: _CanadaRun, loss: TaxTransaction) -> str:
    return (date.fromisoformat(run.get_sort_date(loss)[:10]) + timedelta(days=30)).isoformat()


_Parts: TypeAlias = Dict[Any, float]
_Outside: TypeAlias = Dict[Tuple['RowId', _Holder], float]


def held_by_part(moved: Optional[_Followed], held: _Parts,
                 rec: _SLLoss) -> _Parts:
    """What each holder backs a loss with at day 30, `held` by its own balance, where
    the window has a move (`moved`, indexes `_own_move_held`): the units followed part
    by part, less an earlier fill's. Those units, and the ones held outside the files,
    are kept on the sale for `note_held_outside`. Transfers out alone take nothing from what the balances back: where the
    parts come to less, the balances stand."""
    rec._grp_state['moved'] = None
    if moved is None:
        return held
    parts = {h: max(0.0, n - rec._grp_claim.get(h, 0.0)) for h, n in moved.held.items()}
    if not moved.own_move and (sum(parts.values())
                         < sum(held.values()) - pool_qty_eps(rec.tx.symbol, rec.loss['qty'])):
        return held
    rec._grp_state['moved'] = moved
    return parts


def held_with_transfers(rows: Sequence[Tuple[TaxTransaction, float, str, str]],
                        bought: Dict[int, float], loss_day: str) -> Optional[_Followed]:
    """`held_by_part`'s units for a caller with no engine run (`tjs wash-radar`): what
    became of `bought` ({a purchase's place in `rows`: its units}) by the end of the 30th
    day after `loss_day` (a row's id is its place in `rows`); None where no transfer lies
    in the window. `rows`: (row, its
    units, its day, its registered account, '' for a taxable one), in the books' order; a
    transfer the files do not pair is a TRANSFER_CUSTODY_TYPE row (backlog TJ-6492)."""
    walk = [(replace(t, id=str(n), account=acct or t.account), q)
            for n, (t, q, _day, acct) in enumerate(rows)]
    days = {id(t): rows[n][2] for n, (t, _q) in enumerate(walk)}
    run = SimpleNamespace(get_sort_date=lambda t: days[id(t)], affiliated_ids=(),
                          sheltered_ids={str(n) for n, r in enumerate(rows) if r[3]})
    pas = SimpleNamespace(_open_memo={id(walk[n][0]): q for n, q in bought.items()})
    day = date.fromisoformat(loss_day)
    return _own_move_held(datetime(day.year, day.month, day.day),
                          (day + timedelta(days=30)).isoformat(), walk,
                          [walk[n][0] for n in bought], set(), lambda t: False,
                          lambda t, q: q, pas=cast("_SLPass", pas), run=cast("_CanadaRun", run))


def note_held_outside(*, held: _SLHeld, rec: _SLLoss, run: _CanadaRun) -> None:
    """Keep, for a loss, the rows that sent replacements outside the files (indexes
    `_own_move_held`) where the sale's denial drew on them and would be less without
    them, or less of it for good (your taxable accounts hold units to back it in their
    place). A state of this pass: the last one's stands."""
    run._sl_idx.away.pop(rec.tx.id, None)
    if not rec._grp_state.get('moved') or 'alloc' not in rec._grp_state:
        return
    kept: _Parts
    outside: _Outside
    kept, outside = rec._grp_state['moved'][:2]
    if not outside:
        return
    eps = pool_qty_eps(rec.tx.symbol, rec._grp_state['units'])
    # (What every holder had for the sale: a later fill's has its claims off.)
    in_all = rec._grp_state.setdefault('held', held.held_substituted)
    drawn: Dict[_Holder, float] = {}
    for trg, n in rec._grp_state['alloc']:
        if trg.id not in rec._call_ids:
            h = _sl_holder(run, trg)
            drawn[h] = drawn.get(h, 0.0) + n
    own = ('taxable',)
    if (in_all - sum(outside.values()) >= rec._grp_state['units'] - eps
            and kept.get(own, 0.0) <= drawn.get(own, 0.0) + eps):
        return
    rests: List[RowId] = []
    for h, n in drawn.items():
        away = {i: u for (i, o), u in outside.items() if o == h}
        if away and n > kept.get(h, 0.0) - sum(away.values()) + eps:
            rests += away
    if rests:
        run._sl_idx.away[rec.tx.id] = rests


def note_older_calls(units: Callable[[TaxTransaction, float], float], *, held: _SLHeld, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> None:
    """Keep, for a loss on shares, the calls on them bought before its window and still
    open at the end of day 30, where shares bought in the window were sold again by then
    and so back no denial (CA-SL-15; backlog TJ-6504). Whether such a call is a "right to
    acquire the substituted property" the Act's words leave open: nothing is denied, and
    the run names it (`older_call_flags`). `units(t, q)`: q of row t in the loss's units.
    A state of this pass: the last one's stands."""
    idx = run._sl_idx
    idx.older_calls.pop(rec.tx.id, None)
    if is_option_symbol(rec.tx.symbol) or rec.loss.get('direction', 'LONG') != 'LONG':
        return
    sold = pas._grp_units.get(rec._gid, rec.loss['qty'])
    if min(sold, held.held_substituted) >= sold - pool_qty_eps(rec.tx.symbol, sold):
        return                      # every unit sold is denied already
    # The shares bought in the window that no holder has at day 30.
    bought = sum(units(t, _sl_opening_qty(pas, t))
                 for t in rec.potential_triggers if t.id not in rec._call_ids)
    kept = sum(n for h, n in held._held_h.items() if h[0] != 'call')
    if min(sold, bought) <= kept + pool_qty_eps(rec.tx.symbol, sold):
        return
    if idx.call_symbols is None:
        idx.call_symbols = {}
        for t in run.all_txs:
            und = _sl_call_und(pas._cls_root, t.symbol) if parse_option_right(t.symbol) == 'C' else None
            if und:
                idx.call_symbols.setdefault(
                    run.split_timeline.class_at(und, t.date), set()).add((t.symbol, und))
    start = (rec.loss_date - timedelta(days=30)).strftime('%Y-%m-%d')
    open_: Dict[Tuple[_Holder, str], float] = {}
    first: Dict[Tuple[_Holder, str], str] = {}
    last_sym: Dict[Tuple[_Holder, str], str] = {}
    seen: Set[str] = set()
    for sym, und in sorted(idx.call_symbols.get(rec.loss_alias, ())):
        if sym in seen or (parse_option_expiry(sym) or '9999') <= rec.end_window_date:
            continue
        seen.add(sym)
        for t in pas._sl_bal_sym.get(sym, ()):
            d = run.get_sort_date(t)
            if d > rec.end_window_date or not rec.same(und, t.date, None):
                continue
            k = (_sl_holder(run, t), _ca_opt_root(run, sym))
            # (a contract bought in the window is counted already: CA-SL-05)
            n = _sl_opening_qty(pas, t) if d >= start and t.id in rec._call_ids else 0.0
            open_[k] = open_.get(k, 0.0) + t.quantity - n
            last_sym[k] = sym
            if t.quantity > 0 and d < start:
                first.setdefault(k, d)
    found = [{'option_symbol': last_sym[k], 'option_acquired': first[k], 'option_qty': q}
             for k, q in sorted(open_.items(), key=repr) if q > pool_qty_eps(k[1]) and k in first]
    if found:
        idx.older_calls[rec.tx.id] = found


def older_call_flags(run: _CanadaRun, losses: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The warn-only flags of `note_older_calls`, one per loss row and call, in the shape
    of the other replacement flags (engine/replacement)."""
    return [{'rule': 'older_call_vs_loss', 'loss_symbol': loss['symbol'],
             'loss_date': loss['date'], 'loss_amount': M.present(M.of(loss['amount']), 2),
             'loss_id': loss.get('id', ''), **call, 'held_at_window_end': True,
             'statute': "ITA s.54 ('a right to acquire')"}
            for loss in losses for call in run._sl_idx.older_calls.get(loss.get('id', ''), ())]
