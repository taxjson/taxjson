"""Which split rows may be copies of one split, read over whole books: the
other reading `tjs run` says beside the one it books (lib/split_readings;
CA-CORP-12 / US-CORP-13; backlog TJ-6145, TJ-6162, TJ-6163, TJ-6305, TJ-6308
to TJ-6311). No engine, walk or filing figure reads it: the books are booked
by corporate_timeline `split_events_across_books`, as before, and this rule
only shows where it reads the rows otherwise.

Each broker reports a split its own way: on its own date (the effective day,
or days later), at its own ratio (the shares it delivered over the shares
held: a 3-for-2 of 25 shares reads 1.48), under the ticker its export uses
that day, or not at all. `split_events` reads the three books (taxable,
registered, affiliated) together: which rows are copies of one split, each
account's own ratio, the ratio an account that held the shares and reports
no copy is counted at, and where the rows cannot tell one split from two.

Words: a row is one account's SPLIT row that keeps its ticker; the security
is every ticker joined by renames and mergers (rows are compared within it,
never by ticker text); an account's units before a day are its own rows of
the security by trade date before that day, through the renames and every
earlier split at the ratio it is counted at: unknown (no row before it),
none (rows that net to nothing) or a count (`_Units`).

The identity (`_classify`): the earliest row not yet placed opens a split
on its day d1; each other account's earliest unplaced row (day d2, n days
later, ratio r2) is read by the first line that fits:
  I1 n = 0: the same split, each account at its own ratio;
  I2 ratios on two sides of 1: another split;
  I3 the account held none before d1 and bought before d2: another split;
  I4 a member's ratio (`split_ratios_match`) within SPLIT_DATE_WINDOW_DAYS: the
     same split (the published premise: two real splits at one ratio a week
     apart do not happen);
  T  a member's own later row at its ratio within the week of d2: another
     split (an account's own rows show both: `told_apart`);
  I5 within LATE_COPY_DAYS, it held a count before d1 and none before d2: the
     same split (its row has no other shares to be of);
  I6 within LATE_COPY_DAYS, it held a count before d1, a ratio a row prints
     delivers every member's holding and its own, each holding that prints
     another ratio large enough to tell (`_one_ratio`), and a member whose
     units the books show still held through d2 and reports no split of its
     own after d1: the same split, said as booked late;
  I7 within LATE_COPY_DAYS, it held no count before d1 and bought none
     before d2: the same split (its row scales none of its shares), unless
     another account's row follows within the week, at its ratio, or at any
     where its ratio is no member's: a split its row dates (`later_row`: I8);
  Z1 within the week, other ratios, it held a count before d1: the rows
     cannot tell one split from two, unless a member's own row of another
     split is on d2 (`member_row_on`: I8);
  Z2 within the week, other ratios, its units before d1 unknown and it
     bought before d2: the rows cannot tell (that member's row: I8);
  I8 anything else: another split.
Z1 and Z2 are counted as two splits, as the books count them; the check
says the one split they may be (lib/split_readings). T, the member's row on
d2, the member's units in I6, the printed ratio on a holding large enough
to tell, I6 said within the week and I7's later row keep the books' reading
where the rows support it.

A row placed in a split dated before it from books that hold none of the
security through both days (I7; I4 alike) dates nothing: where the next
split's copies are all dated after it, within LATE_COPY_DAYS, the row may
be that split's, made on its day with every holder's copy dated late. It
stays read as the earlier split's (`undated` records the other reading and
whether the taxable trades between the two days move).

One account's own rows at one ratio, within the week of the split's first
copy: from two files, one split reported twice, as the books read them;
from one file, one split a day apart, two splits more than a day apart. A
row more than a week after that copy is another split. Where the reading
of one file's rows a day apart as one split, or of two files' as two,
differs from the books', it is recorded (`twice`). At other ratios on two
days, two splits.

An account that held a count through a split and reports no copy of it is
counted at the taxable copies' ratio where they give one, at their
combined ratio (their delivered over their held shares) where they give
several, and a taxable account at none where only a registered or
affiliated account reports it (the taxable pool is not scaled, as
before)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date as _date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS, _field, account_tie,
                                            normalize_symbol_new, split_ratio_places,
                                            split_ratio_precision, split_ratios_close,
                                            split_ratios_match)

# A copy dated this many days after the split it is read as a copy of, at most
# (I5 to I7): past it, another split, each account that held through it lent
# its ratio. It bounds the other reading the run says, never a figure
# (provisional: owner question, TJ-6356).
LATE_COPY_DAYS = 31
# Units at or under this are none (a count that nets to nothing).
HELD_EPS = 1e-6
# I6's evidence: a holding that prints another ratio than the one read tells
# them apart with at least this many whole shares delivered; fewer allow
# almost any ratio (2 shares delivered 3 allow 1.25 to under 2) (`_one_ratio`).
TELL_SHARES = 10
# A delivered count read as whole shares to at most this many shares (a
# ratio printed to its own precision: 7 x 1.428571 is 10; `_delivers`).
_WHOLE_MAX = 0.01
_TRADES = ('BUYSELL', 'ASSIGN', 'OPENING_BALANCE', 'TRANSFER')
# The answers that join a row to the split it is read against.
_SAME = ('I1', 'I4', 'I5', 'I6', 'I7')
TAXABLE, REGISTERED_ONLY = 0, 'registered'


@dataclass
class SplitEvent:
    """One split (`split_events`): its ticker and moment (the earliest
    copy's), its copies (every row, an account's repeats too), each
    account's own ratio (`delivered`), the units each account held before
    its day (`held`: None unknown), the ratio each account that held the
    shares and reports no copy is counted at (`lent`, with `lent_why`:
    'one', 'several' or 'registered', this last counted at none), the
    copies dated past the week (`late`: account -> days), whether no one
    ratio delivers every holding of a one-day split (`unmatched`), an
    account's copies at one ratio on two days read otherwise than the
    books read them (`twice`: the account, the two days, 'one' where they
    are read as one split, 'two' as two), where the rows
    cannot tell it from the split before it, ('Z1' or 'Z2', that split's
    index, the account) (`unclear`), and each copy from books that hold
    none of the security that may be the next split's (`undated`: its
    account, its day, that split's index, and whether the taxable books
    trade the security between the two days)."""
    symbol: str
    day: str
    time: str
    copies: List[Any] = field(default_factory=list)
    delivered: Dict[str, float] = field(default_factory=dict)
    held: Dict[str, Optional[float]] = field(default_factory=dict)
    lent: Dict[str, float] = field(default_factory=dict)
    lent_why: Dict[str, str] = field(default_factory=dict)
    late: Dict[str, int] = field(default_factory=dict)
    unmatched: bool = False
    twice: List[Tuple[str, str, str, str]] = field(default_factory=list)
    unclear: Optional[Tuple[str, int, str]] = None
    book: Dict[str, int] = field(default_factory=dict)
    undated: List[Tuple[str, str, int, bool]] = field(default_factory=list)

    def ratio_for(self, account: str, *, registered_reaches: bool = False) -> Optional[float]:
        """The ratio `account`'s units take in this split: its own, the one
        it is counted at, or None (it is not scaled). A taxable account's
        units where only a registered or affiliated account reports the
        split (REGISTERED_ONLY) take its ratio with `registered_reaches`
        (the US engine's: a split is the security's, US-CORP-13), else none
        (Canada's taxable pool, as before: CA-CORP-12)."""
        if account in self.delivered:
            return self.delivered[account]
        if self.lent_why.get(account) == REGISTERED_ONLY and not registered_reaches:
            return None
        return self.lent.get(account)

    def ratios(self) -> List[float]:
        """The members' ratios, one each up to rounding (the earliest
        copy's of those that round alike: 2.333333333 before a later
        2.333333), lowest first."""
        return self._distinct(self.delivered.values())

    def taxable_ratios(self) -> List[float]:
        """The taxable members' ratios, as `ratios`."""
        return self._distinct(r for a, r in self.delivered.items()
                              if self.book.get(a, TAXABLE) == TAXABLE)

    @staticmethod
    def _distinct(ratios: Iterable[float]) -> List[float]:
        out: List[float] = []
        for r in ratios:                      # (members in the order placed)
            if not any(split_ratios_close(o, r) for o in out):
                out.append(r)
        return sorted(out)


def _day(t: Any) -> str:
    return str(_field(t, 'date') or '')[:10]


def _days(a: str, b: str) -> Optional[int]:
    try:
        return (_date.fromisoformat(b) - _date.fromisoformat(a)).days
    except ValueError:
        return None


def _ratio(t: Any) -> Optional[float]:
    try:
        r = float(_field(t, 'quantity') or 0)
    except (TypeError, ValueError):
        return None
    return r if r > 0 else None


def ratio_text(r: float) -> str:
    """A ratio as a line prints it: every place it has (its repr, 3 for
    3.0), so the line is the row it names."""
    text = repr(float(r))
    return text[:-2] if text.endswith('.0') else text


def _qty(t: Any) -> Optional[float]:
    try:
        return float(_field(t, 'quantity') or 0)
    except (TypeError, ValueError):
        return None


class Books:
    """The books as the identity reads them: each row's account and book,
    the securities (tickers joined by renames), each account's unit rows of
    a security, and its renames. `openings`: (account, ticker, day, units)
    of the units an opening at an unknown cost holds from its day, which
    the books' rows do not carry (the pass's missing-history log): among an
    account's unit rows, and apart in `opening_rows` (TJ-6145)."""

    def __init__(self, books: Sequence[Iterable[Any]],
                 openings: Iterable[Tuple[str, str, str, float]] = ()) -> None:
        self.book: Dict[str, int] = {}
        self.parent: Dict[str, str] = {}
        self.splits: List[Any] = []
        self.renames: List[Any] = []
        trades: List[Any] = []
        for li, rows in enumerate(books):
            for t in rows:
                a = account_tie(t)
                self.book.setdefault(a, li)
                act = _field(t, 'action')
                if act == 'SPLIT':
                    sym = str(_field(t, 'symbol') or '')
                    new = normalize_symbol_new(sym, _field(t, 'symbol_new'))
                    if new:
                        self.renames.append(t)
                        self._join(sym, new)
                    elif _ratio(t) is not None and _day(t):
                        self.splits.append(t)
                elif act in _TRADES and _qty(t) is not None:
                    trades.append(t)
        self.units_rows: Dict[Tuple[str, str], List[Tuple[str, float]]] = {}
        # Each security's taxable trades by (trade day, settlement day).
        self.taxable_days: Dict[str, List[Tuple[str, str]]] = {}
        secs = {self.security(str(_field(t, 'symbol') or '')) for t in self.splits}
        for t in trades:
            sec = self.security(str(_field(t, 'symbol') or ''))
            if sec in secs:
                self.units_rows.setdefault((account_tie(t), sec), []).append(
                    (_day(t), float(_qty(t) or 0.0)))
                if self.book.get(account_tie(t), TAXABLE) == TAXABLE:
                    self.taxable_days.setdefault(sec, []).append(
                        (_day(t), str(_field(t, 'date_settle') or '')[:10]))
        self.opening_rows: Dict[Tuple[str, str], List[Tuple[str, float]]] = {}
        for a, sym, d, q in openings:
            sec = self.security(str(sym or ''))
            if sec in secs and d:
                row = (str(d)[:10], float(q))
                self.units_rows.setdefault((a, sec), []).append(row)
                self.opening_rows.setdefault((a, sec), []).append(row)
        for v in self.units_rows.values():
            v.sort(key=lambda x: x[0])
        self.rename_at: Dict[str, List[Tuple[str, Dict[str, float], float]]] = {}
        self._rename_events(secs)

    def _find(self, s: str) -> str:
        while self.parent.get(s, s) != s:
            s = self.parent[s]
        return s

    def _join(self, a: str, b: str) -> None:
        ra, rb = self._find(a), self._find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)

    def security(self, sym: str) -> str:
        return self._find(sym)

    def _rename_events(self, secs: Set[str]) -> None:
        """Each security's renames and mergers by (old, new) within the
        week, one event each: (its day, {account: its own ratio}, the first
        row's ratio)."""
        by: Dict[Tuple[str, str], List[Any]] = {}
        for t in sorted(self.renames, key=_day):
            sym = str(_field(t, 'symbol') or '')
            by.setdefault((sym, normalize_symbol_new(sym, _field(t, 'symbol_new'))), []).append(t)
        for (sym, _new), rows in by.items():
            sec = self.security(sym)
            if sec not in secs:
                continue
            cluster: List[Any] = []
            for t in rows + [None]:
                gap = _days(_day(cluster[-1]), _day(t)) if cluster and t is not None else None
                if cluster and (t is None or gap is None or gap > SPLIT_DATE_WINDOW_DAYS):
                    own: Dict[str, float] = {}
                    for c in cluster:
                        own.setdefault(account_tie(c), float(_qty(c) or 0.0))
                    self.rename_at.setdefault(sec, []).append(
                        (_day(cluster[0]), own, float(_qty(cluster[0]) or 0.0)))
                    cluster = []
                if t is not None:
                    cluster.append(t)


