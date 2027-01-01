"""The other reading of a project's split rows, said beside the books (CA-CORP-12 /
US-CORP-13; backlog TJ-6145, TJ-6162, TJ-6163, TJ-6305, TJ-6310, TJ-6311, TJ-6124).

Each broker reports a split its own way: on its own date, at its own ratio (the
shares it delivered over the shares held), under the ticker its export uses that
day. The books group the rows as they always have (corporate_timeline
`split_events_across_books`: copies at one ratio within the week are one split, a
row at another ratio or more than a week later another), and no figure here
moves. `analyze` reads the same book files the pass across accounts read, groups
the rows a second time by the identity of lib/split_identity (each account at the
ratio its own row delivered, a copy up to LATE_COPY_DAYS late, the ticker changes
followed), walks each account's units under both, and returns a finding for each
security whose units differ: the rows, what each reading books, and the statement
fact that settles it. No line to write is offered: each finding ends sending the
person to the broker's statement. It is read-only: the rows are its own copies of
the files (dicts), the units an opening at an unknown cost holds read from the
pass's missing-history log (`openings`), and a fault in it is the caller's one
Warning that the check could not run (pipeline/stages `_say_split_readings`).

What is said: a taxable account's units that differ where the books hold more
splits than the other reading reads (`MORE`: two accounts' rows at two ratios, a
copy 8 to 31 days late, copies either side of a ticker change), the same count
made of other rows (`OTHER`), and two splits the identity cannot tell from one
(`UNCLEAR`, its Z1 / Z2 rows: booked as two, as the books book them, the one
split they may be said). Not said: where the books hold fewer splits than the
other reading (one ratio within the week read as one split, with the books' own
note; provisional: owner question, TJ-6356), an account counted at another account's
ratio (a lend: both readings book it alike; provisional: owner question, TJ-6356). A
difference in a registered or affiliated account's units only is a finding of
`tjs run --details` and `--json` alone (provisional: owner question, TJ-6356).

The self-check: the walk under the books' reading must give the units the pass
recorded (Canada: the pool's, US: each taxable account's); where it does not, the
check's picture of the run is not the run's and it claims nothing of the other
reading: one line says the security was not compared (`NOT_COMPARED`), with
`--details` and in the advisory alone.

The findings, the pass's pool gaps (pipeline/stages `_blend_gap_items`) and the
hash of every file the check read are written to work/split_readings.state
(`state_text`) where a pass has one of them or the check could not run
(`worth_keeping`; a project with nothing to say gains no byte), which
`read_state` reads back only while every one of those files holds the bytes it
read and a completed run vouched for the state (lib/records `vouched`): the
readiness advisories (lib/readiness `other_reading_advisories`) and the run's
closing line read it."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from taxjson.lib import split_identity as SI
from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS, account_tie,
                                            normalize_symbol_new, split_events_across_books,
                                            split_ratios_close)
from taxjson.model import money as M
from taxjson.rules import ids as R

STATE = "split_readings.state"
FORMAT = "split-readings/1"
# The findings the run's default console shows one line each; the rest counted.
SHOWN = 3
# Units that differ by more than this many, and this part of the units, differ:
# the pool-gap warning's own absolute tolerance, and five times the ratio
# tolerance under which the books read two copies as one split.
TOL_ABS, TOL_REL = 1e-4, 5e-6
# The self-check: the walk's units against the pass's, this part of them.
SELF_CHECK_REL = 1e-3
# The shapes.
MORE, OTHER, UNCLEAR, NOT_COMPARED = "more-splits", "other-rows", "cannot-tell", "not-compared"
SAID = (MORE, OTHER, UNCLEAR)
RULES = {False: R.CA_CORP_12, True: R.US_CORP_13}
# The `Booked (...)` clause of each reading of the rows, fixed words.
WHY_RATIO = "a row at another ratio is another split"
WHY_LATE = f"a row more than {SPLIT_DATE_WINDOW_DAYS} days after is another split"
WHY_TICKER = "a row after a ticker change is another split"
WHY_ROWS = f"rows at one ratio within {SPLIT_DATE_WINDOW_DAYS} days are one split"
LIMITS = "docs/limits.md, Splits"
# Where each finding sends the person: the statement, never a line to write.
CHECK = ("Check the broker's statement for the units after each split; no line is "
         "offered for it (" + LIMITS + ").")
RUN_DETAILS = "tjs run --details"
FIX = ("check the broker's statement for the units after each split (each account's "
       "shares at the close of {on}); no line is offered for it (" + LIMITS + ")")
NOT_RUN_FIX = "tjs run"
NOT_COMPARED_FIX = "nothing of the other reading is claimed"
# The default view's line where the check could not run, the first that fits
# the width (the fault itself: --details).
NOT_RUN_SHORT = ("the split-reading check could not run; the books are as computed — tjs splits",
                 "the split-reading check could not run — tjs splits")
POOL_GAP_FIX = ("tjs splits ACCOUNT and tjs sanity: check each account's splits and "
                "holdings of it against the broker's")


# ---------------------------------------------------------------- reading the books

def _doc(path: Optional[Path]) -> Dict[str, Any]:
    """A work/ file as the views read it (json_input `read_work_doc`: a
    damaged one is refused, which is the check's fault: it does not run);
    {} for none."""
    from taxjson.lib.json_input import read_work_doc
    if path is None or not Path(path).is_file():
        return {}
    return read_work_doc(Path(path))


def _rows(path: Optional[Path]) -> List[Dict[str, Any]]:
    """The rows of a book file, as dicts of the check's own; [] for none."""
    return [dict(r) for r in (_doc(path).get("transactions") or [])]


def _inventory(path: Path) -> List[Dict[str, Any]]:
    return list(_doc(path).get("inventory") or [])


def openings(path: Path) -> List[Tuple[str, str, str, float]]:
    """(account, ticker, day, units) of each opening at an unknown cost the
    pass booked (its gains file's `missing_history_log`, the entries it
    inserted: lib/missing_history), which the books' rows do not carry: an
    OPENING ... cost=unknown line's units, held from its day, before that
    day's split (the engine's order)."""
    out = []
    for e in _doc(path).get("missing_history_log") or []:
        if not isinstance(e, dict) or not e.get("inserted"):
            continue
        try:
            q = float(e.get("opening_qty") or 0.0)
        except (TypeError, ValueError):
            continue
        sym = str(e.get("anchor_symbol") or e.get("symbol") or "")
        day = str(e.get("anchor_date") or "")[:10]
        if q and sym and day:
            out.append((str(e.get("account") or ""), sym, day, q))
    return out


@dataclass
class _Booked:
    """One split as the books apply it (`split_events_across_books`): its day
    (the copy it is applied on), the kept copy's ratio, its copies, and whether
    a taxable copy is among them (Canada's taxable pool is scaled by those
    only, CA-CORP-12; every account by every split in the US, US-CORP-13)."""
    sec: str
    day: str
    ratio: float
    symbol: str
    copies: List[Any]
    taxable: bool


def _day(t: Any) -> str:
    return str((t.get("date") if isinstance(t, dict) else getattr(t, "date", "")) or "")[:10]


def _ratio(t: Any) -> float:
    try:
        return float((t.get("quantity") if isinstance(t, dict) else getattr(t, "quantity", 0)) or 0)
    except (TypeError, ValueError):
        return 0.0


def booked_events(books: Sequence[List[Any]], b: SI.Books) -> List[_Booked]:
    """The plain splits the books apply, by the books' own function (a
    rename or merger is walked alike by both readings: `Books.rename_at`)."""
    _drop, events = split_events_across_books(books, note=False)
    taxable = {id(t) for t in books[0]} if books else set()
    out = []
    for kept, copies, at in events:
        sym = str(kept.get("symbol") or "")
        if normalize_symbol_new(sym, kept.get("symbol_new")) or _ratio(kept) <= 0 or not _day(at):
            continue
        out.append(_Booked(sec=b.security(sym), day=_day(at), ratio=_ratio(kept), symbol=sym,
                           copies=list(copies), taxable=any(id(c) in taxable for c in copies)))
    return out


# ---------------------------------------------------------------- the walk

@dataclass
class _Walk:
    """An account's units of a security under one reading: before each of
    its trade rows and at the end (`points`), at the close of each day
    (`close`), and its first sale of more than it held (`oversold`: day,
    units over)."""
    points: List[float]
    close: List[Tuple[str, float]]
    oversold: Optional[Tuple[str, float]] = None

    def at_close(self, day: str) -> float:
        held = 0.0
        for d, u in self.close:
            if d > day:
                break
            held = u
        return held


def _tol(*xs: float) -> float:
    return max(TOL_ABS, TOL_REL * max(abs(x) for x in xs))


def walk(rows: List[Tuple[str, float]], renames: List[Tuple[str, Dict[str, float], float]],
         acct: str, sched: List[Tuple[str, float]],
         opens: Iterable[Tuple[str, float]] = ()) -> _Walk:
    """`acct`'s units by day, a day's scalings (its renames, the schedule's
    splits) before its trades, its openings at an unknown cost (`opens`)
    before both."""
    steps = [(d, 1, q) for d, q in rows] + [(d, -1, q) for d, q in opens]
    steps += [(d, 0, own.get(acct, first) or 1.0) for d, own, first in renames]
    steps += [(d, 0, r) for d, r in sched]
    held, points, close = 0.0, [], []
    over: Optional[Tuple[str, float]] = None
    for d, trade, q in sorted(steps, key=lambda s: (s[0], s[1])):
        if trade > 0:
            points.append(held)
            if q < 0 and over is None and held > -_tol(held) and held + q < -_tol(held):
                over = (d, -(held + q))
            held += q
        elif trade < 0:
            held += q
        else:
            held *= q
        if close and close[-1][0] == d:
            close[-1] = (d, held)
        else:
            close.append((d, held))
    points.append(held)
    return _Walk(points, close, over)


def _differs(a: _Walk, b: _Walk) -> bool:
    return any(abs(x - y) > _tol(x, y) for x, y in zip(a.points, b.points))


# ---------------------------------------------------------------- the two readings

def _units(x: float) -> str:
    """Units as the messages print them: to 4 places, no trailing zeros."""
    s = f"{float(x):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _ratio_text(r: float) -> str:
    s = f"{float(r):.6f}".rstrip("0").rstrip(".")
    return s or "0"


def _names(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


@dataclass
class Finding:
    """One security's other reading (`analyze`): its shape, the rule, whether a
    taxable account's units differ (else only a registered or affiliated
    account's: `taxable` False), the figures (`on` the day, each account's
    units as booked and on the other reading), and the texts the run and the
    readers print (`brief`: the default view's line without its figures,
    where the width has no room for them)."""
    symbol: str
    shape: str
    rule: str
    taxable: bool = True
    on: str = ""
    booked: Dict[str, float] = field(default_factory=dict)
    other: Dict[str, float] = field(default_factory=dict)
    head: str = ""
    details: List[str] = field(default_factory=list)
    short: str = ""
    brief: str = ""
    # How many of `details` are the figures (the rest: the check that settles it).
    facts: int = 0

    def record(self) -> Dict[str, Any]:
        return {"symbol": self.symbol, "shape": self.shape, "rule": self.rule,
                "taxable": self.taxable, "compared": self.shape != NOT_COMPARED,
                "on": self.on or None,
                "booked": {a: M.units(u, 6) for a, u in sorted(self.booked.items())} or None,
                "other": {a: M.units(u, 6) for a, u in sorted(self.other.items())} or None,
                "head": self.head, "details": list(self.details),
                "facts": self.facts, "short": self.short}


class _Readings:
    """Both readings of one set of books (taxable, registered, affiliated)."""

    def __init__(self, books: Sequence[List[Any]], us: bool,
                 opened: Iterable[Tuple[str, str, str, float]] = ()) -> None:
        self.books = [list(b) for b in books]
        self.us = us
        opened = list(opened)
        self.b = SI.Books(self.books, opened)
        self.booked = booked_events(self.books, self.b)
        self.other = SI.split_events(self.books, opened)

    def secs(self) -> List[str]:
        return sorted({e.sec for e in self.booked}
                      | {self.b.security(e.symbol) for e in self.other})

    def accounts(self, sec: str) -> List[str]:
        return sorted(a for (a, s) in self.b.units_rows if s == sec)

    def scales(self, e: _Booked, acct: str) -> bool:
        """Whether the books' split `e` scales `acct`'s units: every
        account's in the US; in Canada a registered or affiliated
        account's by every split, a taxable account's by one with a
        taxable copy (the taxable pool's)."""
        return self.us or self.b.book.get(acct, SI.TAXABLE) != SI.TAXABLE or e.taxable

    def walk(self, acct: str, sec: str, sched: List[Tuple[str, float]]) -> _Walk:
        opens = self.b.opening_rows.get((acct, sec), [])
        rows = [r for r in self.b.units_rows.get((acct, sec), [])
                if not any(r is o for o in opens)]
        return walk(rows, self.b.rename_at.get(sec, []), acct, sched, opens)


@dataclass
class _Part:
    """The rows one or both readings join into splits (an episode): the
    books' splits and the other reading's of them, and how they differ."""
    booked: List[_Booked]
    other: List[SI.SplitEvent]
    kind: str = ""


def _parts(booked: List[_Booked], other: List[SI.SplitEvent]) -> List[_Part]:
    """The episodes: the rows each reading joins, joined (union-find over the
    rows), each with its kind: MORE where the books hold more splits of them,
    'fewer' where fewer, OTHER where as many of other rows, 'day' or 'ratio'
    where the same rows are applied on another day or at another ratio
    (an account counted at a lent ratio), '' where both read them alike."""
    par: Dict[int, int] = {}

    def find(x: int) -> int:
        while par.setdefault(x, x) != x:
            x = par[x]
        return x
    for copies in [e.copies for e in booked] + [e.copies for e in other]:
        ids = [id(c) for c in copies]
        for i in ids[1:]:
            par[find(i)] = find(ids[0])
        if ids:
            find(ids[0])
    parts: Dict[int, _Part] = {}
    for e in booked:
        if e.copies:
            parts.setdefault(find(id(e.copies[0])), _Part([], [])).booked.append(e)
    for o in other:
        if o.copies:
            parts.setdefault(find(id(o.copies[0])), _Part([], [])).other.append(o)
    out = list(parts.values())
    for p in out:
        bp = sorted(tuple(sorted(id(c) for c in e.copies)) for e in p.booked)
        op = sorted(tuple(sorted(id(c) for c in e.copies)) for e in p.other)
        if len(p.booked) > len(p.other):
            p.kind = MORE
        elif len(p.booked) < len(p.other):
            # (not said: the books' own note says it; provisional: owner
            # question, TJ-6356)
            p.kind = "fewer"
        elif bp != op:
            p.kind = OTHER
        else:
            by = {tuple(sorted(id(c) for c in e.copies)): e for e in p.booked}
            for o in p.other:
                e = by[tuple(sorted(id(c) for c in o.copies))]
                # (the same rows on another day, or an account counted at a
                # lent ratio: not said, both readings book it alike;
                # provisional: owner question, TJ-6356)
                if e.day != o.day:
                    p.kind = "day"
                elif any(not split_ratios_close(r, e.ratio)
                         for r in list(o.delivered.values()) + list(o.lent.values()) if r):
                    p.kind = p.kind or "ratio"
    return out


class _Security:
    """One security's comparison (`analyze`)."""

    def __init__(self, rd: _Readings, sec: str) -> None:
        self.rd, self.sec = rd, sec
        self.booked = [e for e in rd.booked if e.sec == sec]
        self.other = [e for e in rd.other if rd.b.security(e.symbol) == sec]
        self.accts = rd.accounts(sec)
        self.parts = _parts(self.booked, self.other)

    def taxable(self, acct: str) -> bool:
        return self.rd.b.book.get(acct, SI.TAXABLE) == SI.TAXABLE

    def booked_sched(self, acct: str, swap: Iterable[_Part] = (),
                     mods: Optional[Dict[str, Any]] = None) -> List[Tuple[str, float]]:
        """`acct`'s splits as the books apply them, the parts in `swap` as
        the other reading reads them; `mods` (the cannot-tell reading):
        {"drop": set of (id of a booked split, account or None for all),
        "add": [(account, day, ratio)]}."""
        swapped = {id(e) for p in swap for e in p.booked}
        out = [(e.day, e.ratio) for e in self.booked
               if id(e) not in swapped and self.rd.scales(e, acct)
               and not (mods and ((id(e), acct) in mods["drop"] or (id(e), None) in mods["drop"]))]
        for p in swap:
            for o in p.other:
                r = o.ratio_for(acct, registered_reaches=self.rd.us)
                if r:
                    out.append((o.day, r))
        for a, d, r in (mods or {}).get("add", ()):
            if a == acct:
                out.append((d, r))
        return out

    def walks(self, swap: Iterable[_Part] = (), mods: Optional[Dict[str, Any]] = None
              ) -> Tuple[Dict[str, _Walk], Dict[str, _Walk]]:
        swap = list(swap)
        booked = {a: self.rd.walk(a, self.sec, self.booked_sched(a)) for a in self.accts}
        other = {a: self.rd.walk(a, self.sec, self.booked_sched(a, swap, mods))
                 for a in self.accts}
        return booked, other

    def compare(self) -> Optional[Dict[str, Any]]:
        """The other reading of this security where it moves an account's
        units: its shape, the parts it reads otherwise, both walks and the
        accounts that differ; None where none does."""
        said = [p for p in self.parts if p.kind in (MORE, OTHER)]
        if said:
            booked, other = self.walks(said)
            diff = [a for a in self.accts if _differs(booked[a], other[a])]
            if any(self.taxable(a) for a in diff):
                return {"shape": MORE if any(p.kind == MORE for p in said) else OTHER,
                        "parts": said, "booked": booked, "other": other, "diff": diff}
        else:
            diff = []
        got = self.unclear()
        if got is not None:
            return got
        if diff:
            return {"shape": MORE if any(p.kind == MORE for p in said) else OTHER,
                    "parts": said, "booked": booked, "other": other, "diff": diff}
        return None

    def unclear(self) -> Optional[Dict[str, Any]]:
        """Two splits the identity cannot tell from one (its Z1 / Z2 rows),
        booked as two by both readings: the one split they may be, the
        account `b` of the later row at its own row's ratio on the first's
        day and not split again (no one is, where its row is the later
        split's only copy), where that moves a taxable account's units."""
        for e in self.other:
            if not e.unclear:
                continue
            _zone, i1, b = e.unclear
            first = self.rd.other[i1] if 0 <= i1 < len(self.rd.other) else None
            r2 = float(e.delivered.get(b) or 0)
            b1 = self._booked_of(first)
            b2 = self._booked_of(e)
            if first is None or not r2 or b1 is None or b2 is None or b1 is b2:
                continue
            drop = {(id(b1), b), (id(b2), b)}
            if len(e.delivered) == 1:
                drop.add((id(b2), None))
            mods = {"drop": drop, "add": [(b, b1.day, r2)]}
            booked, other = self.walks((), mods)
            diff = [a for a in self.accts if _differs(booked[a], other[a])]
            if any(self.taxable(a) for a in diff):
                part = _Part([b1, b2], [first, e], UNCLEAR)
                return {"shape": UNCLEAR, "parts": [part], "booked": booked, "other": other,
                        "diff": diff, "unclear": (first, e, b, r2)}
        return None

    def _booked_of(self, o: Optional[SI.SplitEvent]) -> Optional[_Booked]:
        if o is None:
            return None
        ids = {id(c) for c in o.copies}
        return next((e for e in self.booked if ids & {id(c) for c in e.copies}), None)

    def may_differ(self) -> bool:
        """Whether the readings book other splits of this security: rows
        they join otherwise (MORE, OTHER), or two splits the identity cannot
        tell from one; where they do not, no walk can tell them apart."""
        return (any(p.kind in (MORE, OTHER) for p in self.parts)
                or any(e.unclear for e in self.other))

    def self_check(self, recorded: Dict[str, float]) -> Optional[Tuple[str, float, float]]:
        """(account or '', the run's units, the walk's) where the walk under
        the books' reading does not give the taxable units the pass recorded
        (`recorded`: {'' : the pool's} in Canada, {account: its} in the US);
        None where it does."""
        booked = {a: self.rd.walk(a, self.sec, self.booked_sched(a)) for a in self.accts}
        tax = [a for a in self.accts if self.taxable(a)]
        if not tax:
            return None
        if not self.rd.us:
            mine = sum(booked[a].points[-1] for a in tax)
            got = recorded.get("", 0.0)
            if abs(got - mine) > SELF_CHECK_REL * max(1.0, abs(got)):
                return "", got, mine
            return None
        for a in tax:
            got = recorded.get(a, 0.0)
            mine = booked[a].points[-1]
            if abs(got - mine) > SELF_CHECK_REL * max(1.0, abs(got)):
                return a, got, mine
        return None


# ---------------------------------------------------------------- the texts

def _shown_symbol(b: SI.Books, sec: str, rows: List[Any]) -> str:
    """The security's ticker as the books last name it: the latest ticker
    change's new ticker, else the latest of `rows`' tickers."""
    last = None
    for t in b.renames:
        sym = str(t.get("symbol") or "")
        if b.security(sym) == sec and (last is None or _day(t) >= _day(last)):
            last = t
    if last is not None:
        return normalize_symbol_new(str(last.get("symbol") or ""), last.get("symbol_new")) or sec
    rows = sorted(rows, key=_day)
    return str(rows[-1].get("symbol") or sec) if rows else sec


def _rows_text(rows: List[Any], shown: str) -> str:
    by: Dict[str, List[str]] = {}
    for t in sorted(rows, key=lambda t: (_day(t), account_tie(t))):
        sym = str(t.get("symbol") or "")
        by.setdefault(_day(t), []).append(
            f"{account_tie(t)} x{_ratio_text(_ratio(t))}" + (f", as {sym}" if sym != shown else ""))
    return _names([f"{d} ({', '.join(v)})" for d, v in by.items()])


def _why(parts: List[_Part]) -> str:
    """The `Booked (...)` clause: why the books read the rows as they do."""
    if any(p.kind == OTHER for p in parts) and not any(p.kind in (MORE, UNCLEAR) for p in parts):
        return WHY_ROWS
    rows = [c for p in parts for e in p.booked for c in e.copies]
    if len({str(c.get("symbol") or "") for c in rows}) > 1:
        return WHY_TICKER
    ratios = [_ratio(c) for c in rows]
    if any(not split_ratios_close(r, ratios[0]) for r in ratios):
        return WHY_RATIO
    return WHY_LATE


def _other_how(got: Dict[str, Any], mine: List[SI.SplitEvent]) -> str:
    """The other reading's parenthesis: how many splits (`mine`, those that
    scale the accounts it names), on which day, and which account's row is
    read at its own ratio or late."""
    if got["shape"] == UNCLEAR:
        first, _e, b, _r2 = got["unclear"]
        return f"1 split on {first.day}, {b} at its own row's ratio, booked late"
    own = any(any(not split_ratios_close(r, next(iter(o.delivered.values())))
                  for r in o.delivered.values()) for o in mine)
    late = sorted({a for o in mine for a in o.late})
    n = len(mine)
    bits = [_plural(n, "split", "splits") + (f" on {mine[0].day}" if n == 1 and late else "")]
    if own:
        bits.append("each account at its own row's ratio")
    if late:
        bits.append(f"{_names([a + chr(39) + 's' for a in late])} row booked late")
    return ", ".join(bits)


def _groups(events: List[Any]) -> str:
    out = []
    for e in sorted(events, key=lambda e: e.day):
        accts = sorted({account_tie(c) for c in e.copies})
        out.append(f"{e.day} ({', '.join(accts)})")
    return _names(out)


def _figures(units: Dict[str, float]) -> str:
    return ", ".join(f"{a} {_units(u)}" for a, u in sorted(units.items()))


def _oversold(got: Dict[str, Any], accts: List[str]) -> List[str]:
    out = []
    for a in accts:
        ob, oo = got["booked"][a].oversold, got["other"][a].oversold
        if ob and not oo:
            out.append(f"As booked, {a} sells {_units(ob[1])} more than it holds on {ob[0]}.")
        elif oo and not ob:
            out.append(f"On the other reading {a} would sell {_units(oo[1])} more than it holds "
                       f"on {oo[0]}: the rows speak against it.")
    return out


def _counts(sec_: _Security, got: Dict[str, Any], accts: List[str]
            ) -> Tuple[int, List[SI.SplitEvent]]:
    """(how many of the books' splits, the other reading's splits) of the
    episode that scale the units of `accts`, the accounts the finding
    names: a split only a registered account reports is not one of a
    taxable account's in Canada (`_Readings.scales`), nor on the other
    reading (`ratio_for`; TJ-6145)."""
    rd = sec_.rd
    nb = sum(1 for p in got["parts"] for e in p.booked if any(rd.scales(e, a) for a in accts))
    return nb, [o for p in got["parts"] for o in p.other
                if any(o.ratio_for(a, registered_reaches=rd.us) for a in accts)]


def finding(sec_: _Security, got: Dict[str, Any]) -> Finding:
    """The finding of a comparison (`_Security.compare`), its texts: the
    counts are those of the splits that scale the units it prints."""
    rd, parts = sec_.rd, got["parts"]
    rule = RULES[rd.us]
    rows = list({id(c): c for p in parts for e in p.booked for c in e.copies}.values())
    rows += [c for p in parts for o in p.other for c in o.copies
             if id(c) not in {id(r) for r in rows}]
    shown = _shown_symbol(rd.b, sec_.sec, rows)
    taxable = any(sec_.taxable(a) for a in got["diff"])
    accts = [a for a in got["diff"] if sec_.taxable(a) == taxable]
    on = max(_day(c) for c in rows)
    booked, other = got["booked"], got["other"]
    if all(abs(booked[a].at_close(on) - other[a].at_close(on))
           <= _tol(booked[a].at_close(on), other[a].at_close(on)) for a in accts):
        days = sorted({d for a in accts for d, _u in booked[a].close + other[a].close})
        on = next((d for d in [x for x in days if x > on] + [x for x in days if x < on]
                   if any(abs(booked[a].at_close(d) - other[a].at_close(d))
                          > _tol(booked[a].at_close(d), other[a].at_close(d)) for a in accts)),
                  on)
    b_units = {a: booked[a].at_close(on) for a in accts}
    o_units = {a: other[a].at_close(on) for a in accts}
    nb, mine = _counts(sec_, got, accts)
    shape = got["shape"]
    no = 1 if shape == UNCLEAR else len(mine)
    # (as many splits of the accounts named, of other rows or at other ratios)
    alike = shape == OTHER or nb == no
    may = f"{_plural(no, 'split', 'splits')} of other rows" if alike else f"{no}"
    head = (f"{shown}: split rows of {_rows_text(rows, shown)}: booked as "
            f"{_plural(nb, 'split', 'splits')}, may be {may}")
    why = _why(parts)
    if shape == OTHER:
        booked_line = (f"Booked ({rule}: {why}): {_groups([e for p in parts for e in p.booked])}: "
                       f"{_figures(b_units)} at the close of {on}.")
        other_line = (f"The other reading: {_groups([o for p in parts for o in p.other])}: "
                      f"{_figures(o_units)}.")
    else:
        booked_line = f"Booked ({rule}: {why}): {_figures(b_units)} at the close of {on}."
        other_line = f"The other reading ({_other_how(got, mine)}): {_figures(o_units)}."
    details = [booked_line, other_line] + _oversold(got, accts)
    facts = len(details)
    if not taxable:
        loss = "wash-sale" if rd.us else "superficial-loss"
        wrong = f"a {loss} count of {shown} that reads {_names(accts)}'s shares is wrong"
    else:
        wrong = f"the figures filed for {shown} are wrong"
    details.append(f"If the statements show the second figures at the close of {on}, "
                   f"{wrong}. {CHECK}")
    tb, to = sum(b_units.values()), sum(o_units.values())
    may = _plural(no, "other split", "other splits") if alike else f"{no}"
    if_ = "if so" if alike else f"if {no}"
    lead = f"{shown}: booked as {_plural(nb, 'split', 'splits')}, may be {may}"
    short = f"{lead}: {_units(tb)} units held, {_units(to)} {if_} — {RUN_DETAILS}"
    return Finding(symbol=shown, shape=shape, rule=rule, taxable=taxable, on=on,
                   booked=b_units, other=o_units, head=head, details=details, short=short,
                   brief=f"{lead} — {RUN_DETAILS}", facts=facts)


def not_compared(rd: _Readings, sec: str, bad: Tuple[str, float, float]) -> Finding:
    acct, got, mine = bad
    rows = [c for e in rd.booked if e.sec == sec for c in e.copies]
    shown = _shown_symbol(rd.b, sec, rows)
    who = f"{acct}: " if acct else ""
    head = (f"{shown}: splits not compared with the other reading ({who}run holds "
            f"{_units(got)}, check counts {_units(mine)}) — tjs splits")
    return Finding(symbol=shown, shape=NOT_COMPARED, rule=RULES[rd.us], head=head, short=head)


def more_text(n: int) -> str:
    """The line for the findings past the SHOWN first."""
    whose = "security's" if n == 1 else "securities'"
    return f"{n} more {whose} splits booked on one of two readings — {RUN_DETAILS}"


def not_run_text(e: BaseException) -> str:
    return (f"the split-reading check could not run ({type(e).__name__}: {e}); the books "
            f"are as computed — tjs splits")


# ---------------------------------------------------------------- the check

def recorded_units(work: Path, tag: str, members: Iterable[str], b: SI.Books,
                   us: bool) -> Dict[str, Dict[str, float]]:
    """{security: {'' or account: units}}: what the pass across accounts
    recorded at the end of the books (Canada: the pool's, the inventory rows
    of work/.<tag>_gains_wash.json that name no account; US: each account's
    work/<account>_gains_wash.json)."""
    out: Dict[str, Dict[str, float]] = {}

    def add(rows: List[Dict[str, Any]], key: str) -> None:
        for r in rows:
            sec = b.security(str(r.get("symbol") or ""))
            out.setdefault(sec, {})
            out[sec][key] = out[sec].get(key, 0.0) + float(r.get("qty") or 0.0)
    if not us:
        add([r for r in _inventory(work / f".{tag}_gains_wash.json") if not r.get("account")], "")
    else:
        for a in members:
            add(_inventory(work / f"{a}_gains_wash.json"), a)
    return out


def inputs_of(work: Path, tag: str, members: Iterable[str],
              sheltered: Optional[Path]) -> List[Path]:
    """The files the check reads (its state records their hashes)."""
    paths = [work / f".{tag}_base.json", work / f".{tag}_gains_wash.json"]
    if sheltered is not None:
        paths.append(Path(sheltered))
    for a in sorted(members):
        paths += [work / f"{a}_base.json", work / f"{a}_gains_wash.json"]
    return paths


def analyze(work: Path, tag: str, members: Sequence[str], sheltered: Optional[Path],
            us: bool) -> List[Finding]:
    """The findings of the pass across accounts `tag` (its taxable book, the
    registered book it was given), one per security, sorted: the said ones
    (SAID; `taxable` False for a registered account's units only), then the
    securities not compared."""
    books: List[List[Any]] = [_rows(work / f".{tag}_base.json"), _rows(sheltered), []]
    rd = _Readings(books, us, openings(work / f".{tag}_gains_wash.json"))
    rec = recorded_units(work, tag, members, rd.b, us)
    out: List[Finding] = []
    for sec in rd.secs():
        s = _Security(rd, sec)
        if not s.accts:
            continue
        bad = s.self_check(rec.get(sec, {}))
        if bad is not None:
            # (where both readings book the same splits there is nothing to
            # compare: the check's walk not giving the run's units, a day's
            # copies at two clock times say, claims nothing either way)
            if s.may_differ():
                out.append(not_compared(rd, sec, bad))
            continue
        got = s.compare()
        if got is None:
            continue
        out.append(finding(s, got))
    order = {MORE: 0, OTHER: 0, UNCLEAR: 0, NOT_COMPARED: 1}
    return sorted(out, key=lambda f: (order[f.shape], not f.taxable, f.symbol))


# ---------------------------------------------------------------- the state

def state_doc(passes: Dict[str, Dict[str, Any]], us: bool,
              inputs: Dict[str, Optional[str]]) -> Dict[str, Any]:
    return {"format": FORMAT, "country": "usa" if us else "canada", "inputs": inputs,
            "passes": passes}


def pass_doc(found: Optional[List[Finding]], why: Optional[str],
             gaps: Iterable[Tuple[str, str]]) -> Dict[str, Any]:
    """One pass's part of the state: `checked` False with `why` where the
    check could not run; the findings; the pool gaps the pass's own
    warning says (symbol, its text)."""
    return {"checked": found is not None, "why": why,
            "readings": [f.record() for f in found or []],
            "pool_gaps": [{"symbol": s, "text": t} for s, t in gaps]}


def worth_keeping(passes: Dict[str, Dict[str, Any]]) -> bool:
    """Whether a pass of the state has something to carry to the readers:
    a finding, a pool gap, or a check that could not run. A state of none
    is never written: a project with nothing to say gains no byte (its
    readers' answer for no state is the same)."""
    return any(isinstance(ps, dict) and (ps.get("readings") or ps.get("pool_gaps")
                                          or not ps.get("checked"))
               for ps in passes.values())


def state_text(doc: Dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def file_hashes(paths: Iterable[Path], root: Path) -> Dict[str, Optional[str]]:
    """{each path relative to the project `root`: the sha256 of its bytes,
    None for none}."""
    from taxjson.lib.records import sha256_file
    top = Path(os.path.abspath(root))
    out: Dict[str, Optional[str]] = {}
    for p in paths:
        q = Path(os.path.abspath(p))
        try:
            name = q.relative_to(top).as_posix()
        except ValueError:
            name = str(q)
        out[name] = sha256_file(q)
    return out


def drop_state(work: Path) -> None:
    """Remove work/split_readings.state and its record: a full run that
    does not run the pass across accounts leaves none (pipeline/run
    `_run_reports`), nor one the check could not write: a file of yours
    there is moved to work/kept/ (lib/records `remove_written`, TJ-6353). A
    folder that cannot be moved is left; never a refusal."""
    from taxjson.lib.records import remove_written
    try:
        remove_written(Path(work) / STATE)
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change the run; read_state reads no
        # state its record does not vouch for)
        pass


def read_state(work: Path) -> Optional[Dict[str, Any]]:
    """The state a completed run wrote (lib/records `vouched`), while every
    file it read holds the bytes it read; None for none (a project last run
    by an older taxjson, a run that stopped after writing it, books rebuilt
    since by `tjs run --account`): its readers then say nothing, and so
    for a state it cannot read, whatever the fault."""
    try:
        return _read_state(Path(work))
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change a command: what it cannot
        # read is no state)
        return None


def _read_state(work: Path) -> Optional[Dict[str, Any]]:
    from taxjson.lib import records as RC
    p = work / STATE
    if RC.vouched(p, completed=True) != RC.OK:
        return None
    doc = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        return None
    root = work.parent
    inputs = doc.get("inputs")
    if not isinstance(inputs, dict) or not isinstance(doc.get("passes"), dict):
        return None
    for name, digest in inputs.items():
        if RC.sha256_file(Path(name) if Path(name).is_absolute() else root / name) != digest:
            return None
    return doc


def _readings(doc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for ps in (doc or {}).get("passes", {}).values() if isinstance(ps, dict)
            for r in ps.get("readings") or [] if isinstance(r, dict)]


def said(doc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The findings a person is told of: a taxable account's units, compared."""
    return [r for r in _readings(doc) if r.get("taxable") and r.get("compared")]


def summary_items(doc: Optional[Dict[str, Any]]) -> Optional[List[Dict[str, str]]]:
    """reports/run_summary.json's `split_readings`: [{"symbol", "text"}] of
    the said findings, [] for none (or no state), None where the check could
    not run."""
    if doc is None:
        return []
    if any(isinstance(ps, dict) and not ps.get("checked") for ps in doc["passes"].values()):
        return None
    return [{"symbol": str(r.get("symbol")), "text": str(r.get("head"))} for r in said(doc)]


def summary_of(work: Path) -> Optional[List[Dict[str, str]]]:
    """`summary_items` of the run's state (`read_state`: none that cannot
    be read); None (the check could not run) for a fault: the closing
    summary never stops for it."""
    try:
        return summary_items(read_state(work))
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change the run)
        return None


def closing_items(items: Optional[List[Dict[str, str]]], details: bool
                  ) -> List[Tuple[str, str]]:
    """The run's closing block's (label, text): one line counting the
    securities, said only where it fits on one line and in the text lines
    the books' own leave (lib/first_run `_readings_fit`); `--details`: each
    finding's headline, after the books' own. None for items it cannot read (a run_summary.json
    of another hand)."""
    try:
        return _closing_items(items, details)
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change a command)
        return []


def _closing_items(items: Optional[List[Dict[str, str]]], details: bool
                   ) -> List[Tuple[str, str]]:
    if not items:
        return []
    if details:
        return [("Warning", str(i["text"])) for i in items]
    syms = [i["symbol"] for i in items]
    shown = ", ".join(syms[:2]) + (f", {len(syms) - 2} more" if len(syms) > 2 else "")
    return [("Warning", f"splits of {_plural(len(syms), 'security', 'securities')} booked on "
                        f"one of two readings ({shown}) — {RUN_DETAILS}")]


def advisories(doc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The readiness advisories of the state (lib/readiness `build`'s
    `other`): a `split-reading` entry per finding (a registered account's
    too: `taxable` False), one where the check could not run, and a
    `pool-gap` entry per gap the pass across accounts said; none from a
    state it cannot read."""
    try:
        return _advisories(doc)
    except Exception:                               # noqa: BLE001
        # (the check must never stop or change a command)
        return []


def _advisories(doc: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if doc is None:
        return out
    for _tag, ps in sorted(doc["passes"].items()):
        if not isinstance(ps, dict):
            continue
        if not ps.get("checked"):
            out.append({"kind": "split-reading",
                        "detail": f"the split-reading check could not run ({ps.get('why')})",
                        "fix": NOT_RUN_FIX})
        for r in ps.get("readings") or []:
            if not isinstance(r, dict):
                continue
            n = r.get("facts") if isinstance(r.get("facts"), int) else 0
            facts = [str(f) for f in list(r.get("details") or [])[:n]]
            detail = str(r.get("head")) + "".join(". " + f.rstrip(".") for f in facts)
            fix = FIX.format(on=r.get("on")) if r.get("compared") else NOT_COMPARED_FIX
            out.append({"kind": "split-reading", "rule": r.get("rule"), "symbol": r.get("symbol"),
                        "detail": detail, "fix": fix, "on": r.get("on"),
                        "taxable": bool(r.get("taxable")), "compared": bool(r.get("compared")),
                        "booked": r.get("booked"), "other": r.get("other")})
        for g in ps.get("pool_gaps") or []:
            if isinstance(g, dict):
                out.append({"kind": "pool-gap", "symbol": g.get("symbol"),
                            "detail": g.get("text"), "fix": POOL_GAP_FIX})
    return out
