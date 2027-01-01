"""The other reading of an option assignment's delivery (CA-OPT-08; TJ-3223,
TJ-6296, TJ-6297, TJ-6299): the rows of the assignment's account at its strike
from 3 days before to 7 days after it, a marked one first, shared among the
day's assignments of that strike by their shares (the sweep), the option row's
own series' trades in its leg's tax year carried with it, and a sized
assignment's premium on the rows it found, never by proximity.

The books do not read it: they pair as engine/assign `_pair_assign_legs` does.
This reading is walked beside them, on copies of the same rows, only by the
check the gains pass across accounts makes (engine/ca/assign_check), which says
where it gives another figure; it moves no figure. `_ca_solve` reads it only
through the run (`_CanadaRun.assign_reading`, None on the books' walk), and
nothing on the books' path imports this module.

The functions are the sweep as first built for the items above (provisional:
owner question, TJ-6347, the rule exactly as built, its review findings included),
under names of their own: the engine's functions of the same purpose
(engine/assign, engine/premium_ledger) are the books' and stay as they are."""

from __future__ import annotations

import functools

from typing import (
    TYPE_CHECKING, Any, Callable, Dict, Hashable, Iterable, List, NamedTuple, Optional, Sequence,
    Set, Tuple,
)

from taxjson.lib.option_symbols import (
    exercise_target, is_option_symbol, parse_option_expiry, parse_option_strike,
    parse_option_underlying,
)
from taxjson.lib.strike_price import Made, StrikeCurrencies, at_strike, made, strike_price
from taxjson.engine.assign import (
    _ASSIGN_LEG_LEAD_DAYS, _MARKED_LEG_MAX_LAG_DAYS, _AssignCand, _AssignPairs,
    _assign_delivery_shares, _assign_direction, _assign_trade_rows, _day_gap, _pro_rata,
    _run_passes, _signed_day_gap,
)
from taxjson.engine.consts import _MICRO, _NANO, _ZERO
from taxjson.engine.premium_ledger import _AssignPremiumLedger, Taken
from taxjson.engine.ca.solve import _assign_moved_legs

if TYPE_CHECKING:
    from decimal import Decimal

    from taxjson.model.transaction import TaxTransaction
    from taxjson.engine.rows import RowId
    from taxjson.engine.ca.holders import _CanadaRun


# Share-count tolerances of the sweep: a share left over, a need met (the
# engine's own constants, as floats; a quantity under a billionth is none).
_SW_EPS = float(_MICRO)
_SW_TINY = float(_NANO)

# CA-OPT-08's classes of a row that may carry a sized assignment's premium
# under this reading (`_sweep_class`), strongest first: (a) priced at the
# group's strike (a plain one dated before the day, of another quantity than
# a member's, after the marked rows of (b)); (b) marked, at no assignment's
# strike; (c) plain, from the day on, at no assignment's strike, exactly a
# member's quantity, for a member (a) and (b) gave nothing; (d) plain, from
# the day on, a row no assignment holds a share of after (a) to (c): the
# nearest trade; (e) a row of the other direction from the day on, for an
# assignment with no row of its own direction in its window at all: the sign
# fallback.
_SWEEP_CLASSES = 'abcde'


class _SweptPairs(_AssignPairs):
    """`_AssignPairs` with each pair's class (`cls`: {(option id, leg id):
    'a' to 'e'}, `_SWEEP_CLASSES`), which the check's words read."""
    __slots__ = ('cls',)

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.cls: Dict[Tuple[Any, Any], str] = {}


def _swept_series_rank(symbol: Optional[str]) -> Tuple[int, str]:
    """An option series' place among those tied for a delivery: by its
    expiry, then (a call and a put of one expiry in one group) by its text;
    a symbol with no expiry after every one that has, by its text. Never the
    option row's place, which ranks only rows of one series."""
    exp = parse_option_expiry(symbol or '')
    return (0, f"{exp} {symbol or ''}") if exp else (1, symbol or '')


