"""One event in two exports of one account whose copies carry no common id.

The duplicate-rows rule (bin/taxjson_sort.plan_dedup) compares ids. A
broker's own id is one in every export, but a row with none (an older
layout without the ID column, a blank cell) got an id made from its cells
as written, so the same trade in another layout, or beside its copy with an
ID, was a second trade: booked twice, with nothing said (TJ-6376, TJ-6462).

`pair_rows` reads the rows of all the account's exports by what they state
(the instant, the kind, the coins and their quantities, the money) and
finds the events: each row of a file is its own event there (two alike in
one file are two), and across files a row with no id is the copy of at most
one row of each other file. `one_identity` then gives the copies one
content and one id, so the duplicate-rows rule, the fees report, the
transfer evidence and the cash ledger all read one event.

A pair that agrees in all but an amount, or is a few seconds apart, is never
paired on a guess: where each export lacks the other's row it is one row
the broker restated or two trades, the figures differ by reading, and it is
refused, naming both rows (as lib/cash_events `_bare_conflicts` does for a
cash row, TJ-5226)."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.privacy import mask_id
from taxjson.model import money as M

# Quantities agree to the last decimal an export prints; two layouts round
# an amount of money to the cent, one up and one down.
_QTY_TOL = 1.01e-8
_MONEY_TOL = 0.0101
# How far apart two rows alike in all else are still said (seconds): a copy
# whose seconds one export cut.
_NEAR_SECONDS = 60
_SHOWN = 3
# A row's own places, kept when it takes its copy's content.
_OWN_KEYS = frozenset({'account', 'broker_account', 'source_account'})
_OWN_EVIDENCE = ('source_file', 'source_line', 'source_timestamp')


@dataclass(eq=False)
class ExportRow:
    """One row of an export as the pairing reads it. `sides`: each coin and
    its signed quantity; `money`: the amounts it states, each with its
    currency, None for a row that states no value; `states_fee`: its layout has a fee
    column; `legs` and `cash`: what the parse made of it."""
    file: str
    line: int
    row_id: str
    instant: datetime
    kind: str
    sides: Tuple[Tuple[str, float], ...]
    money: Optional[Tuple[Tuple[str, float], ...]] = None
    states_fee: bool = True
    # A move of cash or a cash coin: two amounts of one are the cash
    # ledger's to refuse (TJ-5226), not the pairing's.
    cash_move: bool = False
    legs: List[Dict[str, Any]] = field(default_factory=list)
    cash: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def coins(self) -> Tuple[Any, ...]:
        return (self.kind,) + tuple((s, q > 0) for s, q in self.sides)


@dataclass(eq=False)
class Event:
    """One event: its copies, at most one a file (a file repeating a row
    with one id apart)."""
    row_id: str
    rows: List[ExportRow]

    @property
    def files(self) -> Set[str]:
        return {r.file for r in self.rows}

    def in_file(self, name: str) -> ExportRow:
        return next(r for r in self.rows if r.file == name)


def _distance(a: ExportRow, b: ExportRow) -> Optional[float]:
    """How far two rows of one instant and kind are from one content: None
    for two contents, 0 for one, up to a cent or so between two layouts'
    roundings, more where one of them states no value."""
    if a.coins != b.coins or any(abs(x[1] - y[1]) > _QTY_TOL
                                 for x, y in zip(a.sides, b.sides)):
        return None
    if a.money is None or b.money is None:
        return 0.0 if a.money is b.money else 1.0
    if len(a.money) != len(b.money) or any(
            x[0] != y[0] or abs(x[1] - y[1]) > _MONEY_TOL for x, y in zip(a.money, b.money)):
        return None
    # (a float's last digits are no difference)
    return M.units(sum(abs(x[1] - y[1]) for x, y in zip(a.money, b.money)), 4)


def _copy_of(row: ExportRow, event: Event) -> Optional[float]:
    """`_distance` of a row with no id from an event another file holds: a
    broker's id on a row with no value is no copy of a row that states
    one (whose content would the books keep?)."""
    got = [d for d in (_distance(row, r) for r in event.rows
                       if not (r.row_id and r.money is None and row.money is not None))
           if d is not None]
    return min(got) if got else None


def _events_of_instant(rows: Sequence[ExportRow]) -> List[Event]:
    """The events of one instant: one per broker's id, then file by file
    (by name, so the order the files are given in decides nothing) each row
    with no id the copy of the nearest event its own file does not hold,
    an identified one first; a row left over is an event of its own."""
    by_id: Dict[str, Event] = {}
    for r in sorted((r for r in rows if r.row_id), key=lambda r: (r.row_id, r.file, r.line)):
        by_id.setdefault(r.row_id, Event(r.row_id, [])).rows.append(r)
    events = list(by_id.values())
    bare: Dict[str, List[ExportRow]] = {}
    for r in rows:
        if not r.row_id:
            bare.setdefault(r.file, []).append(r)
    for name in sorted(bare):
        mine = sorted(bare[name], key=lambda r: r.line)
        free = [e for e in events if name not in e.files]
        pairs = sorted((d, j, i) for i, r in enumerate(mine) for j, e in enumerate(free)
                       if (d := _copy_of(r, e)) is not None)
        rows_done: Set[int] = set()
        events_done: Set[int] = set()
        for _d, j, i in pairs:
            if i not in rows_done and j not in events_done:
                rows_done.add(i)
                events_done.add(j)
                free[j].rows.append(mine[i])
        events += [Event("", [r]) for i, r in enumerate(mine) if i not in rows_done]
    return events


def pair_rows(rows: Iterable[ExportRow]) -> List[Event]:
    """The events of an account's exports (`rows`: every file's)."""
    at: Dict[datetime, List[ExportRow]] = {}
    for r in rows:
        at.setdefault(r.instant, []).append(r)
    return [e for t in sorted(at) for e in _events_of_instant(at[t])]


def _facing(a: Event, b: Event) -> Optional[Tuple[ExportRow, ExportRow]]:
    """A row of each event in a file that lacks the other event, None where
    no two files do (one file holding both says they are two), or where
    both have a broker's id (two ids are two events)."""
    if a.row_id and b.row_id:
        return None
    fa, fb = sorted(a.files - b.files), sorted(b.files - a.files)
    return (a.in_file(fa[0]), b.in_file(fb[0])) if fa and fb else None


