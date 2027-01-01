"""The order of one moment's rows that several downloads of one account hold.

Rows with one date and time are booked in the order their file lists them
(tax-logic CA-DATE-14 / US-DATE-13). Where two downloads overlap on a day,
the duplicate-rows rule keeps one copy of each row, and the copies kept come
from whichever file is named first: put one file's after the other's, they
could stand in an order no download gives, a later purchase before the day's
sale (backlog TJ-6290). `moment_order` gives the rows the order the downloads
agree on, and only where they settle it: a file read upside down, or two
trades taken for one row, must not move a day that was right. Which rows are
copies was decided before it (bin/taxjson_sort `plan_dedup`). Rows are
numbers here: no broker, no money, no text.
"""
import heapq
import itertools
from collections import Counter
from typing import (Any, Callable, Container, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional,
                    Sequence, Set, Tuple)

# The ways of telling which of a day's alike fills a download holds, and the
# downloads of unshown direction read both ways, that are tried before the
# downloads are said to give no order.
_MAX_WAYS = 256
_MAX_FREE = 4

# (MIXED: an account whose downloads show both.)
NEWEST, OLDEST, MIXED = "newest", "oldest", "mixed"


class Listing(NamedTuple):
    """How one download lists its rows. `way`: NEWEST or OLDEST first, by
    its dates; "" where they do not show it. `unshown`: the days (with
    `grouped`, "day symbol") whose rows were read without a date showing
    their direction. `grouped`: the export lists each security apart
    (Webull), so its order says nothing between two of them."""
    way: str = ""
    unshown: FrozenSet[str] = frozenset()
    grouped: bool = False


def listing_of(rows: Iterable[Tuple[str, str, str, Optional[int], bool]],
               grouped: bool = False) -> Optional[Listing]:
    """The `Listing` of one download, from its booked rows in the order the
    parse gave them: (day, clock, symbol, line of the file, whether a trade),
    the clock "" for a broker that prints none. A
    parser reads a newest-first export bottom-up, its lines going down, only
    where the dates say so (base `newest_first`); lines that go up are taken
    as listed whether or not a date bears it out. None when a row has no
    line."""
    parts: Dict[str, List[Tuple[int, str, str]]] = {}
    days: Dict[Tuple[str, str], List[int]] = {}
    for day, clock, symbol, line, is_trade in rows:
        if line is None:
            return None
        part = symbol if grouped else ""
        parts.setdefault(part, []).append((line, day, clock))
        if is_trade:
            days.setdefault((part, day), []).append(line)
    ways: Dict[str, str] = {}
    for part, listed in parts.items():
        dates = [when for _line, *when in sorted(listed)]
        if any(d != dates[0] for d in dates):
            ways[part] = (OLDEST if dates == sorted(dates) else
                          NEWEST if dates == sorted(dates, reverse=True) else "")
    way = next(iter(ways.values())) if len(set(ways.values())) == 1 else ""
    unshown = set()
    for (part, day), lines in days.items():
        read = (NEWEST if lines == sorted(lines, reverse=True) else
                OLDEST if lines == sorted(lines) else "")
        if len(lines) > 1 and read != NEWEST and read != (ways.get(part, way) or "-"):
            unshown.add(f"{day} {part}" if grouped else day)
    return Listing(way, frozenset(unshown), grouped)


class MomentOrder(NamedTuple):
    """`rows`: the order they are booked in. `doubt(x, y)`: why the downloads
    do not bear out x before y, or "": AGAINST (two list them in two orders,
    `sides(x, y)` those two), CLASH (what the downloads list and the days they
    cover give no order that holds them all), INFERRED (only the days covered say it), UNSHOWN
    (only a file whose direction is not known says it) or UNKNOWN (nothing
    does)."""
    rows: List[int]
    doubt: Callable[[int, int], str]
    sides: Callable[[int, int], Optional[Tuple[str, str]]]


AGAINST, CLASH, INFERRED = "against", "clash", "inferred"
UNSHOWN, UNKNOWN = "unshown", "unknown"