def _sweep_class(gap: int, marked: bool, at_strike: bool, at_other: bool,
                 sized: bool) -> Optional[int]:
    """The class (`_SWEEP_CLASSES`' index) of a share row of the
    assignment's own account, underlying and direction, dated `gap` days
    from it (-3 to +7), or None when the row may not carry its premium: (a)
    at its strike, marked or plain; a row at another assignment's strike
    (one of this account, underlying and direction whose window holds the
    row) is that one's in (a) to (c), and this one's only as a plain trade
    from its day on in (d); (b) marked; (c) plain, from its day on, exactly
    its quantity; (d) any other plain row from its day on. A plain row at its
    strike dated before its day, of another quantity than its own, ranks
    after the marked rows of (b) (class (b)'s index, unmarked: `_sweep_cand`
    ranks it after them); one of exactly its quantity stays in (a). Never the
    row's place among the day's rows."""
    if at_strike:
        return 1 if gap < 0 and not (marked or sized) else 0
    if at_other:
        return None if marked or gap < 0 else 3
    if marked:
        return 1
    if gap < 0:
        return None
    return 2 if sized else 3


def _sweep_cand(okey: Hashable, lkey: Hashable, q: float, size: float,
                rank: Tuple[Tuple[int, str], int], group: Hashable,
                order: Tuple[Any, ...], pos: int, gap: int, k: int,
                marked: bool, sized: bool) -> _AssignCand:
    """The sweep's candidate (`_sweep_fill`) of class `k`: its class key is
    the class, then, in (a) and (b), a marked row before a plain one and a
    row of exactly the member's quantity before another; `order` is the
    group's (day, strike)."""
    cls = ((k, 0 if marked else 1, 0 if sized else 1) if k < 2 else (k, 0, 0))
    return _AssignCand((), okey, lkey, q, size, k < 2,
                       (pos, cls, abs(gap), gap < 0, order), rank, group)