class _Units:
    """An account's units of a security before a day, through its renames
    and the splits decided so far (`events`), each at the ratio the account
    takes (`SplitEvent.ratio_for`); `extra`: a split not yet decided, (day,
    ratio), read as applied."""

    def __init__(self, books: Books, events: List[SplitEvent]) -> None:
        self.books, self.events = books, events

    def before(self, acct: str, sec: str, day: str,
               extra: Optional[Tuple[str, float]] = None) -> Optional[float]:
        """The units, none (0.0) where what is left is the printed ratios'
        precision on the units they scaled (`split_ratio_precision`)."""
        w = self.walk(acct, sec, day, extra)
        if w is None:
            return None
        held, tol = w
        return 0.0 if tol and abs(held) <= tol + HELD_EPS else held

    def walk(self, acct: str, sec: str, day: str,
             extra: Optional[Tuple[str, float]] = None) -> Optional[Tuple[float, float]]:
        """(the units before `day`, the part of them the printed ratios'
        precision leaves unknown); None where unknown."""
        rows = [r for r in self.books.units_rows.get((acct, sec), []) if r[0] < day]
        if not rows:
            return None
        steps: List[Tuple[str, int, float]] = [(d, 1, q) for d, q in rows]
        for d, own, first in self.books.rename_at.get(sec, []):
            if d < day:
                steps.append((d, 0, own.get(acct, first) or 1.0))
        for e in self.events:
            # (the shares its broker holds: a split only a registered account
            # reports split them too, whatever a country's pool reads)
            r = e.ratio_for(acct, registered_reaches=True)
            if self.books.security(e.symbol) == sec and e.day < day and r:
                steps.append((e.day, 0, r))
        if extra is not None and extra[0] < day:
            steps.append((extra[0], 0, extra[1]))
        held = tol = 0.0
        for _d, trade, q in sorted(steps, key=lambda s: (s[0], s[1])):
            if trade:
                held += q
            else:
                tol = tol * q + abs(held) * split_ratio_precision(q)
                held *= q
        return held, tol

    def low_through(self, acct: str, sec: str, d1: str, d2: str, ratio: float) -> Optional[float]:
        """The least of `acct`'s units from `d1` (after the split there at
        `ratio`) up to `d2`, by its trades between; None where unknown."""
        w = self.walk(acct, sec, d1)
        if w is None:
            return None
        start, tol = w
        held = start * ratio
        tol = tol * ratio + abs(start) * split_ratio_precision(ratio)
        low = abs(held)
        for d, q in self.books.units_rows.get((acct, sec), []):
            if d1 <= d < d2:
                held += q
                low = min(low, abs(held))
        return 0.0 if tol and low <= tol + HELD_EPS else low