def _doubtful(events: Sequence[Event], spans: Dict[str, Tuple[datetime, datetime]]
              ) -> Tuple[List[Tuple[ExportRow, ExportRow]], List[Tuple[ExportRow, ExportRow]]]:
    """(the pairs to refuse, the pairs to say): two events of one kind and
    the same coins, each in an export that lacks the other, that differ in
    an amount at one instant, or in nothing but seconds. An export that
    covers the other row's instant and lacks it contradicts the other
    export: refused. Two reports either side of a year's end each lack the
    other's rows by their dates: two trades, said."""
    refuse, say = [], []
    by: Dict[Tuple[Any, ...], List[Event]] = {}
    for e in events:
        by.setdefault(e.rows[0].coins, []).append(e)
    for group in by.values():
        for i, a in enumerate(group):
            x = a.rows[0]
            if x.cash_move:
                continue
            for b in group[i + 1:]:
                y = b.rows[0]
                gap = (y.instant - x.instant).total_seconds()
                if gap > _NEAR_SECONDS:
                    break
                pair = _facing(a, b)
                if pair is None or (gap and _distance(x, y) is None):
                    continue
                f, g = pair
                covered = (spans[g.file][0] <= f.instant <= spans[g.file][1]
                           or spans[f.file][0] <= g.instant <= spans[f.file][1])
                (refuse if covered else say).append(pair)
    return refuse, say


def _said(r: ExportRow) -> str:
    """A row as a message gives it: the coins and the money it states."""
    coins = " and ".join(f"{q:+.10g} {s}" for s, q in r.sides)
    money = ", ".join(dict.fromkeys(f"{M.shown(n, 2):,.2f} {c}"
                                    for c, n in r.money or () if n))
    return f"{coins}{f' for {money}' if money else ''}"


def _pair_text(what: str, a: ExportRow, b: ExportRow) -> str:
    """Two rows as a message names them, the one with no id first."""
    def named(r: ExportRow) -> str:
        return (f"{r.file} line {r.line} ({'ID ' + mask_id(r.row_id) if r.row_id else 'no ID'}; "
                f"{r.instant:%Y-%m-%d %H:%M:%S} UTC: {_said(r)})")
    return f"{what} {a.kind}: {named(a)} and {named(b)}"