def _sweep_fill(cands: Sequence[_AssignCand], pairs: _SweptPairs) -> _SweptPairs:
    """The sweep: every sized assignment with a strike, in its group (`peer`:
    the assignments of one account, underlying, share direction and strike on
    one day; a lone one is a group of one), fills what it delivers from what
    the legs have left after the exercises' competition (`pairs`, added to
    here). A member's candidates rank by their class (`_sweep_cand`), then
    the nearest day (the day, the next, the day before, and so on), then the
    leg's own place in the stream, then the groups by day, strike and
    series: never the option row's place among the day's rows. At each leg,
    in that order, the members in need for which it ranks alike split it pro
    rata by delivered quantity, each up to what it still needs (`_pro_rata`),
    a leg another group partly claimed going whole, in their order (the
    larger, then `rank`), to each it still covers, never a scrap (TJ-0838). A
    need not met at one leg goes on to the next, and the legs are swept again
    while a sweep placed something. Classes (a) and (b) first, then (c) for
    the assignments they gave nothing; then (d), for the assignments that
    found no row in (a) to (c), on the legs none of them (nor the
    competition) took a share of; then (e), for those still with none. Each
    pair's class goes in `pairs.cls`."""
    group_of = {c.okey: c.peer for c in cands if c.tie is not None}
    groups = set(group_of.values())
    series: Dict[Any, Tuple[int, str]] = {}
    at: Dict[Tuple[Any, Any], Dict[Any, _AssignCand]] = {}
    for c in cands:
        if c.tie is not None:
            at.setdefault((c.peer, c.lkey), {})[c.okey] = c
            series[c.peer] = min(series.get(c.peer, c.rank[0]), c.rank[0])
    taken: Dict[Any, float] = {}
    covered: Dict[Any, float] = {}
    # What is on each leg from outside a group, which TJ-0838's guard
    # reads: {leg: {group: shares that are not its members' own}}.
    outside: Dict[Any, Dict[Any, float]] = {}

    def note(okey: Any, lkey: Any, got: float) -> None:
        taken[lkey] = taken.get(lkey, 0.0) + got
        covered[okey] = covered.get(okey, 0.0) + got
        for peer in groups - {group_of.get(okey)}:
            outside.setdefault(lkey, {})[peer] = (
                outside.get(lkey, {}).get(peer, 0.0) + got)
    for (okey, lkey), got in pairs.qty.items():
        note(okey, lkey, got)
    legq = {c.lkey: c.q for c in cands}

    def tie(c: _AssignCand) -> Tuple[Any, ...]:
        assert c.tie is not None, "`at` holds the sweep's candidates only"
        return c.tie

    def size(m: _AssignCand) -> float:
        assert m.size is not None, "a sweep's candidate is sized (`_sweep_cand`)"
        return m.size

    def give(m: _AssignCand, got: float) -> None:
        note(m.okey, m.lkey, got)
        if m.lkey not in pairs.get(m.okey, ()):
            pairs.setdefault(m.okey, []).append(m.lkey)
        pairs.qty[(m.okey, m.lkey)] = pairs.qty.get((m.okey, m.lkey), 0.0) + got
        pairs.cls.setdefault((m.okey, m.lkey), _SWEEP_CLASSES[tie(m)[1][0]])

    def need(m: _AssignCand) -> float:
        return size(m) - covered.get(m.okey, 0.0)

    def steps(lo: int, hi: int, only: Optional[Set[Any]] = None) -> List[Tuple[Any, ...]]:
        return sorted({(tie(c)[1], tie(c)[2], tie(c)[3], tie(c)[0], (tie(c)[4], series[c.peer]),
                        c.peer, c.lkey)
                       for ms in at.values() for c in ms.values()
                       if lo <= tie(c)[1][0] <= hi and (only is None or c.lkey in only)})

    def sweep(order: List[Tuple[Any, ...]], only: Optional[Set[Any]] = None) -> None:
        placed = True
        for _sweep in range(len(order) + 1):
            if not placed:
                break
            placed = False
            for cls, _gap, _before, _pos, _order, peer, lkey in order:
                rem = legq[lkey] - taken.get(lkey, 0.0)
                grp = [m for m in at[(peer, lkey)].values()
                       if tie(m)[1] == cls and need(m) > _SW_EPS
                       and (only is None or m.okey in only)]
                if rem <= _SW_EPS or not grp:
                    continue
                grp.sort(key=lambda m: (-size(m), m.rank))
                if outside.get(lkey, {}).get(peer, 0.0) > _SW_EPS:
                    for m in grp:
                        if rem >= need(m) - _SW_EPS:
                            got = need(m)
                            rem -= got
                            give(m, got)
                            placed = True
                    continue
                split = _pro_rata(rem, [(m.okey, size(m), need(m), m.rank)
                                        for m in grp])
                for m in grp:
                    if split[m.okey] > _SW_TINY:
                        give(m, split[m.okey])
                        placed = True
    sweep(steps(0, 1))
    # (c), a plain row of exactly a member's quantity, only for a member
    # (a) and (b) gave nothing (its need is then the row's quantity): one
    # that found part of its shares stays short, never topped up from a
    # market trade.
    sweep(steps(2, 2), {o for o in group_of if covered.get(o, 0.0) <= _SW_TINY})
    # (d) and (e) are a last resort: for an assignment that found no row
    # in (a) to (c), on rows no assignment holds a share of then (one that
    # found some takes its whole premium on those).
    none = {o for o in group_of if covered.get(o, 0.0) <= _SW_TINY}
    sweep(steps(3, 3, {lk for lk in legq if taken.get(lk, 0.0) <= _SW_TINY}), none)
    sweep(steps(4, 4), {o for o in none if covered.get(o, 0.0) <= _SW_TINY})
    return pairs


def _swept_pairs(stream: Iterable[TaxTransaction],
                 in_scope: Callable[[TaxTransaction], bool],
                 underlying_of: Callable[[TaxTransaction], Optional[str]],
                 as_booked: bool = False) -> _SweptPairs:
    """Each option ASSIGN in `stream` paired with its own stock legs under
    this reading: the competition among the exercises with no strike or no
    stated size (a warrant, a right: TJ-0954; the candidates with no `tie`),
    then the sweep of every other assignment (`_sweep_fill`), which reads no
    row's place among the day's rows. {option id: [leg id, ...]} with each
    pair's shares and class. A strike is compared with a price in its own
    currency; `as_booked`, with the converted price (`booked_swept`)."""
    cands = _swept_candidates(stream, in_scope, underlying_of, as_booked)
    first = _run_passes([c for c in cands if c.tie is None])
    pairs = _SweptPairs(first)
    pairs.qty = dict(first.qty)
    return _sweep_fill([c for c in cands if c.tie is not None], pairs)