def _whole(d: float, h: float, r: float) -> Optional[int]:
    """`d`, the shares a ratio `r` of `h` delivers, as whole shares where it
    is one to the ratio's printed precision (`_WHOLE_MAX` at most), else
    None (the broker kept the fraction)."""
    tol = max(min(abs(h) * 0.5 * 10 ** -split_ratio_places(r), _WHOLE_MAX), 1e-9 * max(1.0, abs(d)))
    n = math.floor(d + 0.5)                  # (the nearest share: a count, not money)
    return n if abs(d - n) <= tol and n > 0 else None


def _range(h: float, r: float) -> Tuple[float, float, bool]:
    """The true ratios R a copy at `r` of a holding of `h` allows: where it
    delivered whole shares D, any R that gives D rounded down or to the
    nearest share, (D - 0.5) / h <= R < (D + 1) / h; where a fraction was
    kept, R is `r` (the bool: the upper bound is open)."""
    h = abs(h)
    n = _whole(r * h, h, r)
    if n is None:
        tol = 1e-6 * r
        return r - tol, r + tol, False
    return (n - 0.5) / h, (n + 1) / h, True


def _one_ratio(pairs: List[Tuple[Optional[float], float]]) -> bool:
    """I6's evidence: whether a ratio one of `pairs` prints (units held,
    ratio) delivers every holding of the others that prints another
    (`_range`), each such holding delivering at least TELL_SHARES whole
    shares; a holding unknown or none puts no limit."""
    for cand in sorted({r for _h, r in pairs}):
        ok = True
        for h, r in pairs:
            if h is None or abs(h) <= HELD_EPS or split_ratios_match(r, cand):
                continue
            lo, hi, hi_open = _range(h, r)
            n = _whole(r * abs(h), abs(h), r)
            if (not (lo <= cand < hi or (cand == hi and not hi_open))
                    or n is None or n < TELL_SHARES):
                ok = False
                break
        if ok:
            return True
    return False


