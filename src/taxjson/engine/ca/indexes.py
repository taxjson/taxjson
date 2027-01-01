"""The denial pass's row indexes: rows by date window, a class's balance rows,
the ADJUST rows by loss.

Moved from lib/core.py (PLAN step 10).
"""

from __future__ import annotations

from typing import (
    TYPE_CHECKING, Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple, TypeAlias,
)
from datetime import datetime, timedelta

from taxjson.lib.row_types import (
    IN_KIND_WITHDRAWAL_TYPE, LOT_MOVE_TYPE, OWN_MOVE_TYPE, TRANSFER_BOOK_VALUE_TYPE,
    TRANSFER_CUSTODY_TYPE, open_close_codes,
)
from taxjson.lib.pool_eps import pool_qty_eps
from taxjson.lib.unbacked_close import SHORT_WORDS_RE
from taxjson.lib.transfer_windows import _TRANSFER_SEGMENT_MAX_SPAN_DAYS
from taxjson.engine.rows import _iso_ordinal

from taxjson.engine.ca.run_helpers import _sl_holder, _sl_opening_qty

if TYPE_CHECKING:
    from taxjson.model.transaction import TaxTransaction
    from taxjson.engine.rows import RowId
    from taxjson.engine.ca.holders import _CanadaRun, _SLPass
    from taxjson.engine.ca.run_helpers import _Holder


# The rows a wash ADJUST's placement may name (`WashPlace.after`;
# `_place_wash_adjusts` honours each by identity): the position changes of
# a pool.
_SL_WASH_AFTER_ACTIONS = ('BUYSELL', 'ASSIGN', 'OPENING_BALANCE')


class WashPlace(NamedTuple):
    """Where a denied loss's addition (a virtual ADJUST) is applied, kept
    by the ADJUST's id in `run.wash_place` (TJ-4113): `after`, the row it
    is placed right after (`_place_wash_adjusts`: the trigger purchase, a
    pre-loss trigger's loss sale's last fill, or a landing row), and
    `landed`, the row is a landing row (`_sl_landing_row`), so the
    placement no longer follows the sale's last losing fill. An entry
    lives as long as its ADJUST: written whole when the row is made, and
    dropped with it when the denial is retracted (`_ca_solve`)."""
    after: RowId
    landed: bool


# The Canada solver's superficial-loss scans ask, for each loss sale,
# about the rows of ONE identity class inside ONE +/-30-day window.
# Walking every row of the book for every sale made a run cost loss
# sales x rows (TJ-0105: 50,000 rows took half an hour; TJ-0060: 8,000
# rows of one symbol took minutes). The indexes below hand each scan the
# same rows, in the same order, that the full walk kept, so every sum
# adds the same numbers in the same order and every result is unchanged.

class _DatedRows:
    """Rows of one key in their book order, found by date window.
    `date_of(row)` is the date the scan tests, an ISO date (the engines
    refuse any other up front: require_computable_rows, TJ-2702)."""

    __slots__ = ('rows', '_order', '_ords')

    def __init__(self, rows: List[TaxTransaction], date_of: Callable[[TaxTransaction], str]) -> None:
        self.rows = rows
        ords = [_iso_ordinal(date_of(t)) for t in rows]
        self._order = sorted(range(len(rows)), key=ords.__getitem__)
        self._ords = [ords[i] for i in self._order]

    def within(self, center: int, days: int) -> List[TaxTransaction]:
        """The rows dated `center` +/- `days` (inclusive), in book order."""
        import bisect
        lo = bisect.bisect_left(self._ords, center - days)
        hi = bisect.bisect_right(self._ords, center + days)
        return [self.rows[i] for i in sorted(self._order[lo:hi])]


def _own_leg(t: TaxTransaction) -> bool:
    """A leg of a move between two of your registered accounts."""
    return t.action == 'TRANSFER' and getattr(t, 'type', '') == OWN_MOVE_TYPE


def _leg(t: TaxTransaction) -> bool:
    """A leg of a move of your own: between two registered accounts, or a taxable lot
    move (LOT_MOVE_TYPE, one holder: its parts come back as they left)."""
    return _own_leg(t) or (t.action == 'TRANSFER' and getattr(t, 'type', '') == LOT_MOVE_TYPE)