class _SweptOpt(NamedTuple):
    """A sized assignment with a strike, for the sweep: the option row, its
    underlying, strike, share direction (+1 buys), the shares it delivers,
    its account's rows of the underlying and its strike's currency ('': the
    price is read as it stands, converted)."""
    opt: TaxTransaction
    und: str
    strike: float
    d: int
    size: float
    legs: List[TaxTransaction]
    cur: str


def _swept_candidates(stream: Iterable[TaxTransaction],
                      in_scope: Callable[[TaxTransaction], bool],
                      underlying_of: Callable[[TaxTransaction], Optional[str]],
                      as_booked: bool = False) -> List[_AssignCand]:
    """The pairs that may pair under this reading: a candidate leg is a stock
    BUYSELL or marked ASSIGN row on the option's own (account, underlying),
    in the assignment's share direction, dated 3 days before to 7 days after
    the option row. An exercise with no strike or no stated size (a warrant,
    a right) keeps the competition's candidates (engine/assign
    `_assign_candidates`), a row of exactly its units counted as of its
    quantity, a row at a swept assignment's strike its own only when it is
    exactly its quantity after its exercise row; every other assignment is
    the sweep's (`_ca_sweep_candidates`), whose classes come from the rows'
    dates, prices, marks and quantities, never from where its option row
    sits among the day's rows."""
    pos: Dict[RowId, int] = {}
    legs: Dict[Tuple[str, str], List[TaxTransaction]] = {}
    opts = []
    curs = StrikeCurrencies(())
    for i, t in enumerate(stream):
        curs.see(t)
        if not in_scope(t) or t.action not in ('BUYSELL', 'ASSIGN'):
            continue
        if is_option_symbol(t.symbol) or exercise_target(t):
            if t.action == 'ASSIGN':
                opts.append(t)
                pos[t.id] = i
        elif abs(float(t.quantity or 0.0)) > _SW_TINY:
            legs.setdefault((t.account, t.symbol), []).append(t)
            pos[t.id] = i
    if not opts or not legs:
        return []
    found: List[_AssignCand] = []
    swept: List[_SweptOpt] = []
    rest = []
    for o in opts:
        und = underlying_of(o)
        strike = (None if exercise_target(o)
                  else parse_option_strike(o.symbol))
        cur = '' if as_booked else curs.of(o)
        lst = legs.get((o.account, und)) if und else None
        if not lst:
            continue
        d = _assign_direction(o)
        size = _assign_delivery_shares(o)
        if und and size is not None and d is not None and strike and strike > 0:
            swept.append(_SweptOpt(o, und, strike, d, size, lst, cur))
        else:
            rest.append((o, (strike, cur), d, size, lst))
    for o, priced, d, size, lst in rest:
        found += _competed(o, priced, d, size, lst, pos, swept)
    if swept:
        found += _ca_sweep_candidates(swept, pos)
    return found


