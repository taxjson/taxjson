"""A cost row of the Canadian walk that finds no holding: what the books held
before it, and the line that says so (backlog TJ-6541).

The words and their reader are lib/empty_pool's; walk.py decides that nothing
is held (`_adjust_holding`) and what the row books."""
from __future__ import annotations

from typing import (
    TYPE_CHECKING, AbstractSet, Any, Container, Dict, List, Mapping, Optional, Sequence, Set, Tuple)

from taxjson.engine.ca.own_moves import _is_lot_move
from taxjson.engine.journal import _is_listing_journal
from taxjson.engine.rows import _iso_ordinal
from taxjson.engine.split_word import RENAMES_DECLARED, SPLITS_GIVEN, split_dest
from taxjson.lib import empty_pool as EP
from taxjson.lib.pool_eps import pool_qty_eps
from taxjson.lib.stage_msg import emit_line
from taxjson.model import money as M
from taxjson.parsers.toolbox.descriptions import _DIV_QTY_ON_SHS_RE
from taxjson.parsers.toolbox.numbers import desc_number

if TYPE_CHECKING:
    from taxjson.engine.ca.holders import _CanadaIteration, _CanadaRun
    from taxjson.engine.ca.pool import AcbPool
    from taxjson.engine.rows import RowId
    from taxjson.model.transaction import TaxTransaction


def _paid_on(tx: TaxTransaction) -> float:
    """The units the row's description says it was paid on ("ON 100 SHS"),
    0 where it says none."""
    m = _DIV_QTY_ON_SHS_RE.search(tx.description or '')
    return float(desc_number(m.group(1), strict=False) or 0.0) if m else 0.0


class _Units:
    """The units of each ticker of the taxable books, read from the rows in
    the walk's order, a split or a rename applied as it is met: what is held
    (`held`), the most held on any row (`most`), how the last units of a
    ticker went, when and to where (`left`), the renames (`renamed`: old ->
    its row), and the same of `account` alone (`own`; `own_sold`: the
    tickers it had sold out of at their rename). `apart`: the rows of
    accounts whose shares are no taxable units; `routed`: the marked
    shorts', on a pool of their own; `journals`: each journal's legs."""

    def __init__(self, account: str, apart: AbstractSet[RowId], routed: Container[RowId],
                 journals: Mapping[Any, Sequence[TaxTransaction]]) -> None:
        self.account, self.apart = account, apart
        self.routed, self.journals = routed, journals
        self.held: Dict[str, float] = {}
        self.most: Dict[str, float] = {}
        self.left: Dict[str, Tuple[str, str, str]] = {}
        self.renamed: Dict[str, TaxTransaction] = {}
        self.own: Dict[str, float] = {}
        self.own_sold: Set[str] = set()
        self.shorted: Set[str] = set()

    def holds(self, sym: str) -> bool:
        q = self.held.get(sym, 0.0)
        return q > pool_qty_eps(sym, q)

    def _add(self, t: TaxTransaction, q: float, how: Tuple[str, str, str]) -> None:
        sym = t.symbol
        if t.account == self.account:
            self.own[sym] = self.own.get(sym, 0.0) + q
        had = self.held.get(sym, 0.0)
        now = self.held[sym] = had + q
        self.most[sym] = max(self.most.get(sym, 0.0), now)
        if had > pool_qty_eps(sym, had, q) >= now:
            self.left[sym] = how

    def _split(self, t: TaxTransaction, q: float) -> None:
        sym, new = t.symbol, (t.symbol_new or '').strip()
        # (before the split or after it: the payment's units are of its
        # record date, on either side)
        top = self.most.get(sym, 0.0) * max(q, 1.0)
        if not new or new == sym:
            self.own[sym] = self.own.get(sym, 0.0) * q
            self.held[sym] = self.held.get(sym, 0.0) * q
            self.most[sym] = top
            return
        units = self.held.pop(sym, 0.0) * q
        self.held[new] = self.held.get(new, 0.0) + units
        self.most[new] = max(self.most.get(new, 0.0), self.held[new], top)
        if units > pool_qty_eps(new, units):
            self.left[sym] = (EP.RENAMED, t.date, new)
            self.renamed[sym] = t
        if sym in self.own:
            mine = self.own.pop(sym) * q
            self.own[new] = self.own.get(new, 0.0) + mine
            if mine <= pool_qty_eps(new, mine):
                self.own_sold.add(sym)

    def step(self, t: TaxTransaction) -> None:
        if t.id in self.apart:
            return
        sym, q = t.symbol, float(t.quantity or 0.0)
        if t.action == 'SPLIT':
            self._split(t, q)
        elif _is_listing_journal(t):
            legs = self.journals.get(t.journal_pair)
            to = next((x.symbol for x in legs or () if x.symbol != sym), '')
            self._add(t, q, (EP.JOURNALED if to else EP.CLOSED, t.date, to))
        elif _is_lot_move(t):
            self._add(t, q, (EP.CLOSED, t.date, ''))
        elif t.action in ('BUYSELL', 'ASSIGN', 'OPENING_BALANCE'):
            if t.id in self.routed:
                self.shorted.add(sym)
                return
            self._add(t, q, (EP.SOLD, t.date, ''))
            if self.held[sym] < -pool_qty_eps(sym, self.held[sym]):
                self.shorted.add(sym)

    def moved_to(self, sym: str) -> List[str]:
        """`sym`, then each ticker its units went to, up to the one that
        holds them or lost them otherwise."""
        path = [sym]
        while not self.holds(path[-1]):
            how, _day, to = self.left.get(path[-1], ('', '', ''))
            if how not in EP.MOVED or to in path:
                break
            path.append(to)
        return path