# An order, and each row's followers as a bit set over their places in it.
_Order = Tuple[List[int], Dict[int, int]]


def _is_within(short: Sequence[Any], long_: Sequence[Any]) -> bool:
    """`short` is `long_` with some of its items left out."""
    rest = iter(long_)
    return all(any(x == y for y in rest) for x in short)


def _turned(word: Sequence[int], alike: Mapping[int, Tuple[Any, int]]) -> List[int]:
    """A download's rows read the other way round; alike fills keep the
    order of their numbers."""
    fills: Dict[Any, List[int]] = {}
    for r in sorted(word, key=lambda r: -alike[r][1]):
        fills.setdefault(alike[r][0], []).append(r)
    return [fills[alike[r][0]].pop() for r in reversed(word)]


def _linear(today: Sequence[int], edges: Set[Tuple[int, int]]) -> Optional[_Order]:
    """An order of `today`'s rows that keeps every edge (first, then), the
    nearest to today's, and each row's followers as a bit set over their
    places in `today`; None when the edges go round in a circle."""
    at = {r: i for i, r in enumerate(today)}
    after: Dict[int, List[int]] = {r: [] for r in today}
    waits = dict.fromkeys(today, 0)
    for a, b in edges:
        after[a].append(b)
        waits[b] += 1
    ready = [at[r] for r in today if not waits[r]]
    heapq.heapify(ready)
    out: List[int] = []
    while ready:
        r = today[heapq.heappop(ready)]
        out.append(r)
        for b in after[r]:
            waits[b] -= 1
            if not waits[b]:
                heapq.heappush(ready, at[b])
    if len(out) < len(today):
        return None
    follow: Dict[int, int] = {}
    for r in reversed(out):
        bits = 0
        for b in after[r]:
            bits |= 1 << at[b] | follow[b]
        follow[r] = bits
    return out, follow


def _ways(words: Mapping[str, Sequence[int]], alike: Mapping[int, Tuple[Any, int]]
          ) -> List[Dict[str, List[int]]]:
    """The downloads' lists, each way their alike fills can be told apart.
    A parse numbers a file's own alike fills from its first, so a download
    that begins after the day's first purchase calls the second one the
    first: which of the day's its fills are is any choice that keeps their
    order. Where a file holds a later number without the ones before it, the
    numbers are the broker's own (IB's executions) and stand. [] when there
    are too many ways to try."""
    fills: Dict[Any, List[int]] = {}
    for r in {r for w in words.values() for r in w}:
        fills.setdefault(alike[r][0], []).append(r)
    held: Dict[Tuple[str, Any], List[int]] = {}
    for f, w in words.items():
        for place, r in enumerate(w):
            held.setdefault((f, alike[r][0]), []).append(place)
    own = {kind for (f, kind), places in held.items()
           if [alike[words[f][p]][1] for p in places] != list(range(1, len(places) + 1))}
    slots: List[Tuple[str, List[int], List[Tuple[int, ...]]]] = []
    ways = 1
    for (f, kind), places in held.items():
        rows = sorted(fills[kind], key=lambda r: alike[r][1])
        if kind in own or len(places) == len(rows):
            continue
        choices = list(itertools.islice(itertools.combinations(rows, len(places)), _MAX_WAYS + 1))
        ways *= len(choices)
        if ways > _MAX_WAYS:
            return []
        slots.append((f, places, choices))
    out: List[Dict[str, List[int]]] = []
    for pick in itertools.product(*(c for _f, _p, c in slots)):
        way = {f: list(w) for f, w in words.items()}
        for (f, places, _c), rows_ in zip(slots, pick):
            for p, r in zip(places, rows_):
                way[f][p] = r
        out.append(way)
    return out