def _competed(o: TaxTransaction, priced: Tuple[Optional[float], str], d: Optional[int],
              size: Optional[float], lst: List[TaxTransaction], pos: Dict[RowId, int],
              swept: List[_SweptOpt]) -> List[_AssignCand]:
    """An exercise's competition candidates (`_swept_candidates`): a leg that
    sorts before its option row only on strong identity (marked, or the
    delivered quantity at the strike), one after it on one identity sign; a
    row of exactly an unsized exercise's units is of its quantity, one share
    a unit; a row at a swept assignment's strike is a warrant's or a right's
    only when it is exactly its quantity after its exercise row, and only
    when it has no other row. `priced`: its strike and its currency (as
    `_SweptOpt.cur`)."""
    strike, cur = priced
    rank = (_swept_series_rank(o.symbol), pos[o.id])
    mine: List[_AssignCand] = []
    spare: List[_AssignCand] = []
    for leg in lst:
        q = float(leg.quantity)
        if d is not None and (1 if q > 0 else -1) != d:
            continue
        gap = _sw_day_gap(o.date or '', leg.date or '')
        if gap is None or not (-_ASSIGN_LEG_LEAD_DAYS <= gap
                               <= _MARKED_LEG_MAX_LAG_DAYS):
            continue
        after = pos[leg.id] > pos[o.id]
        marked = leg.action == 'ASSIGN'
        at_strike = bool(strike and strike > 0 and _sw_at_strike(leg, strike, cur))
        want = size if size is not None else abs(float(o.quantity or 0.0))
        sized = abs(abs(q) - want) < _SW_EPS
        spared = bool(swept) and _at_swept_strike(swept, leg)
        if spared and not (sized and after):
            continue
        if after:
            if not (marked or at_strike or sized):
                continue
        elif not (marked or (at_strike and sized)):
            continue
        place = (0 if after else 1, abs(pos[leg.id] - pos[o.id]))
        score = (0 if at_strike else 1, 0 if marked else 1,
                 0 if sized else 1, abs(gap)) + place
        strong = marked or at_strike
        (spare if spared else mine).append(_AssignCand((score, pos[o.id]), o.id, leg.id, abs(q),
                                                       size, strong, None, rank, None))
    return mine or spare


def _at_swept_strike(swept: List[_SweptOpt], leg: TaxTransaction) -> bool:
    """Is `leg` priced at the strike of a swept assignment of its account,
    underlying and direction whose window holds it?"""
    sign = 1 if float(leg.quantity or 0.0) > 0 else -1
    return any(s.opt.account == leg.account and s.und == leg.symbol and s.d == sign
               and _sw_at_strike(leg, s.strike, s.cur)
               and _sw_in_window(s.opt.date or '', leg.date or '') is not None for s in swept)


# The candidates' scan asks these of every share row against every strike of
# its account and direction, each solver pass (about 8 million day gaps on a
# book of 400 assignments of one underlying): pure functions of their values,
# so each pair is computed once.
_SW_MEMO = 1 << 16


def _sw_at_strike(leg: TaxTransaction, strike: float, cur: str) -> bool:
    """Is a share row's price the strike, within half a cent, in the strike's
    currency `cur` ('': as it stands, converted; TJ-6417)?"""
    return _sw_at_price(leg.price or 0.0, made(leg), strike, cur)


@functools.lru_cache(maxsize=_SW_MEMO)
def _sw_at_price(price: float, leg: Made, strike: float, cur: str) -> bool:
    """`_sw_at_strike`, once a set of values."""
    return at_strike(strike_price(price, leg, cur), strike)


@functools.lru_cache(maxsize=_SW_MEMO)
def _sw_day_gap(day: str, leg_day: str) -> Optional[int]:
    """engine/assign `_signed_day_gap`, once a pair of days."""
    return _signed_day_gap(day, leg_day)


def _sw_in_window(day: str, leg_day: str) -> Optional[int]:
    """The leg's day gap from the assignment's when it is in the pairing
    window (3 days before to 7 after), else None."""
    gap = _sw_day_gap(day, leg_day)
    if gap is None or not -_ASSIGN_LEG_LEAD_DAYS <= gap <= _MARKED_LEG_MAX_LAG_DAYS:
        return None
    return gap


