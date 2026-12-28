"""The second reading of a Questrade split row (tax-logic CA-XLIST-02 /
US-XLIST-02, CA-CORP-12; backlog
TJ-5947, TJ-6260, TJ-5948, TJ-6303): which lines of its security the
rows' own evidence says the split is of, read beside the books on a copy
of the merged rows (lib/questrade_split_readings). Nothing here books anything: the
books are the parse's, as before; where this reading books other units,
or cannot tell, the run says so.

Questrade writes a split as one row per side of each broker account ("NAME
STK SPLIT ON N SHS", the units received, the side's currency), often under
a bare symbol, an internal code or a blank Symbol cell: the row says how
many units of the company that side held, not which line of the books they
are on. A US share can sit on the CAD side, a TSX share journaled to the
USD side sits on the USD side, and a start file's line has no side at all.
The parse books the row on the listing it can guess and records what the
row states beside the books (lib/listing_evidence `evidence_text`, the
parse's split-evidence sidecar). A split is a fact about a security, not
about a side: every line of that security is scaled, once. Which lines of
the root are the row's security is read from two kinds of evidence, the
name (the lines the broker's own exports use under the row's company name)
and the count ("ON N SHS" summed over the event against the units the books
hold on each line that morning, lib/positions_check `positions_on`); where
both are silent or disagree, the event's reading is "cannot tell" and its
rows stay as the parse booked them. Income rows are not read here
(TJ-6302).

The steps (R1 to R8 below): an event is the folder's Questrade split
rows of one root (two roots a TOBASE line joins are one) and one company
name within SPLIT_DATE_WINDOW_DAYS of the first, taken in date order
(`_split_events`); the candidate lines are the pools of the root holding
units that morning, each named (K), another security (X) or unnamed (U)
(`_classify`), and of them the ones that could hold the rows' units: named,
or of a currency of the rows (`_could_hold`; a line of another currency is
never placed by the count alone, a journal joins it); one such line is the
split's whatever it holds, the two counts recorded where they differ, else
the count picks the lines (`_choose`); the ratio is the books' (`_ratios`);
another source's SPLIT on a candidate pool answers it or makes the event
one it cannot tell (`_other_splits`); one SPLIT row per chosen pool that no
other source answers is written on the copy (`_emit_split`). Each event's
reading is a `Verdict` (`Placement.events`). The rule reads no law: Canada
and the US alike."""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Copies of one split within this many days are one event (CA-CORP-12).
from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS
from taxjson.lib.listing_evidence import (CELL_CODE, CELL_LISTING, DIFFERENT, EQUAL, merge_verdicts,
                                          read_evidence)

# How far before or after an event a hand SPLIT line of the same ratio is
# read against it (R5): within the window it is this split; from the window
# to this many days before, the count decides; after, the reading cannot
# tell. Further back it is history.
OTHER_SPLIT_REACH_DAYS = 60

# Counts are equal when they differ by no more than this part of the count.
_COUNT_TOL = 1e-6
# A row's received units may differ from what one ratio gives its count by
# this much (per-side rounding to whole shares).
_ONE_SHARE = 1.0 + 1e-9
# Ratios a row states are equal within this part (rounding is not equal).
_RATIO_TOL = 1e-9
# The most lines of a root whose subsets the count is tried against, and
# the most hand SPLIT lines whose combinations are tried: past either the
# reading cannot tell (a search with no end is a fault no guard catches).
_CAP_POOLS = 12
_CAP_HAND = 6

# The cases where the reading cannot tell which lines a
# split is of: the event's rows stay as the parse booked them (the books'
# own), and the run says the reading could not tell (lib/questrade_split_readings).
NAMED_REFUSALS: Dict[str, str] = {
    "R3 no set": ("the named lines hold fewer units than the rows count and no set of the "
                  "other lines holds the rest, or none is named and no set holds the count"),
    "R3 several sets": "more than one set of the lines holds the count",
    "R4 sign": "the lines are long and short, or short by another size than the rows state",
    "Q8": ("odd lots over several lines and no row's count one line's: which took the "
           "rounding is not told"),
    "Q3": "a hand SPLIT line of its ratio 8 to 60 days after it, on a line it splits",
    "R5 before": ("a hand SPLIT line of its ratio 8 to 60 days before it that the count fits "
                  "in no reading or several, or with trades of its line between"),
    "cap": (f"more than {_CAP_POOLS} lines of the root, or more than {_CAP_HAND} hand SPLIT "
            "lines beside the rows: too many readings to try"),
}
# The cases the rule cannot settle that are no refusal:
# the rows as the parse booked them, the other lines recorded (`settle`).
AS_THE_BASE: Dict[str, str] = {
    "J": "only lines of another currency, named by nothing, hold the rows' count",
    "missing": ("no line of the rows' currency holds units, and the lines of another currency "
                "hold another count"),
    "gap A": ("the named lines hold more units than the rows count, and a row is of no named "
              "line of its currency and count (rows more than the window apart, or one missing)"),
    "empty line": ("the rows book on a line holding nothing, and only lines the exports name "
                   "for another company hold units"),
    "ratio": "a row, or the rows together, give a ratio of zero or less",
    "rows' ratio": "a row is not, within a share, of the rows' one ratio",
}


@dataclass
class _Row:
    """An evidence row: the row, its facts, where it is in the list."""
    tx: Any
    n: Optional[float]
    q: float
    cell: str
    key: str
    name: str
    side: str
    own: str
    at: str
    lines: Dict[str, str]
    kind: str
    root: str
    # {listing: the name the exports use it under}: the words the second
    # reading names a line by (lib/questrade_split_readings).
    names: Dict[str, str] = field(default_factory=dict)

    @property
    def day(self) -> str:
        return str(self.tx.date or "")

    @property
    def where(self) -> str:
        """file:line of its key."""
        from taxjson.lib.brokerages.base import row_key_parts
        p = row_key_parts(self.key)
        return f"{p[0]}:{p[1]}" if p else self.key