class _Moment:
    """One moment's rows and what the downloads say of them (`moment_order`'s
    arguments), with `kind`, what a row's alike fills share."""

    def __init__(self, today: Sequence[int], alike: Mapping[int, Tuple[Any, int]],
                 ends: FrozenSet[str], starts: FrozenSet[str], security: Mapping[int, Any]):
        self.today, self.alike = list(today), alike
        self.ends, self.starts = ends, starts
        self.at = {r: i for i, r in enumerate(today)}
        self.kind = {r: alike[r][0] for r in today}
        self.security = {r: security.get(r) for r in today}

    def nearest(self, orders: Iterable[_Order]) -> List[int]:
        return min((r for r, _f in orders), key=lambda rows: [self.at[r] for r in rows])

    def _fits(self, f: str, word: Sequence[int], rows: Sequence[int]) -> bool:
        """Download `f`'s rows agree with the whole moment's `rows`, security
        by security (between two securities the order moves no gain): its
        first ones where it ends here, its last where it begins here."""
        for s in {self.security[r] for r in word}:
            part = [self.kind[r] for r in word if self.security[r] == s]
            whole = [self.kind[r] for r in rows if self.security[r] == s]
            if not (part == whole[:len(part)] if f in self.ends else
                    part == whole[-len(part):] if f in self.starts else
                    _is_within(part, whole)):
                return False
        return True

    def upside_down(self, word: Sequence[int], rows: Sequence[int],
                    settled: Mapping[int, int]) -> bool:
        """A download taken before the day was over holds the day's first rows
        (`word`, whatever order it lists them in). Whether for some security
        `rows` has them as its last ones, with one that `word` lacks settled
        before one of them: the list that settles it is upside down."""
        for s in {self.security[r] for r in word}:
            mine = [r for r in word if self.security[r] == s]
            part = Counter(self.kind[r] for r in mine)
            whole = [self.kind[r] for r in rows if self.security[r] == s]
            bits = sum(1 << self.at[r] for r in set(mine))
            if (part != Counter(whole[:len(mine)]) and part == Counter(whole[-len(mine):])
                    and any(settled[r] & bits for r in rows
                            if self.security[r] == s and not bits >> self.at[r] & 1)):
                return True
        return False

    def orders(self, words: Mapping[str, Sequence[int]], unshown: FrozenSet[str]
               ) -> Optional[Tuple[List[_Order], List[_Order]]]:
        """The orders that agree with every list, and those of them that agree
        with the days covered too; none where they fit no order. None when
        there are too many ways to try."""
        whole = [f for f, w in words.items() if len(set(w)) == len(self.today)]
        whole = [f for f in whole if f not in unshown] or whole
        if whole:
            rows = min((list(words[f]) for f in whole), key=lambda w: [self.at[r] for r in w])
            if not all(self._fits(f, w, rows) for f, w in words.items()):
                return [], []
            got = _linear(self.today, set(zip(rows, rows[1:])))
            return ([got], [got]) if got else ([], [])
        fills: Dict[Any, List[int]] = {}
        for r in sorted(self.today, key=lambda r: self.alike[r][1]):
            fills.setdefault(self.kind[r], []).append(r)
        chain = {p for rows_ in fills.values() for p in zip(rows_, rows_[1:])}
        ways = _ways(words, self.alike)
        plain: List[_Order] = []
        dated: List[_Order] = []
        for way in ways:
            edges = chain | {p for w in way.values() for p in zip(w, w[1:])}
            got = _linear(self.today, edges)
            if got is None:
                continue
            plain.append(got)
            for f, w in way.items():
                lacks = set(self.today) - set(w)
                if f in self.ends:
                    edges |= {(w[-1], r) for r in lacks}
                if f in self.starts:
                    edges |= {(r, w[0]) for r in lacks}
            got = _linear(self.today, edges)
            if got is not None:
                dated.append(got)
        return (plain, dated) if ways else None

    def settled(self, orders: Sequence[_Order]) -> Dict[int, int]:
        """Each row's followers in every one of `orders`."""
        out: Dict[int, int] = {}
        for r in self.today:
            bits = -1
            for _rows, follow in orders:
                bits &= follow[r]
            out[r] = bits
        return out

    def placed(self, rows: Sequence[int], settled: Mapping[int, int],
               shared: Container[Any]) -> List[int]:
        """Today's order with each security's rows as `rows` has them, in the
        places that security's rows held: a row that changes places with
        another security's would pass whatever stands between them that is
        not of these downloads. A security of `shared` keeps today's order,
        and one of which `rows` would put two rows the other way round that
        the downloads do not settle."""
        out = list(self.today)
        places: Dict[Any, List[int]] = {}
        for p, r in enumerate(self.today):
            places.setdefault(self.security[r], []).append(p)
        for name, held in places.items():
            mine = [r for r in rows if self.security[r] == name]
            if name not in shared and self._moves_only(mine, settled):
                for p, r in zip(held, mine):
                    out[p] = r
        return out

    def _moves_only(self, mine: Sequence[int], settled: Mapping[int, int]) -> bool:
        """Every two of one security's rows `mine` that stand the other way
        round than today are ones the downloads settle."""
        later = 0
        for r in reversed(mine):
            if later & ((1 << self.at[r]) - 1) & ~settled[r]:
                return False
            later |= 1 << self.at[r]
        return True