def _delivers(pairs: Iterable[Tuple[Optional[float], float]]) -> bool:
    """Whether one ratio delivers every (units held, ratio) of `pairs`: the
    ranges `_range` gives share a point; a holding unknown or none puts no
    limit."""
    lo, hi, hi_open = -1.0, float('inf'), True
    for h, r in pairs:
        if h is None or abs(h) <= HELD_EPS:
            continue
        a, b, b_open = _range(h, r)
        lo = max(lo, a)
        if b < hi or (b == hi and b_open):
            hi, hi_open = b, b_open
    return lo < hi or (lo == hi and not hi_open)


class _Identity:
    """The pass over one security's rows (`split_events`)."""

    def __init__(self, books: Books, sec: str, rows: List[Any], events: List[SplitEvent]):
        self.books, self.sec, self.events = books, sec, events
        self.units = _Units(books, events)
        self.unplaced = sorted(rows, key=lambda t: (_day(t), account_tie(t),
                                                   str(_field(t, 'time') or '')))
        self.splits_of: Dict[str, List[Any]] = {}
        for t in rows:
            self.splits_of.setdefault(account_tie(t), []).append(t)
        self.unclear_rows: Dict[int, Tuple[str, int, str]] = {}

    def held(self, acct: str, day: str, extra: Optional[Tuple[str, float]] = None
             ) -> Optional[float]:
        return self.units.before(acct, self.sec, day, extra)

    def bought(self, acct: str, d1: str, d2: str) -> bool:
        return any(d1 <= d < d2 and q > HELD_EPS
                   for d, q in self.books.units_rows.get((acct, self.sec), []))

    def place(self, ev: SplitEvent, t: Any) -> None:
        """`t` and its account's repeats (its ratio within the week of the
        split's first copy, in another file or a day after `t` in its own)
        as copies of `ev`; a repeat past that week, or more than a day after
        `t` in its file, stays another split (the module's paragraph). Where
        the books may read it otherwise, recorded: a repeat a day after `t`
        in its file read as this split, one past the week but within the
        week of `t` in another file read as another (`twice`)."""
        a, r, d = account_tie(t), float(_ratio(t) or 0), _day(t)
        ev.delivered.setdefault(a, r)
        ev.book.setdefault(a, self.books.book.get(a, TAXABLE))
        late = (_days(ev.day, d) or 0) > SPLIT_DATE_WINDOW_DAYS
        anchor = d if late else ev.day        # (a copy booked late: its own week)
        for u in list(self.unplaced):
            if account_tie(u) != a:
                continue
            n, own = _days(anchor, _day(u)), _days(d, _day(u))
            if u is not t and (n is None or own is None or own < 0
                               or not split_ratios_match(_ratio(u), r)):
                continue
            src = str(_field(u, 'source') or '')    # (no file named: not one file)
            one_file = bool(src) and src == str(_field(t, 'source') or '')
            if u is t or (n <= SPLIT_DATE_WINDOW_DAYS and not (one_file and own > 1)):
                self.unplaced.remove(u)
                ev.copies.append(u)
                if u is not t and own and one_file:
                    ev.twice.append((a, d, _day(u), 'one'))
            elif own <= SPLIT_DATE_WINDOW_DAYS and not one_file:
                ev.twice.append((a, d, _day(u), 'two'))
        x = self.unclear_rows.get(id(t))
        if x is not None and ev.unclear is None:
            ev.unclear = x

    def held_through(self, ev: SplitEvent, b: str, d1: str, d2: str) -> bool:
        """Whether a member of `ev` other than `b` still held a count the
        books show from `d1` up to `d2` and reports no split of its own
        after `d1` up to `d2` (I6; a member whose units are unknown shows
        nothing)."""
        own = {id(c) for c in ev.copies}
        for m, r in ev.delivered.items():
            if m == b or any(d1 < _day(u) <= d2 for u in self.splits_of.get(m, ())
                             if id(u) not in own):
                continue
            h = ev.held.get(m)
            if h is None:
                continue
            low = self.units.low_through(m, self.sec, d1, d2, r)
            if abs(h) > HELD_EPS and low is not None and low > HELD_EPS:
                return True
        return False

    def told_apart(self, ev: SplitEvent, acct: str, d2: str, r2: float) -> bool:
        """Whether a member of `ev` other than `acct` has a row of its own
        not placed in it at `r2`'s ratio within the week of `d2`: that
        account's rows show both splits (T)."""
        for u in self.unplaced:
            m = account_tie(u)
            n = _days(d2, _day(u))
            if (m != acct and m in ev.delivered and n is not None
                    and abs(n) <= SPLIT_DATE_WINDOW_DAYS and _day(u) > ev.day
                    and split_ratios_match(_ratio(u), r2)):
                return True
        return False

    def member_row_on(self, ev: SplitEvent, acct: str, d2: str) -> bool:
        """Whether a member of `ev` other than `acct` has a row of its own
        not placed in it on `d2`: its rows show another split that day,
        `acct`'s row that split's (Z1, Z2)."""
        return any(account_tie(u) != acct and account_tie(u) in ev.delivered
                   and _day(u) == d2 > ev.day for u in self.unplaced)

    def later_row(self, acct: str, d2: str, r2: float, any_ratio: bool = False) -> bool:
        """Whether another account than `acct` has a row not placed yet at
        `r2`'s ratio (`any_ratio`: at any) within the week after `d2`."""
        for u in self.unplaced:
            n = _days(d2, _day(u))
            if (account_tie(u) != acct and n is not None and 0 <= n <= SPLIT_DATE_WINDOW_DAYS
                    and (any_ratio or split_ratios_match(_ratio(u), r2))):
                return True
        return False

    def classify(self, ev: SplitEvent, b: Any) -> str:
        """The line of the identity's table that answers `b`, an account's
        earliest unplaced row, against `ev` (the module's table)."""
        acct, d1, d2 = account_tie(b), ev.day, _day(b)
        n = _days(d1, d2)
        r1, r2 = float(_ratio(ev.copies[0]) or 0), float(_ratio(b) or 0)
        if n is None:
            return 'I8'
        if n == 0:
            return 'I1'
        if (r1 - 1) * (r2 - 1) < 0:
            return 'I2'
        h1 = self.held(acct, d1)
        bought = self.bought(acct, d1, d2)
        none = h1 is not None and abs(h1) <= HELD_EPS
        if none and bought:
            return 'I3'
        member_ratio = any(split_ratios_match(r, r2) for r in ev.delivered.values())
        if member_ratio and n <= SPLIT_DATE_WINDOW_DAYS:
            return 'I4'
        if self.told_apart(ev, acct, d2, r2):
            return 'T'
        count = h1 is not None and not none
        if n <= LATE_COPY_DAYS and count:
            h2 = self.held(acct, d2, (d1, r2))
            if h2 is not None and abs(h2) <= HELD_EPS:
                return 'I5'
            pairs = [(ev.held.get(m), r) for m, r in ev.delivered.items()] + [(h1, r2)]
            if _one_ratio(pairs) and self.held_through(ev, acct, d1, d2):
                return 'I6'
        if n <= LATE_COPY_DAYS and not count and not bought:
            # (another account's row within its week, at its ratio, or at
            # any where its ratio is no member's: it dates that split, as
            # the books read it; recorded where the trades between move,
            # `undated`)
            return 'I8' if self.later_row(acct, d2, r2, not member_ratio) else 'I7'
        if n <= SPLIT_DATE_WINDOW_DAYS and (count or (h1 is None and bought)):
            return 'I8' if self.member_row_on(ev, acct, d2) else ('Z1' if count else 'Z2')
        return 'I8'

    def open(self) -> SplitEvent:
        """The split the earliest unplaced row opens, each other account's
        earliest unplaced row read against it."""
        t0 = self.unplaced[0]
        ev = SplitEvent(symbol=str(_field(t0, 'symbol') or ''), day=_day(t0),
                        time=str(_field(t0, 'time') or '') or '00:00:00')
        ev.held[account_tie(t0)] = self.held(account_tie(t0), ev.day)
        self.place(ev, t0)
        firsts: Dict[str, Any] = {}
        for u in self.unplaced:
            firsts.setdefault(account_tie(u), u)
        for b in sorted(firsts.values(), key=lambda u: (_day(u), account_tie(u))):
            acct = account_tie(b)
            if acct in ev.delivered:
                continue
            got = self.classify(ev, b)
            if got in _SAME:
                ev.held[acct] = self.held(acct, ev.day)
                if got == 'I1' and not _delivers(
                        [(ev.held.get(m), r) for m, r in ev.delivered.items()]
                        + [(ev.held[acct], float(_ratio(b) or 0))]):
                    ev.unmatched = True
                n = _days(ev.day, _day(b)) or 0
                if n > SPLIT_DATE_WINDOW_DAYS or got == 'I6':
                    # (I6 within the week too: another ratio read as this
                    # split, recorded)
                    ev.late[acct] = n
                self.place(ev, b)
            elif got in ('Z1', 'Z2'):
                self.unclear_rows[id(b)] = (got, len(self.events), acct)
        return ev

    def lend(self, ev: SplitEvent) -> None:
        """The ratio each account of the security that held a count before
        `ev`'s day and reports no copy is counted at (the module's last
        paragraph)."""
        taxable = ev.taxable_ratios()
        for (acct, sec) in sorted(self.books.units_rows):
            if sec != self.sec or acct in ev.delivered:
                continue
            h = self.held(acct, ev.day)
            if h is None or abs(h) <= HELD_EPS:
                continue
            ev.held[acct] = h
            mine = self.books.book.get(acct, TAXABLE)
            ev.book.setdefault(acct, mine)
            ratios = taxable or ev.ratios()
            ev.lent[acct] = lend_ratio(ev)
            if not taxable and mine == TAXABLE:
                ev.lent_why[acct] = REGISTERED_ONLY
            else:
                ev.lent_why[acct] = 'one' if len(ratios) == 1 else 'several'

    def undated(self) -> None:
        """Each split's copy from books that hold none of the security on
        its split's day or its own, nor buy between, that may be the next
        split's (the module's paragraph after the table): that split's
        copies all dated after it, within LATE_COPY_DAYS, the account
        reporting none of them, at its ratio (`undated`)."""
        for i, ev in enumerate(self.events):
            for acct in sorted(ev.delivered):
                own = [c for c in ev.copies if account_tie(c) == acct]
                d0 = min(_day(c) for c in own)
                h = self.held(acct, ev.day)
                if (d0 <= ev.day or (h is not None and abs(h) > HELD_EPS)
                        or self.bought(acct, ev.day, d0)):
                    continue
                nxt = next(((j, e) for j, e in enumerate(self.events)
                            if j > i and e.day > d0), None)
                if nxt is None:
                    continue
                j, later = nxt
                n = _days(d0, later.day)
                r0 = ev.delivered[acct]
                if (n is None or n > LATE_COPY_DAYS or acct in later.delivered
                        or not any(split_ratios_match(r0, r) for r in later.ratios())):
                    continue
                moves = any(d0 <= d < later.day or d0 <= s < later.day
                            for d, s in self.books.taxable_days.get(self.sec, ()))
                ev.undated.append((acct, d0, j, moves))
        for i, ev in enumerate(self.events):
            self.dated_by_none(i, ev)

    def dated_by_none(self, i: int, ev: SplitEvent) -> None:
        """A split whose first copy is from books that hold none of the
        security, the holders' copies dated after it, that may be an
        earlier split's at its ratio, within LATE_COPY_DAYS, booked late:
        recorded where the taxable trades between the row and the holders'
        copies move (`undated`, the earlier split's index)."""
        acct, d0 = account_tie(ev.copies[0]), ev.day
        h = ev.held.get(acct)
        later = [_day(c) for c in ev.copies if account_tie(c) != acct]
        if (h is not None and abs(h) > HELD_EPS) or not later or min(later) <= d0:
            return
        k = next((k for k in range(i - 1, -1, -1)
                  if 0 < (_days(self.events[k].day, d0) or 0) <= LATE_COPY_DAYS
                  and any(split_ratios_match(r, ev.delivered[acct])
                          for r in self.events[k].delivered.values())), None)
        d_h = min(later)
        if k is not None and any(d0 <= d < d_h or d0 <= s < d_h
                                 for d, s in self.books.taxable_days.get(self.sec, ())):
            ev.undated.append((acct, d0, k, True))

    def run(self) -> None:
        while self.unplaced:
            ev = self.open()
            self.lend(ev)
            self.events.append(ev)
        self.undated()