@dataclass
class _Pool:
    """A candidate pool: its symbol, its lines and their units, its class
    (K, X or U), why, whether the exports name it at all, and the other
    source's line that answers it (R5)."""
    sym: str
    lines: Dict[str, float]
    cls: str = "U"
    why: str = ""
    named_any: bool = False
    answered: str = ""
    joined: Tuple[str, ...] = ()
    sides: Tuple[str, ...] = ()

    @property
    def units(self) -> float:
        return sum(self.lines.values())

    @property
    def currencies(self) -> Set[Optional[str]]:
        """The currencies its lines holding units trade in (None: a line
        whose listing names none), those of the lines the map joins into
        it (`joined`: a journal's two lines are one pool in both), and
        those of the rows that moved its units (`sides`)."""
        return ({_line_currency(s) for s, q in self.lines.items() if abs(q) > 1e-9}
                | {_line_currency(s) for s in self.joined if len(self.joined) > 1}
                | set(self.sides))

    def trades_in(self, sides: Iterable[str]) -> bool:
        """Whether a line of it holding units trades in one of `sides` (a
        line whose listing names no currency may)."""
        cur = self.currencies
        return None in cur or bool(cur & set(sides))


def _line_currency(sym: str) -> Optional[str]:
    """The currency a listing trades in, by its suffix (SYQ.TO CAD, SYQ.US
    USD, a fund's US-dollar unit class SYQ.U.TO USD: lib/markets); None
    where the symbol names no listing."""
    from taxjson.lib.markets import suffix_currency, usd_unit_listing
    from taxjson.lib.markets_data import suffix_of
    s = str(sym or "").upper()
    if "." not in s:
        return None
    if usd_unit_listing(s) == s:
        return "USD"
    return suffix_currency(suffix_of(s))


@dataclass
class _Event:
    kind: str
    rows: List[_Row]
    root: str
    name: str
    day: str = ""
    last: str = ""
    keyed: Set[int] = field(default_factory=set)
    # Another event of its root and name 8 to 60 days from it: the rows of
    # one split more than the window apart, read as two (`place`).
    apart: bool = False

    def __post_init__(self) -> None:
        self.rows.sort(key=lambda r: (r.day, r.key))
        self.day = self.rows[0].day
        self.last = self.rows[-1].day


def _eq(a: float, b: float) -> bool:
    return abs(a - b) <= _COUNT_TOL * max(abs(a), abs(b), 1e-3)


def _days(a: str, b: str) -> Optional[int]:
    from datetime import date
    try:
        return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days
    except (TypeError, ValueError):
        return None


def _root(sym: str) -> str:
    from taxjson.lib.cross_listings import listing_root
    return listing_root(sym)


def _evidence_row(t: Any, text: str) -> Optional[_Row]:
    """The evidence row of `t` (`text`: its evidence), None where it has
    none that reads. Only a SPLIT row is read: any other row stays where
    the parse booked it (TJ-6302)."""
    if str(t.action or "") != "SPLIT":
        return None
    ev = read_evidence(text)
    if ev is None or not str(ev.get("row") or ""):
        return None
    try:
        n = float(ev["n"]) if ev.get("n") is not None else None
        q = float(ev.get("q") or 0.0)
    except (TypeError, ValueError):
        return None
    at = str(ev.get("at") or t.symbol or "")
    root = _root(at)
    if not root:
        return None
    lines = ev.get("lines") if isinstance(ev.get("lines"), dict) else {}
    names = ev.get("names") if isinstance(ev.get("names"), dict) else {}
    return _Row(t, n, q, str(ev.get("cell") or ""), str(ev["row"]),
                str(ev.get("name") or ""), str(ev.get("side") or ""),
                str(ev.get("own") or ""), at,
                {str(k): str(v) for k, v in lines.items()}, "split", root,
                {str(k): str(v) for k, v in names.items()})


def _split_events(rows: Sequence[_Row]) -> List[_Event]:
    """R1: one root, one company name, days within the window of the
    first (all broker accounts and files of the folder together)."""
    out: List[_Event] = []
    groups: Dict[Tuple[str, str], List[_Row]] = {}
    for r in rows:
        if r.kind == "split":
            groups.setdefault((r.root, r.name), []).append(r)
    for (root, name), rs in groups.items():
        rs.sort(key=lambda r: (r.day, r.key))
        cur: List[_Row] = []
        for r in rs:
            gap = _days(cur[0].day, r.day) if cur else None
            if cur and (gap is None or gap > SPLIT_DATE_WINDOW_DAYS):
                out.append(_Event("split", cur, root, name))
                cur = []
            cur.append(r)
        if cur:
            out.append(_Event("split", cur, root, name))
    return out


# A Verdict's outcome: the reading booked the event itself (its rows
# replaced on the copy), kept the parse's rows (a case the rule cannot
# settle, AS_THE_BASE), or could not tell (NAMED_REFUSALS).
PLACED, AS_BOOKED, CANNOT_TELL = "placed", "as booked", "cannot tell"


@dataclass
class Other:
    """A hand (or another source's) SPLIT line the reading met beside an
    event, and how: `role` "near" (within the window: this split), "far"
    (8 to 60 days before), "late" (8 to 60 days after), "moved" (before,
    with trades of its pool between), "alone" (it books its pool alone),
    "gone" (its count is not the rows': left out on the copy)."""
    where: str
    date: str
    symbol: str
    ratio: float
    pool: str
    gap: int
    role: str
    tx: Any = field(default=None, repr=False, compare=False)


@dataclass
class Verdict:
    """What the reading did with one event (`place`): its `outcome`
    (PLACED / AS_BOOKED / CANNOT_TELL), its `kind` (a NAMED_REFUSALS or
    AS_THE_BASE key; "" for a placed event), `why` (the case in words),
    the event (its rows, root, name, days), the lines of its root
    (`syms`), the candidate pools ({pool: (class, units that morning)}),
    the chosen pools ({pool: (ratio, day)}) and what it writes (`plan`),
    the stated count and the held
    count where they differ (`stated`, `held`; None where they agree), the
    pools another reading would book (`settle`, of a case kept as the
    parse booked it) and the hand lines it met (`hand`)."""
    outcome: str
    kind: str
    why: str
    event: Any
    syms: Set[str]
    pools: Dict[str, Tuple[str, float]] = field(default_factory=dict)
    chosen: Dict[str, Tuple[float, str]] = field(default_factory=dict)
    stated: Optional[float] = None
    held: Optional[float] = None
    settle: List[str] = field(default_factory=list)
    hand: List[Other] = field(default_factory=list)
    names: Dict[str, str] = field(default_factory=dict)
    # What a placed event writes (`_emit_split`): (symbol, ratio, day, the
    # event row's key it is traced to, whether it is that row's own copy).
    plan: List[Tuple[str, float, str, str, bool]] = field(default_factory=list)