def moment_order(today: Sequence[int], words: Mapping[str, Sequence[int]],
                 alike: Mapping[int, Tuple[Any, int]],
                 ends: FrozenSet[str] = frozenset(), starts: FrozenSet[str] = frozenset(),
                 gaps: FrozenSet[str] = frozenset(), unshown: FrozenSet[str] = frozenset(),
                 account_way: str = "", security: Optional[Mapping[int, Any]] = None,
                 midday: FrozenSet[str] = frozenset(),
                 shared: Container[Any] = (), one_account: bool = True) -> MomentOrder:
    """The order of the rows `today` (as the books hold them now), each kept
    row of one moment, from the downloads that list them (`words`: each
    file's rows of the moment, a copy as the row kept for it, in its order).

    - A download that holds them all gives the order; else an order that
      agrees with every download's list. `alike` is each row's (content,
      number among its alike fills): alike fills are told apart by the order
      alone (`_ways`).
    - A download covers one stretch of time: one whose rows end in this
      moment (`ends`: it has earlier days, nothing later) has every row it
      lacks after its own, one whose rows begin in it (`starts`) before its
      own. An order that breaks this is none: a file was read upside down,
      or two trades were taken for one row. One of `gaps` reaches past both
      ends and lacks a row all the same: only a whole download is believed
      beside it.
    - The direction of one of `unshown` is not known. It is read as the
      account's other downloads list (`account_way`), else as its parse read
      it; an order that needs that reading, where the other one fits the
      rest too, is not settled. One of `midday` holds this moment alone and
      lacks a row of it: it was taken before the day was over, so the rows it
      lacks came after its own. That moves no row, but an order that has them
      all before its own is none. Nor is a whole download's order that a
      file of `unshown`, read as the account's others list, contradicts
      (read either way, where they are MIXED). A download sorted again by
      date shows a direction its days do not have.
    - What is not settled keeps today's order, as does a security when an
      order would move two of its rows that are not. `security`: each row's;
      rows of two are never compared. `shared`: the securities whose order
      these downloads cannot settle, a file that is none of them holding rows
      of the moment too: they stay as they were booked, and nothing is said
      of a pair these downloads list the other way round.
    - Not `one_account`: the downloads may be two accounts', and one's list
      tells nothing of the other's rows. Today's order stays whole, and a
      pair is settled only where one download lists it as booked."""
    m = _Moment(today, alike, ends, starts, security or {})
    sure = {f: w for f, w in words.items() if f not in unshown}
    if not one_account:
        kept = _as_today(m, sure, UNKNOWN)

        def open_(x: int, y: int) -> str:
            both = {r for r in today if m.kind[r] in (m.kind[x], m.kind[y])}
            why = kept.doubt(x, y)
            # (One file lists them both, and may list them upside down.)
            return UNSHOWN if why == UNKNOWN and any(both <= set(words[f]) for f in unshown) else why
        return kept._replace(doubt=open_)
    free = [f for f in sorted(words) if f in unshown and len({m.kind[r] for r in words[f]}) > 1]
    whole = any(len(set(w)) == len(today) for w in sure.values())
    mixed, account_way = account_way == MIXED, "" if account_way == MIXED else account_way
    first = account_way == NEWEST
    readings: List[Optional[Tuple[List[_Order], List[_Order]]]] = []
    if len(free) <= _MAX_FREE and (whole or not gaps):
        for turn in itertools.product((first, not first), repeat=len(free)):
            turned = {f for f, t in zip(free, turn) if t}
            readings.append(m.orders({f: _turned(w, alike) if f in turned else w
                                      for f, w in words.items()}, unshown))
            if readings[-1] is None or whole and (
                    account_way or bool(readings[-1][1]) != mixed):
                break
    tried = [r for r in readings if r is not None]
    if not tried or len(tried) < len(readings):
        return _as_today(m, sure, UNKNOWN)
    # Beside a whole download any reading of the others that fits will do,
    # where the account shows no direction: the last tried.
    plain, dated = tried[-1] if whole else tried[0]
    if not dated:
        return _as_today(m, sure, CLASH)
    others = [] if whole else tried[1:]
    found = m.settled(dated + [o for _p, d in others for o in d])
    listed = m.settled(plain + [o for p, _d in others for o in p if not account_way])
    likely = m.settled(dated)
    rows = m.placed(m.nearest(dated), found, shared)
    if any(m.upside_down(words[f], rows, found) for f in midday):
        return _as_today(m, sure, CLASH)

    def doubt(x: int, y: int) -> str:
        at = m.at[y]
        if found[x] >> at & 1:
            return "" if listed[x] >> at & 1 else INFERRED
        if found[y] >> m.at[x] & 1:
            # (Settled the other way, with a move that is not.)
            return "" if m.security[x] in shared else CLASH
        if likely[x] >> at & 1:
            return "" if account_way and listed[x] >> at & 1 else UNSHOWN
        return UNSHOWN if likely[y] >> m.at[x] & 1 else UNKNOWN
    return MomentOrder(rows, doubt, lambda x, y: None)