def _custody_out(t: TaxTransaction) -> bool:
    """A registered account's unmatched transfer out (CA-SL-16): a move to an account
    the files do not show, never a disposition (backlog TJ-6492). One that an arrival
    netted inside another account may answer is not (TRANSFER_ANSWERED_TYPE)."""
    return (t.action == 'BUYSELL' and t.quantity < 0
            and getattr(t, 'type', '') == TRANSFER_CUSTODY_TYPE)


def _arrival(t: TaxTransaction) -> bool:
    """A registered account's arrival the pipeline could not pair: it may be what a
    `_custody_out` row sent."""
    return (t.action == 'BUYSELL' and t.quantity > 0
            and getattr(t, 'type', '') == TRANSFER_CUSTODY_TYPE)


def _marks_short(t: TaxTransaction) -> bool:
    """A trade the broker marks as one of a short position: a sale that opens it, or a
    purchase that closes it."""
    return t.action == 'BUYSELL' and (
        bool(SHORT_WORDS_RE.search((t.description or '').upper()))
        or ('O' if t.quantity < 0 else 'C') in open_close_codes(t))


def _by_hand(t: TaxTransaction, run: _CanadaRun) -> bool:
    """A taxable account's purchase, or opening, entered in a .tt file."""
    return (t.action == 'BUYSELL' and t.quantity > 0
            and t.id not in run.sheltered_ids and t.id not in run.affiliated_ids
            and str(getattr(t, 'source', '') or '').lower().endswith('.tt'))


def _rows_tell_all(walk: List[_WalkRow], rows: List[_WalkRow], run: _CanadaRun,
                   since: str, until: str) -> bool:
    """Whether a loss's rows say where each registered account's shares are at the end of
    `walk`: none was withdrawn in kind (a taxable account's purchase, CA-INKIND-05, whose
    departure from the plan is a transfer like any other) or may have been (a taxable
    account's arrival at its book value, or its purchase in a .tt file: a withdrawal the
    broker's export does not show can be entered only so), `since` to `until`, the days a
    move of the window can have a leg on; and no registered account is short, in the broker's words or
    by selling more than it holds. In any other book a transfer's shares cannot be told
    from those the account sold, gave up or owes, so a move in transit and a transfer out
    of the files are read as the balances alone show them (backlog TJ-6491, TJ-6492)."""
    if any((getattr(t, 'type', '') in (IN_KIND_WITHDRAWAL_TYPE, TRANSFER_BOOK_VALUE_TYPE)
            or _by_hand(t, run))
           and since <= run.get_sort_date(t) <= until for t, _q in rows):
        return False
    held: Dict[str, float] = {}
    for t, q in walk:
        if t.id in run.sheltered_ids:
            if _marks_short(t):
                return False
            held[t.account] = n = held.get(t.account, 0.0) + q
            if n < -pool_qty_eps(t.symbol, q):
                return False
    return True


# Units below this are none (what is left of a leg after its pairs).
_DUST = 1e-9

# A walked row and its units in the loss's; what moved between two legs, by the
# legs' id().
_WalkRow: TypeAlias = Tuple['TaxTransaction', float]
_Links: TypeAlias = Dict[int, List[Tuple['TaxTransaction', float]]]