@dataclass
class Placement:
    """What `place` read: the copy's rows as the reading books them, and
    each event's Verdict in the events' order."""
    rows: List[Any]
    events: List[Verdict] = field(default_factory=list)


class _Book:
    """The folder's rows, the pools the map makes of their lines, and the
    units on a line on a day (lib/positions_check `positions_on`).
    `mapped`: the renames this merge applied to the rows; `pools`: the
    map's joins ({symbol: pool}), which group the lines for the count."""

    def __init__(self, rows: List[Any], mapped: Dict[str, str],
                 pools: Dict[str, str], distinct: Set[frozenset]) -> None:
        self.rows = rows
        self.mapped = mapped
        self.pools = pools
        self.distinct = distinct
        self.made: Set[int] = set()
        self._roots: Dict[str, str] = {}
        # The currencies of the rows that move each line's units (no
        # SPLIT row: none of those this module reads): the side of the
        # account the books hold them on (a US share bought from the CAD
        # side, a spin-off's leg).
        self.sides: Dict[str, Set[str]] = {}
        for t in rows:
            if (t.action != "SPLIT" and float(t.quantity or 0.0) and t.currency):
                self.sides.setdefault(str(t.symbol or ""), set()).add(str(t.currency).upper())

    def pool_of(self, sym: str) -> str:
        return self.pools.get(sym, sym)

    def members(self, pool: str) -> Tuple[str, ...]:
        """The lines the map joins into `pool`, the pool's own among them."""
        return tuple(sorted({pool} | {s for s, p in self.pools.items() if p == pool}))

    def root_of(self, sym: str) -> str:
        r = self._roots.get(sym)
        if r is None:
            r = self._roots[sym] = _root(sym)
        return r

    def lines_of_root(self, root: str, extra: Iterable[str]) -> Set[str]:
        """Every symbol of the rows whose pool is one of the root's (its
        own root, or the pool of a line `extra` names), and the symbols a
        rename row carries into one of them."""
        pools = {self.pool_of(s) for s in extra if s}
        syms = {str(t.symbol or "") for t in self.rows}
        syms |= {str(t.symbol_new or "") for t in self.rows if t.symbol_new}
        mine = {s for s in syms if s and (self.root_of(s) == root
                                          or self.pool_of(s) in pools
                                          or self.root_of(self.pool_of(s)) == root)}
        grew = True
        while grew:
            grew = False
            for t in self.rows:
                if (t.action == "SPLIT" and t.symbol_new
                        and str(t.symbol_new) in mine and str(t.symbol) not in mine):
                    mine.add(str(t.symbol))
                    grew = True
        return mine

    def units(self, syms: Set[str], day: str, *, drop: Set[int],
              before: bool = True, settled: bool = False) -> Dict[str, float]:
        """{symbol: units} of `syms` on `day` (`before`: that morning),
        the rows whose id() is in `drop` left out."""
        from taxjson.lib.positions_check import positions_on
        view = [{"action": t.action, "date": t.date, "date_settle": t.date_settle,
                 "time": t.time, "symbol": t.symbol, "symbol_new": t.symbol_new,
                 "quantity": t.quantity}
                for t in self.rows
                if id(t) not in drop and (str(t.symbol or "") in syms
                                          or str(t.symbol_new or "") in syms)]
        pos = positions_on(view, day, before=before, settled=settled)
        return {s: q for s, q in pos.items() if s in syms}


def _sources(book: _Book, line: str) -> str:
    """Where a line's rows come from (their files), for the messages."""
    files = sorted({str(t.source or "") for t in book.rows
                    if str(t.symbol or "") == line and t.source})
    return ", ".join(files[:3]) + (", ..." if len(files) > 3 else "")


def _pools(book: _Book, units: Dict[str, float]) -> Dict[str, _Pool]:
    """The pools of the root that hold units, with their lines."""
    out: Dict[str, _Pool] = {}
    for s, q in units.items():
        if abs(q) <= 1e-9:
            continue
        p = book.pool_of(s)
        joined = book.members(p)
        sides = tuple(sorted(set().union(*(book.sides.get(m, set()) for m in joined))))
        out.setdefault(p, _Pool(p, {}, joined=joined, sides=sides)).lines[s] = q
    return {p: pool for p, pool in out.items() if abs(pool.units) > 1e-9}


def _classify(book: _Book, ev: _Event, pools: Dict[str, _Pool],
              answered: Optional[Dict[str, str]] = None) -> None:
    """R2: each pool named (K: the exports use one of its lines under the
    row's company name, or a row of the event names it in a dotted cell,
    or another source's line of the event's ratio within the window
    answers it, `answered`), another security (X: the exports use its
    lines only under another company's name, or ticker.map keeps it apart
    from a K pool: DISTINCT), or unnamed (U)."""
    verdicts: Dict[str, Set[str]] = {}
    for r in ev.rows:
        for line, v in r.lines.items():
            verdicts.setdefault(book.pool_of(line), set()).add(v)
        if r.cell == CELL_LISTING:
            verdicts.setdefault(book.pool_of(str(r.tx.symbol or r.at)), set()).add(EQUAL)
    for p, pool in pools.items():
        v = verdicts.get(p)
        pool.named_any = bool(v)
        if answered and p in answered:
            pool.cls, pool.why, pool.answered = "K", f"named by {answered[p]}", answered[p]
        elif v and merge_verdicts(v) == EQUAL:
            pool.cls, pool.why = "K", f"named {ev.name!r} in the exports"
        elif v and merge_verdicts(v) == DIFFERENT:
            pool.cls, pool.why = "X", "another company's name in the exports: left out"
        elif v:
            pool.why = "the exports name it otherwise"
        else:
            pool.why = f"{_sources(book, next(iter(pool.lines)))}, no name"
    named = [p for p in pools.values() if p.cls == "K"]
    for pool in pools.values():
        if pool.cls == "K":
            continue
        for k in named:
            if any(frozenset((a, b)) in book.distinct
                   for a in (*pool.lines, pool.sym) for b in (*k.lines, k.sym)):
                pool.cls, pool.why = "X", f"DISTINCT from {k.sym} in ticker.map: left out"


def _sets(pools: Sequence[_Pool], total: float) -> List[Tuple[_Pool, ...]]:
    """The sets of `pools` whose units add up to `total` (more than
    _CAP_POOLS pools: `_Cap`, the reading cannot tell)."""
    if len(pools) > _CAP_POOLS:
        raise _Cap()
    out: List[Tuple[_Pool, ...]] = []
    for k in range(1, len(pools) + 1):
        for c in combinations(pools, k):
            if _eq(sum(abs(p.units) for p in c), total):
                out.append(c)
    return out


