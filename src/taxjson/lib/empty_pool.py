"""A cost row that finds no holding (Canada): the engine's line, written and
read in one place.

The Canadian engine books a return of capital on a pool that holds nothing as
a gain (ITA s.40(3), CA-ACB-07) and leaves a basis increase there for the next
purchase (CA-ACB-13). What that means for the return depends on why nothing is
held (`Held`): the position was sold before the payment (the gain stands), the
books never held it, or never as many units as the payment names (a purchase
is missing from the files, and the figure is wrong), or its units are under
another ticker by then (the row belongs there). The engine finds which
(engine/ca/empty_pool `_held_before`) and says it (`line_text`); `tjs run`
shows it, the readiness record (lib/readiness) and `tjs find-missing-history`
read it back (`read_line`) from the .diag each pass leaves in work/ (backlog
TJ-6541)."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Why the pool holds nothing when the row posts.
SOLD = "sold"           # held, and sold before it
CLOSED = "closed"       # held, and none left (moved out, a short covered)
NEVER = "never"         # never held in these books
FEW = "few"             # never as many units as the row says it was paid on
RENAMED = "renamed"     # its units are under another ticker since a rename
JOURNALED = "journaled"  # its units are on another listing since a journal
# A purchase is missing from the files; the row is on the wrong ticker.
MISSING = (NEVER, FEW)
MOVED = (RENAMED, JOURNALED)

# The console's topic (lib/out ATTENTION_TOPICS): the lines `tjs run` shows
# by it, whichever pass says them.
TOPIC = "cost adjustment: "
ATTENTION = f"warning: ATTENTION: {TOPIC}"

ROC = "return of capital"
ADJUST = "ADJUST"
S861 = "s.86.1 cost reduction"


@dataclass(frozen=True)
class Hop:
    """A rename between the row's ticker and the one its units are under:
    its day, the two tickers, the day of the row's account's own copy where
    that is after the row (`late`), and where the .tt or ticker.map RENAME
    line that declares it already is (`line`)."""
    day: str
    old: str
    new: str
    late: str = ""
    line: str = ""

    @property
    def fold(self) -> str:
        """The .tt line that puts the old ticker's later rows on the new."""
        return f"`RENAME {self.day} {self.old} {self.new} late=fold`"


@dataclass(frozen=True)
class Held:
    """What the books held of a row's security before it: `how` (SOLD ...),
    the most units they held (`most`) and the units the row names (`paid`)
    where those are fewer, the ticker the units are under (`now`), since
    when, the renames on the way (`hops`), whether the row is a
    `[[distributions]]` entry's (`counted`: the run's own warning gives its
    line), and when the books hold units the row reaches after it (`later`:
    from and to, '' for from the row on and for still held; None: never)."""
    how: str
    most: float = 0.0
    paid: float = 0.0
    now: str = ""
    since: str = ""
    hops: Tuple[Hop, ...] = ()
    counted: bool = False
    later: Optional[Tuple[str, str]] = None