def _link_legs(walk: List[_WalkRow], later: List[_WalkRow], sends: Set[int],
               date_of: Callable[[TaxTransaction], str]
               ) -> Tuple[_Links, List[_WalkRow], Dict[int, float]]:
    """The legs of a loss's own-account moves paired: {a leg's id(): [(the other
    leg, units)]}, and the arrivals dated after the window (among the legs of `later`) of
    a move that left inside it, each with the units it shares with those.

    The legs inside the window (`walk`) first: the same units, the closest date; then
    what is left, in parts (a move that posts in parts, or gathers two senders' units
    in one leg: the pipeline nets a whole segment that sums to zero, backlog TJ-1102),
    as close as one segment's legs can be. What they leave of a departure pairs with a
    later arrival in another account by the same two steps, unless a later departure is
    closer to it: shares in transit when the window ends (backlog TJ-6491).
    An unmatched transfer out of a registered account (`sends`, by id()) pairs with an
    arrival of the same units that no departure answers (`_arrival`) at or after it. An
    arrival of other units, or one up to a segment's span before it in another account,
    may be part of what it sent, or none of it, and the same one may be part of what each
    of two sent: the third result, {a send's id(): the units such arrivals could take},
    which count as on neither side (backlog TJ-6492). So do the units of a departure that
    its own account took back inside the window: they are not in transit."""
    left = {id(t): abs(q) for t, q in (*walk, *later)}
    at = {id(t): n for n, (t, _q) in enumerate((*walk, *later))}
    # (each leg's day once: an account can hold hundreds)
    day = {id(t): _iso_ordinal(date_of(t)) for t, _q in (*walk, *later)
           if t.action == 'TRANSFER' or id(t) in sends or _arrival(t)}
    links: _Links = {}
    back_home: Dict[int, float] = {}

    def _gap(o: TaxTransaction, i: TaxTransaction) -> int:
        return day[id(i)] - day[id(o)]

    def _fits(o: TaxTransaction, i: TaxTransaction, same: bool, near: bool) -> bool:
        if same and abs(left[id(o)] - left[id(i)]) > _DUST * max(1.0, left[id(o)]):
            return False
        if id(o) in sends:
            return at[id(i)] > at[id(o)] or (
                not same and o.account != i.account
                and -_gap(o, i) <= _TRANSFER_SEGMENT_MAX_SPAN_DAYS)
        return (o.account != i.account and getattr(o, 'type', '') == getattr(i, 'type', '')
                and (not near or abs(_gap(o, i)) <= _TRANSFER_SEGMENT_MAX_SPAN_DAYS))

    def _pair(outs: List[TaxTransaction], ins: List[TaxTransaction], same: bool,
              near: bool, into: _Links = links) -> None:
        outs, ins = ([t for t in ts if left[id(t)] > _DUST] for ts in (outs, ins))
        found = [(id(o) in sends and day[id(i)] < day[id(o)], abs(_gap(o, i)), n, m, o, i)
                 for n, o in enumerate(outs)
                 for m, i in enumerate(ins) if _fits(o, i, same, near)]
        for *_rank, o, i in sorted(found, key=lambda e: e[:4]):
            n = min(left[id(o)], left[id(i)])
            if n > _DUST:
                left[id(o)] -= n
                left[id(i)] -= n
                into.setdefault(id(o), []).append((i, n))
                into.setdefault(id(i), []).append((o, n))

    legs = [t for t, _q in walk if _leg(t)]
    outs, ins = ([t for t in legs if t.quantity * sign > 0] for sign in (-1, 1))
    for same in (True, False):
        _pair(outs, ins, same, not same)
    # A departure its own account took back in the window (a custody round trip, whichever
    # legs the pipeline paired): those units are neither in transit nor outside the files.
    gone = [t for t, _q in walk if t.quantity < 0 and (_own_leg(t) or id(t) in sends)]
    back = [t for t, _q in walk if t.quantity > 0 and (_own_leg(t) or _arrival(t))]
    for o in gone:
        for i in back:
            n = min(left[id(o)], left[id(i)])
            if (n > _DUST and i.account == o.account and at[id(i)] > at[id(o)]
                    and not (id(o) in sends and _arrival(i))
                    and _gap(o, i) <= _TRANSFER_SEGMENT_MAX_SPAN_DAYS):
                left[id(o)] -= n
                left[id(i)] -= n
                back_home[id(o)] = back_home.get(id(o), 0.0) + n
    for same in (True, False):
        _pair([t for t in outs if _own_leg(t)] + [t for t, _q in later if t.quantity < 0],
              [t for t, _q in later if t.quantity > 0], same, True)
    unsure = dict(back_home)
    sent, came = [t for t, _q in walk if id(t) in sends], [t for t, _q in walk if _arrival(t)]
    _pair(sent, came, True, True)
    for o in sent:      # (each may have sent what came: an arrival counts against every one)
        n = min(left[id(o)], sum(left[id(i)] for i in came if _fits(o, i, False, True)))
        if n > _DUST:
            unsure[id(o)] = unsure.get(id(o), 0.0) + n
    left_here = {id(t) for t in outs}
    transit = [(t, sum(n for o, n in links.get(id(t), ()) if id(o) in left_here)) for t, _q in later]
    return links, [(t, n) for t, n in transit if n > 0.0], unsure