@dataclass
class _Choice:
    """R3's answer: the pools (with `exact`: the count says so; `quiet`:
    nothing to say where it does not, the person's own lines name them),
    the parse's line (`provisional`), or none (`why`)."""
    pools: List[_Pool]
    exact: bool
    provisional: bool = False
    why: str = ""
    quiet: bool = False
    # A case's kind (`NAMED_REFUSALS`: it cannot tell; else kept as the
    # parse booked it: `_as_the_base`), and the lines its other reading
    # books.
    kind: str = ""
    settle: List[str] = field(default_factory=list)


def _could_hold(pools: Dict[str, _Pool], sides: Set[str]) -> Tuple[List[_Pool], List[_Pool]]:
    """(the pools of the root that may be the row's security: every one
    holding units but another company's, the lines that could hold the
    rows' units: of those, the named ones and the unnamed ones that trade
    in a currency of the rows). A row is never placed on a line of
    another currency by its count alone: a start file's SYQ.TO beside a
    US-dollar row is another company as often as the same one, and a
    journal that moved units across makes the pool trade in both
    (TJ-5947)."""
    cands = [p for p in pools.values() if p.cls != "X"]
    could = [p for p in cands if p.cls == "K" or p.trades_in(sides)]
    return cands, could


def _choose(pools: Dict[str, _Pool], total: float, sides: Set[str],
            rows: Sequence[_Row] = ()) -> _Choice:
    """R3: which pools a split is of, or none (`why`). The pools that
    may be its security (`_could_hold`): none, and the parse's line
    stands (`_keep_provisional`); only one that could hold the units, and
    it is that line whatever it holds (where the count differs both are
    recorded); only lines of another currency named by nothing, none;
    else the names and the count over the lines that could hold the
    units, and named lines holding more units than the rows count give
    none (a row of the split is missing, or its rows are more than the
    window apart and read as two splits) unless the person's hand lines
    name each, or each of the `rows` is of the named line of its currency
    and count (`_match_rows`). A case's `kind` says whether it is
    a refusal (`NAMED_REFUSALS`: it cannot tell) or the rows are kept as
    the parse booked them."""
    cands, could = _could_hold(pools, sides)
    if not cands:
        return _Choice([], False, provisional=True)
    if len(could) == 1:
        # One line of the root could hold the rows' units: it is the
        # split's, as the parse booked it (TJ-5947).
        return _Choice(list(could), _eq(abs(could[0].units), total))
    if not could:
        others = " and ".join(sorted(p.sym for p in cands))
        if _holds_count(cands, total):
            return _Choice([], False, kind="J", settle=sorted(p.sym for p in cands), why=(
                f"no line of the rows' currency holds units, only {others}, of another "
                "currency and named by nothing, which the count alone never places it on"))
        # (no ready line: the rows' units are missing, TJ-5947)
        return _Choice([], False, kind="missing", why=(
            f"no line of the rows' currency holds units, and {others}, of another currency "
            f"and named by nothing, hold{'s' if len(cands) == 1 else ''} "
            f"{_n(sum(abs(p.units) for p in cands))}, not the rows' {_n(total)}: the rows' "
            "units are missing from the books"))
    named = [p for p in could if p.cls == "K"]
    unnamed = [p for p in could if p.cls == "U"]
    if named:
        held = sum(abs(p.units) for p in named)
        rest = total - held
        if _eq(held, total):
            return _Choice(named, True)
        if held > total:
            if all(p.answered for p in named):
                # The person's hand lines name every one (R5).
                return _Choice(named, False, quiet=True)
            # Each row of the named line of its currency and count: the
            # rows of one split more than the window apart read as two,
            # each on its own line (TJ-5947).
            own = _match_rows(rows, named, own_currency=True) if rows else None
            if own is not None:
                return _Choice([p for p in named if p.sym in own], True)
            # Two or more lines could hold the units: kept as the parse
            # booked it.
            return _Choice([], False, kind="gap A", settle=sorted(p.sym for p in named), why=(
                f"the named lines hold {_n(held)} and the rows are on {_n(total)}: a row "
                f"of it is missing, or its rows are more than {SPLIT_DATE_WINDOW_DAYS} "
                "days apart and read as two splits"))
        if not unnamed:
            # (the books and the broker differ: both counts recorded)
            return _Choice(named, False)
        fits = _sets(unnamed, rest)
        if len(fits) == 1:
            return _Choice(named + list(fits[0]), True)
        return _Choice([], False, kind="R3 several sets" if fits else "R3 no set", why=(
            f"the named lines hold {_n(held)} and the rows are on {_n(total)}, and "
            + ("no set of the other lines holds the rest" if not fits
               else "more than one set of the other lines holds the rest")))
    fits = _sets(unnamed, total)
    if len(fits) == 1:
        return _Choice(list(fits[0]), True)
    return _Choice([], False, kind="R3 several sets" if fits else "R3 no set", why=(
        "no line is named, and " + ("more than one set of lines holds " if fits
                                    else "no set of lines holds ") + _n(total)))


def _holds_count(pools: Sequence[_Pool], total: float) -> bool:
    """Whether one of `pools`, or all of them together, hold `total`."""
    return (any(_eq(abs(p.units), total) for p in pools)
            or _eq(sum(abs(p.units) for p in pools), total))


def _part_of_share(x: float) -> float:
    """How far `x` units are from a whole number of shares."""
    f = x % 1.0
    return min(f, 1.0 - f)


def _n(x: float) -> str:
    return f"{x:g}"


@dataclass
class _Emit:
    """One SPLIT a chosen pool takes: its ratio, the row it is traced to
    (its source and line), and the row whose day it takes."""
    ratio: float
    row: _Row
    day: _Row