def _later(u: _Units, rest: List[TaxTransaction], sym: str,
           any_time: bool = False) -> Optional[Tuple[str, str]]:
    """When the books hold units of `sym`, or of the ticker they go to, from
    the row on (`rest`, the rows after it, stepped on `u`): (the day of the
    first, the day of the last sale, each the later of its two dates; '' for
    a first held at the row, and for a last still held), or None where they
    never do. A lot held into a tax year carries what the row did to its
    cost into that year's figures, and a sell-out ends that, but where units
    come back within the 30 days a superficial loss carries its cost on
    (CA-SL-02). `any_time`: to the last sale of all, whatever came between
    (a missing purchase's units may be in any of them)."""
    first: Optional[str] = '' if u.holds(sym) else None
    last = gone = ''
    for t in rest:
        u.step(t)
        day = max(t.date, t.date_settle or '')
        if u.holds(sym):
            if last and not any_time and _iso_ordinal(t.date[:10]) - _iso_ordinal(gone[:10]) > 30:
                break
            first, last = day if first is None else first, ''
            continue
        path = u.moved_to(sym)
        if len(path) > 1 and u.holds(path[-1]):
            sym = path[-1]
        elif first is not None and not last:
            last, gone = day, t.date
    return None if first is None else (first, last)


def _hops(run: _CanadaRun, u: _Units, path: List[str], tx: TaxTransaction) -> Tuple[EP.Hop, ...]:
    """Each rename of `path` (a journal is none), with the day of the row's
    account's own copy of it where that is after the row (no line puts the
    row on the new ticker there: TJ-6136), and the .tt RENAME line that
    declares it already."""
    out = []
    for old, new in zip(path, path[1:]):
        if u.left[old][0] != EP.RENAMED:
            continue
        row, dest = u.renamed[old], split_dest(old, new)
        late = [d for s, a, d, _r, to, _h in run._ev_memo.get(SPLITS_GIVEN, ())
                if s == old and a == tx.account and d > tx.date and to == dest]
        lines = {a: (d, where) for s, to, a, d, where in run._ev_memo.get(RENAMES_DECLARED, ())
                 if s == old and to == dest}
        day, line = lines.get(tx.account) or min(lines.values(), default=(row.date, ''))
        out.append(EP.Hop(day, old, new, late=min(late, default=''), line=line))
    return tuple(out)