def _ca_sweep_candidates(swept: Sequence[_SweptOpt], pos: Dict[RowId, int]) -> List[_AssignCand]:
    """The sweep's candidates (`_sweep_class`, `_sweep_cand`): each
    assignment's rows of its direction in its window, by class; an
    assignment with no row of its direction in its window at all, the rows
    of the other direction from its day on, class (e). Its group is
    (account, underlying, strike, share direction, day): an exercise and an
    assignment of one strike that buy (or sell) on one day are one group.
    Its candidates never read its row's place among the day's rows. A row
    marked ASSIGN whose price the books cannot compare with the strike (one
    settled in Canadian dollars, the strike in US ones) ranks as at it: the
    mark is the broker's word (TJ-6417)."""
    strikes: Dict[Tuple[str, str, int], List[Tuple[float, str, str]]] = {}
    for s in swept:
        strikes.setdefault((s.opt.account, s.und, s.d), []).append(
            (s.strike, (s.opt.date or '')[:10], s.cur))
    found = []
    for s in swept:
        o = s.opt
        day = (o.date or '')[:10]
        group = (o.account, s.und, s.strike, s.d, day)
        rank = (_swept_series_rank(o.symbol), pos[o.id])
        own = False
        other = []
        for leg in s.legs:
            q = float(leg.quantity)
            gap = _sw_in_window(o.date or '', leg.date or '')
            if gap is None:
                continue
            if (1 if q > 0 else -1) != s.d:
                if gap >= 0:
                    other.append((leg, gap))
                continue
            own = True
            marked = leg.action == 'ASSIGN'
            at_own = _sw_at_strike(leg, s.strike, s.cur) or (
                marked and strike_price(leg.price or 0.0, made(leg), s.cur) is None)
            at_other = not at_own and any(
                k != s.strike and _sw_at_strike(leg, k, cur)
                and _sw_in_window(when, leg.date or '') is not None
                for k, when, cur in strikes[(o.account, s.und, s.d)])
            sized = abs(abs(q) - s.size) < _SW_EPS
            k = _sweep_class(gap, marked, at_own, at_other, sized)
            if k is not None:
                found.append(_sweep_cand(o.id, leg.id, abs(q), s.size, rank, group,
                                         (day, s.strike), pos[leg.id], gap, k, marked, sized))
        if not own:
            found += [_sweep_cand(o.id, leg.id, abs(float(leg.quantity)), s.size, rank, group,
                                  (day, s.strike), pos[leg.id], gap, 4, False, False)
                      for leg, gap in other]
    return found


def _swept_place(stream: List[TaxTransaction], pairs: Dict[RowId, List[RowId]],
                 year_of: Callable[[TaxTransaction], str]) -> List[TaxTransaction]:
    """engine/assign `_place_assign_options` (each paired option ASSIGN row
    moved to just before its first stock leg when that leg sorts earlier), and
    the rows of the option's own series in its account between that leg and
    the option row (a write, a buy-back) in the leg's tax year moved with it,
    in their order, so the option row is never read before them and closes
    the contracts the books hold at its own row; one of a later tax year
    stays, after the leg's year end (`_carried_series`); every other row
    keeps its place."""
    if not pairs:
        return stream
    trade = _assign_trade_rows(stream)
    before: Dict[int, List[Tuple[int, TaxTransaction]]] = {}
    moved = set()
    for oid, lids in pairs.items():
        first = min(lids, key=lambda lid: trade.get(lid, (0,))[0])
        if oid in trade and first in trade and trade[first][0] < trade[oid][0]:
            before.setdefault(id(trade[first][1]), []).append(trade[oid])
            moved.add(id(trade[oid][1]))
    for _lo, leg, entry in _carried_series(stream, pairs, trade, year_of).values():
        before.setdefault(id(leg), []).append(entry)
        moved.add(id(entry[1]))
    if not moved:
        return stream
    out = []
    for t in stream:
        if id(t) in moved:
            continue
        for _i, o in sorted(before.get(id(t), ()), key=lambda x: x[0]):
            out.append(o)
        out.append(t)
    return out


def _carried_series(stream: List[TaxTransaction], pairs: Dict[RowId, List[RowId]],
                    trade: Dict[RowId, Tuple[int, TaxTransaction]],
                    year_of: Callable[[TaxTransaction], str]
                    ) -> Dict[int, Tuple[int, TaxTransaction, Tuple[int, TaxTransaction]]]:
    """The rows `_swept_place` carries with a moved option row: each row of
    the option's own series in its account strictly between its first leg
    and itself, in the leg's tax year (`year_of`), bound for the earliest leg
    any option row carrying it moves to: {id(row): (that leg's position, the
    leg, (the row's position, the row))}. An assignment row of the series
    moves by its own pairs; a solver's DISALLOW or ADJUST stays."""
    out: Dict[int, Tuple[int, TaxTransaction, Tuple[int, TaxTransaction]]] = {}
    for oid, lids in pairs.items():
        first = min(lids, key=lambda lid: trade.get(lid, (0,))[0])
        if oid not in trade or first not in trade or trade[first][0] >= trade[oid][0]:
            continue
        (lo, leg), (hi, o) = trade[first], trade[oid]
        for i in range(lo + 1, hi):
            t = stream[i]
            if (t.account == o.account and t.symbol == o.symbol
                    and t.action not in ('ASSIGN', 'DISALLOW', 'ADJUST')
                    and year_of(t) == year_of(leg)
                    and (id(t) not in out or lo < out[id(t)][0])):
                out[id(t)] = (lo, leg, (i, t))
    return out