def _match_rows(rows: Sequence[_Row], pools: Sequence[_Pool], *,
                own_currency: bool = False) -> Optional[Dict[str, List[_Row]]]:
    """{pool: the rows it takes}: a row whose count is one pool's units
    alone takes that pool; the other rows of one currency together take
    the one pool left whose units their counts add up to (two broker
    accounts' rows on one line beside an odd lot on the other, TJ-5947);
    with `own_currency`, only a line of the row's currency. None where a
    row is left over."""
    def fits(p: _Pool, side: Optional[str]) -> bool:
        return not own_currency or _line_currency(p.sym) == side
    by: Dict[str, List[_Row]] = {}
    left: List[_Row] = []
    for r in rows:
        hit = [p for p in pools if r.n is not None and _eq(abs(p.units), r.n) and fits(p, r.side)]
        if len(hit) == 1 and hit[0].sym not in by:
            by[hit[0].sym] = [r]
        else:
            left.append(r)
    for side in sorted({r.side for r in left}, key=str):
        grp = [r for r in left if r.side == side]
        if any(r.n is None for r in grp):
            return None
        n = sum(r.n or 0.0 for r in grp)
        hit = [p for p in pools if p.sym not in by and _eq(abs(p.units), n)
               and side in p.currencies and fits(p, side)]
        if len(hit) != 1:
            return None
        by[hit[0].sym] = grp
    return by


def _ratios(ev: _Event, choice: _Choice) -> Tuple[Optional[Dict[str, _Emit]], str, str]:
    """R4: {pool: what it takes}, or None, why it cannot be told and the
    kind (`NAMED_REFUSALS`, else booked as the base books it). The sign is
    the books': short where the chosen pools are short. Where the rows
    match the pools (`_match_rows`), each pool takes its own rows'
    ratio."""
    signs = {1 if p.units > 0 else -1 for p in choice.pools}
    if len(signs) > 1:
        return None, "the lines it would be of are long and short", "R4 sign"
    s = signs.pop()
    total = sum(r.n or 0.0 for r in ev.rows)
    held = sum(abs(p.units) for p in choice.pools)
    if s < 0 and not _eq(held, total):
        return (None, f"the lines are short {_n(held)}, not the {_n(total)} the rows are on",
                "R4 sign")
    by = _match_rows(ev.rows, choice.pools)
    if by is not None and set(by) == {p.sym for p in choice.pools}:
        out: Dict[str, _Emit] = {}
        for p in choice.pools:
            grp = by[p.sym]
            n = sum(r.n or 0.0 for r in grp)
            own = (n + s * sum(r.q for r in grp)) / (n or 1.0)
            if own <= 0:
                return None, f"{grp[0].where} gives a ratio of {_n(own)}", "ratio"
            if any(abs(s * r.q - (own - 1.0) * (r.n or 0.0)) > _ONE_SHARE for r in grp):
                break
            out[p.sym] = _Emit(own, grp[0], grp[0])
        else:
            return out, "", ""
    ratio = (total + s * sum(r.q for r in ev.rows)) / total if total else 0.0
    if ratio <= 0:
        return None, f"the rows give a ratio of {_n(ratio)}", "ratio"
    for r in ev.rows:
        if abs(s * r.q - (ratio - 1.0) * (r.n or 0.0)) > _ONE_SHARE:
            return None, (f"{r.where}'s {_n(r.q)} on {_n(r.n or 0.0)} is not the ratio "
                          f"{ratio:.6g} of the rows together"), "rows' ratio"
    if len(choice.pools) > 1:
        own = [((r.n or 0.0) + s * r.q) / (r.n or 1.0) for r in ev.rows]
        odd = [p for p in choice.pools
               if _part_of_share(abs(p.units) * ratio) > _COUNT_TOL * max(1.0, abs(p.units) * ratio)]
        if any(abs(x - own[0]) > _RATIO_TOL * abs(own[0]) for x in own) or odd:
            # Odd lots over two lines the books keep apart: the rows do not
            # say which line took the rounding.
            return None, ("the rows' ratios differ by rounding and no row's count is one "
                          "line's: which line took the rounding cannot be told"
                          if not odd else
                          f"at its ratio {ratio:.6g} {', '.join(p.sym for p in odd)} would hold "
                          "part of a share, and no row's count is one line's: which line "
                          "took the rounding cannot be told"), "Q8"
    first = ev.rows[0]
    return {p.sym: _Emit(ratio, next((r for r in ev.rows if str(r.tx.symbol) in p.lines
                                      or str(r.tx.symbol) == p.sym), first), first)
            for p in choice.pools}, "", ""


def _ratio_of(ev: _Event, sign: int = 1) -> float:
    total = sum(r.n or 0.0 for r in ev.rows)
    return (total + sign * sum(r.q for r in ev.rows)) / total if total else 0.0


@dataclass
class _Other:
    """Another source's SPLIT on a line of the root (R5): how many days
    before the event it is dated (negative: after), and its file:line."""
    tx: Any
    pool: str
    gap: int
    where: str


def _other_splits(book: _Book, ev: _Event, syms: Set[str], skip: Set[int],
                  lines: Dict[Tuple[str, str], int]) -> List[_Other]:
    """The SPLIT rows of another source (a .tt line without the event's
    key, a corporate-action row, another broker's row) on the root's
    lines within OTHER_SPLIT_REACH_DAYS of the event, renames left out."""
    from taxjson.lib.brokerages.base import source_identity
    out: List[_Other] = []
    for t in book.rows:
        if (t.action != "SPLIT" or id(t) in skip or str(t.symbol or "") not in syms
                or (t.symbol_new and str(t.symbol_new) != str(t.symbol))):
            continue
        before = _days(str(t.date or ""), ev.day)
        after = _days(ev.last, str(t.date or ""))
        if before is None or after is None:
            continue
        gap = before if before > 0 else (-after if after > 0 else 0)
        if abs(gap) > OTHER_SPLIT_REACH_DAYS:
            continue
        ln = lines.get((source_identity(t.source, t.source_key), str(t.id or "")))
        where = f"{t.source}:{ln}" if ln else str(t.source or "another source's row")
        out.append(_Other(t, book.pool_of(str(t.symbol)), gap, where))
    return out


def _same_ratio(a: float, b: float, units: float, rows: int = 1) -> bool:
    """Two ratios one split's within one share over `units` per row of the
    event: each of its `rows` rounds its side by up to a share, so the
    rows' ratio is that far from the split's own (TJ-5947)."""
    return abs(a - b) * abs(units) <= _ONE_SHARE * max(1, rows)


def _moved(t: Any, sym: str, *, fresh_id: bool) -> Any:
    """A copy of row `t` on `sym`, its id kept (as a ticker.map rename
    keeps it); a second row made from one row gets an id of its own."""
    import copy
    c = copy.copy(t)
    c.symbol = sym
    if c.action == "SPLIT":
        c.symbol_new = ""
    if fresh_id:
        c.id = c.compute_id()
    return c


