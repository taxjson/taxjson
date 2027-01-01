"""Questrade's share exchanges (backlog TJ-6644): an issuer's shares replaced
by a new company's under a new ticker (a merger, a plan of arrangement), which
the export posts as `MGR` rows of units and no cash, the old shares out and the
new ones in. `plan_exchanges` pairs the rows of ALL of an account's exports
into exchanges, or refuses them with the reason. It is the one reading of
them, held by the account's context (lib/brokerages/questrade
`_plan_qt_positions`): the parser leaves the rows of an exchange to the
corporate-action stage and says each refused one UNBOOKED, the stage books the
exchanges (lib/corp_actions `_qt_exchange_events`), and the position plan
counts them. So no row is dropped by both, and none is booked by both.

One shape alone has been seen (one removal, one receipt, one day, "@ 1:1"), so
what a row does not state is refused, never guessed."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from taxjson.lib.brokerages.base import (DESC_NUMBER_RE, BrokerageParseError,
                                         desc_number, row_key_parts, unbooked_text)
from taxjson.lib.stage_msg import emit_line

# The two sides of one exchange are posted at most this many days apart (as
# RBC's: lib/corp_actions `pair_rbc_reorganizations`).
WINDOW_DAYS = 7
# Why a row whose Symbol names no security is no leg (`MgrRow.why`).
NO_SYMBOL = "its Symbol names no security"
_EPS = 1e-9
# Each row of an exchange: what it moves, and its key in each export that
# holds it (corp_actions `CorporateAction.exchange_rows`).
ExchangeRows = Sequence[Tuple[str, Tuple[str, ...]]]
# "@ 1:1", "1 FOR 10", "1 NEW = 2 OLD": which number is the new shares' is the
# quantities' to say.
_RATIO_RE = re.compile(rf'(?:@\s*{DESC_NUMBER_RE}\s*:|{DESC_NUMBER_RE}\s+(?:FOR|NEW\s*=))'
                       rf'\s*{DESC_NUMBER_RE}', re.I)
# "FROM 00000A101 TO 00000B202": the old and the new security's codes.
_CODES_RE = re.compile(r'\bFROM\s+(\S*\d\S*)\s+TO\s+(\S*\d\S*)', re.I)
_RECEIVED_RE = re.compile(r'\b(?:SHRS|SHS|SHARES?|UNITS?)\s+RECEIVED\b', re.I)
# The event's wording after the security's name.
_EVENT_RE = re.compile(r'\s+(?:PLAN\s+OF\s+ARRANGEMENT|(?:RESULT\s+OF\s+)?MERGER|'
                       r'(?:SHRS|SHS|SHARES?|UNITS?)\s+RECEIVED|@\s*\d|'
                       r'FROM\s+\S*\d\S*\s+TO\s).*$', re.I)


def security_name(words: str) -> str:
    """The security's name in an `MGR` row's Description (`_EVENT_RE` cut)."""
    return _EVENT_RE.sub('', ' '.join((words or '').split()))


@dataclass(eq=False)
class MgrRow:
    """One `MGR` row of an account's exports: its broker account, day, the
    listing the parse books its Symbol on ('' for none) and that listing's
    currency, the Symbol cell, the signed units, the words, whether a money
    cell is not 0, its line in each file that holds it, and why it is no leg
    of an exchange whatever stands beside it ('' for a leg)."""
    account: str
    day: str
    listing: str
    currency: str
    symbol: str
    qty: float
    words: str
    cash: bool = False
    places: Dict[str, int] = field(default_factory=dict)
    why: str = ''


@dataclass(eq=False)
class Side:
    """What one listing gives up, or receives, on one day of an exchange: its
    rows (two lots of one holding are two rows, no copies)."""
    rows: List[MgrRow]

    @property
    def first(self) -> MgrRow:
        return self.rows[0]

    @property
    def qty(self) -> float:
        return abs(sum(r.qty for r in self.rows))


@dataclass(eq=False)
class Exchange:
    """One exchange: the shares given up (`out`) and received (`into`), and
    its ratio, (new, old), None where the rows state none or the quantities
    do not tell which way round it reads (`ways`: each way that fits)."""
    out: Side
    into: Side
    ways: Set[Tuple[float, float]]
    ratio: Optional[Tuple[float, float]] = None
    # The old shares the exports' other rows hold on its day, before it.
    held: float = 0.0

    @property
    def rows(self) -> List[MgrRow]:
        return self.out.rows + self.into.rows


@dataclass
class ExchangePlan:
    """The exchanges of an account's exports, and what the parse says of each
    row by its place (file, line): `booked` a row the corporate-action stage
    books, `cancelled` a row another takes back, `refused` why a row is booked
    by no one."""
    exchanges: List[Exchange] = field(default_factory=list)
    booked: Set[Tuple[str, int]] = field(default_factory=set)
    cancelled: Set[Tuple[str, int]] = field(default_factory=set)
    refused: Dict[Tuple[str, int], str] = field(default_factory=dict)

    def refuse(self, rows: Sequence[MgrRow], why: str) -> None:
        self.refused.update((at, why) for r in rows for at in r.places.items())


def _days(a: MgrRow, b: MgrRow) -> int:
    return abs((date.fromisoformat(a.day) - date.fromisoformat(b.day)).days)


def _standing(legs: List[MgrRow], plan: ExchangePlan) -> List[MgrRow]:
    """`legs` without an entry and the row that takes it back: the same words,
    listing and account, the units negated, on or after it (a reversal repeats
    its original's Description). The parse's note names them."""
    left: List[MgrRow] = []
    for r in sorted(legs, key=lambda r: r.day):
        entry = next((o for o in reversed(left) if abs(o.qty + r.qty) < _EPS
                      and (o.account, o.listing, o.words) == (r.account, r.listing, r.words)),
                     None)
        if entry is None:
            left.append(r)
            continue
        left.remove(entry)
        for x in (entry, r):
            plan.cancelled.update(x.places.items())
    return left


def _windows(legs: List[MgrRow]) -> List[Tuple[List[Side], List[Side]]]:
    """(removals, receipts) of each run of sides of one account that the
    window joins: two exchanges of one week are read together."""
    sides: Dict[tuple, Side] = {}
    for r in sorted(legs, key=lambda r: (r.account, r.day, r.listing, r.qty)):
        sides.setdefault((r.account, r.day, r.listing, r.qty > 0), Side([])).rows.append(r)
    left, out = list(sides.values()), []
    while left:
        run = [left.pop(0)]
        for s in run:                       # (grows as it is read)
            near = [o for o in left if o.first.account == s.first.account
                    and (o.first.qty > 0) != (s.first.qty > 0)
                    and _days(o.first, s.first) <= WINDOW_DAYS]
            run += near
            left = [o for o in left if o not in near]
        out.append(([s for s in run if s.first.qty < 0], [s for s in run if s.first.qty > 0]))
    return out


def _stated(rows: Sequence[MgrRow]) -> Set[Tuple[float, float]]:
    """The ratios the rows' words state, each pair of numbers in order of size.
    BrokerageParseError for a number that is none (a decimal comma)."""
    out = set()
    for m in filter(None, (_RATIO_RE.search(r.words) for r in rows)):
        a, b = sorted(desc_number(x, where=m.group(0), field='ratio')
                      for x in m.groups() if x)
        out.add((a, b))
    return out


def _terms(out: Side, into: Side, alone: bool) -> Tuple[Set[Tuple[float, float]], str]:
    """(the ways round the stated ratio fits the quantities, why the two
    sides are no exchange or '')."""
    rows = out.rows + into.rows
    if any(_RECEIVED_RE.search(r.words) for r in out.rows):
        return set(), ("its words say shares received and its Quantity takes them out: an "
                       "exchange of a short position, whose rows read the other way round")
    codes = {tuple(c.upper() for c in m.groups())
             for m in (_CODES_RE.search(r.words) for r in rows) if m}
    if len(codes) > 1:
        return set(), "the two rows name different securities (FROM ... TO ...)"
    try:
        stated = _stated(rows)
    except (BrokerageParseError, ValueError) as e:
        return set(), f"its ratio is no number taxjson can read ({e})"
    if len(stated) > 1:
        return set(), "the two rows state different ratios"
    q_out, q_in = out.qty, into.qty
    if (out.first.listing == into.first.listing and abs(q_out - q_in) < _EPS
            and not any(_RECEIVED_RE.search(r.words) for r in into.rows)):
        return set(), (f"both rows are of {out.first.listing} and as many units: an exchange "
                       f"under one ticker, or an entry and its reversal, and the words do "
                       f"not say which")
    if not stated:
        if alone and out.first.day == into.first.day:
            return set(), ''
        return set(), ("the rows state no ratio, and "
                       + ("are not of one day" if alone else "more than one exchange is near"))
    (small, large), = stated
    # Each row's own fraction of a share is paid in cash, or rounded up.
    slack = max(len(out.rows), len(into.rows)) - _EPS
    ways = {(new, old) for new, old in ((small, large), (large, small))
            if old > 0 and new > 0 and abs(q_out * new / old - q_in) < slack}
    return ways, '' if ways else (
        f"{q_out:g} {out.first.listing} out and {q_in:g} {into.first.listing} in do not fit "
        f"the stated ratio {small:g}:{large:g} either way round")


def _alike(out: Side, into: Side) -> bool:
    """Whether the names of the two sides share a company word."""
    from taxjson.lib.cross_listings import lead_words
    from taxjson.lib.symbol_codes import exact_name
    a, b = (set().union(*(lead_words(exact_name(security_name(r.words))) for r in s.rows))
            for s in (out, into))
    return bool(a & b)


def _paired(outs: List[Side], ins: List[Side], cash: List[MgrRow],
            nameless: List[MgrRow], plan: ExchangePlan) -> List[Exchange]:
    """The exchanges of one window: a lone removal and a lone receipt that fit
    each other, by a company word they share or by the ratio they state (an
    acquirer's name is another), and then with no `nameless` row beside them
    that may be the true other side; of several, each removal with the one
    receipt that its name and its ratio give and no other removal's do, else
    none (never crossed)."""
    rows = [r for s in outs + ins for r in s.rows]
    names = {r.listing for r in rows}
    if any(c.account == r.account and _days(c, r) <= WINDOW_DAYS
           and (not outs or not ins or not c.listing or c.listing in names)
           for c in cash for r in rows):
        why = ("an MGR row beside it carries cash: an exchange for shares and cash is not "
               "modelled")
    elif len(outs) == len(ins) == 1:
        ways, why = _terms(outs[0], ins[0], True)
        if not why and not _alike(outs[0], ins[0]):
            if not _stated(rows):
                why = "the rows state no ratio, and their names share no company word"
            elif any(n.account == r.account and _days(n, r) <= WINDOW_DAYS
                     for n in nameless for r in rows):
                why = ("their names share no company word, and an MGR row with no "
                       "Symbol beside them may be the other side of one")
        if not why:
            return [Exchange(outs[0], ins[0], ways)]
    elif not outs or not ins:
        why = (f"no MGR row of the shares {'received' if outs else 'given up'} is within "
               f"{WINDOW_DAYS} days of it in this account's exports: if the broker shows one, "
               f"add the export that holds it")
    else:
        fits = [Exchange(o, i, ways) for o in outs for i in ins
                for ways, no in (_terms(o, i, False),) if not no and _alike(o, i)]
        if len({id(e.out) for e in fits}) == len({id(e.into) for e in fits}) == len(fits) \
                == len(outs) == len(ins):
            return fits
        why = (f"{len(outs)} removals and {len(ins)} receipts of shares within "
               f"{WINDOW_DAYS} days ({', '.join(sorted(names))}), and "
               f"their names and ratios do not pair them one to one")
    plan.refuse(rows, why)
    return []


def _against(ex: Exchange, held: Callable[[str, str, str], float],
             traded: Callable[[str, str], Sequence[str]]) -> str:
    """Why the account's other rows say `ex` is no exchange of shares it
    holds, or one no single day books ('' when none does)."""
    out, into = ex.out.first, ex.into.first
    for r in (out, into):
        ex.held = held(r.account, r.listing, out.day)
        if ex.held < -_EPS:
            return (f"the exports' rows before {out.day} leave {r.listing} short "
                    f"{-ex.held:g}: a short position, shares sold before the exchange's "
                    f"day, or a purchase in no export (an opening balance or a ticker "
                    f"change in a .tt file is not read here)")
        # (the event is of the removal's day: a trade of the new shares before
        # it would be read without them, one of the old at another cost)
        day = next((d for d in sorted(traded(r.account, r.listing))
                    if into.day <= d < out.day), None)
        if day:
            return (f"the new shares are received on {into.day}, the old ones taken out on "
                    f"{out.day}, and {r.listing} is traded on {day}, between the two")
    # (with the shares bought on the day itself)
    after = (date.fromisoformat(out.day) + timedelta(days=1)).isoformat()
    ex.held = max(held(out.account, out.listing, day) for day in (out.day, after))
    return ''


def plan_exchanges(rows: Sequence[MgrRow], held: Callable[[str, str, str], float],
                   traded: Callable[[str, str], Sequence[str]]) -> ExchangePlan:
    """The plan of an account's `MGR` rows, each once however many exports
    hold it. `held(account, listing, day)`: the units the exports' other rows
    leave at the start of a day; `traded(account, listing)`: the days of those
    rows. Never across two broker accounts."""
    plan = ExchangePlan()
    cash = [r for r in rows if r.cash]
    plan.refuse(cash, "an MGR row with cash in it: what the cash is of, taxjson cannot tell")
    for r in rows:
        if r.why and not r.cash:
            plan.refuse([r], r.why)
    found: List[Exchange] = []
    for outs, ins in _windows(_standing([r for r in rows if not r.why and not r.cash], plan)):
        found += _paired(outs, ins, cash, [r for r in rows if r.why == NO_SYMBOL], plan)

    def before(account: str, listing: str, day: str) -> float:
        # (with what the exchanges before it moved)
        return held(account, listing, day) + sum(
            q for ex in plan.exchanges for acct, at, on, q in moves(ex)
            if (acct, at) == (account, listing) and on < day)
    for ex in sorted(found, key=lambda e: e.out.first.day):
        why = _against(ex, before, traded)
        if why:
            plan.refuse(ex.rows, why)
            continue
        plan.exchanges.append(ex)
        plan.booked.update(at for r in ex.rows for at in r.places.items())
    # One ratio per pair of listings and stated numbers: a small holding fits
    # it both ways round, and another account's holding settles it.
    same: Dict[tuple, Set[Tuple[float, float]]] = {}
    for ex in plan.exchanges:
        key = (ex.out.first.listing, ex.into.first.listing, *sorted(next(iter(ex.ways), ())))
        same[key] = same.get(key, ex.ways) & ex.ways
    for ex in plan.exchanges:
        ways = same[(ex.out.first.listing, ex.into.first.listing,
                     *sorted(next(iter(ex.ways), ())))]
        ex.ratio = next(iter(ways)) if len(ways) == 1 else None
    return plan


def moves(ex: Exchange) -> List[Tuple[str, str, str, float]]:
    """(broker account, listing, day, signed units) of an exchange, on the day
    the stage books it: the removal's."""
    out, into = ex.out.first, ex.into.first
    return [(out.account, out.listing, out.day, -ex.out.qty),
            (out.account, into.listing, out.day, ex.into.qty)]


def _booked_key(keys: Sequence[str], booked: Set[Tuple[str, str]]) -> str:
    """The one of a row's `keys` (one for each export that holds it) a .tt
    line carries, '' for none."""
    return next((k for k in keys if (row_key_parts(k) or ('', 0, ''))[::2] in booked), '')


def say_unbooked(rows: ExchangeRows, why: str, booked: Set[Tuple[str, str]]) -> None:
    """The UNBOOKED line of each row of an exchange, the reason on the first,
    under the key a .tt line carries (`booked`: (file as shown, hash)) where
    two exports hold the row."""
    for i, (what, keys) in enumerate(rows):
        emit_line(unbooked_text(_booked_key(keys, booked) or keys[0], f"{what}: " + (
            f"NOT booked: a row of the same exchange as {rows[0][0]}" if i else why)))


def booked_by_key(rows: ExchangeRows, booked: Optional[Set[Tuple[str, str]]]) -> bool:
    """Whether a .tt line books a row of the exchange by its key: the person
    books it, so it is no event. Its rows are said UNBOOKED, as before the
    stage read them, and the run takes out those that have a line."""
    if not any(_booked_key(keys, booked or set()) for _what, keys in rows):
        return False
    say_unbooked(rows, "NOT booked: a line of yours books a row of this exchange by its "
                       "row= key, so each of its rows needs a line of its own", booked or set())
    return True