def _as_today(m: _Moment, sure: Mapping[str, Sequence[int]], why: str) -> MomentOrder:
    """Today's order, and what the downloads of a known direction (`sure`)
    say of it. A pair is borne out when one of them holds every fill of
    both kinds, none lists them another way and `why` is not CLASH."""
    def places(rows: Sequence[int]) -> Dict[Any, List[int]]:
        out: Dict[Any, List[int]] = {}
        for p, r in enumerate(rows):
            out.setdefault(m.kind[r], []).append(p)
        return out
    booked = places(m.today)
    held = {f: places(w) for f, w in sorted(sure.items())}

    def listed(at: Mapping[Any, List[int]], a: Any, b: Any) -> List[Any]:
        return [k for _p, k in sorted([(p, 0) for p in at.get(a, ())]
                                      + [(p, 1) for p in at.get(b, ())])]

    def split(x: int, y: int) -> Tuple[List[str], List[str]]:
        """The downloads that list the two as booked, and otherwise."""
        a, b = m.kind[x], m.kind[y]
        want = listed(booked, a, b)
        two = [f for f, at in held.items() if a in at and b in at]
        good = [f for f in two if _is_within(listed(held[f], a, b), want)]
        return good, [f for f in two if f not in good]

    def sides(x: int, y: int) -> Optional[Tuple[str, str]]:
        good, bad = split(x, y)
        return (good[0], bad[0]) if good and bad else None

    def doubt(x: int, y: int) -> str:
        good, bad = split(x, y)
        if bad:
            return AGAINST if good else CLASH
        if why == CLASH:
            return CLASH
        a, b = m.kind[x], m.kind[y]
        whole = any(all(len(held[f][k]) == len(booked[k]) for k in (a, b)) for f in good)
        return "" if whole else why
    return MomentOrder(list(m.today), doubt, sides)