def place(rows: List[Any], *, evidence: Dict[int, str],
          mapped: Optional[Dict[str, str]] = None,
          pools: Optional[Dict[str, str]] = None,
          distinct: Optional[Set[frozenset]] = None,
          lines: Optional[Dict[Tuple[str, str], int]] = None) -> Placement:
    """Read the folder's Questrade split rows that carry evidence (R1 to
    R8) on `rows`, the caller's own copy (rows are replaced in it where the
    reading books an event itself). `evidence`: {id(row): its evidence
    text}; `mapped`: the renames this merge applied to the rows; `pools`:
    the map's joins ({symbol: pool}, ticker_map_rules `merge_renames` with
    to_base: the base books are in them already, the native books are
    grouped by them for the count); `distinct`: ticker.map's DISTINCT
    pairs; `lines`: the .tt lines of the rows (`source_lines_of`), for the
    hand lines' file:line."""
    book = _Book(list(rows), mapped or {}, pools or {}, distinct or set())
    lines = lines or {}
    ev_rows = [r for r in (_evidence_row(t, evidence[id(t)]) for t in book.rows
                           if id(t) in evidence) if r is not None]
    for r in ev_rows:
        # R1 groups by the pool's root: two roots a TOBASE line joins are
        # one security.
        r.root = book.root_of(book.pool_of(str(r.tx.symbol or "") or r.at)) or r.root
    _code_rows_to_their_event(ev_rows)
    out = Placement(book.rows)
    if ev_rows:
        events = _split_events(ev_rows)
        events.sort(key=lambda e: (e.day, e.root, e.name))
        for ev in events:
            ev.apart = any(e is not ev and (e.root, e.name, e.kind) == (ev.root, ev.name, ev.kind)
                           and abs(_days(e.day, ev.day) or 10 ** 6) <= OTHER_SPLIT_REACH_DAYS
                           for e in events)
        ids = {id(r.tx) for r in ev_rows}
        for ev in events:
            _place_event(book, ev, ids, lines, out)
    out.rows = book.rows
    return out


def _code_rows_to_their_event(rows: Sequence[_Row]) -> None:
    """A row under an internal code nothing resolved (its root is the code:
    X000001.TO) whose company name is the name of another root's rows
    within SPLIT_DATE_WINDOW_DAYS takes that root: it is a row of their
    split (an interlisted share's CAD row under the code, its USD row
    under the bare symbol), where one root's rows have the name
    (TJ-5947)."""
    from taxjson.lib.symbol_codes import _INTERNAL_CODE_RE
    for r in rows:
        if r.cell != CELL_CODE or not _INTERNAL_CODE_RE.match(r.root):
            continue
        near = {o.root for o in rows if o is not r and o.name == r.name and o.name
                and not _INTERNAL_CODE_RE.match(o.root)
                and abs(_days(o.day, r.day) if _days(o.day, r.day) is not None
                        else SPLIT_DATE_WINDOW_DAYS + 1) <= SPLIT_DATE_WINDOW_DAYS}
        if len(near) == 1:
            r.root = near.pop()


class _Cap(Exception):
    """More lines, or hand lines, than the reading tries (_CAP_POOLS,
    _CAP_HAND): the event is one it cannot tell."""


def _place_event(book: _Book, ev: _Event, evidence: Set[int],
                 lines: Dict[Tuple[str, str], int], out: Placement) -> None:
    """One event read: placed (its rows replaced on the copy by what the
    rule books), kept as the parse booked it, or one the reading cannot
    tell (its rows kept); its Verdict appended to `out.events`."""
    extra = ({r.at for r in ev.rows} | {r.own for r in ev.rows}
             | {ln for r in ev.rows for ln in r.lines}
             | {str(r.tx.symbol or "") for r in ev.rows})
    syms = book.lines_of_root(ev.root, extra)
    v = Verdict(PLACED, "", "", ev, syms)
    out.events.append(v)
    try:
        _read_event(book, ev, evidence, lines, syms, v)
    except _Cap:
        v.outcome, v.kind, v.why = CANNOT_TELL, "cap", NAMED_REFUSALS["cap"]


def _seen(o: "_Other", role: str) -> Other:
    """`o` as a Verdict's hand line."""
    return Other(o.where, str(o.tx.date or ""), str(o.tx.symbol or ""),
                 float(o.tx.quantity or 0.0), o.pool, o.gap, role, o.tx)


def _cannot(v: Verdict, kind: str, why: str, pools: Dict[str, _Pool],
            hand: Sequence["_Other"] = (), role: str = "") -> None:
    """`v` an event the reading cannot tell (a NAMED_REFUSALS case): its
    rows stay as the parse booked them."""
    v.outcome, v.kind, v.why = CANNOT_TELL, kind, why
    _note_pools(v, pools)
    v.hand += [_seen(o, role) for o in hand]


def _note_pools(v: Verdict, pools: Dict[str, _Pool]) -> None:
    v.pools = {p.sym: (p.cls, p.units) for p in pools.values()}
    v.names = {p.sym: p.why for p in pools.values()}