def _sends_after_what_came(walk: List[_WalkRow], sends: Set[int],
                           date_of: Callable[[TaxTransaction], str]) -> List[_WalkRow]:
    """`walk` with each unmatched transfer out (`sends`, by id()) after what its account
    bought or got that day, which was there for it, up to that account's next sale: a sale
    the books put after the transfer sold what it left (backlog TJ-6492)."""
    walk = list(walk)
    for n in range(len(walk) - 1, -1, -1):
        out = walk[n][0]
        if id(out) not in sends:
            continue
        last = n
        for m in range(n + 1, len(walk)):
            t, q = walk[m]
            if date_of(t) != date_of(out):
                break
            if t.account == out.account:
                if q > 0:
                    last = m
                elif id(t) not in sends:
                    break
        walk.insert(last, walk.pop(n))
    return walk


class _Followed(NamedTuple):
    """What `_own_move_held` found, by the holder that acquired the units: `held`, those
    still held when the window ends; `outside`, those among them that an account outside
    the files holds, by the row that sent them (backlog TJ-6492); `own_move`, a move
    of your own lies in the window; `at`, {the holder that acquired them: {the holder that
    has them: units}} of those in an account of the files; `sent`, {a row that sent units
    outside: every unit it sent that is still there, the older ones too}."""
    held: Dict[Any, float]
    outside: Dict[Tuple[RowId, _Holder], float]
    own_move: bool
    at: Dict[_Holder, Dict[_Holder, float]]
    sent: Dict[RowId, float]