def _tax_year_of(run: _CanadaRun) -> Callable[[TaxTransaction], str]:
    """A row's tax year: its settlement date's, or its trade date's on
    tax_date = "trade"."""
    trade = run.year_end_basis == 'trade'
    return lambda t: str((t.date if trade else run.get_sort_date(t)) or '')[:4]


class _SweptLedger(_AssignPremiumLedger):
    """The premium ledger under this reading: the books' (engine/
    premium_ledger `_AssignPremiumLedger`) with three changes. A sized
    assignment with a strike (`_swept_option`) is marked `swept` when it is
    first staged, and takes its premium on the rows its pairing found, by
    shares (a member that found fewer shares than it delivers takes its whole
    premium on those, `stage`), never by proximity (`_reserved`); an entry of
    another kind (a warrant's, a right's) is taken by a row of the other
    direction only when no row of its own direction is dated 3 days before to
    7 after it (`_later_legs`). `cls` (the pairs' classes) and `carried`
    ({row id: the option row's id} of the rows `_carried_series` moved) are
    the pass's, for the check's words; `apart`, whether the reading by the
    converted price (`booked_swept`) may give other figures than this one."""

    def __init__(self, stream: Iterable[TaxTransaction],
                 is_leg: Callable[[TaxTransaction], bool],
                 pairs: _SweptPairs, carried: Dict[RowId, RowId], apart: bool = False) -> None:
        super().__init__(stream, is_leg, pairs)
        self.apart = apart
        self.cls: Dict[Tuple[RowId, RowId], str] = dict(pairs.cls)
        self.carried = carried
        # The share direction of the row `take` is taking for (`_later_legs`).
        self._taking: Optional[int] = None

    def stage(self, opt_tx: TaxTransaction, underlying: str, amount: Decimal,
              deferred: Decimal = _ZERO,
              tainted: bool = False,
              sources: Optional[List[Dict[str, Any]]] = None,
              chunk: Optional[Dict[str, Any]] = None,
              outlay: Decimal = _ZERO) -> None:
        """The books' `stage`, then a new entry of a sized assignment with a
        strike marked `swept`, its shares those its pairing found where they
        are fewer than it delivers (the whole premium on them)."""
        key = (opt_tx.account, underlying)
        had = any(e['src'] == opt_tx.id for e in self._e.get(key, ()))
        super().stage(opt_tx, underlying, amount, deferred, tainted, sources, chunk, outlay)
        entry = None if had else next(
            (e for e in self._e.get(key, ()) if e['src'] == opt_tx.id), None)
        if entry is None or entry['shares'] is None:
            return
        sized = entry['shares']
        if self._swept_option(opt_tx, sized):
            found = sum(self._pair_qty.get((opt_tx.id, leg), 0.0) for leg in entry['legs'])
            entry['swept'] = True
            if _SW_TINY < found < sized - _SW_EPS:
                entry['shares'] = found

    @staticmethod
    def _swept_option(opt_tx: TaxTransaction, shares: Optional[float]) -> bool:
        """Is this an assignment the sweep pairs (sized, with a strike)? An
        exercise with no strike or no stated size keeps the competition and
        the proximity rule (TJ-0954)."""
        strike = None if exercise_target(opt_tx) else parse_option_strike(opt_tx.symbol)
        return bool(shares and strike and strike > 0 and _assign_direction(opt_tx) is not None)

    def _reserved(self, e: Dict[str, Any], idx: int) -> bool:
        """A swept entry is never taken by proximity (`take`'s step 2, the
        one reader): its nearest trade and sign fallback are pairs."""
        return bool(e.get('swept')) or super()._reserved(e, idx)

    def _later_legs(self, e: Dict[str, Any], acct: str, sym: str, idx: int) -> List[float]:
        """The books' `_later_legs`; for an entry that is not swept, of the
        other direction than the row being taken, with a row of its own
        direction dated 3 days before to 7 after it (`_own_direction_near`),
        a leg still to come: `take`'s step 2 then leaves it to that row."""
        if (self._taking is not None and not e.get('swept')
                and e['dir'] not in (None, self._taking)
                and self._own_direction_near(e, acct, sym)):
            return [0.0]
        return super()._later_legs(e, acct, sym, idx)

    def take(self, tx: TaxTransaction) -> Taken:
        """The books' `take`, with the row's share direction known to
        `_later_legs` while it runs."""
        self._taking = 1 if float(tx.quantity or 0.0) > 0 else -1
        try:
            return super().take(tx)
        finally:
            self._taking = None

    def _own_direction_near(self, e: Dict[str, Any], acct: str, sym: str) -> bool:
        """Is a share row of `e`'s direction dated 3 days before to 7 days
        after its option row?"""
        for (_i, d, q) in self._legs.get((acct, sym), ()):
            if abs(q) < _SW_TINY or e['dir'] is None or (1 if q > 0 else -1) != e['dir']:
                continue
            gap = _day_gap(e['date'] or '', d or '')
            if gap is not None and -_ASSIGN_LEG_LEAD_DAYS <= gap <= _MARKED_LEG_MAX_LAG_DAYS:
                return True
        return False