def _read_event(book: _Book, ev: _Event, evidence: Set[int],
                lines: Dict[Tuple[str, str], int], syms: Set[str], v: Verdict) -> None:
    """`_place_event`'s reading of one event into `v`."""
    drop = {id(r.tx) for r in ev.rows}
    total = sum(r.n or 0.0 for r in ev.rows)
    sides = {r.side for r in ev.rows if r.side}
    others = _other_splits(book, ev, syms, drop | evidence | book.made, lines)
    near = [o for o in others if abs(o.gap) <= SPLIT_DATE_WINDOW_DAYS]
    far_before = [o for o in others if o.gap > SPLIT_DATE_WINDOW_DAYS]
    far_after = [o for o in others if o.gap < -SPLIT_DATE_WINDOW_DAYS]
    # R5: another source's line of the event's ratio within the window is
    # this split: the count reads its pool as not split by it (what it
    # books: `_answer`); a line of another ratio is today's conflict, as
    # the books read it.
    base = drop | {id(o.tx) for o in near}
    units = book.units(syms, ev.day, drop=base)
    hand: Dict[str, _Other] = {}
    for o in near:
        u = sum(q for s, q in units.items() if book.pool_of(s) == o.pool)
        if abs(u) > 1e-9 and _same_ratio(float(o.tx.quantity),
                                         _ratio_of(ev, 1 if u > 0 else -1), u, len(ev.rows)):
            hand.setdefault(o.pool, o)
    answered = {p: o.where for p, o in hand.items()}
    if not answered:
        base = drop
        units = book.units(syms, ev.day, drop=base)
    pools = _pools(book, units)
    # What the rule books with no hand line beside it: a hand line of a
    # pool it would not split stands alone (`_answer`).
    bare = _pools(book, units)
    _classify(book, ev, bare)
    by_rule = {p.sym for p in _choose(bare, total, sides, ev.rows).pools}
    _classify(book, ev, pools, answered)
    far = [o for o in far_before if o.pool in pools and _same_ratio(
        float(o.tx.quantity), _ratio_of(ev),
        pools[o.pool].units / (float(o.tx.quantity) or 1.0), len(ev.rows))]
    choice, early = _choose(pools, total, sides, ev.rows), {}
    if far:
        if len(far) > _CAP_HAND:
            raise _Cap()
        # 8 to 60 days before: the count with each such line applied or not.
        fits = []
        for k in range(len(far) + 1):
            for undone in combinations(far, k):
                ps = _pools(book, book.units(syms, ev.day,
                                             drop=base | {id(o.tx) for o in undone}))
                _classify(book, ev, ps, {**answered, **{o.pool: o.where for o in undone}})
                c = _choose(ps, total, sides, ev.rows)
                if c.exact:
                    fits.append((undone, ps, c))
        if len(fits) != 1:
            _cannot(v, "R5 before", "the count fits " + (
                "no reading" if not fits else "more than one reading")
                + " of the hand line(s) of its ratio dated before it", pools, far, "far")
            return
        undone, pools, choice = fits[0]
        moved = [o for o in undone if _trades_between(book, o, ev.day)]
        if moved:
            # The line dates the split before trades of its pool the rows
            # date after it: which side of the split those trades are on
            # cannot be told.
            _cannot(v, "R5 before", "its pool trades between a hand line of its ratio dated "
                    "before it and the rows", pools, moved, "moved")
            return
        early = {o.pool: o for o in undone}
    choice = _weeks_apart(ev, pools, choice)
    if choice.provisional:
        _keep_provisional(book, ev, pools, v)
        return
    # The lines the split is of, or those that could hold its units: a
    # hand line of its ratio 8 to 60 days after one of them makes it one
    # the reading cannot tell (the same split dated late, or a second).
    late = _late(ev, far_after, {p.sym: p for p in choice.pools} if choice.pools
                 else _printed(pools, sides) if choice.kind in NAMED_REFUSALS
                 else {})
    if late:
        _cannot(v, "Q3", f"a hand SPLIT line of its ratio is dated 8 to "
                f"{OTHER_SPLIT_REACH_DAYS} days after it", pools, late, "late")
        return
    if not choice.pools:
        if choice.kind not in NAMED_REFUSALS:
            _as_the_base(ev, pools, v, choice.kind, choice.why, choice.settle, far_after)
            return
        _cannot(v, choice.kind, choice.why, pools)
        return
    emits, why, kind = _ratios(ev, choice)
    if emits is None:
        if kind not in NAMED_REFUSALS:
            _as_the_base(ev, pools, v, kind, why, [], far_after)
            return
        _cannot(v, kind, why, pools)
        return
    _note_pools(v, pools)
    if not choice.exact and not choice.quiet:
        # The lines it is of hold other than the rows count.
        v.stated, v.held = total, sum(abs(p.units) for p in choice.pools)
    beside, alone, gone = _answer(ev, choice, emits, hand, early, by_rule, v)
    v.chosen = {p.sym: (float(f"{emits[p.sym].ratio:.12g}"), emits[p.sym].day.day)
                for p in choice.pools if p.sym in emits}
    _emit_split(book, ev, choice, emits, beside, alone, gone, v)


def _weeks_apart(ev: _Event, pools: Dict[str, _Pool], choice: _Choice) -> _Choice:
    """R3 finding no lines for a split whose other rows are 8 to 60 days
    from it (`_Event.apart`): the named line of its currency and count,
    else kept as the parse booked it (gap A; TJ-5947)."""
    if choice.pools or not ev.apart or choice.kind not in ("R3 no set", "R3 several sets"):
        return choice
    named = [p for p in pools.values() if p.cls == "K"]
    own = _match_rows(ev.rows, named, own_currency=True)
    if own is not None:
        return _Choice([p for p in named if p.sym in own], True)
    return _Choice([], False, kind="gap A", settle=sorted(p.sym for p in named),
                   why=choice.why + "; a split row of its name is dated 8 to "
                   f"{OTHER_SPLIT_REACH_DAYS} days from it")


def _late(ev: _Event, far_after: Sequence[_Other], pools: Dict[str, _Pool]) -> List[_Other]:
    """Another source's lines of the event's ratio 8 to 60 days after it on
    one of `pools` (R5)."""
    return [o for o in far_after if o.pool in pools and _same_ratio(
        float(o.tx.quantity), _ratio_of(ev), pools[o.pool].units, len(ev.rows))]


def _printed(pools: Dict[str, _Pool], sides: Set[str]) -> Dict[str, _Pool]:
    """The pools of a case the reading cannot tell that a hand line
    after it is read against: those that could hold the rows' units."""
    return {p.sym: p for p in _could_hold(pools, sides)[1]}


def _trades_between(book: _Book, o: _Other, day: str) -> List[Any]:
    """The rows moving units of `o`'s pool from the hand line's day to the
    event's (lib/positions_check's quantity rows)."""
    from taxjson.lib.positions_check import _QTY_ACTIONS
    start = str(o.tx.date or "")[:10]
    return [t for t in book.rows
            if t.action in _QTY_ACTIONS and abs(float(t.quantity or 0.0)) > 1e-12
            and book.pool_of(str(t.symbol or "")) == o.pool
            and start <= str(t.date or "")[:10] < day]