def _held_before(run: _CanadaRun, it: _CanadaIteration, pool: AcbPool, symbol: str,
                 tx: TaxTransaction) -> EP.Held:
    """What the taxable books held of `symbol` before `tx`, a row that finds
    its pool empty (`_Units`). Never, where no row left the books any long
    units (a short alone never held it); fewer than the row names, by the
    most units held on any row before it, so that a sale before the payment
    and a payment on part of the holding are no finding. The most is the
    whole pool's: a payment on more units than its own account held, which
    another account's bring up to the count, is not told apart here (that
    account's own pass says it). Neither, where the row's own account holds
    units another account's short offsets: its purchase is in the files."""
    u = _Units(tx.account, run.sheltered_ids | run.affiliated_ids, run._short_routed, it._jlegs)
    rows = it.current_tx_list
    at = next((n for n, t in enumerate(rows) if t is tx), len(rows))
    for t in rows[:at]:
        u.step(t)
    rest = rows[at + 1:]
    gain = M.of(tx.net_amount) < 0
    mine = u.own.get(symbol, 0.0)
    offset = mine > pool_qty_eps(symbol, mine)
    top = u.most.get(symbol, 0.0)
    if top <= pool_qty_eps(symbol, top) and not pool.closed_holding:
        # (what a short seller owes the lender, posted after the cover, is
        # no missing purchase)
        if offset or (symbol in u.shorted and not gain):
            return EP.Held(EP.CLOSED)
        return EP.Held(EP.NEVER, later=_later(u, rest, symbol, gain))
    how, since, _to = u.left.get(symbol, (EP.CLOSED, '', ''))
    if how == EP.RENAMED and symbol in u.own_sold:
        how = EP.SOLD           # (the units renamed were other accounts')
    if how in EP.MOVED:
        path = u.moved_to(symbol)
        if u.holds(path[-1]):
            how, since, _to = u.left[path[-2]]
            hops = _hops(run, u, path, tx)
            return EP.Held(how, now=path[-1], since=since, hops=hops,
                           counted=str(tx.id or '').startswith('DIST-'),
                           later=_later(u, rest, path[-1]))
        how = EP.SOLD
    paid = _paid_on(tx)
    if top > 0 and paid >= top + 1 and not offset:      # (a count printed in whole units)
        return EP.Held(EP.FEW, most=top, paid=paid,
                       later=_later(u, rest, symbol, gain))
    return EP.Held(how)


def _warn_adjust_on_empty_pool(run: _CanadaRun, it: _CanadaIteration, pool: AcbPool, symbol: str,
                              tx: TaxTransaction, empty_roc: bool,
                              kept: bool = False, s861: bool = False) -> None:
    """The warning of an ADJUST row that finds no holding (walk.py
    `_adjust_holding`): a return of capital booked as a gain (`empty_roc`),
    else an amount the next position takes; `kept`, the pool is a holding
    under the unit tolerance whose cost the row would take; `s861`, an
    s.86.1 spin-off's cost reduction no sale before it could take, which is
    its own case where the parent was held, and a missing purchase where it
    never was."""
    if kept:
        cut, cost = -M.of(tx.net_amount), M.of(pool.total_cost)
        emit_line(f"{EP.ATTENTION}{symbol}: the return of capital "
            f"of {cut:.2f} on {tx.date} would leave no cost on a "
            f"holding of {abs(pool.qty):g} unit(s), too few to tell "
            f"from no position once they carry none: booked as a "
            f"capital gain in that year, and the holding keeps its "
            f"cost of {cost:.2f} for its sale. The total is right; "
            f"{min(cut, cost):.2f} of that gain belongs to the "
            f"sale (the ACB is reduced first, ITA s.53(2)(h)): if "
            f"the sale falls in another year, move that amount "
            f"between the two years by hand.")
        return
    held = _held_before(run, it, pool, symbol, tx)
    if s861 and held.how not in EP.MISSING:
        emit_line(
            f"{EP.ATTENTION if run.pool_words and not run.registered else 'warning: '}"
            f"{symbol}: the s.86.1 spin-off "
            f"on {tx.date} reduces the cost of shares "
            f"sold before it, and taxjson cannot move "
            f"the reduction to that sale (a loss, a "
            f"superficial loss, a missing purchase or "
            f"no taxable sale on these books): booked "
            f"below as a gain on {tx.date}. Correct "
            f"that sale by hand: a .tt ADJUST before "
            f"it is booked beside this amount, not "
            f"in its place.")
        return
    amount = M.of(tx.net_amount)
    emit_line(EP.line_text(
        symbol, EP.S861 if s861 else EP.ROC if empty_roc else EP.ADJUST,
        -amount if s861 or empty_roc else amount, tx.date, tx.date_settle or tx.date,
        tx.account, held, filed=run.pool_words, registered=run.registered))