def _own_move_held(loss_date: datetime, end_window_date: str, rows: List[_WalkRow],
                   triggers: List[TaxTransaction], call_ids: Set[RowId],
                   gone_by_end: Callable[[TaxTransaction], bool],
                   units: Callable[[TaxTransaction, float], float], *, pas: _SLPass,
                   run: _CanadaRun, outside: bool = True
                   ) -> Optional[_Followed]:
    """Per holder of the triggers (the account that ACQUIRED them), the
    units it acquired in a loss's window that are still held at its end,
    when a move of your own between two of the accounts (balance-only
    TRANSFER rows of type `own_account_move`, lib/pipeline) or an
    unmatched transfer out of a registered account (`_custody_out`) lies in
    the window; else None (the caller's min(acquired, held) per holder
    stands — the same figure without such a move). `_Followed` has the
    figures it gives.

    The class's balance rows dated by day 30 are walked in date order,
    each holder's units in parts: older ones, and the ones acquired in
    the window (`triggers`, their opening units) by the holder that
    acquired them. A sale or a move out takes the older units first
    (FIFO); a move in takes the parts its out legs moved (`_link_legs`:
    the other account's leg of the same units, the closest date; else what
    is left of the other accounts' legs, pro rata over each out leg's
    parts) — so a replacement bought in one registered account and moved to
    another is still held (backlog TJ-0654, TJ-1102), and older units
    moved in back nothing. A move whose arrival is dated after the window
    is in transit at its end: that leg is walked then, so its units are held
    by the account they go to (backlog TJ-6491). What an
    unmatched transfer out sent, and no arrival takes, is held outside the
    files (CA-SL-16; `outside` False: it left like a sale,
    as the other reading of a call has it, engine/ca/call_reading). Those two
    only where the rows tell where the shares are (`_rows_tell_all`).
    `rows`: (row, units) pairs in the
    loss's units (`_sl_identical_units`); `units(t, q)`: q of trigger t in
    those units; the holder and the opening quantity are the pass's
    (`_sl_holder`, `_sl_opening_qty`), the booking date the run's."""
    _sd = run.get_sort_date
    start = (loss_date - timedelta(days=30)).strftime('%Y-%m-%d')
    sends = {id(t) for t, _q in rows if outside and _custody_out(t)}
    here = [t for t, _q in rows
            if (_own_leg(t) or id(t) in sends) and start <= _sd(t) <= end_window_date]
    own_move = any(map(_own_leg, here))
    if not here:
        return None
    trig = {t.id: units(t, _sl_opening_qty(pas, t)) for t in triggers
            if t.id not in call_ids}
    walk = sorted(((t, q) for t, q in rows if _sd(t) <= end_window_date and not gone_by_end(t)),
                  key=lambda p: _sd(p[0]))
    later: List[_WalkRow] = []
    placed = _sends_after_what_came(walk, sends, _sd)
    span = timedelta(days=30 + _TRANSFER_SEGMENT_MAX_SPAN_DAYS)
    if _rows_tell_all(placed, rows, run, *((loss_date + n * span).strftime('%Y-%m-%d') for n in (-1, 1))):
        walk = placed
        later = [(t, q) for t, q in rows if _sd(t) > end_window_date and _own_leg(t)]
    elif own_move:
        sends = set()
    else:
        return None
    links, transit, unsure = _link_legs(walk, later, sends, _sd)
    old: Dict[_Holder, float] = {}
    # holder -> {the holder that acquired them: units acquired in the
    # window}
    new: Dict[_Holder, Dict[_Holder, float]] = {}
    landed: Set[int] = set()
    sent: Dict[Tuple[int, int], Dict[_Holder, float]] = {}
    # What went outside the files: [the row, its units, those bought in the window].
    away: List[Tuple[RowId, float, Dict[_Holder, float]]] = []

    def _add(h: _Holder, parts: Dict[_Holder, float]) -> None:
        mine = new.setdefault(h, {})
        for o, n in parts.items():
            mine[o] = mine.get(o, 0.0) + n
            old[h] = old.get(h, 0.0) - n

    for t, q in (*walk, *transit):
        h = _sl_holder(run, t)
        if t.id in trig:
            n = min(max(0.0, trig[t.id]), max(0.0, q))
            old[h] = old.get(h, 0.0) + q
            _add(h, {h: n})
            continue
        if q >= 0:
            old[h] = old.get(h, 0.0) + q
            landed.add(id(t))
            for leg, _n in links.get(id(t), ()):
                _add(h, sent.pop((id(leg), id(t)), {}))
            continue
        take = -q
        rest = take - min(take, max(0.0, old.get(h, 0.0)))
        moved: Dict[_Holder, float] = {}
        for o in sorted(new.get(h, {}), key=repr):
            if rest <= 0.0:
                break
            n = min(rest, max(0.0, new[h][o]))
            if n > 0.0:
                new[h][o] -= n
                moved[o] = n
                rest -= n
        old[h] = old.get(h, 0.0) - (take - sum(moved.values()))
        linked = unsure.get(id(t), 0.0)
        for i, n in links.get(id(t), ()):
            linked += n
            share = {o: x * n / take for o, x in moved.items()}
            if id(i) in landed:
                _add(_sl_holder(run, i), share)
            else:
                sent[(id(t), id(i))] = share
        if id(t) in sends and take - linked > _DUST:
            away.append((t.id, take - linked,
                         {o: x * (take - linked) / take for o, x in moved.items()}))
    out: Dict[Any, float] = {}
    at: Dict[_Holder, Dict[_Holder, float]] = {}
    for h, parts in new.items():
        total = sum(max(0.0, n) for n in parts.values())
        # A holder short of its older units holds less than its parts.
        keep = max(0.0, min(total, old.get(h, 0.0) + total))
        for o, n in parts.items():
            if total > 0.0 and n > 0.0:
                out[o] = out.get(o, 0.0) + n * keep / total
                at.setdefault(o, {})[h] = n * keep / total
    for _id, _units, parts in away:
        for o, n in parts.items():
            out[o] = out.get(o, 0.0) + n
    for t in triggers:
        out.setdefault(_sl_holder(run, t), 0.0)
    return _Followed(out, {(i, o): n for i, _units, parts in away
                           for o, n in parts.items() if n > _DUST}, own_move,
                     at, {i: n for i, n, _parts in away})