@dataclass(frozen=True)
class Row:
    """An engine line of a row on an empty pool, read back. `account` and
    `how` are '' on a line of a release that did not say them; `later` is
    `Held.later`."""
    symbol: str
    kind: str
    amount: str
    day: str
    account: str
    settle: str
    how: str
    now: str
    text: str
    later: Optional[Tuple[str, str]] = None

    @property
    def key(self) -> Tuple[str, ...]:
        """The event: the same from every pass that says it."""
        return (self.symbol, self.kind, self.amount, self.day, self.account)

    @property
    def missing(self) -> bool:
        """Whether its purchase is missing from the files."""
        return self.how in MISSING

    def in_year(self, year: Any) -> bool:
        """Whether its gain is of `year` (None: any), on either of its dates
        where they are in two years."""
        return year is None or str(year) in (self.day[:4], (self.settle or self.day)[:4])

    def reaches(self, year: Any) -> bool:
        """Whether it is an earlier year's row, and the books hold units of
        `year` it reaches: held into the year or sold in it."""
        if self.in_year(year) or self.day[:4] > str(year) or self.later is None:
            return False
        first, last = self.later
        return first[:4] <= str(year) and (not last or last[:4] >= str(year))

    def moves(self, year: Any) -> bool:
        """Whether a figure of `year` is wrong by it: its own year's gain; or
        the cost of units held into the year or sold in it, which a row on a
        ticker they left did not reach, or a basis increase nothing was held
        for went into. An earlier year's gain on a security the files never
        bought may be one too (`reaches`), and cannot be told from here: the
        missing units may be gone since."""
        return self.in_year(year) or (self.reaches(year)
                                      and (self.how in MOVED or self.kind == ADJUST))

    @property
    def what(self) -> str:
        """`<account>'s return of capital of 30.00 on 2025-06-30`."""
        who = f"{self.account}'s " if self.account else ""
        return f"{who}{self.kind} of {self.amount} on {self.day}"


def why_text(h: Held, symbol: str, kind: str, books: str, who: str) -> str:
    """The line's words after its dash: why nothing is held (`_WHY` reads
    them back)."""
    if h.how == NEVER:
        return f"{books} never held {symbol} before it ({who})"
    if h.how == FEW:
        return (f"{books} never held more than {h.most:g} {symbol} before it, and it was "
                f"paid on {h.paid:g} ({who})")
    if h.how == RENAMED:
        return f"its units are {h.now} since the rename of {h.since} ({who})"
    if h.how == JOURNALED:
        return f"its units are {h.now} since the journal of {h.since} ({who})"
    if h.how == SOLD:
        it = "this ADJUST" if kind == ADJUST else "it"
        return f"the position was fully sold before {it} posted ({who})"
    return f"no units were left when it posted ({who})"


# A line's head, and why nothing is held. The account and the second date are
# in the words since TJ-6541; a line without them is an earlier release's.
_LINE = re.compile(
    r"^warning: (?:ATTENTION: cost adjustment: )?(?P<sym>.+?) "
    r"(?P<kind>ADJUST|return of capital|s\.86\.1 cost reduction) of "
    r"(?P<amt>-?[0-9.,]+) on (?P<day>\S+) hits an EMPTY pool(?: — (?P<why>.*))?")
_WHO = r" \((?P<acct>[^();]*)(?:; settles (?P<settle>\S+))?\)"
_WHY = [(how, re.compile(rx + _WHO)) for how, rx in (
    (NEVER, r"^.+? never held .+? before it"),
    (FEW, r"^.+? never held more than \S+ .+? before it, and it was paid on \S+"),
    (RENAMED, r"^its units are (?P<now>\S+) since the rename of \S+"),
    (JOURNALED, r"^its units are (?P<now>\S+) since the journal of \S+"),
    (SOLD, r"^the position was fully sold before (?:it|this ADJUST) posted"),
    (CLOSED, r"^no units were left when it posted"))]


# When the books hold units the row reaches, after it (`Held.later`).
_LATER = re.compile(r"\((?:from (?P<first>\d{4}-\d\d-\d\d), )?"
                    r"(?:held to (?P<last>\d{4}-\d\d-\d\d)|still held)\)")


def _later_text(later: Tuple[str, str]) -> str:
    first, last = later
    return ("(" + (f"from {first}, " if first else "")
            + (f"held to {last}" if last else "still held") + ")")