def swept(stream: List[TaxTransaction], in_scope: Callable[[TaxTransaction], bool],
          is_leg: Callable[[TaxTransaction], bool], run: _CanadaRun, as_booked: bool = False
          ) -> Tuple[_SweptPairs, Dict[RowId, TaxTransaction], List[TaxTransaction], _SweptLedger]:
    """The reading `_ca_solve` calls in place of the books' pairing, each
    pass (`_CanadaRun.assign_reading`): the pairs (`_swept_pairs`), the moved
    legs (the books' `_assign_moved_legs`, and each carried row's leg), the
    stream placed (`_swept_place`) and its ledger (`_SweptLedger`)."""
    year_of = _tax_year_of(run)
    pairs = _swept_pairs(stream, in_scope, run._assign_underlying, as_booked)
    apart = False
    if not as_booked:
        booked = _swept_pairs(stream, in_scope, run._assign_underlying, True)
        apart = (pairs, pairs.qty, pairs.cls) != (booked, booked.qty, booked.cls)
    moved = _assign_moved_legs(stream, pairs)
    trade = _assign_trade_rows(stream)
    carried: Dict[RowId, RowId] = {}
    for _lo, leg, (_i, t) in _carried_series(stream, pairs, trade, year_of).values():
        moved.setdefault(t.id, leg)
        carried[t.id] = leg.id
    placed = _swept_place(stream, pairs, year_of)
    return pairs, moved, placed, _SweptLedger(placed, is_leg, pairs, carried, apart)


def booked_swept(stream: List[TaxTransaction], in_scope: Callable[[TaxTransaction], bool],
                 is_leg: Callable[[TaxTransaction], bool], run: _CanadaRun
                 ) -> Tuple[_SweptPairs, Dict[RowId, TaxTransaction], List[TaxTransaction],
                            _SweptLedger]:
    """`swept` by the converted price, as the books' own pairing reads it and
    as this reading did before TJ-6417: walked where its pairs are not
    `swept`'s, so an option in another currency has both said."""
    return swept(stream, in_scope, is_leg, run, as_booked=True)


def underlying_name(opt: TaxTransaction) -> str:
    """An option's underlying by its own symbol (a warrant's exercise target),
    for a reader that has no run's resolver."""
    return exercise_target(opt) or parse_option_underlying(opt.symbol) or opt.symbol or ''
