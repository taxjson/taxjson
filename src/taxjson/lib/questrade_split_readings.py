"""The merge's second reading of the Questrade split rows (tax-logic
CA-XLIST-02 / US-XLIST-02; backlog TJ-5947, TJ-6260,
TJ-5948, TJ-6303). The books are booked as before: the account's base
merge (bin/taxjson_merge2 `_say_questrade_split_readings`) hands `readings` a copy
of its rows and the parse's evidence (lib/listing_evidence: the sidecar
work/<account>_questrade_split_evidence.state), and the placement rule
(lib/listing_placement `place`) reads the copy. Where it books other
units than the books, or cannot tell which lines a split is of, one
finding (a headline and its detail: what is booked, the other reading, the
rows and the reason) goes in work/<account>_split_findings.state
(`write_findings`); no line to write is offered, and nothing is booked
here. The run, `tjs sum` and `tjs form-export` say the findings (`said`)
but where another taxable account's split scales the lines (the books
across accounts are then not the account's own rows). A fault here is the
caller's one finding that the check did not run (bin/taxjson_merge2
`_READINGS_FAILED`)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from taxjson.lib import listing_placement as LP
from taxjson.lib.listing_evidence import FAILED, SIDECAR_KIND

# The last line of every reading: the person reads the statement; a check
# that books nothing offers no line to write (TJ-5947).
TO_THE_STATEMENT = ("Check the broker's statement for the units on each line after the "
                    "split; no line is offered for it.")
# The findings beside the account's books (`write_findings`, `said`).
FINDINGS_SUFFIX = "_split_findings.state"
FINDINGS_KIND = "split_findings"
# Say the count shape too: the rule books the lines the books do, and the
# rows' "ON N SHS" is not what those lines hold (provisional: owner
# question, TJ-6343).
SAY_COUNT = True
# Units equal within this much.
_TOL = 1e-6
# The kinds kept as the parse booked them whose other reading is said
# (the rule cannot settle them: lib/listing_placement AS_THE_BASE).
_CANNOT_TELL_KINDS = ("J", "empty line", "gap A", "ratio", "rows' ratio")
# The kinds whose question is which lines the split is of: none where the
# root holds one line (its count may still be off).
_WHICH_LINES_KINDS = ("J", "empty line", "ratio", "rows' ratio", "R3 no set", "R3 several sets",
                      "R4 sign", "Q8")
# A headline names at most this many pools, then `+N`.
_SHOWN = 2


class ReadingError(Exception):
    """A sidecar that cannot be read, or that joins no split row: the
    check did not run (said, never silence)."""


def rule_id(country: Any) -> str:
    """The rule the lines cite: CA-XLIST-02, US-XLIST-02 in a US project
    (the country read through lib/country)."""
    from taxjson.lib.country import is_usa
    from taxjson.rules import ids as R
    return R.US_XLIST_02 if is_usa(country) else R.CA_XLIST_02


def read_sidecars(paths: Iterable[Any]) -> List[Dict[str, str]]:
    """The entries with evidence of the parse's sidecars at `paths`, in
    their order. A file missing or not the parse's, or a row whose
    evidence the parse could not read (FAILED): ReadingError."""
    out: List[Dict[str, str]] = []
    for p in paths or ():
        p = Path(p)
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ReadingError(f"{p.name}: {e}") from None
        rows = doc.get("rows") if isinstance(doc, dict) else None
        if not isinstance(doc, dict) or doc.get("kind") != SIDECAR_KIND or not isinstance(rows, list):
            raise ReadingError(f"{p.name} is not the parse's split evidence")
        for e in rows:
            if not isinstance(e, dict) or not all(
                    isinstance(e.get(k), str) for k in ("source", "id", "evidence")):
                raise ReadingError(f"{p.name}: an entry without its source, id or evidence")
            if e["evidence"] == FAILED:
                raise ReadingError(f"the parse could not read the split row {e['id']} of "
                                   f"{e['source']}")
            if e["evidence"]:
                out.append({"source": e["source"], "source_key": str(e.get("source_key") or ""),
                            "id": e["id"], "evidence": e["evidence"]})
    return out


def _join(rows: Sequence[Any], entries: Sequence[Dict[str, str]],
          cut: Sequence[Any], unlabel: Callable[[str], str]) -> Dict[int, str]:
    """{id(row): evidence} of the SPLIT rows the entries name, by (source,
    its key, id: a dedup relabel `<id>~N` read as its id), in order. An
    entry whose row the dedup dropped (a copy in another export) joins
    nothing; entries none of which joins a split row of the rows or of
    the opening cut (`cut`) are ReadingError. `unlabel`: an id without
    its dedup relabel (the caller's: bin/taxjson_sort `_RELABEL`)."""
    queue: Dict[Tuple[str, str, str], List[str]] = {}
    for e in entries:
        queue.setdefault((e["source"], e["source_key"], e["id"]), []).append(e["evidence"])
    out: Dict[int, str] = {}
    seen = False
    for t in list(rows) + list(cut):
        if str(getattr(t, "action", "") or "") != "SPLIT":
            continue
        k = (str(t.source or ""), str(t.source_key or ""), unlabel(str(t.id or "")))
        q = queue.get(k)
        if q is None:
            continue
        seen = True
        if q and not any(t is c for c in cut):
            out[id(t)] = q.pop(0)
    if entries and not seen:
        raise ReadingError(f"no split row of {entries[0]['source']} reached the merge")
    return out


@dataclass
class _Finding:
    """One event to say: its verdict, the units per pool (B: the books, O:
    the other reading; 0 the morning of its first day, 1 the evening of
    its last), the shape, and the reason lines of the other reading."""
    v: Any
    shape: str
    b1: Dict[str, float]
    o1: Dict[str, float] = field(default_factory=dict)
    reasons: List[str] = field(default_factory=list)
    why: str = ""
    # The day the units are read after (a hand line's after the rows).
    asof: str = ""
    # The count shape's figures, as the books hold them, and its day.
    stated: float = 0.0
    held: float = 0.0
    day: str = ""


def readings(rows: List[Any], *, evidence: Sequence[Dict[str, str]],
             map_file: Optional[str], to_base: bool, country: Any,
             lines: Dict[Tuple[str, str], int], cut: Sequence[Any] = (),
             unlabel: Callable[[str], str] = lambda i: i) -> List[Dict[str, Any]]:
    """The findings of the folder's Questrade split rows (module
    docstring), each {"head", "detail", "lines", "to"} (`_Ctx.text`):
    `rows`, the caller's own copy of the merge's rows after the map and
    the opening cut-off; `evidence`, the sidecars' entries
    (`read_sidecars`); `map_file`, the merge's map (a row its DELETE line
    names is no row of the merge: its entry joins nothing); `to_base`, a
    base-currency merge; `lines`, the .tt lines of the rows
    (`source_lines_of`); `cut`, the rows the opening cut-off left out
    (joined, never read); `unlabel`, a row's id without the dedup's
    relabel (`_join`)."""
    from taxjson.lib.listing_evidence import read_evidence
    from taxjson.lib.ticker_map_rules import merge_renames
    tmap = None
    if map_file:
        from taxjson.lib.map_file import parse_map_file
        tmap = parse_map_file(Path(map_file))[0]
    if tmap is not None and tmap.delete:
        # (TJ-5947) the rows of a ticker the map deletes never reach the merge
        evidence = [e for e in evidence
                    if str((read_evidence(e["evidence"]) or {}).get("at") or "") not in tmap.delete]
    joined = _join(rows, evidence, cut, unlabel)
    if not joined:
        return []
    mapped = merge_renames(tmap, to_base=to_base) if tmap else {}
    pools = merge_renames(tmap, to_base=True) if tmap else {}
    distinct = set(tmap.distinct) if tmap else set()
    base = list(rows)
    done = LP.place(list(rows), evidence=joined, mapped=mapped, pools=pools,
                    distinct=distinct, lines=lines)
    ctx = _Ctx(base, done.rows, pools, mapped, rule_id(country))
    out: List[Dict[str, Any]] = []
    for v in done.events:
        f = ctx.finding(v, done.events)
        if f is not None:
            out.append(ctx.text(f))
    return out


def _view(rows: Iterable[Any]) -> List[Dict[str, Any]]:
    """The fields lib/positions_check `positions_on` reads, of each row,
    and its broker account (`acct`: the hashed id, '' on a hand line)."""
    return [{"action": t.action, "date": t.date, "date_settle": t.date_settle, "time": t.time,
             "symbol": t.symbol, "symbol_new": t.symbol_new, "quantity": t.quantity, "_id": id(t),
             "acct": str(getattr(t, "source_account", "") or "")}
            for t in rows]


def _g(x: float) -> str:
    return f"{x:g}"


def _ratio(x: float) -> str:
    return f"{float(x):.12g}"


class _Ctx:
    """What the findings are read against: the books' rows (`base`), the
    reading's (`done`), the map's pools and renames, the rule's id."""

    def __init__(self, base: List[Any], done: List[Any], pools: Dict[str, str],
                 mapped: Dict[str, str], rid: str) -> None:
        self.base, self.done = base, done
        self.bview, self.dview = _view(base), _view(done)
        self.pools, self.mapped, self.rid = pools, mapped, rid

    def pool_of(self, sym: str) -> str:
        return self.pools.get(sym, sym)

    def members(self, pool: str) -> List[str]:
        return sorted({pool} | {s for s, p in self.pools.items() if p == pool})

    def units(self, view: List[Dict[str, Any]], syms: Set[str], day: str, *,
              before: bool) -> Dict[str, float]:
        """{pool: units} of the lines `syms` in `view` on `day`
        (`before`: that morning; else that evening)."""
        from taxjson.lib.positions_check import positions_on
        sub = [r for r in view if str(r["symbol"] or "") in syms
               or str(r["symbol_new"] or "") in syms]
        out: Dict[str, float] = {}
        for s, q in positions_on(sub, day, before=before).items():
            if s in syms:
                p = self.pool_of(s)
                out[p] = out.get(p, 0.0) + q
        return {p: q for p, q in out.items() if abs(q) > 1e-9}

    # -- the shape of one verdict

    def finding(self, v: Any, events: Sequence[Any]) -> Optional[_Finding]:
        ev = v.event
        syms = set(v.syms) | {s for s, *_ in v.plan}
        b0 = self.units(self.bview, syms, ev.day, before=True)
        b1 = self.units(self.bview, syms, ev.last, before=False)
        o0 = self.units(self.dview, syms, ev.day, before=True)
        o1 = self.units(self.dview, syms, ev.last, before=False)
        if v.outcome == LP.PLACED and _differs(b0, b1, o0, o1):
            f = _Finding(v, "two", b1, o1)
            self._placed(f)
            return f
        undecided = v.outcome == LP.CANNOT_TELL or (v.outcome == LP.AS_BOOKED
                                                    and v.kind in _CANNOT_TELL_KINDS)
        if undecided and (v.kind not in _WHICH_LINES_KINDS or len(self._lines(v)) > 1):
            return self._cannot_tell(v, syms, b0, b1, events)
        # (one line of the root: which lines it is of is no question; its
        # count may still be off)
        if SAY_COUNT and (undecided or v.kind == "missing" or (
                v.stated is not None and v.held is not None
                and abs(v.stated - v.held) > _TOL * max(1.0, abs(v.stated)))):
            return self._count(v, syms, b1)
        return None

    def _count(self, v: Any, syms: Set[str], b1: Dict[str, float]) -> Optional[_Finding]:
        """(provisional: owner question, TJ-6343) The count shape: on a day of
        the event's rows, the shares they state against what the books
        hold that morning, of the lines those rows book on, each of their
        broker accounts' units and the hand lines' (a long and a short
        count both); another line's or another broker's units are not what
        the rows count, and rows of another day count after its split."""
        by_day: Dict[str, List[Any]] = {}
        for r in v.event.rows:
            by_day.setdefault(r.day, []).append(r)
        for day in sorted(by_day):
            rows = by_day[day]
            on = {self.pool_of(str(r.tx.symbol or "")) for r in rows}
            held = sum(abs(u) for part in self._own(rows)
                       for p, u in self.units(part, syms, day, before=True).items() if p in on)
            stated = sum(r.n or 0.0 for r in rows)
            if abs(stated - held) > _TOL * max(1.0, stated):
                return _Finding(v, "count", b1, stated=stated, held=held, day=day)
        return None

    def _lines(self, v: Any) -> Set[str]:
        """The pools the event could be of: those of its root holding
        units, and those its rows book on."""
        return ({p for p, (_c, u) in v.pools.items() if abs(u) > 1e-9}
                | set(self._rows_on(v)))

    def _own(self, rows: Sequence[Any]) -> List[List[Dict[str, Any]]]:
        """The books' rows of each of `rows`' broker accounts, then the
        hand lines' (no broker account)."""
        accts = sorted({str(getattr(r.tx, "source_account", "") or "") for r in rows} - {""})
        return [[x for x in self.bview if x["acct"] == a] for a in accts + [""]]

    def _rows_on(self, v: Any) -> List[str]:
        """The pools the event's rows book on in the books."""
        return sorted({self.pool_of(str(r.tx.symbol or "")) for r in v.event.rows})

    def _cannot_tell(self, v: Any, syms: Set[str], b0: Dict[str, float],
                     b1: Dict[str, float], events: Sequence[Any]) -> _Finding:
        """A case the rule cannot settle: its other reading's units where one
        is built (`_other`), else the case in one line."""
        built = self._other(v, syms, events)
        if built is not None:
            view, reasons, asof = built
            if asof > v.event.last:
                # A hand line dated after the rows: both readings after it.
                b1 = self.units(self.bview, syms, asof, before=False)
            o0 = self.units(view, syms, v.event.day, before=True)
            o1 = self.units(view, syms, asof, before=False)
            if _differs(b0, b1, o0, o1):
                return _Finding(v, "two", b1, o1, reasons=reasons, asof=asof)
        return _Finding(v, "cannot", b1, why=self._why(v))

    def _why(self, v: Any) -> str:
        ev = v.event
        n = sum(r.n or 0.0 for r in ev.rows)
        kept = sum((r.n or 0.0) + r.q for r in ev.rows)
        held = ", ".join(f"{p} {_g(u)}" for p, (c, u) in sorted(v.pools.items()) if c != "X")
        if v.kind == "R3 no set":
            return (f"the rows are stated on {_g(n)} shares; no line or set of lines of {ev.root} "
                    f"holds that many" + (f": {held}" if held else ""))
        if v.kind == "R3 several sets":
            return f"the rows' {_g(n)} shares fit more than one set of lines: {held}"
        if v.kind == "R4 sign":
            # (the rule's own words: long and short lines, or short by
            # another size than the rows state), with every line's units
            every = ", ".join(f"{p} {_g(u)}" for p, (_c, u) in sorted(v.pools.items())
                              if abs(u) > 1e-9)
            return (v.why or LP.NAMED_REFUSALS["R4 sign"]) + (f": {every}" if every else "")
        if v.kind == "Q8":
            return (f"the rows keep {_g(kept)} of {_g(n)} shares on {len(v.pools)} lines: which "
                    "line took the rounding is not told")
        if v.kind in ("Q3", "R5 before"):
            hand = [o for o in v.hand if o.role in ("late", "far", "moved")]
            if hand:
                lines = _and([f"{o.where} (SPLIT {o.date} {o.symbol} x{_g(o.ratio)})" for o in hand])
                return (f"{lines} {'is' if len(hand) == 1 else 'are'} 8 to 60 days from the rows: "
                        "this split entered on another day, or a split of its own")
        return LP.AS_THE_BASE.get(v.kind) or LP.NAMED_REFUSALS.get(v.kind) or v.why or v.kind

    # -- the other reading of a case kept as booked

    def _other(self, v: Any, syms: Set[str], events: Sequence[Any]
               ) -> Optional[Tuple[List[Dict[str, Any]], List[str], str]]:
        """(the books' rows with the other reading, its reason lines, the
        day its units are read after) of a case the rule cannot settle, or
        None where it has no one other reading of the rows. The rows of
        no one ratio (the ratio kinds: a long and a short, two splits
        read as one event) have none: their sum is no ratio."""
        ev = v.event
        mine = {id(r.tx) for r in ev.rows}
        if v.kind in ("J", "empty line") and len(v.settle) == 1:
            to = v.settle[0]
            view = [dict(r) for r in self.bview]
            reasons = []
            for r in ev.rows:
                listing = self._listing(to, r.side)
                for x in view:
                    if x["_id"] == id(r.tx):
                        x["symbol"] = self.mapped.get(listing, listing)
                held = v.pools.get(to, ("", 0.0))[1]
                if v.kind == "J":
                    # (nothing of the booked line's units: the rows cannot
                    # show what a line holds under an earlier name, TJ-5947)
                    why = (f"{to} holds the row's {_g(r.n or 0.0)} shares in "
                           f"{_cur_of(to) or 'another currency'}")
                else:
                    name = _names_of(r).get(to) or _names_of(r).get(listing)
                    why = (f"{to} holds the row's {_g(held)} shares"
                           + (f", under the name {name}" if name else "")
                           + "; a renamed company keeps its line: then the booking is right")
                reasons.append(f"- {r.where}: {to} x{_g(float(r.tx.quantity or 0.0))} ({why})")
            return view, reasons, ev.last
        if v.kind in ("Q3", "R5 before"):
            hands = [o for o in v.hand if o.role in ("late", "far", "moved")]
            if len(hands) != 1 or hands[0].tx is None:
                return None
            o = hands[0]
            if self.pool_of(str(o.symbol or "")) not in self._rows_on(v):
                # The hand line splits a line no row books: left out, the
                # split would reach that line not at all, which is no
                # reading of the rows (TJ-5947).
                return None
            view = [dict(r) for r in self.bview if r["_id"] != id(o.tx)]
            reasons = [f"- {o.where} (SPLIT {o.date} {o.symbol} x{_g(o.ratio)}) is this split "
                       "entered on another day: one split, not two"]
            return view, reasons, max(ev.last, o.date)
        if v.kind == "gap A":
            mine_q = {_ratio(float(r.tx.quantity or 0.0)) for r in ev.rows}
            earlier = [e for e in events if e is not v and e.event.root == ev.root
                       and e.event.name == ev.name and e.event.day < ev.day
                       and (LP._days(e.event.day, ev.day) or 10 ** 6) <= LP.OTHER_SPLIT_REACH_DAYS
                       # (rows of another ratio are another split)
                       and {_ratio(float(r.tx.quantity or 0.0)) for r in e.event.rows} == mine_q]
            if not earlier:
                return None
            e0 = earlier[-1].event
            view = [dict(r) for r in self.bview if r["_id"] not in mine]
            on = ", ".join(f"{p} x{_g(float(r.tx.quantity or 0.0))}"
                           for r in ev.rows for p in [self.pool_of(str(r.tx.symbol or ""))])
            reasons = [f"- the rows of {e0.day} and {ev.day} are one split: {on} once"]
            return view, reasons, ev.last
        return None

    def _listing(self, pool: str, side: str) -> str:
        """The listing a row of currency `side` takes on `pool`: its member
        of that currency where there is exactly one, else the pool's own
        symbol."""
        own = [s for s in self.members(pool) if _cur_of(s) == str(side or "").upper()]
        return own[0] if len(own) == 1 else pool

    # -- a placed event whose units differ

    def _placed(self, f: _Finding) -> None:
        """The reason lines of a placed event's other reading."""
        v = f.v
        ev = v.event
        by_key: Dict[str, List[Tuple[str, float, str, str, bool]]] = {}
        for e in v.plan:
            by_key.setdefault(e[3], []).append(e)
        later: List[str] = []
        ratios = {_ratio(e[1]) for e in v.plan}
        if any(abs(float(e[1]) - float(r.tx.quantity or 0.0)) > 1e-9
               for r in ev.rows for e in by_key.get(r.key, []) if e[4]) and len(ratios) == 1:
            # The rows' one ratio where each row states its own (TJ-5948).
            n = sum(r.n or 0.0 for r in ev.rows)
            kept = sum((r.n or 0.0) + r.q for r in ev.rows)
            f.reasons.append(f"- the rows together keep {_g(kept)} of {_g(n)} shares: every line "
                             f"x{_g(v.plan[0][1])}")
        for r in ev.rows:
            mine = by_key.get(r.key, [])
            booked = str(r.tx.symbol or "")
            if not mine:
                continue
            moves = [e for e in mine if self.pool_of(e[0]) != self.pool_of(booked) or not e[4]]
            if not moves and all(e[2] == r.day for e in mine):
                continue
            shown = " and ".join(f"{e[0]} x{_g(e[1])}" for e in mine)
            f.reasons.append(f"- {r.where}: {shown} ({self._because(v, r, mine)})")
            later += [self._trades_between(e, r) for e in mine if e[2] != r.day]
        f.reasons += [x for x in later if x]
        for o in v.hand:
            if o.role == "gone":
                f.reasons.append(f"- {o.where} (SPLIT {o.date} {o.symbol} x{_g(o.ratio)}) is left "
                                 "out: the rows' count is the split's")
            elif o.role == "far":
                f.reasons.append(f"- {o.where} (SPLIT {o.date} {o.symbol} x{_g(o.ratio)}) is this "
                                 "split entered on another day: one split, not two")

    def _because(self, v: Any, r: Any, mine: Sequence[Tuple[str, float, str, str, bool]]) -> str:
        pools = {p: u for p, (c, u) in v.pools.items()}
        on = [self.pool_of(e[0]) for e in mine]
        if len(on) > 1:
            parts = " + ".join(f"{p} {_g(pools.get(p, 0.0))}" for p in on)
            held = sum(abs(pools.get(p, 0.0)) for p in on)
            if abs(held - (r.n or 0.0)) <= _TOL * max(1.0, held):
                return f"its {_g(r.n or 0.0)} shares are {parts}"
            n = sum(x.n or 0.0 for x in v.event.rows)
            if abs(held - n) <= _TOL * max(1.0, held):
                # (TJ-5947) rows of two broker accounts over the lines: the rows' count
                return f"the rows' {_g(n)} shares are {parts}"
            return f"the lines hold {parts}"
        p = on[0]
        line = mine[0][0]
        if _cur_of(line) and _cur_of(line) != str(r.side or "").upper():
            own = self._listing(p, r.side)
            if own != p and _cur_of(own) == str(r.side or "").upper():
                return f"the {_g(r.n or 0.0)} shares were journaled to the {r.side} side: {own}"
        rest = "; ".join(
            f"{q} holds {_g(u)}" + (f", under the name {_names_of(r).get(q)}; a renamed "
                                   "company keeps its line: then the booking is right"
                                   if v.pools.get(q, ("", 0))[0] == "X" and _names_of(r).get(q)
                                   else "")
            for q, u in sorted(pools.items()) if q != p)
        return f"{p} holds the row's {_g(pools.get(p, 0.0))} shares" + (f"; {rest}" if rest else "")

    def _trades_between(self, e: Tuple[str, float, str, str, bool], r: Any) -> str:
        """A placed split dated before its row's own day: the shares the
        line traded between, which it does not split."""
        from taxjson.lib.positions_check import _QTY_ACTIONS
        sym, day = e[0], e[2]
        moved = [x for x in self.bview if x["action"] in _QTY_ACTIONS
                 and self.pool_of(str(x["symbol"] or "")) == self.pool_of(sym)
                 and day < str(x["date"] or "") <= r.day]
        if not moved:
            return ""
        k = sum(float(x["quantity"] or 0.0) for x in moved)
        days = ", ".join(sorted({str(x["date"]) for x in moved}))
        return (f"- one split dated {day} on both lines: the {_g(abs(k))} shares "
                f"{'bought' if k > 0 else 'sold'} {days} are not split")

    # -- the text

    def text(self, f: _Finding) -> Dict[str, Any]:
        """The finding as the readers say it: {"head": its headline,
        "detail": its lines (both readings, the rows, the reason; the
        statement last), "lines": every listing of the pools whose units
        it states (where the readings differ; else those the rows book
        on), "to": the day its units are read after}."""
        v = f.v
        ev = v.event
        if f.shape == "two":
            shown = [p for p in sorted(set(f.b1) | set(f.o1))
                     if abs(f.b1.get(p, 0.0) - f.o1.get(p, 0.0)) > _TOL]
            head = (f"{ev.day}: booked {_some(shown, f.b1)}; could be {_some(shown, f.o1)} "
                    f"({self.rid})")
        else:
            shown = self._rows_on(v)
            head = (f"{f.day} {ev.root}: split stated on {_g(f.stated)} shares, its lines "
                    f"held {_g(f.held)} ({self.rid})" if f.shape == "count" else
                    f"{ev.day}: booked {_some(shown, f.b1)}; which lines of {ev.root} "
                    f"split is not told ({self.rid})")
        d: List[str] = [f"Booked, as before: {_every(shown, f.b1)} after the split."]
        for r in ev.rows:
            d.append(f"- {r.where} (ON {_g(r.n or 0.0)} SHS {r.q:+g}, {r.side}): "
                     f"{r.tx.symbol} x{_g(float(r.tx.quantity or 0.0))}")
        if f.shape == "two":
            d.append(f"Another reading: {_every(shown, f.o1)}.")
            d += f.reasons
        elif f.shape == "cannot":
            d.append(f"Why: {f.why}")
        elif f.held < f.stated:
            d.append("The books hold fewer units than the rows count (a purchase missing from "
                     "the books: tjs find-missing-history).")
        else:
            d.append("The books hold units the rows do not count (a purchase not yet settled, "
                     "a fraction, units from another source).")
        d.append(TO_THE_STATEMENT)
        return {"head": head, "detail": d,
                "lines": sorted({m for p in shown for m in self.members(p)}),
                "to": max(ev.last, f.asof)}


def _differs(b0: Dict[str, float], b1: Dict[str, float], o0: Dict[str, float],
             o1: Dict[str, float]) -> bool:
    """Some pool's units after the split differ, unless an earlier split
    of the root differed already and this one only carries it (the same
    ratio on both readings)."""
    for p in set(b1) | set(o1):
        B1, O1 = b1.get(p, 0.0), o1.get(p, 0.0)
        if abs(O1 - B1) <= _TOL:
            continue
        B0, O0 = b0.get(p, 0.0), o0.get(p, 0.0)
        if (abs(O0 - B0) > _TOL and abs(B0) > 1e-9 and abs(O0) > 1e-9
                and abs(O1 / O0 - B1 / B0) <= _TOL):
            continue
        return True
    return False


def _cur_of(sym: str) -> Optional[str]:
    return LP._line_currency(sym)


def _names_of(r: Any) -> Dict[str, str]:
    """{listing: the name the exports use it under}, of an evidence row."""
    return dict(getattr(r, "names", None) or {})


def _some(pools: Sequence[str], units: Dict[str, float]) -> str:
    """`SYM n` of the first _SHOWN pools, then `+N`."""
    shown = ", ".join(f"{p} {_g(units.get(p, 0.0))}" for p in list(pools)[:_SHOWN])
    more = len(pools) - _SHOWN
    return (shown or "nothing") + (f" +{more}" if more > 0 else "")


def _every(pools: Sequence[str], units: Dict[str, float]) -> str:
    """`SYM n` of each pool."""
    return ", ".join(f"{p} {_g(units.get(p, 0.0))}" for p in pools) or "nothing"


def _and(names: Sequence[str]) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# -- the findings beside the books, and what is said of them

def findings_path(work: Any, account: str) -> Path:
    """work/<account>_split_findings.state."""
    return Path(work) / f"{account}{FINDINGS_SUFFIX}"


def write_findings(path: Any, found: Sequence[Dict[str, Any]]) -> None:
    """The merge's findings at `path`, written whole (no file where there
    are none). An OSError is the caller's (bin/taxjson_merge2)."""
    from taxjson.lib.cli_diag import write_text_atomic
    path = Path(path)
    if not found:
        from taxjson.lib.records import remove_written
        remove_written(path)
        return
    write_text_atomic(path, json.dumps({"kind": FINDINGS_KIND, "findings": list(found)},
                                       indent=1, sort_keys=True) + "\n")


def read_findings(path: Any) -> List[Dict[str, Any]]:
    """The findings written at `path` ([] where there is no file);
    ReadingError where the file is not the merge's."""
    path = Path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ReadingError(f"{path.name}: {e}") from None
    found = doc.get("findings") if isinstance(doc, dict) else None
    if not isinstance(doc, dict) or doc.get("kind") != FINDINGS_KIND or not isinstance(found, list):
        raise ReadingError(f"{path.name} is not the merge's split findings")
    out: List[Dict[str, Any]] = []
    for f in found:
        if not (isinstance(f, dict) and isinstance(f.get("head"), str)
                and isinstance(f.get("detail"), list) and isinstance(f.get("lines"), list)):
            raise ReadingError(f"{path.name}: a finding without its headline, detail or lines")
        out.append({"head": f["head"], "detail": [str(x) for x in f["detail"]],
                    "lines": [str(x) for x in f["lines"]], "to": str(f.get("to") or "")})
    return out


# The headline said where an account's findings cannot be read.
FINDINGS_UNREAD = "the Questrade split-row check's findings could not be read; books as before"


def said(work: Any, accounts: Iterable[str], taxable: Iterable[str]
         ) -> List[Tuple[str, str, List[str]]]:
    """(account, headline, detail) of each finding of `accounts`, in
    their order, as the run, `tjs sum` and `tjs form-export` say them:
    but a finding of an account of `taxable` whose lines another account
    of `taxable` splits (a SPLIT row of its books dated on or before the
    finding's day and the split window after it): the books across the
    taxable accounts carry that split onto the lines, so what the
    account's own rows book is not what its books hold (TJ-5947)."""
    from datetime import date, timedelta
    from taxjson.lib.corporate_timeline import SPLIT_DATE_WINDOW_DAYS
    work = Path(work)
    pooled = list(dict.fromkeys(taxable))
    splits: Dict[str, List[Tuple[str, str]]] = {}

    def _splits_of(b: str) -> List[Tuple[str, str]]:
        if b not in splits:
            got: List[Tuple[str, str]] = []
            try:
                doc = json.loads((work / f"{b}_base.json").read_text(encoding="utf-8"))
                for t in doc.get("transactions") or []:
                    if isinstance(t, dict) and t.get("action") == "SPLIT":
                        for k in ("symbol", "symbol_new"):
                            if t.get(k):
                                got.append((str(t[k]), str(t.get("date") or "")[:10]))
            except (OSError, ValueError, AttributeError):
                # (books that cannot be read split nothing here: the
                # finding is said)
                got = []
            splits[b] = got
        return splits[b]

    def _elsewhere(a: str, f: Dict[str, Any]) -> bool:
        if a not in pooled or not f["lines"] or not f["to"]:
            return False
        try:
            until = (date.fromisoformat(f["to"][:10])
                     + timedelta(days=SPLIT_DATE_WINDOW_DAYS)).isoformat()
        except ValueError:
            return False
        lines = set(f["lines"])
        return any(sym in lines and day <= until
                   for b in pooled if b != a for sym, day in _splits_of(b))

    out: List[Tuple[str, str, List[str]]] = []
    for a in dict.fromkeys(accounts):
        try:
            found = read_findings(findings_path(work, a))
        except ReadingError as e:
            out.append((a, FINDINGS_UNREAD, [str(e)]))
            continue
        out += [(a, f["head"], f["detail"]) for f in found if not _elsewhere(a, f)]
    return out
