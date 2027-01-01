"""The share exchanges the corporate-action stage must not book as elected
(backlog TJ-6644): a line of the person's own may already book the exchange,
a carried cost would move old shares that are kept, or traded that day, or
ticker.map makes the two tickers one. Before Questrade's `MGR` rows were read,
taxjson left them UNBOOKED and advised a purchase of the new shares, so books
hold such lines.

`refuse_carried_by_hand` stops the run, for every broker, where a rename and
an election that sells the old shares would book them twice. A Questrade
exchange has a safer way: its rows are left UNBOOKED, as they were before the
stage read them (`say_unbooked`), so the person's own books stand, and
`--strict` and the filing commands refuse them until each row has its line.
An exchange a line names by a row key is no event at all
(lib/questrade_exchanges `booked_by_key`); `left_unbooked` gives the reason for
any other. Whether a line without a key is of the exchange is never guessed
from its size or its day, nor how many shares are held where anything but
trades brought them: each doubt leaves the rows UNBOOKED. A row of a CSV read
by a column mapping (`csv_lines`) is a line of the person's as a .tt one is.

The lines are read, never checked: the run's .tt and ticker.map readers
report a malformed one."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib.corp_actions import (CorporateAction, _rbc_lag, _tt_source,
                                      zero_value_merger_rows)
from taxjson.lib.rename_decl import WINDOW_DAYS
from taxjson.lib.stage_msg import emit_line
from taxjson.lib.symbol_codes import _INTERNAL_CODE_RE

# A line at most this many days before the exchange's day can be of it (as a
# cash in lieu's: corp_actions `_TT_FRACTION_DAYS`); after it, any can.
NEAR_DAYS = 50
# The lines that add units to a ticker or take them from it: an OPENING of
# unknown cost too, which `tjs find-missing-history` writes.
_UNITS = ('BUYSELL', 'ASSIGN', 'TRANSFER', 'ACQUIRED', 'OPENING')
# Exports round a part of a share (a reinvested dividend's): held and exchanged
# units that differ by less are the same.
_ROUNDED = 0.01
# At most this many lines are named in one message.
_NAMED = 12
# Where a line of the run's effective map comes from (dated_events
# `effective_lines`: "# .tt: inputs/<account>/<file>.tt:N | ...").
_ORIGIN_RE = re.compile(r"#\s*\.tt:\s*(\S+)")


@dataclass(frozen=True)
class HandLine:
    """One line of the person's: where it is, its action and day, the symbol
    it names (a RENAME's or SPLIT's old one), the new one, its signed units
    (a SPLIT's ratio), whether it carries a row key, the later day of a trade
    settled after it or of an ACQUIRED line's arrival, whether a RENAME
    books the old ticker's later rows under the new one (`late=fold`), and
    whether it is a row of a generic CSV."""
    where: str
    action: str
    day: str
    symbol: str
    new: str = ''
    units: float = 0.0
    keyed: bool = False
    until: str = ''
    fold: bool = False
    csv: bool = False

    def __str__(self) -> str:
        """The line as a message names it."""
        moved = f'to {self.new}' if self.new else f'{self.units:g}'
        return f"{self.where} ({self.action} {self.day} {self.symbol} {moved})"


def _number(word: str) -> Optional[float]:
    try:
        return float(word.replace(',', ''))
    except ValueError:
        return None


def _tt_line(where: str, text: str) -> Optional[HandLine]:
    """The line of a .tt file that moves units, None for any other."""
    words = text.split('#')[0].upper().split()
    keyed = any(w.startswith('ROW=') for w in words)
    act = words[0] if words else ''
    if act == 'RENAME' and len(words) >= 4:
        return HandLine(where, act, words[1], words[2], words[3], 1.0, keyed,
                        fold='LATE=FOLD' in words)
    if act == 'SPLIT' and len(words) >= 6:
        return HandLine(where, act, words[1], words[3], words[4],
                        _number(words[5]) or 0.0, keyed)
    if act not in _UNITS or len(words) < 5:
        return None
    # (an OPENING line has no time column)
    at = 2 if act == 'OPENING' else 3
    units, day, until = _number(words[at + 1]), words[1], ''
    if act == 'ACQUIRED':
        until = words[9] if len(words) > 9 else ''
    for w in words:
        if w.startswith('SETTLED='):
            until = w[8:]
        elif w.startswith('TRADED='):
            day, until = w[7:], day
    return HandLine(where, act, day, words[at], '', units, keyed, until) if units else None


def hand_lines(paths: Iterable[Any], ticker_map: Optional[Path] = None) -> List[HandLine]:
    """The lines of the account's .tt files that move units, then the dated
    RENAMEs of the run's map: ticker.map's, and every account's .tt's, since
    a ticker change reaches each account that holds the old symbol."""
    from taxjson.lib.tt_format import tt_lines
    out: List[HandLine] = []
    for p in map(Path, paths or ()):
        try:
            text = p.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeDecodeError):
            continue                    # (the .tt stage reports it)
        out += filter(None, (_tt_line(_tt_source(p, n), line)
                             for n, line in enumerate(tt_lines(text), 1)))
    try:
        text = Path(ticker_map).read_text(encoding='utf-8-sig') if ticker_map else ''
    except (OSError, UnicodeDecodeError):
        text = ''
    for n, line in enumerate(text.splitlines(), 1):
        words = line.split('#')[0].upper().split()
        if words[:1] == ['RENAME'] and len(words) >= 4:
            m = _ORIGIN_RE.search(line)
            out.append(HandLine(m.group(1) if m else f"ticker.map:{n}", 'RENAME',
                                words[3], words[1], words[2], 1.0,
                                fold='LATE=FOLD' in words))
    return out


def csv_lines(rows: Iterable[dict]) -> List[HandLine]:
    """The rows of a generic CSV (`where` and all) that move units, as lines:
    the person may have made the file, and named it after any broker."""
    return [HandLine(str(t.get('where') or ''), t['action'], str(t.get('date') or ''),
                     str(t.get('symbol') or '').upper(),
                     str(t.get('symbol_new') or t.get('symbol') or '').upper()
                     if t['action'] == 'SPLIT' else '', float(t.get('quantity') or 0),
                     until=str(t.get('date_settle') or ''), csv=True)
            for t in rows if t.get('action') in (*_UNITS, 'SPLIT')]


@dataclass
class Other:
    """Another taxable account of the project: its parsed rows, a reader of its
    exports' events, and its lines but the RENAMEs (those are the run's map's,
    `Beside.lines`)."""
    rows: List[dict]
    events: Callable[[], List[CorporateAction]]
    lines: List[HandLine] = field(default_factory=list)


@dataclass
class Beside:
    """What the run holds beside the events: the person's lines
    (`hand_lines`, `csv_lines`), the parses' rows of every account (`books`)
    and of the account itself with its transfers (`own`, None where they are
    not known), none of them a row of `lines`, the map's undated renames and
    its lines that make them (`joined`), the .tt files' row keys (`booked`:
    (file as shown, hash)), the project's other taxable accounts where this is
    one (`others`), and a reader of the events of the account's other brokers
    (`events`: the stage reads one broker's exports)."""
    lines: List[HandLine] = field(default_factory=list)
    books: List[dict] = field(default_factory=list)
    own: Optional[List[dict]] = None
    renames: Dict[str, str] = field(default_factory=dict)
    joined: List[str] = field(default_factory=list)
    booked: Set[Tuple[str, str]] = field(default_factory=set)
    others: Dict[str, Other] = field(default_factory=dict)
    events: Callable[[], List[CorporateAction]] = list

    def named(self, symbol: Any) -> str:
        """`symbol` as the map's undated renames make it: a line may write
        the name the books hold, or the export's own."""
        from taxjson.lib.ticker_map_rules import map_symbol
        return str(map_symbol(str(symbol or '').upper(), self.renames))

    def pair(self, ev: CorporateAction) -> Tuple[str, str]:
        """The old and the new ticker of an exchange."""
        return self.named(ev.source_symbol), self.named(ev.target_symbol)

    def pooled(self) -> List[List[HandLine]]:
        """The lines of each taxable account, the account's own first."""
        return [self.lines, *(o.lines for o in self.others.values())]

    def without(self, lines: Sequence[HandLine]) -> Beside:
        """The same, `lines` taken out."""
        return replace(self, lines=[x for x in self.lines if x not in lines], others={
            n: replace(o, lines=[x for x in o.lines if x not in lines])
            for n, o in self.others.items()})


def map_joins(ticker_map: Optional[Path]) -> List[str]:
    """The map's lines that make two tickers one, without their comments."""
    try:
        text = Path(ticker_map).read_text(encoding='utf-8-sig') if ticker_map else ''
    except (OSError, UnicodeDecodeError):
        return []
    lines = [' '.join(line.split('#')[0].split()) for line in text.splitlines()]
    return [x for x in lines if len(x.split()) == 3
            and x.split()[0].upper() in ('GLOBAL', 'TOBASE', 'JOURNAL', 'RENAME')]


def _near(ev: CorporateAction, line: HandLine) -> bool:
    """Whether the line's day is one a line of the exchange can have."""
    lag = _rbc_lag(ev.date, line.day)
    return lag is not None and lag >= -NEAR_DAYS


def _held(old: str, before: Callable[[str], bool], events: Sequence[CorporateAction],
          rows: Optional[List[dict]], beside: Beside) -> Tuple[float, str]:
    """The units of the ticker `old` held before a day, by the parses' `rows`
    and the person's lines: trades, and the exports' splits of what one broker
    account trades. Anything else that brought shares or changed their number
    leaves it not known: infinite, and what it was."""
    if rows is None:
        return math.inf, "the account's other rows were not read"
    for e in events:
        if before(e.date) and beside.pair(e)[1] == old != beside.pair(e)[0]:
            return math.inf, f"the exchange of {e.source_symbol} on {e.date}"
    held, units = 0.0, []
    for x in (x for x in beside.lines if before(x.day)):
        sym = beside.named(x.symbol)
        if (x.new and beside.named(x.new) == old and (sym != old or x.action == 'SPLIT')) or (
                sym == old and x.action in ('TRANSFER', 'ACQUIRED')):
            return math.inf, str(x)
        if sym == old and x.action in _UNITS:
            units.append(x)
            held += x.units
    mine = [t for t in sorted(rows, key=lambda t: str(t.get('date') or ''))
            if before(str(t.get('date') or ''))
            and old in (beside.named(t.get('symbol')), beside.named(t.get('symbol_new')))]
    ours = {t.get('source_account') for t in mine}
    for x in units:                     # (an opening balance counts what came before it)
        if x.action == 'OPENING' and (any(str(t.get('date') or '') < x.day for t in mine)
                                      or any(y.day < x.day for y in units)):
            return math.inf, str(x)
    for t in mine:
        sym, new = beside.named(t.get('symbol')), beside.named(t.get('symbol_new'))
        act, n = t.get('action'), float(t.get('quantity') or 0)
        if act == 'TRANSFER' or (act == 'SPLIT' and (sym != old or units or len(ours) > 1)):
            return math.inf, (f"{t.get('where') or t.get('source')} ({act} {t.get('date')} "
                              f"{t.get('symbol')} {n:g})")
        if act == 'SPLIT':
            held *= (n or 1.0) if new in ('', old) else 0.0
        elif act in _UNITS and sym == old:
            held += n
    return held, ''


def _moved_by(line: HandLine, ev: CorporateAction, events: Sequence[CorporateAction],
              beside: Beside) -> float:
    """The units of the old ticker the account held for `line` (a RENAME or
    SPLIT of it) to move, before the line's day, a SPLIT's own day too: 0 for
    none, infinite where that is not known."""
    held = _held(beside.pair(ev)[0], lambda day: day < line.day or (
        line.action == 'SPLIT' and day == line.day),
        [e for e in events if e is not ev], beside.own, beside)[0]
    return held if held > 1e-6 else 0.0


def _in_ratio(line: HandLine, ev: CorporateAction) -> bool:
    """Whether `line` (a RENAME or SPLIT) gives the exchange's new shares for
    its old ones, within the fraction of a share that is paid in cash."""
    return abs(line.units * ev.qty_disposed - ev.qty_received) < 1 - 1e-6


def _left(ev: CorporateAction, events: Sequence[CorporateAction],
          rows: Optional[List[dict]], beside: Beside) -> Tuple[float, str]:
    """The old shares left after the exchange (every broker's of the event
    taken out), 0 for none, below it where more were exchanged than the rows
    and lines hold; infinite where that is not known, and why."""
    old, tgt = beside.pair(ev)[0], ev.target_symbol.upper()
    events = [*events, *beside.events()]
    if rows is not None:                # (the new ticker can be one with it)
        rows = [t for t in rows if str(t.get('symbol') or '').upper() != tgt
                and not t.get('corp_event_id')]
    beside = replace(beside, lines=[x for x in beside.lines if x.symbol != tgt])
    same = [e for e in events if e.date == ev.date and beside.pair(e) == beside.pair(ev)]
    left, why = _held(old, lambda day: day <= ev.date, [e for e in events if e not in same],
                      rows, beside)
    left -= sum(e.qty_disposed for e in same)
    return (left if abs(left) > 1e-6 else 0.0), why


def _kept(ev: CorporateAction, events: Sequence[CorporateAction],
          rows: Optional[List[dict]], beside: Beside) -> Tuple[float, str]:
    """`_left`, 0 too where the exchange took more than was held."""
    left, why = _left(ev, events, rows, beside)
    return max(left, 0.0), why


def _lacking(ev: CorporateAction, left: float) -> str:
    """Why an exchange of more shares than the account's rows and lines hold
    is not booked: the cost of the rest is in no export, and the new shares
    would carry, or the sale would take, only what is known of it."""
    root, dot, listing = ev.source_symbol.partition('.')
    if _INTERNAL_CODE_RE.match(root):
        return (f"NOT booked: its row names the old shares by Questrade's internal code {root}, "
                f"which no export resolves, so their cost is not known. Add a line to ticker.map "
                f"with the ticker you held: GLOBAL {ev.source_symbol} <TICKER>{dot}{listing}, then tjs run")
    return (f"NOT booked: {ev.qty_disposed:g} {ev.source_symbol} were exchanged, and this account's "
            f"exports and .tt lines hold {-left:g} fewer on {ev.date}, so the cost of those is not "
            f"known. Add the older export that has their purchase, or an OPENING line with their "
            f"cost (tjs opening {ev.account} FILE), then tjs run")


def refuse_carried_by_hand(events: Sequence[CorporateAction], rows: Sequence[dict],
                           beside: Beside) -> None:
    """ValueError where a line (a SPLIT or RENAME of the old symbol to the
    new) carries the cost of an exchange whose election taxes it: the line
    moves the holding and the election then sells it, so the shares would be
    booked twice. A line dated after the exchange moves what the election
    left (shares bought later), one dated before the account held the old
    ticker moved nothing (another account's, or ticker.map's), a RENAME with
    `late=fold` books the election's sale under the new ticker, and a carried
    cost (a rollover) moves nothing a second time: the merge applies the two
    once. A RENAME can be another account's: where the shares held on its day
    are not known, the run goes on, and says that the election's sale comes
    after the rename (pipeline/run `_check_renamed_late`): `late=fold` or
    `late=separate` on the line then books it once either way. (Beside one, a
    Questrade exchange is UNBOOKED: `_moves`.)"""
    sold = {(r.get('corp_event_id'), beside.named(r.get('symbol'))) for r in rows
            if r.get('action') == 'BUYSELL' and float(r.get('quantity') or 0) < 0}
    for ev in events:
        old, new = beside.pair(ev)
        if ev.action_type != 'merger' or old == new or (ev.event_id, old) not in sold:
            continue
        for x in beside.lines:
            if (x.action in ('SPLIT', 'RENAME') and not (x.fold or x.csv) and _near(ev, x)
                    and x.day <= ev.date
                    and (beside.named(x.symbol), beside.named(x.new)) == (old, new)):
                held = _moved_by(x, ev, events, beside)
                if not held or (x.action == 'RENAME' and held == math.inf):
                    continue
                # (a line of the exchange's own shares and ratio can stay)
                whole = not _kept(ev, events, beside.own, beside)[0] and (
                    _in_ratio(x, ev) or any(y.action == 'SPLIT' and beside.named(y.symbol)
                                            == beside.named(y.new) == new for y in beside.lines))
                raise ValueError(
                    f"{x.where} moves {ev.source_symbol} to {ev.target_symbol} "
                    f"by hand, and the election of event {ev.event_id} sells the same "
                    f"shares: the exchange would be booked twice. Remove the line"
                    + (", or elect the event `ignore` to keep it" if whole else ""))


def _moves(ev: CorporateAction, carried: bool, events: Sequence[CorporateAction],
           beside: Beside) -> List[HandLine]:
    """The RENAMEs and SPLITs (none with a row key) that move the old ticker's
    shares where the exchange cannot be booked beside them: to the new ticker,
    at another ratio before a carried exchange (nothing is left for the
    exchange's own), long before a taxed one, a RENAME just before a taxed one
    where the shares held are not known, after a taxed one (or with
    `late=fold`) that left old shares in a taxable account, or in another
    account's .tt file or a generic CSV; and to
    a third ticker, near the exchange's day (the run books one rename of a
    ticker within WINDOW_DAYS, and refuses a second) or as a step on the way to
    the new one."""
    old, new = beside.pair(ev)
    own = [x for x in beside.lines if x.new and not x.keyed]
    theirs = [x for lines in beside.pooled()[1:] for x in lines if x.new and not x.keyed]
    moves = [x for x in own + theirs if beside.named(x.symbol) == old != beside.named(x.new)]
    kept = not carried and bool(_kept(ev, events, beside.own, beside)[0]
                                or _kept_elsewhere(ev, beside))
    found = []
    for x in moves:
        lag = _rbc_lag(ev.date, x.day)
        if beside.named(x.new) == new:
            held = _moved_by(x, ev, events, beside) if x.day <= ev.date and not x.fold else 0.0
            if x in theirs or x.csv or (kept and (x.fold or x.day > ev.date)) or (held and (
                    not _in_ratio(x, ev) if carried else not _near(ev, x)
                    or (x.action == 'RENAME' and held == math.inf))):
                found.append(x)
            continue
        steps, at = [x], {beside.named(x.new)}
        for y in sorted(own + theirs, key=lambda y: y.day):
            if beside.named(y.symbol) in at and beside.named(y.symbol) != new:
                steps.append(y)
                at.add(beside.named(y.new))
        soon = lag is None or lag <= WINDOW_DAYS
        if (soon and _near(ev, x)) or (new in at and (soon or kept)):
            found += steps if new in at else [x]
    return found


def _lots(lines: Iterable[HandLine], units: float) -> List[HandLine]:
    """The first trades of one file, one after another by day, that come to
    just `units`: in one lot or in many, on one day or on several."""
    lines = sorted(lines, key=lambda x: (x.where, x.day))
    for i in range(len(lines)):
        total = 0.0
        for n, x in enumerate(lines[i:], i + 1):
            if x.where != lines[i].where:
                break
            total += x.units
            if abs(total - units) < 1e-6:
                return lines[i:n]
    return []


def _traded_pair(ev: CorporateAction, beside: Beside) -> List[HandLine]:
    """A sale of just the shares exchanged and a purchase of just those
    received, in any lots, within NEAR_DAYS of the exchange, in the exports of
    one taxable account: the person may have entered it in a broker's own
    layout."""
    old, new = beside.pair(ev)
    for rows in (beside.own or [], *(o.rows for o in beside.others.values())):
        near = [x for x in csv_lines(t for t in rows if not t.get('corp_event_id'))
                if x.action == 'BUYSELL' and abs(_rbc_lag(ev.date, x.day) or 0) <= NEAR_DAYS]
        sold = _lots((x for x in near if beside.named(x.symbol) == old and x.units < 0),
                     -ev.qty_disposed)
        bought = _lots((x for x in near if beside.named(x.symbol) == new and x.units > 0),
                       ev.qty_received)
        if sold and bought:
            return sold + bought
    return []


def _by_hand(ev: CorporateAction, carried: bool, events: Sequence[CorporateAction],
             beside: Beside) -> List[HandLine]:
    """The lines that may have the exchange's shares in the books already,
    beside the event's own rows, in the .tt files and the generic CSVs of any
    taxable account:
    whatever takes the old ticker's shares out (from NEAR_DAYS before the
    exchange on), whatever adds shares of the new one (what an account's lines
    hold on the exchange's day, and any added after it), a SPLIT of either
    ticker beside a RENAME, which an exchange at another ratio than 1 applies
    too, and a line that moves the old ticker (`_moves`). In which lots, and on
    which day, the person entered them is not theirs to match, so a trade of
    their own is caught too. A line with a row key books the row it names.
    Where the two tickers are one, an ordinary sale or purchase is no sign: the
    exchange is a sale and a purchase."""
    old, new = beside.pair(ev)
    every = list(dict.fromkeys(x for lines in beside.pooled() for x in lines))
    news = {new}                        # (and what it was renamed to since)
    for x in sorted(every, key=lambda x: x.day):
        if x.action == 'RENAME' and x.day >= ev.date and beside.named(x.symbol) in news:
            news.add(beside.named(x.new))
    found, out, into = [], [], []
    for lines in beside.pooled():
        own = [(x, beside.named(x.symbol)) for x in lines if not x.keyed]
        found += [x for x, sym in own if x.action == 'SPLIT' and _near(ev, x)
                  and sym in news | {old} and beside.named(x.new) == sym
                  and abs(ev.qty_disposed - ev.qty_received) > 1e-6]
        units = [(x, sym) for x, sym in own if x.action in _UNITS]
        out += [x for x, sym in units if sym == old and x.units < 0 and _near(ev, x)]
        adds = [x for x, sym in units if sym in news]
        if old == new:
            into += [x for x in adds if x.units > 0 and _near(ev, x)]
            continue
        held = sum(x.units for x in adds if x.day <= ev.date) > 1e-6
        into += [x for x in adds if x.units > 0 and (held or x.day > ev.date)]
    if old != new:
        found += out + into + _moves(ev, carried, events, beside)
    elif out and into:
        found += out + into
    return [x for x in every if x in found]


def _trade_on_the_day(ev: CorporateAction, beside: Beside, new: bool = False) -> str:
    """What moved the old ticker (the `new` one) on the exchange's day (a trade, or one made
    before it and settled after it), in a parse of the run or a line of the
    person's: one that books another row by its key too."""
    old = beside.pair(ev)[new]
    for t in beside.books:
        day, settled = str(t.get('date') or ''), str(t.get('date_settle') or '')
        what = 'exchanged by another election' if t.get('corp_event_id') else 'traded'
        if (t.get('action') in ('BUYSELL', 'ASSIGN', 'TRANSFER')
                and (day == ev.date or day < ev.date < settled)
                and beside.named(t.get('symbol')) == old):
            return f"{t.get('symbol')} was {what} on {day} (settled {settled or day})"
    for x in (x for lines in beside.pooled() for x in lines):
        if x.action not in _UNITS or beside.named(x.symbol) != old:
            continue
        if x.action == 'ACQUIRED' and x.until == ev.date:
            return f"{x.symbol} arrived on {x.until} ({x.where})"
        if x.day == ev.date or (x.day < ev.date < x.until and x.action != 'ACQUIRED'):
            return f"{x.symbol} was traded on {x.day} ({x.where})"
    return ''


def _kept_elsewhere(ev: CorporateAction, beside: Beside) -> str:
    """Which other taxable account held old shares on the exchange's day that
    its own exports do not exchange by then ('' for none), by its exports and
    its lines, or may have: a cost carry-over moves the whole pool's (Canada),
    so those would be averaged with the new ones. An earlier RENAME to a third
    ticker moved them; one to the new ticker is the person's for the exchange,
    and no sign that this account exchanged too."""
    old, new = beside.pair(ev)
    moved = max((x.day for x in beside.lines if x.action == 'RENAME' and x.day <= ev.date
                 and beside.named(x.symbol) == old and beside.named(x.new) != new), default='')
    for name, other in beside.others.items():
        rows = [t for t in other.rows if not t.get('corp_event_id')
                and str(t.get('date') or '') >= moved]
        kept, cause = _held(old, lambda day: day <= ev.date, (), rows, Beside(
            renames=beside.renames, lines=[x for x in other.lines if x.day >= moved]))
        if kept > 1e-6:
            kept -= sum(e.qty_disposed for e in other.events() if e.action_type == 'merger'
                        and e.date <= ev.date and beside.pair(e)[0] == old)
        if kept > 1e-6:
            return ((f"{name} may hold {ev.source_symbol} on {ev.date} ({cause} leaves it not "
                     f"known how many)" if cause else
                     f"{name} holds {ev.source_symbol} on {ev.date} that its exports do not "
                     f"exchange by then")
                    + ", and a cost carry-over would average them with the new shares")
    return ''


def _folded(ev: CorporateAction, beside: Beside) -> List[HandLine]:
    """The RENAMEs that book the exchange's old shares under the new ticker
    (`late=fold`, dated by its day)."""
    return [x for x in beside.lines if x.fold and x.day <= ev.date
            and (beside.named(x.symbol), beside.named(x.new)) == beside.pair(ev)]


def _read_otherwise(ev: CorporateAction, rows: Sequence[dict],
                    events: Sequence[CorporateAction], beside: Beside, home: str) -> bool:
    """Whether a taxed exchange of one ticker for itself may have another
    figure than one of two tickers: a loss on it, or on an earlier sale of the
    ticker, that the shares received would deny, or old shares kept in one
    holding with them. Only purchases in the country's own currency (`home`),
    none dearer than any of those sales, show that it has not: whatever else
    gave the old shares their cost leaves it open."""
    def units(t: dict) -> float:
        return float(t.get('quantity') or 0)

    def each(t: dict) -> Decimal:
        return abs(Decimal(str(t.get('net_amount') or 0)) / Decimal(str(t['quantity'])))

    def before(ts: Iterable[dict]) -> List[dict]:
        return [t for t in ts if t.get('action') in (*_UNITS, 'SPLIT')
                and str(t.get('date') or '') <= ev.date
                and old in (beside.named(t.get('symbol')), beside.named(t.get('symbol_new')))]
    old = beside.pair(ev)[0]
    sales = [r for r in rows if r.get('action') == 'BUYSELL' and units(r) < 0]
    if not sales:
        return False
    pool = before([*(beside.own or ()), *(t for o in beside.others.values() for t in o.rows)])
    moves = [*before(beside.books), *pool]
    bought = [t for t in moves if units(t) > 0]
    sold = sales[:1] + [t for t in moves if units(t) < 0]
    merged = [e for es in (events, beside.events(), *(o.events() for o in beside.others.values()))
              for e in es if beside.pair(e)[1] == old]
    held = sum(units(t) for t in pool if not t.get('corp_event_id'))
    return (any(t['action'] != 'BUYSELL' or t.get('currency') != home for t in moves + sold)
            or any(each(t) > each(r) + Decimal('0.005') for t in bought for r in sold)
            or any(e.date < ev.date for e in merged)
            or held > sum(e.qty_disposed for e in merged if e.date == ev.date) + 1e-6
            or any((x.action != 'RENAME' and beside.named(x.symbol) == old
                    and (x.units > 0 or x.day <= ev.date))
                   or (x.new and beside.named(x.new) == old != beside.named(x.symbol))
                   for lines in beside.pooled() for x in lines))


def _one_by_the_map(ev: CorporateAction, carried: bool, events: Sequence[CorporateAction],
                    beside: Beside, averaged: bool) -> str:
    """Why an exchange whose two tickers a line of the person's makes one (an
    undated ticker.map line, or a RENAME with `late=fold`) cannot be booked
    ('' where it can): they are one pool, so a ratio would scale the new
    shares held before the exchange too, and a taxed one would read the shares
    received as a repurchase of those given up, and deny a loss. What the old
    shares cost is not known here, so no taxed one is booked; a carried one of
    as many shares moves nothing, and is, where no new shares held before nor
    old ones kept were averaged with them in the one pool. One whose two
    sides the broker itself gives one ticker has no line to remove: it is left
    only where that ticker was traded that day too, which would average the
    two costs (`averaged`: Canada's cost, not US lots); `warn_one_ticker` says
    the rest."""
    src, tgt = ev.source_symbol.upper(), ev.target_symbol.upper()
    folded, joined = _folded(ev, beside), len(set(beside.pair(ev))) == 1
    traded = '' if carried or not averaged or not (joined or folded) else (
        _trade_on_the_day(ev, beside) or _trade_on_the_day(ev, beside, new=True))
    if src == tgt and traded:
        return (f"NOT booked: {traded}, and the exchange has that one ticker on both sides, so "
                f"the old and the new shares' costs would be averaged in it. Book the exchange "
                f"by hand: a line for each row with its row= key, in a .tt file of this "
                f"account, dated the day that trade settled where it was of old shares")
    if src == tgt or not (joined or folded):
        return ''
    before = any(x.symbol == tgt and x.day <= ev.date and x.units > 0
                 for lines in beside.pooled() for x in lines if x.action in _UNITS) or any(
        str(t.get('symbol') or '').upper() == tgt and str(t.get('date') or '') <= ev.date
        and float(t.get('quantity') or 0) > 0 for t in beside.books
        if t.get('action') in _UNITS and not t.get('corp_event_id'))
    even = abs(ev.qty_disposed - ev.qty_received) < 1e-6
    if carried and (even or folded) and not (before and (joined or not even)) and not (
            joined and (_kept(ev, events, beside.own, beside)[0] or _kept_elsewhere(ev, beside))):
        return ''
    lines = ([x for x in beside.joined if {src, tgt} & set(x.upper().split()[1:])] if joined
             else [f"RENAME {x.day} {x.symbol} {x.new} late=fold" for x in folded])
    lines = list(dict.fromkeys(lines))
    where = 'ticker.map' if joined else ', '.join(dict.fromkeys(x.where for x in folded))
    return (f"NOT booked: {where} makes {src} and {tgt} one security"
            + (f" ({'; '.join(lines)})" if lines else "")
            + f", so their shares would be averaged or scaled together, or a loss on the "
              f"exchange denied. The two are one only since {ev.date}: remove that line, "
              f"then tjs run")


def _no_value(ev: CorporateAction, rows: Sequence[dict]) -> str:
    """Why an exchange taxed with no value for its new shares is not booked:
    its old ones would be sold for 0. Where IB's export in the account has the
    exchange too, its rows state a value, so the one election asks for none."""
    for r in zero_value_merger_rows(list(rows)):
        elected = f"{ev.event_id}={r.get('corp_election')}"
        return (f"NOT booked: the election taxes it, and gives no value for a new share. Set "
                f"it: tjs elections {ev.account} --set {elected} --hint fmv_per_share=<value>")
    return ''


def left_unbooked(ev: CorporateAction, rows: Sequence[dict],
                  events: Sequence[CorporateAction], beside: Beside, country: str) -> str:
    """Why the exchange `ev`, resolved to `rows`, is left UNBOOKED ('' to book
    it): only one whose rows the extractor names (`exchange_rows`), and never
    one elected `ignore`, which has no rows. `ignore` is not offered: the
    election is every broker's whose export has the event."""
    if not ev.exchange_rows or not rows:
        return ''
    from taxjson.lib.country import is_canada
    carried = any(r.get('action') == 'SPLIT' for r in rows)
    lines = _by_hand(ev, carried, events, beside)
    if len(set(beside.pair(ev))) > 1:
        lines += _traded_pair(ev, beside)
    # (one name by the map: _one_by_the_map says why, or nothing moves)
    apart = carried and len(set(beside.pair(ev))) > 1
    here = is_canada(country)
    if apart and here and lines and all(x.units < 0 for x in lines) and abs(
            sum(x.units for x in lines) + ev.qty_disposed) > 1e-6 and _trade_on_the_day(ev, beside):
        lines = []                      # (a trade of the day, not the exchange)
    rest, why = beside.without(lines), ''
    if apart:
        trade = _trade_on_the_day(ev, rest) if here else ''
        kept, cause = (0.0, '') if trade else _kept(ev, events, rest.own, rest)
        if trade:
            why = (f"{trade}, and a cost carry-over moves every share held at the start of "
                   f"{ev.date}, those of that trade too")
        elif kept:
            why = ((f"{cause} leaves it not known how many more" if cause else f"{kept:g} more")
                   + f" {ev.source_symbol} are held on {ev.date} than the {ev.qty_disposed:g} "
                     f"exchanged, and a cost carry-over would move those too")
        elif here:
            why = _kept_elsewhere(ev, rest)
    if why:     # (a line that moves every old share to the new ticker has to go too)
        lines += [x for x in dict.fromkeys(x for own in beside.pooled() for x in own)
                  if x.new and not x.keyed and x not in lines
                  and (beside.named(x.symbol), beside.named(x.new)) == beside.pair(ev)]
    if lines:
        named = ', '.join(map(str, lines[:_NAMED]))
        each = 'line or CSV row' if any(x.csv for x in lines) else 'line'
        more = f" and {len(lines) - _NAMED} more" if len(lines) > _NAMED else ''
        if not why:
            return (f"NOT booked: {named}{more} may have its shares in the books by hand, and "
                    f"they would count twice. Delete each {each} you entered for it, then tjs "
                    f"run. If one is of other shares, or to keep your own figures, book the "
                    f"exchange by hand in place of each {each} you entered for it: a line for "
                    f"each of its UNBOOKED rows, ending with the row's row= key, in a .tt file "
                    f"of this account")
        why = f"{named}{more} may have its shares in the books by hand, and {why}"
    if why:
        instead = f", in place of each {each} you entered for it" if lines else ""
        return (f"NOT booked: {why}. Book the exchange by "
                f"hand{instead}: a sale of the {ev.qty_disposed:g} old shares at their cost "
                f"and a purchase of the {ev.qty_received:g} new ones for the same amount "
                f"(docs/limits.md \"A partial share-for-share exchange\"), a line for "
                f"each row with its row= key, in a .tt file of this account")
    left = _left(ev, events, rest.own, rest)[0] if len(set(beside.pair(ev))) > 1 else 0.0
    return (_lacking(ev, left) if left < -_ROUNDED else
            _one_by_the_map(ev, carried, events, beside, here) or _no_value(ev, rows))


def as_questrade_rows(ev: CorporateAction, rows: List[dict], beside: Beside) -> List[dict]:
    """The rows of a Questrade exchange, its trades marked as Questrade's: the
    event has the id another broker's export of it has (one election), and as
    many shares exchanged there give the same rows, which are another
    holding's and no copy. Its exports' trades have no clock (00:00:00), so
    the shares received come before that day's sales of them; not where the
    map makes the two tickers one, whose old shares are sold first."""
    from taxjson.lib.tt_format import compute_tt_id
    if not ev.exchange_rows:
        return rows
    apart = len(set(beside.pair(ev))) > 1 and not _folded(ev, beside)
    out = []
    for r in rows:
        if r.get('action') == 'BUYSELL':
            r = {**r, 'id': compute_tt_id({**r, 'corp_event_id': f'{ev.event_id} questrade'})}
            if apart and r['symbol'] == ev.target_symbol and float(r['quantity']) > 0:
                r['time'] = ''
        out.append(r)
    return out


def warn_one_ticker(ev: CorporateAction, rows: Sequence[dict], events: Sequence[CorporateAction],
                    beside: Beside, country: str) -> None:
    """ATTENTION where a taxed Questrade exchange of one ticker for itself can
    have another figure than one of two tickers (`_read_otherwise`): the
    country's denial pass reads the shares received as a repurchase of those
    given up, or sold before."""
    from taxjson.lib.country import home_currency, is_canada
    old, new = beside.pair(ev)
    if (ev.exchange_rows and old == new
            and _read_otherwise(ev, rows, events, beside, home_currency(country))):
        denied = 'is denied as superficial' if is_canada(country) else 'is a wash sale'
        emit_line(f"warning: ATTENTION: Questrade: the exchange of {ev.source_symbol} on "
                  f"{ev.date} has one ticker on both sides: a loss on it, or on a sale of "
                  f"{ev.source_symbol} before it, {denied}, the shares received read as a "
                  f"repurchase, and old shares kept are one holding with them. Where they are "
                  f"another company's, that is wrong: check the DENIED column of tjs sum.")