def _moved_to(h: Held, symbol: str, account: str) -> str:
    """What puts a row on the ticker its units are under."""
    if h.how == JOURNALED:
        return "date the row before the journal, or enter it on that listing."
    late = next((p.late for p in h.hops if p.late), "")
    if late:
        return (f"{account}'s own copy of the rename is dated {late}, after the row, so no line "
                f"moves it: correct that year's gain and the later sale's cost by hand.")
    if h.counted:
        return (f"add the .tt line the run's \"{account}'s count leaves out\" warning gives, then "
                f"tjs run.")
    # One line for each rename on the way: a line from the first ticker to the
    # last is refused. One the files declare already is changed where it is: a
    # second line against its late=separate stops the run (where the broker's
    # own row books the rename the books do not hold the line: said too).
    add = [p.fold for p in h.hops if not p.line]
    change = [f"make your RENAME line ({p.line}) read {p.fold}" for p in h.hops if p.line]
    todo = change + ([f"add the .tt line{'s' if len(add) > 1 else ''} {' and '.join(add)}, "
                      f"in place of any RENAME line you have for it"] if add else [])
    return (f"{', '.join(todo)}, then tjs run (not if {symbol} is another security by then"
            + (": its own purchase is missing then)." if change else ")."))


def line_text(symbol: str, kind: str, amount: Any, day: str, settle: str, account: str,
              h: Held, *, filed: bool = True, registered: bool = False) -> str:
    """The engine's line of a row on an empty pool. `amount`: positive; a
    `kind` of ADJUST is a basis increase, any other a reduction booked as a
    gain. `filed` false: the pass is one account's own of several whose
    shares are one pool (the pass across the accounts is the one filed), so
    the line is that account's report's and no console topic. `registered`:
    a registered account's own books, in no taxable total."""
    who = account + (f"; settles {settle}" if settle and settle[:4] != day[:4] else "")
    books = "the books" if filed and not registered else f"{account}'s own books"
    why = why_text(h, symbol, kind, books, who)
    gain = kind != ADJUST
    add = ("add the older export, or the purchase as a .tt BUYSELL line, then tjs run "
           "(`tjs find-missing-history` lists it)")
    if registered:
        rest = (": booked in that account's own books alone, a registered account's: in no "
                "taxable total" + (f". Its purchase is missing: {add}." if h.how in MISSING
                                   else "."))
    elif not filed:
        rest = (f". {account}'s own report alone books it so; the figures filed pool every "
                f"account's shares (reports/{account}_wash.sum)."
                + (f" If {account} held it, its purchase is missing from the files." if
                   h.how in MISSING else ""))
    elif h.how in MISSING:
        rest = (": a purchase is missing from the files. "
                + ("It is booked as a capital gain in that year, as if the shares had no cost "
                   "left (ITA s.40(3))" if gain else
                   "The amount waits for the next purchase's ACB" if h.later is None else
                   f"The amount is in the ACB of units bought since {_later_text(h.later)}")
                + f", which is wrong while shares are missing: {add}."
                + (f" The files trade {symbol} after it {_later_text(h.later)}."
                   if gain and h.later else ""))
    elif h.how in MOVED:
        rest = (": "
                + (f"booked as a capital gain in that year, and {h.now} keeps a cost too high by "
                   f"the amount" if gain else
                   f"the amount waits for the next purchase of {symbol}, and {h.now} keeps a "
                   f"cost too low by it")
                + (f" {_later_text(h.later)}" if h.later else "")
                + f". It belongs to {h.now}: {_moved_to(h, symbol, account)}")
    elif gain:
        rest = (", so there is no ACB to reduce: booked as a capital gain in that year "
                "(ITA s.40(3), ACB nil). If it belongs to the sold position, re-date the "
                "ADJUST before the final sale instead.")
    else:
        rest = (", so the amount waits for the NEXT purchase's ACB instead of the position "
                "that earned it (CA-ACB-13). Re-date the ADJUST before the final sale "
                "(adjusting that disposition's gain) or apply it manually.")
    # A registered account's gain after its sale is in no return and right as
    # it is: its report says it, no console.
    loud = filed and (not registered or h.how in MISSING + MOVED)
    return (f"{ATTENTION if loud else 'warning: '}{symbol} {kind} of {amount:.2f} on {day} "
            f"hits an EMPTY pool — {why}{rest}")