class _ClassBalances:
    """One identity class's balance rows (BUYSELL, ASSIGN, TRANSFER,
    OPENING_BALANCE) in processing order, for the day-30 balance walks.

    `prefix(end)` is the number of leading rows whose sort date is on or
    before `end` — None when the rows are not in sort-date order (then
    the caller walks them all, as before). When the class is one raw
    symbol that no split or rename acts on, every row's quantity is
    already in the loss's units (the lineage factor is exactly 1.0), and
    the per-holder running sums answer a walk in one lookup: each is the
    walk's own sum, added in the walk's order from 0.0."""

    __slots__ = ('rows', 'dates', 'sorted', 'unit_symbol', '_hpos',
                 '_hsum', '_tpos', '_tsum', '_cum', '_int_exact')

    def __init__(self, rows: List[TaxTransaction], run: _CanadaRun) -> None:
        self.rows = rows
        self.dates = [run.get_sort_date(t) for t in rows]
        self.sorted = all(a <= b for a, b in zip(self.dates,
                                                 self.dates[1:]))
        syms = {t.symbol for t in rows}
        self.unit_symbol = None
        if (self.sorted and len(syms) == 1
                and not (syms & run._split_syms)):
            self.unit_symbol = next(iter(syms))
            self._hpos: Dict[_Holder, List[int]] = {}
            self._hsum: Dict[_Holder, List[float]] = {}
            self._tpos: List[int] = []
            self._tsum: List[float] = []
            self._cum: List[float] = []
            acc = 0.0
            exact = True
            mag = 0.0
            for i, t in enumerate(rows):
                u = t.quantity * 1.0
                h = _sl_holder(run, t)
                hs = self._hsum.setdefault(h, [])
                self._hpos.setdefault(h, []).append(i)
                hs.append((hs[-1] if hs else 0.0) + u)
                if t.id not in run.sheltered_ids and t.id not in run.affiliated_ids:
                    self._tpos.append(i)
                    self._tsum.append((self._tsum[-1] if self._tsum
                                       else 0.0) + u)
                acc += u
                self._cum.append(acc)
                mag += abs(u)
                if exact and not (float(u).is_integer() and mag < 2.0**52):
                    exact = False
            self._int_exact = exact

    def prefix(self, end: str) -> Optional[int]:
        if not self.sorted:
            return None
        import bisect
        return bisect.bisect_right(self.dates, end)

    def holder_sums(self, k: int) -> Dict[_Holder, float]:
        """{holder: the sum of its units among the first k rows}, for
        each holder with a row there (the walk's dict, key for key)."""
        import bisect
        out: Dict[_Holder, float] = {}
        for h, pos in self._hpos.items():
            j = bisect.bisect_left(pos, k)
            if j:
                out[h] = self._hsum[h][j - 1]
        return out

    def taxable_sum(self, k: int) -> Tuple[int, float]:
        """(how many taxable rows among the first k, their running sum)."""
        import bisect
        j = bisect.bisect_left(self._tpos, k)
        return j, (self._tsum[j - 1] if j else 0.0)

    def first_taxable(self) -> TaxTransaction:
        return self.rows[self._tpos[0]]

    def total(self, k: int) -> float:
        """`sum()` of the first k rows' units. Whole units add exactly
        whatever the order or the algorithm (Python 3.12's compensated
        sum() included), so the running sum is sum()'s own result;
        otherwise sum() runs over the same values in the same order."""
        if not k:
            return 0
        if self._int_exact:
            return self._cum[k - 1]
        import itertools
        return sum(itertools.islice((t.quantity * 1.0 for t in self.rows),
                                    k))


class _WashAdjustIndex:
    """The solver's ADJUST rows by each `WASH_<loss id>__` prefix their
    id starts with, in list order: `of(x)` is exactly the rows `v` of
    the list with v.action == 'ADJUST' and
    v.id.startswith(f"WASH_{x}__")."""

    def __init__(self, rows: Iterable[TaxTransaction] = ()) -> None:
        self._by: Dict[str, List[TaxTransaction]] = {}
        for v in rows:
            self.add(v)

    def add(self, v: TaxTransaction) -> None:
        s = v.id
        if (v.action != 'ADJUST' or not isinstance(s, str)
                or not s.startswith('WASH_')):
            return
        p = s.find('__', 5)
        while p != -1:
            self._by.setdefault(s[:p + 2], []).append(v)
            p = s.find('__', p + 1)

    def of(self, loss_id: RowId) -> List[TaxTransaction]:
        return self._by.get(f"WASH_{loss_id}__", [])