def _two_way_out(r: ExportRow) -> str:
    """What books `r` as an event of its own: its `.tt` lines, or, for a
    row a .tt file cannot hold (a coin move), one with no value or one with
    a cash side of its own (a Convert's stablecoins, which the coin's line
    would leave out of the cash ledger), its row in the other export too."""
    from taxjson.lib.tt_format import tx_to_tt_line
    lines = ([tx_to_tt_line(t) for t in r.legs]
             if r.money is not None and not r.cash
             and all(t.get('action') != 'TRANSFER' for t in r.legs) else [])
    if lines and all(lines):
        return (f"delete the row from {r.file} and write {'; '.join(f'`{x}`' for x in lines)} "
                f"in a .tt file of the account's folder")
    return "put each row in the other export too, its cells in that file's columns"


def _refusal(what: str, pairs: List[Tuple[ExportRow, ExportRow]]) -> str:
    """The refusal of the pairs `_doubtful` found, the first few named."""
    out = []
    for a, b in pairs[:_SHOWN]:
        a, b = (b, a) if a.row_id else (a, b)
        out.append(f"{_pair_text(what, a, b)}, and neither export holds the other's row. "
                   f"If they are two: {_two_way_out(a)}.")
    more = (f" {len(pairs) - _SHOWN} more pair(s) like these." if len(pairs) > _SHOWN else "")
    return (f"{len(pairs)} row(s) of two exports are one event stated two ways, or two events "
            f"one export lacks: booking both would count one trade twice, booking one would "
            f"leave a trade out. {' '.join(out)}{more} If they are one: delete the wrong "
            f"copy's row from its export, keeping both files (a file taken out takes its other "
            f"rows with it). Then `tjs run`.")


def _take_content(row: ExportRow, src: ExportRow) -> None:
    """The legs of `row` become those of `src`, its copy in another export:
    one content, so one id and one figure whichever copy the books keep.
    Where each was read stays its own."""
    for leg, other in zip(row.legs, src.legs):
        own = {k: leg[k] for k in _OWN_KEYS if k in leg}
        ev, theirs = leg.get('staking_reward'), other.get('staking_reward')
        content = {k: v for k, v in other.items() if k not in _OWN_KEYS}
        if isinstance(ev, dict) and isinstance(theirs, dict):
            content['staking_reward'] = {**theirs, **{k: ev[k] for k in _OWN_EVIDENCE if k in ev}}
        leg.clear()
        leg.update(content, **own)


def _shape(r: ExportRow) -> List[Tuple[Any, Any]]:
    return [(t.get('action'), t.get('symbol')) for t in r.legs]


def one_identity(what: str, rows: Sequence[ExportRow],
                 spans: Dict[str, Tuple[datetime, datetime]]) -> Tuple[str, List[str]]:
    """Give the copies of each event of an account's exports (`rows`, every
    file's; `spans`: each file's first and last instant) one content and one
    id, and their cash events the same id. Returns (the refusal of the pairs
    that are one event or two, "" for none; the lines to say). `what`: the
    broker, for the messages."""
    events = pair_rows(rows)
    refuse, say = _doubtful(events, spans)
    if refuse:
        return _refusal(what, refuse), []
    for e in events:
        src = next((r for r in e.rows if r.row_id), None) or min(
            e.rows, key=lambda r: (r.money is None, not r.states_fee, r.file, r.line))
        for r in e.rows:
            if r is not src and not r.row_id and _shape(r) == _shape(src):
                _take_content(r, src)
        # The cash side of a trade is the trade's event: by the day alone
        # the ledger read two trades alike as one (or one as two).
        stem = e.row_id or (str(src.legs[0].get('id') or '').rsplit('-', 1)[0]
                            if src.kind == 'Convert' and src.legs else "")
        if stem:
            for r in e.rows:
                for ev in r.cash:
                    ev['_broker_id'] = stem
    return "", [
        f"{_pair_text(what, *(p if not p[0].row_id else p[::-1]))} are booked as two: they are "
        f"alike but for the seconds, and neither export covers the other's. If they are one, "
        f"delete one copy's row from its export, then `tjs run`." for p in say]