def read_line(line: str) -> Optional[Row]:
    """The row of an engine line (`line_text`, or an earlier release's), or
    None for any other line."""
    m = _LINE.match(line)
    if m is None:
        return None
    acct = settle = how = now = ""
    for h, rx in _WHY:
        w = rx.match(m["why"] or "")
        if w:
            how, acct, settle = h, w["acct"], w["settle"] or ""
            now = w.groupdict().get("now") or ""
            break
    w = _LATER.search(m["why"] or "")
    return Row(symbol=m["sym"], kind=m["kind"], amount=m["amt"], day=m["day"], account=acct,
               settle=settle, how=how, now=now, text=line,
               later=(w["first"] or "", w["last"] or "") if w else None)


def concise(line: str) -> Optional[str]:
    """The line in one row of a narrow terminal, the command first to act on
    (lib/stage_msg `_CONCISE`), or None for a line without its reason."""
    r = read_line(line)
    if r is None or not r.how:
        return None
    head = f"Warning: {r.symbol}: {r.kind} of {r.amount}"
    if r.missing:
        return f"{head}, no purchase — `tjs find-missing-history`"
    if r.how in MOVED:
        return f"{head}, its units are {r.now} — `tjs run --details`"
    if r.kind == ADJUST:
        return f"{head} after the sale waits for a purchase — `tjs run --details`"
    return f"{head} after the sale: a {r.day[:4]} gain — `tjs run --details`"


# ------------------------------------------------------- the passes' files

def rows_of(path: Path) -> List[Row]:
    """The rows the .diag `path` says, in its order ([] when it is not
    there: that pass said nothing)."""
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return []
    return [r for r in map(read_line, text.splitlines()) if r is not None]


def only_in(rows: Iterable[Row], others: Iterable[Row]) -> List[Row]:
    """The rows of `rows` no row of `others` is the event of, counted: two
    alike rows against one leave one."""
    left = Counter(r.key for r in others)
    out = []
    for r in rows:
        if left[r.key] > 0:
            left[r.key] -= 1
        else:
            out.append(r)
    return out


def own_missing_unsaid(own: Iterable[Row], filed: Iterable[Row]) -> List[Row]:
    """The rows an account's own pass (one of several whose shares are one
    pool) finds a purchase missing for, that the pass across the accounts
    does not: another account's shares take the amount there, or were sold
    before it (lib/readiness's advisory)."""
    said = {r.key for r in filed if r.missing}
    return [r for r in own if r.missing and r.key not in said]


def own_lines_to_show(own: Iterable[Row], filed: Optional[Iterable[Row]]) -> List[str]:
    """The lines of an account's own pass (one of several whose shares are
    one pool; no console topic there) `tjs run` shows, with the topic: a row
    whose purchase is missing that the pass across the accounts, `filed`,
    says nothing of; every row where that pass did not run (None: `tjs run
    --account`)."""
    said = {r.key for r in filed or ()}
    return [ATTENTION + r.text[len("warning: "):] for r in own
            if not r.text.startswith("warning: ATTENTION: ")
            and (filed is None or (r.missing and r.key not in said))]


def missing_rows(work: Path, sheltered: Dict[str, bool], mirrors: Iterable[str]) -> List[Row]:
    """Each cost row whose purchase is missing in the books of the accounts
    of `sheltered` ({account: whether it is a registered one}), by the pass
    whose figures are filed: for a taxable account the pass across the
    accounts where it ran (its mirror beside the account, <account><tag> for
    `mirrors`' tags), else the account's own (`tjs find-missing-history`)."""
    out: Dict[Tuple[str, ...], Row] = {}
    for a in sorted(sheltered):
        if sheltered[a] or not (Path(work) / f"{a}_gains_wash.json").is_file():
            rows = rows_of(Path(work) / f"{a}_gains.json.diag")
        else:
            rows = [r for tag in mirrors for r in rows_of(Path(work) / f"{a}{tag}")]
        for r in rows:
            if r.missing and r.account in sheltered:
                out.setdefault(r.key, r)
    return list(out.values())