def _answer(ev: _Event, choice: _Choice, emits: Dict[str, _Emit], hand: Dict[str, _Other],
            early: Dict[str, _Other], by_rule: Set[str],
            v: Verdict) -> Tuple[Dict[str, str], Set[str], Set[int]]:
    """What a pool another source's line answers books (R5): of a ratio
    CA-CORP-12 reads as the rows' (`split_ratios_close`), a line within the
    window on a pool the rule splits without it (`by_rule`) takes the
    broker's row beside it on its line (`beside`: applied once, at the
    broker's ratio where the line rounds it); on any other pool it stands
    alone (`alone`: the person's line names a line the rule would not, and
    nothing more is booked there), and one 8 to 60 days before answers
    alone too. A line whose ratio gives another count than the rows
    deliver (the rows keep whole shares, the fraction paid in cash) is left
    out (`gone`), the pool taking the broker's count. Each line met is in
    `v.hand`."""
    from taxjson.lib.corporate_timeline import split_ratios_close
    beside: Dict[str, str] = {}
    alone: Set[str] = set()
    gone: Set[int] = set()
    for p in choice.pools:
        o, e = hand.get(p.sym) or early.get(p.sym), emits.get(p.sym)
        if not p.answered or o is None or e is None:
            continue
        line, rows = float(o.tx.quantity), float(f"{e.ratio:.12g}")
        if split_ratios_close(line, rows) and p.sym in hand and p.sym in by_rule:
            beside[p.sym] = str(o.tx.symbol)
            v.hand.append(_seen(o, "near"))
        elif split_ratios_close(line, rows) and p.sym in hand:
            alone.add(p.sym)
            v.hand.append(_seen(o, "alone"))
        elif split_ratios_close(line, rows):
            alone.add(p.sym)
            v.hand.append(_seen(o, "far"))
        else:
            gone.add(id(o.tx))
            v.hand.append(_seen(o, "gone"))
    return beside, alone, gone


def _keep_provisional(book: _Book, ev: _Event, pools: Dict[str, _Pool], v: Verdict) -> None:
    """A split no line of whose root may be its security (`_could_hold`):
    the rows as the parse booked them where no line holds units, or where
    each books on a line holding units under another company's name (a
    company renamed: the parse's line, as before; where it holds other
    than the rows count, both counts recorded). A row on a line holding
    nothing while such a line holds units is a case it cannot settle
    (`_as_the_base`, "empty line")."""
    held = {p.sym: p for p in pools.values()}
    at = {book.pool_of(str(r.tx.symbol or "")) for r in ev.rows}
    if held and not at <= set(held):
        empty = ", ".join(sorted(at - set(held)))
        _as_the_base(ev, pools, v, "empty line",
                     f"it books on {empty}, which holds nothing, and "
                     "only lines the exports name for another company hold units",
                     sorted(held), ())
        return
    v.outcome = AS_BOOKED
    _note_pools(v, pools)
    mine = [held[a] for a in sorted(at) if a in held]
    total = sum(r.n or 0.0 for r in ev.rows)
    if mine and not _eq(sum(abs(p.units) for p in mine), total):
        v.stated, v.held = total, sum(abs(p.units) for p in mine)


def _as_the_base(ev: _Event, pools: Dict[str, _Pool], v: Verdict, kind: str,
                 why: str, settle: Sequence[str], far_after: Sequence[_Other] = ()) -> None:
    """A split the rule cannot settle outside the named refusals
    (`NAMED_REFUSALS`; `kind`, its case in `AS_THE_BASE`): its rows where
    the parse put them, the other reading's lines recorded (`settle`, the
    pools that hold units of them) and a hand line of its ratio 8 to 60
    days after one of them (`late`)."""
    v.outcome, v.kind, v.why = AS_BOOKED, kind, why
    _note_pools(v, pools)
    other = {s: pools[s] for s in settle if s in pools}
    v.settle = sorted(other)
    v.hand += [_seen(o, "late") for o in (_late(ev, far_after, other) if other else [])]
    if kind == "missing":
        v.stated = sum(r.n or 0.0 for r in ev.rows)
        v.held = sum(abs(p.units) for p in pools.values() if p.cls != "X")


def _emit_split(book: _Book, ev: _Event, choice: _Choice, emits: Dict[str, _Emit],
                beside: Optional[Dict[str, str]] = None, alone: Optional[Set[str]] = None,
                gone: Optional[Set[int]] = None, v: Optional[Verdict] = None) -> None:
    """R8: one SPLIT row per chosen pool no other source answers (each line
    of it holding units, where the books keep the pool's lines apart), its
    day the row's whose count matched it or the event's first, traced to
    a broker row of the event (its source and line); the event's other
    rows go. A row left on its own line at its own ratio and day is kept
    as it is; a broker row written on more than one line keeps its id on
    one (its own line, else the first) and each other copy takes an id of
    its own.
    What another source's line answers (`_answer`): `beside`, the pools
    whose broker row goes on that line's symbol, where the two are one
    split as CA-CORP-12 reads copies; `alone`, the pools the line answers
    alone; `gone`, the lines left out of the copy (the pool takes the
    broker's count). `v`: the Verdict whose `plan` it records."""
    beside, alone, gone = beside or {}, alone or set(), gone or set()
    mine = {id(r.tx) for r in ev.rows} | gone
    plan: List[Tuple[str, _Emit]] = []
    for p in choice.pools:
        e = emits.get(p.sym)
        if e is None or p.sym in alone:
            continue
        on = ([beside[p.sym]] if p.sym in beside
              else sorted(q for q, u in p.lines.items() if abs(u) > 1e-9) or [p.sym])
        plan += [(s, e) for s in on]
    keeper: Dict[int, str] = {}
    for s, e in plan:
        if str(e.row.tx.symbol) == s:
            keeper.setdefault(id(e.row.tx), s)
    for s, e in plan:
        keeper.setdefault(id(e.row.tx), s)
    made: List[Any] = []
    for s, e in plan:
        t, d = e.row.tx, e.day.tx
        ratio = float(f"{e.ratio:.12g}")
        own = keeper[id(t)] == s
        if (own and str(t.symbol) == s and t.date == d.date
                and float(t.quantity) == ratio and not t.symbol_new):
            c = t
        else:
            c = _moved(t, s, fresh_id=False)
            c.quantity = ratio
            c.date, c.time, c.date_settle = d.date, d.time, d.date_settle or d.date
            if not own:
                c.id = c.compute_id()
            book.made.add(id(c))
        made.append(c)
        if v is not None:
            v.plan.append((s, ratio, str(d.date or ""), e.row.key, own))
    first = next((k for k, t in enumerate(book.rows) if id(t) in mine - gone), len(book.rows))
    rest = [t for t in book.rows if id(t) not in mine]
    keep = sum(1 for t in book.rows[:first] if id(t) not in mine)
    book.rows[:] = rest[:keep] + made + rest[keep:]