def _combined(ev: SplitEvent, taxable_only: bool) -> float:
    """The reporters' combined ratio: their delivered shares over their held
    shares at `ev` (the taxable members' where `taxable_only`); their mean
    where none held a count the books show."""
    pairs = [(ev.held.get(a), r) for a, r in ev.delivered.items()
             if not taxable_only or ev.book.get(a, TAXABLE) == TAXABLE]
    held = sum(abs(h) for h, _r in pairs if h is not None)
    if held > HELD_EPS:
        return sum(abs(h) * r for h, r in pairs if h is not None) / held
    return sum(r for _h, r in pairs) / len(pairs)


def lend_ratio(ev: SplitEvent) -> float:
    """The ratio an account of `ev`'s security with no copy of it is
    counted at where one is lent (`SplitEvent.lent`): the taxable copies'
    one ratio, else their combined ratio; with no taxable copy, the
    copies' (a registered account's units; a taxable account's are not
    scaled, REGISTERED_ONLY)."""
    taxable = ev.taxable_ratios()
    if len(taxable) == 1:
        return taxable[0]
    if taxable:
        return _combined(ev, True)
    ratios = ev.ratios()
    return ratios[0] if len(ratios) == 1 else _combined(ev, False)


def split_events(books: Sequence[Iterable[Any]],
                 openings: Iterable[Tuple[str, str, str, float]] = ()) -> List[SplitEvent]:
    """The splits of `books` (taxable, registered, affiliated: whole books,
    dict rows or engine rows; the trades too, which the holdings are read
    from, and the `openings` at an unknown cost: `Books`), each security's
    in date order (the module's rule). The same books give the same list,
    whatever their order."""
    b = Books(books, openings)
    by_sec: Dict[str, List[Any]] = {}
    for t in b.splits:
        by_sec.setdefault(b.security(str(_field(t, 'symbol') or '')), []).append(t)
    out: List[SplitEvent] = []
    for sec in sorted(by_sec):
        mine: List[SplitEvent] = []
        _Identity(b, sec, by_sec[sec], mine).run()
        base = len(out)
        for e in mine:
            if e.unclear is not None:
                e.unclear = (e.unclear[0], e.unclear[1] + base, e.unclear[2])
            e.undated = [(a, d, j + base, m) for a, d, j, m in e.undated]
        out += mine
    return out

