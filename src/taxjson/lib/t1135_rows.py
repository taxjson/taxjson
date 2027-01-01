"""Which row of the T1135 a holding is (tax-logic CA-RPT-19).

A row is one security held long, in one place, at some time in the year.
bin/taxjson_t1135 `walk_costs` walks the engine's pools and tells `Rows`
what it sees of each: the pool keys (a symbol; SYMBOL@ACCOUNT for a
Canadian issuer's shares held with a custodian abroad; CASH:... for an
account's cash) are the rows' names, and `Rows` keeps what a key alone
does not say:

* a ticker change carries the row to the new symbol: what the year saw of
  the holding, and the income and gains the books date before the change
  under the old one (`row_of`; backlog TJ-6511). The old symbol's own
  later holding (another company's ticker by then) is a row of its own;
* a merger is no ticker change: the old holding keeps its row, which ends
  the year at nil, and the partner's takes its cost from that day (backlog
  TJ-6512). So does a holding changed into shares that are not foreign
  property;
* which keys were held long in the year, only short, or not at all: a
  short is an obligation, and income that trails a sale of an earlier year
  is of no property held (backlog TJ-6514, TJ-6515, TJ-6516).
"""
from datetime import date as _date
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS


class _Change:
    """One ticker change of a row: `old` to `new` on `date`; `again`, the
    day `old` was next held long (None: never)."""
    __slots__ = ("date", "old", "new", "again")

    def __init__(self, date: str, old: str, new: str) -> None:
        self.date, self.old, self.new = date, old, new
        self.again: Optional[str] = None


def _within(start: str, end: str, days: int) -> bool:
    try:
        return (_date.fromisoformat(end[:10])
                - _date.fromisoformat(start[:10])).days <= days
    except ValueError:
        return False


class Rows:
    """What the year saw of each pool key (the module docstring).

    `same_security`: the (old, new) symbols a ticker change joins as one
    security by their ISIN even where the new one was held already
    (lib/t1135_issuer.Holdings `kept`)."""

    def __init__(self, same_security: Iterable[Tuple[str, str]] = ()) -> None:
        self._same = set(same_security)
        # Held at some point of the year, and held while the cost was
        # unknown: a holding at a known zero cost is still a property row,
        # and a cost unknown while held leaves the year's maximum unknown
        # even once the shares are sold (the drained pool clears its flag).
        self.held: Set[str] = set()
        self.unknown: Set[str] = set()
        # Held long, and short, at some point of the year. A key only ever
        # short is an obligation, not property.
        self.long: Set[str] = set()
        self.short: Set[str] = set()
        self._mergers: Set[Tuple[str, str]] = set()
        self._changes: List[_Change] = []
        self._since: Dict[str, str] = {}    # symbol: long since that day
        self._known: Set[str] = set()       # the engine's pools

    # ------------------------------------------------------ the holding

    def pool(self, symbol: str, date: str, long: bool) -> None:
        """The pool of `symbol` after an engine row of `date`."""
        self._known.add(symbol)
        if not long:
            self._since.pop(symbol, None)
        else:
            self._since.setdefault(symbol, date)

    def key(self, key: str, date: str, long: bool) -> None:
        """The row `key` after a step of `date`: an old symbol held long
        again after its change is a holding of its own from that day."""
        if long:
            for c in reversed(self._changes):
                if c.old == key:
                    if c.again is None:
                        c.again = date
                    break

    def saw(self, key: str, *, long: bool, short: bool, unknown: bool,
            future: bool) -> None:
        """The state of `key` at a time of the year.
        A futures contract is a row only for a cost added to it; held at nil
        cost it is a note, so never `held`."""
        if long:
            self.long.add(key)
            if not future:
                self.held.add(key)
                if unknown:
                    self.unknown.add(key)
        elif short:
            self.short.add(key)

    # ----------------------------------------------- changes and mergers

    def merges(self, old: str, new: str, date: str) -> bool:
        """Whether the change of `old` into `new` on `date` (asked before its
        rows are taken) is a merger into shares already held, not a ticker
        change. Shares of the new symbol bought no more than a week before it
        are the changed ones: one broker posts a change days after another's
        first trades under the new ticker (SPLIT_DATE_WINDOW_DAYS, how far
        apart one change's copies may lie)."""
        since = self._since.get(new)
        merger = (since is not None and (old, new) not in self._same
                  and not _within(since, date, SPLIT_DATE_WINDOW_DAYS))
        if merger:
            self._mergers.add((old, new))
        return merger

    def step(self, renames: Iterable[Tuple[str, str]], date: str,
             held: Callable[[str], bool]) -> Callable[[str, str, str], bool]:
        """The changes a step of `date` makes (`renames`: (old, new) symbols,
        no new one for a row that changes none), asked before its rows are
        taken: whether the row `key` of `old` stays where it is as `old`
        becomes `new`. It does in a merger, and where the year saw it only
        short and it is over (a short of the account's own, covered before
        the change of ticker, is not the new symbol's; backlog TJ-3284):
        `held` (long or short, in the pool now) says no."""
        now = {k for k in (*self.long, *self.short, *self._known) if held(k)} \
            if any(new and new != old for old, new in renames) else set()
        joined = {(old, new) for old, new in renames
                  if new and new != old and self.merges(old, new, date)}
        return lambda old, new, key: (old, new) in joined or (
            key in self.short and key not in now and key not in self.long)

    def changed(self, old: str, new: str, date: str, foreign: bool) -> None:
        """The row `old` is `new` from `date` on. `foreign`: it was foreign
        property under `old` (a Canadian issuer's income from before a change
        that made it foreign is no row's)."""
        for seen in (self.held, self.unknown):
            if old in seen:
                seen.discard(old)
                seen.add(new)
        for seen in (self.long, self.short):
            if old in seen:
                seen.add(new)
        if foreign:
            self._changes.append(_Change(date, old, new))

    def merged(self, old: str, new: str) -> bool:
        """Whether every change of `old` into `new` was a merger: what was
        said of the one is not said of the other."""
        return ((old, new) in self._mergers
                and not any((c.old, c.new) == (old, new) for c in self._changes))

    def row_of(self, key: str, date: str) -> str:
        """The row an amount the books date `date` under `key` belongs to:
        `key`'s own holding of that day, followed through the ticker changes
        after it. One dated after the change under the old symbol (a dividend
        that trails in) is the changed holding's too, until the old symbol is
        held again."""
        for c in self._changes:
            if c.old == key and (c.again is None or date < c.again
                                 or date <= c.date):
                key = c.new
        return key

    # ------------------------------------------------------ what is no row

    def short_only(self) -> List[str]:
        return sorted(self.short - self.long)

    def no_row(self, key: str, symbol: str, gain: float) -> Optional[str]:
        """Why a year's income or gain on `key` (a holding of `symbol`), which
        has no cost on the form, is no row either: "short" (held only short in
        the year), "not_held" (held at no time of it), else None: a row at no
        cost. That is a futures contract held long; a symbol no pool of the
        engine's ever had (income with no purchase in the files: history may
        be missing); and a gain in an account abroad that the books never show
        holding the shares it sold (how they came there is what is missing)."""
        if key in self.long:
            return None
        if key in self.short:
            return "short"
        if symbol not in self._known or (key != symbol and abs(gain) >= 0.005):
            return None
        return "not_held"
