"""Ticker changes as DATED events (owner decision on audit A2-0197).

A rename is an event in the books, like a trade or a dividend: on its
date the position, the ACB / basis lots and the acquisition dates carry
from the old symbol to the new one, and the superficial-loss / wash-sale
rule treats OLD before the date and NEW after it as one security. It is
booked as a SPLIT row with a `symbol_new` (ratio 1 for a pure ticker
change) and comes from one of three places:

  - a broker row (IB's Corporate Actions, the corp-action stage's
    `rename` election, a parser's own SPLIT — IB's one contract id under
    two symbols is one, event_source "ib-conid");
  - a `.tt` line `RENAME <date> OLD NEW [late=...]` in any account's
    folder (lib/dated_events: the run writes it into its effective map)
    or, legacy, a ticker.map line `RENAME OLD NEW YYYY-MM-DD` — the
    pipeline books the SPLIT row in every account that held OLD before
    the date (none is added where the broker already booked the event);
  - a `.tt` line `SPLIT <date> <time> OLD NEW 1` (that account only).

After the date OLD is NOT automatically the same security. A trade in
OLD after the rename date is either the broker still booking the
renamed shares under the old ticker, or another company that now uses
the ticker — the export cannot tell. Such rows are listed by
`tjs renames`, stop `tjs run --strict`, and stay a separate
security until the user declares them on the dated line (.tt form):

  RENAME YYYY-MM-DD OLD NEW late=fold      the late OLD rows ARE the
                                           renamed shares: booked as NEW
  RENAME YYYY-MM-DD OLD NEW late=separate  another security: kept as OLD

An UNDATED ticker.map rename (`GLOBAL OLD NEW`, or `RENAME OLD NEW`
without a date) keeps its old meaning — every row of OLD, at any date,
is NEW — and `tjs renames` suggests the dated form when a broker
event gives the date.
"""
from __future__ import annotations

from taxjson.project.accounts import account_of, accounts_of
from taxjson.project.settings import settings_of
from taxjson.lib.stage_msg import emit_line
from taxjson.lib.account_list import names_of
from taxjson.lib.rename_decl import (KIND_ANY, LATE_FOLD, SOURCE_IB_CONID,
                                     SOURCE_MAP, SOURCE_TT, WINDOW_DAYS,
                                     DatedRename, _days)
from taxjson.lib.rename_rows import (TICKER_MAP_SOURCE, _g, _option_root,
                                     rename_events, rename_target,
                                     underlying_change)

import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from taxjson.lib import project_layout as _PL
from taxjson.model import money as M


# Rows that move a position (a late one names the old ticker after its
# rename).
_POSITION_ACTIONS = ("BUYSELL", "ASSIGN", "TRANSFER", "OPENING_BALANCE")
# A contract count below this is a closed position (_book_option_series).
_SERIES_EPS = 1e-9


class RenameConflict(ValueError):
    """A dated ticker.map RENAME disagrees with the broker's own event."""


# ----------------------------------------------------------------- rows


def names_symbol(sym: str, old: str) -> bool:
    """The row's symbol is `old` or an option on it."""
    return sym == old or _option_root(sym) == old


# An undated ticker.map rename (GLOBAL, RENAME without a date).
UNDATED_SOURCE = "legacy undated map"


def row_stamp(r: Any) -> Tuple[str, str]:
    """(date, time) of a row (no time: the start of its day)."""
    return (str(_g(r, "date"))[:10], str(_g(r, "time") or "00:00:00"))


class RenameNeedsCountry(RenameConflict):
    """The order of a row and a rename row on one day differs between
    the Canada and the US engine, and no country was given."""


class _Ordered:
    """A row's fields for the engines' sort key (dicts or rows)."""
    __slots__ = ("action", "date", "date_settle", "time", "quantity",
                 "symbol", "exercise_of")

    def __init__(self, r: Any) -> None:
        self.action = str(_g(r, "action")).upper()
        self.date = str(_g(r, "date"))[:10]
        self.date_settle = str(_g(r, "date_settle") or "")[:10]
        self.time = str(_g(r, "time") or "00:00:00")
        try:
            self.quantity = float(_g(r, "quantity", 0.0) or 0.0)
        except (TypeError, ValueError):
            self.quantity = 0.0
        self.symbol = str(_g(r, "symbol"))
        self.exercise_of = str(_g(r, "exercise_of") or "")


# The engine's ordering ladder per country (lib/corporate_timeline): the
# Canada engine orders by settle date and takes a SPLIT ahead of every
# execution of its settle date (whatever its clock time); the US engine
# orders by trade date and clock time.
_ENGINE_PROFILE = {"canada": "ca_main", "usa": "us_main"}


def _engine_after(r: Any, rename_row: Any, country: str) -> bool:
    from taxjson.lib.corporate_timeline import event_sort_key
    prof = _ENGINE_PROFILE[country]
    return (event_sort_key(_Ordered(r), profile=prof)
            > event_sort_key(_Ordered(rename_row), profile=prof))


def after_rename_row(r: Any, rename_row: Any, country: str) -> bool:
    """Row `r` comes after the account's rename row `rename_row` in the
    books of `country`'s engine (lib/corporate_timeline.event_sort_key):
    in Canada a SPLIT is taken ahead of every execution of its settle
    date, so an OLD trade executed that day — before the rename row's
    clock time too — is after it (third pre-release review, 1); in the
    US a later date, or a later time that day (a rename row stamped
    00:00:00 precedes the day's trades). Without a `country` (a stage
    tool run on its own) the rows where the two engines agree are
    decided and any other is refused (RenameNeedsCountry)."""
    from taxjson.lib.country import canonical_country
    if country:
        return _engine_after(r, rename_row, canonical_country(country))
    ca = _engine_after(r, rename_row, "canada")
    us = _engine_after(r, rename_row, "usa")
    if ca == us:
        return ca
    raise RenameNeedsCountry(
        f"{_g(r, 'symbol')} on {str(_g(r, 'date'))[:10]} "
        f"{_g(r, 'time') or ''}: whether it comes after the rename row "
        f"{_g(rename_row, 'symbol')} -> {_g(rename_row, 'symbol_new')} "
        f"of that day depends on the country's engine — pass --country")


def _own_rename_row(rows: Iterable[Any]) -> Any:
    """The earliest (date, time) of an account's rename rows of one
    change."""
    return min(rows, key=row_stamp)


def late_rows(rows: Iterable[Any], events: List[Dict[str, Any]],
              country: str = "") -> List[Tuple[Any, Dict[str, Any]]]:
    """(row, event) for each position row that names a renamed ticker
    (or an option on it) AFTER the rename in its account's books: the
    LATEST rename of the ticker before the row. "After" is the order of
    `country`'s engine: past the account's own rename row
    (after_rename_row — in Canada every execution of the rename row's
    settle date; in the US a later date or clock time, and a booked
    SPLIT is dated at the start of its day, 00:00:00, so an OLD row that
    day is already late), or, in an account with no rename row of its
    own, on or after the event's date — the same rows `late=fold`
    re-books (apply_dated_renames). An option row answers to its
    underlying's renames and to its own contract's (the row a declared
    rename books per open contract, _book_option_series; a .tt SPLIT of
    the contract): the latest it comes after, the underlying's on a tie
    (TJ-5008)."""
    by_old: Dict[str, List[Dict[str, Any]]] = {}
    for e in events:
        by_old.setdefault(e["old"], []).append(e)
    for v in by_old.values():
        v.sort(key=lambda e: e["date"])
    if not by_old:
        return []

    def acct_of(r: Any) -> str:
        return str(_g(r, "_acct") or _g(r, "account") or "")

    out = []
    for r in rows:
        if str(_g(r, "action")).upper() not in _POSITION_ACTIONS:
            continue
        sym = str(_g(r, "symbol"))
        root = _option_root(sym)
        cands = by_old.get(sym, []) + (by_old.get(root, []) if root else [])
        if not cands:
            continue
        if root:
            cands = sorted(cands, key=lambda e: e["date"])      # (stable)
        acct = acct_of(r)
        hit = None
        for e in cands:
            own = [x for x in e["rows"] if acct_of(x) == acct]
            if (after_rename_row(r, _own_rename_row(own), country) if own
                    else row_stamp(r)[0] >= e["date"]):
                hit = e
        if hit is not None:
            out.append((r, hit))
    return out


def matching_lines(dated: Iterable[DatedRename], event: Dict[str, Any],
                   mapping: Optional[Dict[str, str]] = None
                   ) -> List[DatedRename]:
    """The dated declarations that name `event`: the line's OLD (through
    the stage's undated renames, `mapping`) is the event's old symbol and
    its date is within WINDOW_DAYS of the event's — or the event moves
    one option contract from the line's OLD to its NEW (underlying_change:
    the row a declared rename books per open contract, TJ-5008)."""
    from taxjson.lib.ticker_map_rules import map_symbol
    out = []
    under = underlying_change(event["old"], event["new"])
    for dr in dated:
        gap = _days(dr.date, event["date"])
        old = map_symbol(dr.old, mapping or {})
        if ((old == event["old"]
             or (old, map_symbol(dr.new, mapping or {})) == under)
                and gap is not None and gap <= WINDOW_DAYS):
            out.append(dr)
    return out


def declared_late(dated: Iterable[DatedRename], event: Dict[str, Any],
                  mapping: Optional[Dict[str, str]] = None,
                  account: Optional[str] = None, held: bool = True) -> str:
    """The late= choice the declarations make for `event` ('' when none);
    with `account`, the choice for that account's late rows
    (DatedRename.late_for: its own line's, else the event's when the
    account `held` OLD before the date — its books carry the event)."""
    for dr in matching_lines(dated, event, mapping):
        late = (dr.late_for(account, held) if account is not None
                else dr.late)
        if late:
            return late
    return ""


# ------------------------------------------------- the pipeline stage

def _booked_source(dr: DatedRename) -> str:
    """The `source` of the SPLIT row a declaration books: the .tt file's
    name for a .tt line, else TICKER_MAP_SOURCE."""
    if dr.source == SOURCE_TT and dr.where:
        name = dr.where.rsplit(":", 1)[0].rsplit("/", 1)[-1]
        if name.lower().endswith(".tt"):
            return name
    return TICKER_MAP_SOURCE


def apply_dated_renames(txs: List[Any], dated: Iterable[DatedRename],
                        *, stream=None, kind: str = KIND_ANY,
                        country: str = "",
                        mapping: Optional[Dict[str, str]] = None
                        ) -> List[Any]:
    """Book each dated RENAME (a .tt line through the run's effective map, or a
    legacy ticker.map line) in `txs` (TaxTransactions on their RAW symbols,
    before the undated renames apply): a SPLIT row OLD -> NEW (ratio 1) on the
    date in every account that holds OLD (or an open option on it: its open
    contracts follow, _book_option_series) before it (a `.tt` `OPENING ...
    cost=unknown` line is such a holding: the merge stages hold the lines as
    OPENING_BALANCE rows here, missing_history `hold_declared_openings`,
    TJ-5042), unless the account
    already books a rename of OLD within WINDOW_DAYS (to NEW: nothing to add;
    to another symbol: refused). OLD is the declared symbol and every raw
    spelling the undated renames (`mapping`, e.g. `GLOBAL RAW OLD`) map onto it
    (third pre-release review, 4). The renames apply in DATE order whatever
    order they were declared in, so a chain A -> B -> C carries the position
    twice: an account holds B before the second date when an earlier rename row
    moved A into B (H3) — on the same date too: any rename row into B that day,
    booked here for A -> B or the broker's / a .tt SPLIT (second pre-release
    review, 11; third, 3); the B -> C row is then stamped no earlier than it.
    `late=fold` (DatedRename.late_for) re-books the account's OLD rows (and
    options on OLD) AFTER its own rename row in `country`'s engine order
    (after_rename_row: the rows late_rows calls late — an OLD row the account
    books before its broker's rename row is still OLD) as NEW; the event's
    late= applies to the accounts that held OLD before the date, an account
    that never did folds only on a line of its own (second pre-release review,
    5 and 8). `kind`: the accounts' kind (KIND_SECURITIES on the equity merge,
    KIND_CRYPTO on the crypto map stage) — a .tt RENAME applies only to
    accounts of its declaring account's kind (DatedRename.applies_to). Returns
    the new list."""
    from taxjson.lib.ticker_map_rules import map_symbol
    from taxjson.model.transaction import TaxTransaction
    stream, mapping = stream or sys.stderr, mapping or {}
    # Stable: two renames on one date keep their declared order.
    dated = sorted((dr for dr in dated if dr.applies_to(kind)),
                   key=lambda dr: dr.date)
    if not dated:
        return txs
    out = list(txs)
    # The rename rows this function booked (an earlier event's row on the
    # same date moves a position into the next link of a chain).
    ours: set = set()
    for dr in dated:
        # The raw spellings of OLD: the declared symbol and every symbol
        # an undated rename maps onto it.
        olds = {dr.old} | {k for k, v in mapping.items() if v == dr.old}
        # Accounts with an OLD position before the date: OLD rows, or a
        # rename row that moved another symbol into OLD (on the date:
        # any such row — `into` keeps the latest, which the booked row
        # must follow).
        held, into = _holders(out, dr, olds)
        held = {**_option_holders(out, dr, olds), **held}
        booked: Dict[str, str] = {}
        for t in out:
            new = rename_target(t)
            if new and t.symbol in olds:
                gap = _days(t.date, dr.date)
                if gap is not None and gap <= WINDOW_DAYS:
                    booked[t.account] = new
                    if map_symbol(new, mapping) != map_symbol(dr.new,
                                                              mapping):
                        raise RenameConflict(
                            f"{dr.where}: RENAME {dr.old} {dr.new} "
                            f"{dr.date} disagrees with the rename "
                            f"{t.symbol} -> {new} on {t.date} the books "
                            f"already carry (account {t.account}) — fix "
                            f"the {'.tt' if dr.source == SOURCE_TT else 'ticker.map'}"
                            f" line ({dr.line!r})")
        added = []
        for acct in sorted(held):
            if acct in booked:
                continue
            last = held[acct]
            prev = into.get(acct)
            added.append(TaxTransaction(
                action="SPLIT", date=dr.date,
                # (after a same-day rename row into OLD: a chain's
                # second link never precedes its first)
                time=max("00:00:00", row_stamp(prev)[1] if prev
                         is not None else ""),
                date_settle=dr.date, symbol=dr.old, symbol_new=dr.new,
                quantity=1.0, price=0.0, net_amount=0.0,
                currency=last.currency or "", account=acct,
                # (where it was declared is the row's source, not its
                # description: the row id stays the same when a legacy
                # ticker.map line moves to a .tt file)
                description=(f"Ticker change {dr.old}→{dr.new} "
                             f"(a dated RENAME; no disposition: "
                             f"basis, acquisition dates and identity "
                             f"carried)"),
                source=_booked_source(dr),
                event_source=dr.source or SOURCE_MAP))
        if added:
            emit_line(f"note: {dr.where}: RENAME {dr.old} -> {dr.new} on "
                      f"{dr.date} booked in {len(added)} account(s) "
                      f"({', '.join(t.account for t in added)}).",
                      file=stream)
            # Placed before the first row dated on or after the rename
            # (the rows are already in the pipeline's order), after the
            # rows booked for an earlier rename that day and after the
            # day's rename rows into OLD.
            at = next((i for i, t in enumerate(out)
                       if (t.date or "") >= dr.date), len(out))
            while at < len(out) and id(out[at]) in ours \
                    and (out[at].date or "") == dr.date:
                at += 1
            prevs = {id(t) for t in into.values()}
            for i, t in enumerate(out):
                if id(t) in prevs:
                    at = max(at, i + 1)
            out[at:at] = added
            ours.update(id(t) for t in added)
        # Each account's own rename row of this change: its late rows
        # are the ones after it.
        own: Dict[str, Any] = {}
        new_m = map_symbol(dr.new, mapping)
        for t in out:
            tgt = rename_target(t)
            if t.symbol in olds and tgt \
                    and map_symbol(tgt, mapping) == new_m:
                gap = _days(t.date, dr.date)
                if gap is not None and gap <= WINDOW_DAYS:
                    if t.account not in own \
                            or row_stamp(t) < row_stamp(own[t.account]):
                        own[t.account] = t
        _book_option_series(out, dr, olds, own, country, ours, stream)
        moved: Dict[str, int] = {}
        kept: Dict[str, int] = {}
        m = {o: dr.new for o in olds}
        for t in out:
            if t.action == "SPLIT" or not any(names_symbol(t.symbol, o)
                                              for o in olds):
                continue
            if t.account in own:
                # (a broker's row a few days BEFORE the declared date
                # included: the rows after it are late)
                if not after_rename_row(t, own[t.account], country):
                    continue
                choice = dr.late_for(t.account)
            elif (t.date or "") < dr.date:
                continue
            else:
                choice = dr.late_for(t.account, held=False)
                if not choice and dr.late == LATE_FOLD:
                    kept[t.account] = kept.get(t.account, 0) + 1
            if choice == LATE_FOLD:
                t.symbol = map_symbol(t.symbol, m)
                moved[t.account] = moved.get(t.account, 0) + 1
        if moved:
            emit_line(f"note: {dr.where}: {sum(moved.values())} {dr.old} "
                      f"row(s) after the rename ({dr.date}) booked as "
                      f"{dr.new} "
                      f"(late=fold"
                      + (f": {', '.join(sorted(moved))}"
                         if dr.lates else "") + ").", file=stream)
        for acct, n in sorted(kept.items()):
            emit_line(f"note: {dr.where}: {n} {dr.old} row(s) of account "
                      f"{acct} on or after {dr.date} are kept as {dr.old}: "
                      f"late=fold applies to the accounts that held "
                      f"{dr.old} before the date, and {acct} did not "
                      f"(another company may use the ticker now) — "
                      f"`tjs renames` lists them; a .tt line of "
                      f"{acct}'s own (`RENAME {dr.date} {dr.old} {dr.new} "
                      f"late=fold` or `late=separate`) settles them.",
                      file=stream)
        _follow_exercise_targets(out, dr, olds)
    return out


def _holders(rows: List[Any], dr: DatedRename, olds: set
             ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """({account: a row of it} for the accounts with an OLD position
    before the rename's date, {account: its latest rename row into OLD on
    the date}): OLD rows, or a rename row that moved another symbol into
    OLD (on the date: any such row, which the booked row must follow).
    Units held before the data and opened on the day itself (an
    OPENING_BALANCE row: a `.tt` `OPENING ... cost=unknown` line the
    merge holds) are held too: an opening is booked first on its day, so
    the rename carries it (missing_history `_symbol_after`; TJ-5042)."""
    held: Dict[str, Any] = {}
    into: Dict[str, Any] = {}
    for t in rows:
        d = t.date or ""
        if d > dr.date:
            continue
        if d == dr.date:
            if rename_target(t) in olds:
                held[t.account] = t
                if t.account not in into \
                        or row_stamp(t) >= row_stamp(into[t.account]):
                    into[t.account] = t
            elif t.action == "OPENING_BALANCE" and t.symbol in olds:
                held.setdefault(t.account, t)
            continue
        if ((t.action in _POSITION_ACTIONS + ("SPLIT",)
             and t.symbol in olds)
                or rename_target(t) in olds):
            held[t.account] = t
    return held, into


def _series_positions(rows: List[Any], dr: DatedRename, olds: set, before: Any
                      ) -> Tuple[Dict[Tuple[str, str], float],
                                 Dict[Tuple[str, str], Any], set]:
    """Each account's option contracts as its rows `before(t)` leave them:
    ({(account, contract): units, bought + / written -}, the contract's
    last such row, the contracts on OLD with a rename row of their own for
    this change). A rename row of a contract carries its units to the new
    symbol, so a contract opened again after an earlier change is a new
    position (TJ-5008 review, 3); a ratio SPLIT scales them. A contract on
    OLD with a rename row of its own within WINDOW_DAYS of the date (a
    broker's adjustment, a .tt SPLIT of the contract) is left to that row:
    it keeps its units here (it was held at the change) and is named in
    the third value."""
    net: Dict[Tuple[str, str], float] = {}
    last: Dict[Tuple[str, str], Any] = {}
    gone: set = set()
    for t in rows:
        sym = t.symbol or ""
        root = _option_root(sym)
        if root is None:
            continue
        key, tgt = (t.account, sym), rename_target(t)
        gap = _days(t.date, dr.date)
        own_row = bool(tgt) and root in olds and gap is not None \
            and gap <= WINDOW_DAYS
        if own_row:
            gone.add(key)
        if not before(t) or own_row:
            continue
        if tgt:
            net[(t.account, tgt)] = (net.get((t.account, tgt), 0.0)
                                     + net.pop(key, 0.0) * (t.quantity or 1.0))
            last[(t.account, tgt)] = t
        elif t.action == "SPLIT":
            net[key] = net.get(key, 0.0) * (t.quantity or 1.0)
        elif t.action in _POSITION_ACTIONS:
            net[key] = net.get(key, 0.0) + (t.quantity or 0.0)
            last[key] = t
    return net, last, gone


def _open_on(net: Dict[Tuple[str, str], float], olds: set, day: str
             ) -> List[Tuple[str, str]]:
    """The (account, contract) of `net` on OLD still open and not expired
    before `day`."""
    from taxjson.lib.option_symbols import parse_option_expiry
    return [k for k in sorted(net)
            if _option_root(k[1]) in olds and abs(net[k]) >= _SERIES_EPS
            and (parse_option_expiry(k[1]) or "9999") >= day]


def _option_holders(rows: List[Any], dr: DatedRename, olds: set
                    ) -> Dict[str, Any]:
    """{account: a row of it} for the accounts holding an option contract
    on OLD at the date: open (bought or written) and not expired before
    it. A contract closed or expired earlier is no holding: the account
    does not carry the event or inherit its late= (TJ-5008 review, 2)."""
    net, last, _gone = _series_positions(
        rows, dr, olds, lambda t: (t.date or "") < dr.date)
    return {a: last[(a, sym)] for a, sym in _open_on(net, olds, dr.date)}


def _book_option_series(out: List[Any], dr: DatedRename, olds: set,
                        own: Dict[str, Any], country: str, ours: set,
                        stream: Any) -> None:
    """An option follows its underlying's change (CA-ACB-RENAME /
    US-BASIS-RENAME; TJ-5008): in each account with a rename row of this
    change (`own`: the one booked here or its broker's), every contract
    on OLD the account still holds at that row — bought or written, its
    rows not after the row netted (_series_positions; after_rename_row:
    the later ones are late rows) — gets a SPLIT row of its own beside
    it, ratio 1, to the same expiry, right, strike and market on NEW
    (map_symbol), inserted into `out`: premium, contracts and dates
    carry, no disposition. Left on OLD: a contract closed out before the
    row, one that expired before it (its missing-expiry warning names
    the export's symbol), and one with a rename row of its own within
    WINDOW_DAYS of the date. Then the late rows of each moved contract
    (_fold_late_rows)."""
    from taxjson.lib.option_symbols import parse_option_expiry
    from taxjson.lib.ticker_map_rules import map_symbol
    from taxjson.model.transaction import TaxTransaction

    def before(t: Any) -> bool:
        row = own.get(t.account)
        return row is not None and t is not row \
            and not after_rename_row(t, row, country)
    net, last, gone = _series_positions(out, dr, olds, before)
    m = {o: dr.new for o in olds}
    added: Dict[str, List[Any]] = {}
    # -> [new symbol, the moved units left, the units held on NEW]
    moved: Dict[Tuple[str, str], List[Any]] = {}
    stuck: List[str] = []
    for acct, sym in _open_on(net, olds, ""):
        row = own.get(acct)
        if row is None or (acct, sym) in gone \
                or (parse_option_expiry(sym) or "9999") < (row.date or ""):
            continue
        new = map_symbol(sym, m)
        if new == sym:
            stuck.append(f"{acct}: {sym}")
            continue
        moved[(acct, sym)] = [new, net[(acct, sym)], net[(acct, sym)]]
        added.setdefault(acct, []).append(TaxTransaction(
            action="SPLIT", date=row.date, time=row_stamp(row)[1],
            date_settle=row.date_settle or row.date, symbol=sym,
            symbol_new=new, quantity=1.0, price=0.0, net_amount=0.0,
            currency=last[(acct, sym)].currency or "", account=acct,
            description=(f"Ticker change {dr.old}→{dr.new}: the option "
                         f"contract follows its underlying (a dated "
                         f"RENAME; no disposition: premium, contracts "
                         f"and dates carried)"),
            source=_booked_source(dr),
            event_source=dr.source or SOURCE_MAP))
    for acct, rows in added.items():
        at = next(i for i, t in enumerate(out) if t is own[acct]) + 1
        out[at:at] = rows
        ours.update(id(t) for t in rows)
    if added:
        emit_line(f"note: {dr.where}: RENAME {dr.old} -> {dr.new}: "
                  f"{sum(len(v) for v in added.values())} open option "
                  f"contract(s) on {dr.old} follow it to {dr.new} ("
                  + "; ".join(f"{a}: {', '.join(t.symbol for t in v)}"
                              for a, v in sorted(added.items())) + ").",
                  file=stream)
    if stuck:
        emit_line(f"warning: {dr.where}: RENAME {dr.old} -> {dr.new}: "
                  f"{len(stuck)} open option contract(s) on {dr.old} "
                  f"stay under it\n"
                  f"  Their symbols cannot be re-spelled on {dr.new} "
                  f"({'; '.join(stuck)}). Move each with a .tt line of its "
                  f"own: `SPLIT {dr.date} 00:00:00 <the contract> <the "
                  f"contract on {dr.new}> 1`.", file=stream)
    _fold_late_rows(out, dr, olds, own, country, moved, added, stream)


# The note for the late rows booked as NEW against a moved contract
# (_fold_late_rows): its fixed words, and how `tjs renames` reads it
# back from the run's .diag (_booked_as_new).
_FOLD_WORDS = "belong to option contract(s) it moved to"
_FOLD_NOTE_RE = re.compile(
    r"^note: (?P<where>\S+): RENAME (?P<old>\S+) -> (?P<new>\S+): \d+ "
    r"row\(s\) of account (?P<acct>\S+) under \S+ after the change "
    + re.escape(_FOLD_WORDS) + r" .*? whatever late= says \((?P<rows>.*)\)\.$")
_FOLD_ROW_RE = re.compile(r"^(\d{4}-\d\d-\d\d) (\w+) (\S+) (\S+) "
                          r"-> (\S+) \[(.*)\]$")


def _fold_late_rows(out: List[Any], dr: DatedRename, olds: set,
                    own: Dict[str, Any], country: str,
                    moved: Dict[Tuple[str, str], List[Any]],
                    added: Dict[str, List[Any]], stream: Any) -> None:
    """While units the event moved are left in the account (bought or
    written), EVERY row after the change under that contract's OLD symbol
    is the same contract, which the broker still names by its old root:
    it is booked as the NEW contract whatever late= says — a close (a
    sale or buy-to-close, an expiry, an assignment or exercise), an
    addition, and a close of more than is held alike — and a note names
    the rows per account (owner rulings on the TJ-5008 reviews). late=
    guards rows that could be another company's under a reused ticker;
    while the account holds the moved contract, a row of that very
    contract is its own, and left on OLD it made a second position
    beside the NEW one (a written contract on OLD beside a bought one on
    NEW). Only MOVED units count (`moved[key][1]`): what the event moved,
    with the rows under OLD booked here added (the same contract), less
    each close under either root, never raised by a purchase under NEW;
    once none is left, a later row under the OLD symbol follows late= as
    a share's late row does, though the account opened the NEW contract
    again. A close of more than the account holds of the NEW contract
    (`moved[key][2]`, every row counted) opens the excess the other way
    (a sale of 2 against 1 bought: 1 written), and an ATTENTION line
    names the row and the excess. An assignment's or exercise's share leg
    of that day under OLD follows its contract."""
    by_new = {(a, v[0]): (a, sym) for (a, sym), v in moved.items()}
    booked = {id(t) for v in added.values() for t in v}
    folded: Dict[str, List[str]] = {}
    legs: set = set()
    for t in out:
        key = (t.account, t.symbol)
        if id(t) in booked or t.action not in _POSITION_ACTIONS \
                or (key not in moved and key not in by_new) \
                or not after_rename_row(t, own[t.account], country):
            continue
        left, dq = moved[by_new.get(key, key)], (t.quantity or 0.0)
        closes = bool(left[1]) and (dq < 0) != (left[1] < 0)
        if key not in moved:
            # Under NEW: a close takes moved units, a purchase adds none.
            if closes:
                left[1] = 0.0 if abs(dq) >= abs(left[1]) else left[1] + dq
            left[2] += dq
            continue
        if abs(left[1]) < _SERIES_EPS:
            continue                    # no moved unit left: late= decides
        folded.setdefault(t.account, []).append(
            f"{t.date} {t.action} {t.symbol} {dq:g} -> {left[0]} "
            f"[{t.source or ''}]")
        over = abs(dq) - abs(left[2])
        if closes and over > _SERIES_EPS:
            emit_line(
                f"warning: ATTENTION: rename: {dr.where}: RENAME {dr.old} -> "
                f"{dr.new}: {t.account}: {t.date} {t.action} {t.symbol} "
                f"{dq:g} closes {over:g} more than the {abs(left[2]):g} "
                f"contract(s) the account held of it\n"
                f"  The row is booked as {left[0]} (the contract the "
                f"change moved): it closes the {abs(left[2]):g} held and "
                f"opens {over:g} {'written' if dq < 0 else 'bought'} "
                f"on {left[0]}. If the excess is another position (an "
                f"opening purchase missing from the files, another "
                f"company's contract), add the missing row or split "
                f"this one.", file=stream)
        t.symbol = left[0]
        if t.action == "ASSIGN":
            legs.add((t.account, t.date))
        left[2] += dq
        # The row is the moved contract's: an addition joins the moved
        # units; a close takes them, and past the last one what it
        # opened the other way (the excess) is theirs too.
        left[1] = left[1] + dq if not closes or abs(dq) < abs(left[1]) \
            else (left[2] if (left[2] < 0) == (dq < 0) else 0.0)
    for t in out:
        if t.action == "ASSIGN" and t.symbol in olds \
                and (t.account, t.date) in legs:
            folded[t.account].append(
                f"{t.date} {t.action} {t.symbol} {t.quantity or 0.0:g} -> "
                f"{dr.new} [{t.source or ''}]")
            t.symbol = dr.new
    for acct, rows in sorted(folded.items()):
        emit_line(f"note: {dr.where}: RENAME {dr.old} -> {dr.new}: "
                  f"{len(rows)} row(s) of account {acct} under {dr.old} "
                  f"after the change {_FOLD_WORDS} {dr.new} and still "
                  f"held: the same contracts, booked as {dr.new} "
                  f"whatever late= says ({'; '.join(rows)}).", file=stream)


def run_notes_missing(root: Path, doc: Dict[str, Any]) -> Optional[str]:
    """The line `tjs renames` adds when the books carry an option
    contract's rename and no diagnostics of the last run are left
    (work/*.diag): the rows booked as NEW against it are read from them
    (_booked_as_new), so none can be listed. None otherwise."""
    cache = Path(root) / "work"
    if not any(underlying_change(e["old"], e["new"]) for e in doc["renames"]) \
            or (cache.is_dir() and any(cache.glob("*.diag"))):
        return None
    return ("Info: the rows under an old symbol booked as the new contract "
            "are read from the last run's diagnostics (work/*.diag), and "
            "none is there: run `tjs run` to list them.")


def _booked_as_new(root: Path, accounts: Iterable[str]
                   ) -> List[Dict[str, Any]]:
    """The late rows the run booked as NEW against a moved contract
    (_fold_late_rows), read back from the notes of the accounts' merge
    stage (work/*.diag): account, date, action, the symbol as the export
    spells it, units, the symbol booked, the row's file, the declaring
    line. Display only (`tjs renames`); no .diag: none."""
    out: List[Dict[str, Any]] = []
    seen: set = set()       # a note once (a copy of it in another .diag)
    accounts = list(accounts)
    cache = Path(root) / "work"
    for p in sorted(cache.glob("*.diag")) if cache.is_dir() else []:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = _FOLD_NOTE_RE.match(line) if _FOLD_WORDS in line else None
            if not m or m["acct"] not in accounts or line in seen:
                continue
            seen.add(line)
            # (every row of the note: two rows alike are two rows)
            for item in m["rows"].split("; "):
                r = _FOLD_ROW_RE.match(item)
                if not r:
                    continue
                out.append({
                    "account": m["acct"], "date": r[1], "action": r[2],
                    "symbol": r[3], "qty": float(r[4]), "booked_as": r[5],
                    "file": r[6], "declared": m["where"],
                    "why": "a row of a contract the change moved and the "
                           "account still held: the same contract, "
                           "whatever late= says"})
    return out


def _follow_exercise_targets(rows: List[Any], dr: DatedRename,
                             olds: set) -> None:
    """A warrant exercise on or after a rename delivers the new symbol's
    shares: its `exercise_of` follows, as a GLOBAL line maps it (TJ-0978).
    Left on OLD in an account with no OLD rows (so no rename row to carry
    it), the engine found no such shares and read the exercise as settled
    in cash: a loss of the warrants' cost (TJ-1132). An account with rows
    still on OLD after the date (`late=separate`, or a broker's rename row
    dated later) keeps its target, as the rows name those shares, unless
    this exercise's own shares arrive under the new symbol."""
    still_old = {t.account for t in rows
                 if t.symbol in olds and (t.date or "") >= dr.date
                 and t.action in _POSITION_ACTIONS}

    def _arrive_as_new(ex) -> bool:
        # The exercise's share leg (a purchase within a few days of it) is
        # on the new symbol and none on the old (TJ-1132).
        legs = set()
        for t in rows:
            if (t.action == "BUYSELL" and t.account == ex.account
                    and float(t.quantity or 0) > 0
                    and (t.symbol == dr.new or t.symbol in olds)):
                gap = _days(t.date, ex.date)
                if gap is not None and gap <= WINDOW_DAYS:
                    legs.add(t.symbol)
        return legs == {dr.new}
    for t in rows:
        if (getattr(t, "exercise_of", "") in olds
                and (t.date or "") >= dr.date
                and (t.account not in still_old or _arrive_as_new(t))):
            t.exercise_of = dr.new


# ------------------------------------------------- reading a project

def _load_rows(path: Path) -> List[Dict[str, Any]]:
    """The rows of a work/ book ([] when the file does not exist). Read
    with the shared work/ reader (json_input.read_work_doc): a file that
    is not JSON, a `transactions` that is not a list, a row that is not
    an object is a ValueError naming the file (and the row) — such rows
    were dropped and a non-list read as no rows, so the report said
    clean (backlog TJ-0320). A valid empty list is no rows."""
    from taxjson.lib.json_input import InputFileError, read_work_doc, rerun_advice
    if not path.exists() and not path.is_symlink():
        return []
    try:
        doc = read_work_doc(path)
    except InputFileError as e:
        raise ValueError(rerun_advice(str(e), " — re-run `tjs run` to rebuild it")) from None
    return list(doc.get("transactions") or [])


def _ticker_map(root: Path):
    """(TickerMap, base-stage undated renames) of the project, or
    (None, {}) without a map."""
    p = _PL.ticker_map_path(Path(root))
    if not p.exists():
        return None, {}
    from taxjson.lib.ticker_map_rules import merge_renames
    from taxjson.lib.map_file import parse_map_file
    tmap = parse_map_file(p)[0]
    try:
        ren = merge_renames(tmap, to_base=True)
    except ValueError:
        ren = {}
    return tmap, ren


def _book_rows(root: Path, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    cache = Path(root) / "work"
    for acct in sorted(cfg.get("accounts") or {}):
        for r in _load_rows(cache / f"{acct}_base.json"):
            r = dict(r)
            r["_acct"] = acct
            out.append(r)
    return out


def _raw_rename_rows(root: Path, acct: str) -> List[Dict[str, Any]]:
    """The account's parsed rows BEFORE ticker.map (broker parses,
    corp-action files, .tt conversions), for the dated-form hint."""
    from taxjson.lib.pipeline import tt_json_path
    cache = Path(root) / "work"
    try:
        lines = (cache / f"{acct}_sources.list").read_text(
            encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):       # re-audit A2-0795
        return []
    files = []
    for ln in lines:
        kind, _, name = ln.partition("/")
        if kind == "tt":
            files.append(tt_json_path(cache, acct, name))
        elif kind:
            files += [cache / f"{acct}_{kind}.json",
                      cache / f"{acct}_{kind}_corp.json"]
    rows = []
    for f in dict.fromkeys(files):
        try:
            rows += [r for r in _load_rows(f) if rename_target(r)]
        except ValueError:
            continue
    return rows


# What `tjs renames` says of a carried position with units a .tt
# OPENING cost=unknown line opened (backlog TJ-5042).
_UNKNOWN_AMONG = ("; units opened at an unknown cost among them (an OPENING "
                  "cost=unknown line): not in the book cost")


def _unknown_openings(root: Path, rows: List[Dict[str, Any]]
                      ) -> List[Dict[str, Any]]:
    """The OPENING_BALANCE rows the gains stages open for one account's
    book `rows` (its .tt `OPENING ... cost=unknown` lines, as
    missing_history.synthesize_openings places them): the books on disk
    never carry them. [] without such lines, or when they cannot be read
    (the run names that)."""
    from taxjson.lib.missing_history import (load_missing_history,
                                             missing_history_arg,
                                             synthesize_openings)
    from taxjson.model.transaction import TaxTransaction
    if not rows:
        return []
    fields = TaxTransaction.__dataclass_fields__
    try:
        mh = missing_history_arg(root)
        if mh is None:
            return []
        txs = [TaxTransaction(**{k: v for k, v in r.items() if k in fields})
               for r in rows]
        have = {id(t) for t in txs}
        out, _log = synthesize_openings(txs, load_missing_history(mh),
                                        flag_stale=False)
    except (OSError, TypeError, ValueError):
        return []
    acct = rows[0].get("_acct")
    return [dict(action="OPENING_BALANCE", date=t.date, time=t.time,
                 symbol=t.symbol, quantity=t.quantity, net_amount=0.0,
                 currency=t.currency, account=t.account, _acct=acct)
            for t in out if id(t) not in have
            and t.action == "OPENING_BALANCE"]


def _unknown_at_renames(rows: List[Dict[str, Any]]) -> set:
    """The ids of the rename rows of one account's `rows` that carry
    units opened at an unknown cost (an OPENING_BALANCE row's, until the
    position is flat)."""
    qty: Dict[str, float] = {}
    taint: Dict[str, bool] = {}
    out = set()
    for r in sorted(rows, key=_walk_key):
        a = str(r.get("action") or "").upper()
        sym = str(r.get("symbol") or "")
        q = float(r.get("quantity") or 0.0)
        if a == "SPLIT":
            new = rename_target(r)
            if taint.get(sym):
                out.add(id(r))
            if q:
                qty[sym] = qty.get(sym, 0.0) * q
            if new:
                qty[new] = qty.get(new, 0.0) + qty.pop(sym, 0.0)
                taint[new] = taint.get(new, False) or taint.pop(sym, False)
        elif a in _POSITION_ACTIONS:
            qty[sym] = qty.get(sym, 0.0) + q
            if a == "OPENING_BALANCE" and q > 0:
                taint[sym] = True
            if abs(qty[sym]) < 1e-9:
                taint[sym] = False
    return out


def _walk_key(r: Dict[str, Any]) -> Tuple[str, int, str]:
    a = str(r.get("action") or "")
    return (str(r.get("date") or ""),
            0 if a in ("OPENING_BALANCE",) else 1 if a == "SPLIT" else 2,
            str(r.get("time") or ""))


def _assign_costs(rows: List[Dict[str, Any]], country: str = ""
                  ) -> Dict[int, float]:
    """{id(share row): cost to add to it} — each assigned or exercised
    option's premium where the books put it (CA-OPT-08 / US-OPT-05): a
    written put's premium comes out of the cost of the shares it
    delivered, a bought call's cost goes into them. Each option is
    paired with its own share legs as the engines pair them
    (engine/assign _pair_assign_legs, the Canadian books' pro rata among
    equal strikes of one day included: CA-OPT-08, TJ-2750) and its
    premium is the closed contracts' own, oldest first (written, US
    bought), or its part of the average cost (Canada bought); the legs
    share it by the shares the pairing says each delivered (a leg two
    assignments share: each one's claim, as the engine's ledger folds it;
    TJ-3177). Sales (a call assigned, a put exercised)
    change the cost of no shares held: not here. The rename's book cost
    added the delivery at the strike only, 1000 where the books carry
    900 (backlog TJ-0852)."""
    import contextlib
    import io
    from taxjson.engine.readers import (
        assign_direction as _assign_direction,
        make_assign_underlying_resolver as _make_assign_underlying_resolver,
        pair_assign_legs as _pair_assign_legs,
    )
    from taxjson.model.transaction import TaxTransaction
    from taxjson.lib.option_symbols import is_option_symbol
    from taxjson.lib.corporate_timeline import event_sort_key
    fields = TaxTransaction.__dataclass_fields__
    txs: List[Any] = []
    row_of: Dict[str, Dict[str, Any]] = {}
    for n, r in enumerate(rows):
        if r.get("action") not in ("BUYSELL", "ASSIGN"):
            continue
        try:
            t = TaxTransaction(**{k: v for k, v in r.items()
                                  if k in fields})
        except (TypeError, ValueError):
            continue
        t.id = f"rename-{n}"            # a base book's ids can repeat
        t.account = str(r.get("_acct") or r.get("account") or "")
        row_of[t.id] = r
        txs.append(t)
    if not any(t.action == "ASSIGN" and is_option_symbol(t.symbol or "")
               for t in txs):
        return {}
    from taxjson.lib.country import lot_rule
    us = bool(country) and lot_rule(country) == "fifo"
    txs.sort(key=lambda x: event_sort_key(
        x, profile="us_main" if us else "ca_main",
        date_of=(lambda t: t.date) if us
        else (lambda t: t.date_settle or t.date)))
    with contextlib.redirect_stderr(io.StringIO()):
        resolve = _make_assign_underlying_resolver(
            txs, lambda t: t.date, quiet=True)
        pairs = _pair_assign_legs(txs, lambda _t: True, resolve,
                                  tie_pro_rata=not us)
    by_id = {t.id: t for t in txs}
    # The open contracts per (account, option), oldest first: [contracts
    # (signed), money]. A close takes the premium of the contracts it
    # closes, oldest first, as the books do (written options in both
    # countries, US bought ones); Canada's bought options are identical
    # properties at their average cost (s.47): one lot (backlog TJ-1069).
    open_lots: Dict[Tuple[str, str], List[List[float]]] = {}
    out: Dict[int, float] = {}
    for t in txs:
        if not is_option_symbol(t.symbol or ""):
            continue
        lots = open_lots.setdefault((t.account, t.symbol), [])
        q = float(t.quantity or 0.0)
        net = abs(float(t.net_amount or 0.0))
        if abs(q) < 1e-12:
            continue
        if not lots or lots[0][0] * q > 0:
            if lots and q > 0 and not us:
                lots[0][0] += q
                lots[0][1] += net
            else:
                lots.append([q, net])
        else:
            # A close (a buy-back, an expiry, an assignment): its part
            # of the premium received or the cost paid.
            part, want = 0.0, abs(q)
            while lots and want > 1e-12:
                lot = lots[0]
                n = min(want, abs(lot[0]))
                piece = lot[1] * n / abs(lot[0])
                part += piece
                lot[1] -= piece
                lot[0] += n if lot[0] < 0 else -n
                want -= n
                if abs(lot[0]) < 1e-9:
                    lots.pop(0)
            if want > 1e-12:    # past flat: the rest opens the other way
                lots.append([want if q > 0 else -want, net * want / abs(q)])
            if t.action != "ASSIGN" or _assign_direction(t) != 1:
                continue
            legs = [by_id[i] for i in pairs.get(t.id, ()) if i in by_id]
            claim = {x.id: pairs.qty.get((t.id, x.id),
                                         abs(float(x.quantity or 0.0)))
                     for x in legs}
            units = sum(claim.values())
            if units < 1e-12:
                continue
            # A written put (short, closed by +q): its premium off the
            # shares' cost; a bought call (long, closed by -q): its cost
            # on them.
            sign = -1.0 if q > 0 else 1.0
            for x in legs:
                key = id(row_of[x.id])
                out[key] = out.get(key, 0.0) + sign * part * claim[x.id] / units
    return out


def _walk_states(rows: List[Dict[str, Any]], country: str = "",
                 extra: Optional[Dict[int, float]] = None):
    """Replay one account's rows: {event row id: (qty, cost)} of the
    renamed symbol just before each rename row (book cost: buys at their
    cost, ADJUST rows added; no superficial-loss or wash-sale
    adjustments). A sale takes cost by the country's rule
    (country.lot_rule): Canada's average cost (CA-ACB-01; also when the
    country is unknown), the US's oldest lots first (US-BASIS-01,
    _walk_fifo: backlog TJ-0309 — the average cost carried 150 where the
    books carry the remaining lot's 200). `extra`: {id(row): cost to add}
    of the share rows an option's premium goes into (_assign_costs)."""
    extra = extra or {}
    if country:
        from taxjson.lib.country import lot_rule
        if lot_rule(country) == "fifo":
            return _walk_fifo(rows, extra)
    state: Dict[str, List[float]] = {}
    snap: Dict[int, Tuple[float, float]] = {}
    from taxjson.lib.corporate_timeline import split_copies
    # One split reported twice is ONE event (CA-CORP-12): a later copy
    # sees the state the first left and changes nothing.
    dup = split_copies(rows, per_account=True)
    for r in sorted(rows, key=_walk_key):
        a = str(r.get("action") or "").upper()
        sym = str(r.get("symbol") or "")
        st = state.setdefault(sym, [0.0, 0.0])
        q = float(r.get("quantity") or 0.0)
        if a == "SPLIT":
            new = rename_target(r)
            snap[id(r)] = (st[0], st[1])
            if id(r) in dup:
                continue
            if q:
                st[0] *= q
            if new:
                dst = state.setdefault(new, [0.0, 0.0])
                dst[0] += st[0]
                dst[1] += st[1]
                state[sym] = [0.0, 0.0]
        elif a in _POSITION_ACTIONS:
            net = abs(float(r.get("net_amount") or 0.0))
            if q > 0:
                st[1] += max(0.0, net + extra.get(id(r), 0.0))
            elif q < 0 and st[0] > 1e-9:
                st[1] -= st[1] * min(1.0, -q / st[0])
            st[0] += q
            if abs(st[0]) < 1e-9:
                st[1] = 0.0
        elif a == "ADJUST":
            st[1] += float(r.get("net_amount") or 0.0)
    return snap


def _walk_fifo(rows: List[Dict[str, Any]],
               extra: Optional[Dict[int, float]] = None):
    """_walk_states for a US book (US-BASIS-01): each symbol's lots
    [qty, cost, date, time], oldest first. A sale takes the oldest lots'
    units and cost (more than held: a short lot of no cost), a purchase
    covers a short position first, a split scales each lot, a rename
    moves the lots to the new symbol in acquisition order (date, then
    time, as the engine merges them), an ADJUST is spread over the long
    lots by units (a lot's cost never below 0: §301(c)(3)). `extra`:
    as _walk_states'."""
    extra = extra or {}
    eps = 1e-9
    lots: Dict[str, List[List[Any]]] = {}
    snap: Dict[int, Tuple[float, float]] = {}

    def _total(held: List[List[Any]]) -> Tuple[float, float]:
        return (sum(lot[0] for lot in held), sum(lot[1] for lot in held))
    from taxjson.lib.corporate_timeline import split_copies
    dup = split_copies(rows, per_account=True)
    for r in sorted(rows, key=_walk_key):
        a = str(r.get("action") or "").upper()
        sym = str(r.get("symbol") or "")
        held = lots.setdefault(sym, [])
        q = float(r.get("quantity") or 0.0)
        if a == "SPLIT":
            snap[id(r)] = _total(held)
            if id(r) in dup:
                continue
            if q:
                for lot in held:
                    lot[0] *= q
            new = rename_target(r)
            if new and new != sym:
                dst = lots.setdefault(new, [])
                dst.extend(held)
                dst.sort(key=lambda lot: (lot[2], lot[3]))
                lots[sym] = []
        elif a in _POSITION_ACTIONS:
            net = abs(float(r.get("net_amount") or 0.0))
            if q > 0:
                net = max(0.0, net + extra.get(id(r), 0.0))
                left = q
                for lot in held:
                    if left <= eps:
                        break
                    if lot[0] < -eps:           # a short lot: covered
                        take = min(left, -lot[0])
                        lot[0] += take
                        left -= take
                held[:] = [lot for lot in held if abs(lot[0]) > eps]
                if left > eps:
                    held.append([left, net * left / q,
                                 str(r.get("date") or ""),
                                 str(r.get("time") or "")])
            elif q < 0:
                left = -q
                while left > eps and held and held[0][0] > eps:
                    lot = held[0]
                    take = min(left, lot[0])
                    lot[1] -= lot[1] * take / lot[0]
                    lot[0] -= take
                    left -= take
                    if lot[0] <= eps:
                        held.pop(0)
                if left > eps:
                    held.append([-left, 0.0, str(r.get("date") or ""),
                                 str(r.get("time") or "")])
        elif a == "ADJUST":
            longs = [lot for lot in held if lot[0] > eps]
            open_q = sum(lot[0] for lot in longs)
            if open_q > eps:
                delta = float(r.get("net_amount") or 0.0)
                for lot in longs:
                    lot[1] = max(0.0, lot[1] + delta * lot[0] / open_q)
    return snap


# The look-alike rename hints a broker parse writes to its .diag
# (captured bytes, one line per message): Questrade's and RBC's "symbol A
# looks renamed to B — ... GLOBAL A B ... B ... first appears on DATE",
# and a dated `RENAME OLD NEW YYYY-MM-DD` a message names (Webull's
# "likely a ticker change", IB's one stock under several symbols).
# (The gaps are bounded: an unbounded lazy `.*?` after each candidate
# start made a long adversarial .diag message quadratic.)
_LOOKS_RE = re.compile(
    r"\b(Questrade|RBC) symbol \S{1,64}(?: \(\w{1,32}\))? looks renamed "
    r"to \S{1,64} .{0,300}?\bGLOBAL (\S{1,64}) (\S{1,64})\s.{0,300}?"
    r"first appears on (\d{4}-\d{2}-\d{2})")
# The hint as written since the dated .tt events (lib/dated_events): the
# .tt line, date first.
_LOOKS_TT_RE = re.compile(
    r"\b(Questrade|RBC) symbol \S{1,64}(?: \(\w{1,32}\))? looks renamed "
    r"to \S{1,64} .{0,300}?\bRENAME (\d{4}-\d{2}-\d{2}) (\S{1,64}) "
    r"(\S{1,64})\s")
_DATED_HINT_RE = re.compile(
    r"`RENAME (\S+) (\S+) (\d{4}-\d{2}-\d{2})`")
_DATED_HINT_TT_RE = re.compile(
    r"`RENAME (\d{4}-\d{2}-\d{2}) (\S+) (\S+)`")
_BROKER_WORD_RE = re.compile(r"\b(Questrade|RBC|Webull|IB)\b")


def _diag_account(name: str, accounts: Iterable[str]) -> str:
    """The account whose stage wrote work/<name> (the longest account
    name the file name starts with), '' when none."""
    best = ""
    for a in accounts:
        if name.startswith(f"{a}_") and len(a) > len(best):
            best = a
    return best


def rename_hints(root: Path, cfg: Dict[str, Any],
                 events: Iterable[Dict[str, Any]] = (),
                 account: Any = None) -> List[Dict[str, Any]]:
    """The look-alike renames the brokers' exports show (_LOOKS_RE,
    _DATED_HINT_RE in the run's work/*.diag) that neither the books (a
    rename event of OLD to NEW) nor ticker.map (a line that joins or
    dates the two, a DISTINCT line) already answer: each with its
    account, date (the new symbol's first row: the latest date the
    change can have) and the `.tt` line `RENAME <date> OLD NEW` that
    books it. `account`: None | a name | names (lib/account_list)."""
    from taxjson.lib import ticker_map_suggest as TS
    cache = Path(root) / "work"
    if not cache.is_dir():
        return []
    accounts = list(cfg.get("accounts") or {})
    st = TS.map_state(_PL.ticker_map_path(Path(root)))
    booked = {(e["old"], e["new"]) for e in events}
    out: List[Dict[str, Any]] = []
    seen = set()
    for p in sorted(cache.glob("*.diag")):
        acct = _diag_account(p.name, accounts)
        if (only := names_of(account)) is not None and acct not in only:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for head, cont in TS._messages(text):
            whole = TS._unquoted(" ".join([head] + [c.strip()
                                                     for c in cont]))
            found = []
            m = _LOOKS_RE.search(whole)
            mt = _LOOKS_TT_RE.search(whole)
            if m:
                found.append((m.group(1), m.group(2).upper(),
                              m.group(3).upper(), m.group(4)))
            elif mt:
                found.append((mt.group(1), mt.group(3).upper(),
                              mt.group(4).upper(), mt.group(2)))
            else:
                b = _BROKER_WORD_RE.search(whole)
                for m in _DATED_HINT_RE.finditer(whole):
                    found.append((b.group(1) if b else "broker",
                                  m.group(1).upper(), m.group(2).upper(),
                                  m.group(3)))
                for m in _DATED_HINT_TT_RE.finditer(whole):
                    found.append((b.group(1) if b else "broker",
                                  m.group(2).upper(), m.group(3).upper(),
                                  m.group(1)))
            for broker, old, new, day in found:
                if old == new or old in ("OLD", "A") \
                        or (acct, old, new) in seen:
                    continue
                seen.add((acct, old, new))
                if (old, new) in booked:
                    continue
                why = TS.already(TS.Suggestion(f"GLOBAL {old} {new}", "",
                                               ""), st)
                if why:
                    continue
                out.append({
                    "account": acct, "broker": broker, "old": old,
                    "new": new, "date": day,
                    "source": f"{broker} looks renamed",
                    "where": f"work/{p.name}",
                    "line": f"RENAME {day} {old} {new}",
                    "map_line": f"RENAME {old} {new} {day}"})
    out.sort(key=lambda h: (h["account"], h["date"], h["old"]))
    return out


def _project_country(cfg: Dict[str, Any]) -> str:
    """The project's canonical country ('' when missing or unknown: the
    late rows then decide only where both engines agree)."""
    from taxjson.lib.country import CountryError, settings_country
    try:
        return settings_country(settings_of(cfg))
    except CountryError:
        return ""


def _denied_into_cost(root: Path, cfg: Dict[str, Any]
                      ) -> Dict[str, List[Tuple[str, float]]]:
    """{symbol: [(loss date, amount)]}: the denied losses (superficial
    in Canada, wash sales in the US) the taxable gains files add to a
    replacement's cost — the part not denied for good. The rename's
    book cost is a replay of the trades without them (`_walk_states`),
    so the view says so when there is one (backlog TJ-0357). A gains
    file that cannot be read adds nothing: this is a note, not a
    figure."""
    import json as _json
    from taxjson.lib.report_model import resolve_gains_files
    accounts = accounts_of(cfg)
    out: Dict[str, List[Tuple[str, float]]] = {}
    try:
        files = resolve_gains_files(Path(root) / "work", None) or {}
    except Exception:                                   # noqa: BLE001
        return out
    for acct, f in files.items():
        if account_of(accounts, acct).type != "taxable":
            continue
        try:
            doc = _json.loads(Path(f).read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        rows = doc.get("transactions") if isinstance(doc, dict) else None
        for g in rows if isinstance(rows, list) else []:
            if not isinstance(g, dict):
                continue
            try:
                kept = (float(g.get("disallowed_amount") or 0)
                        - float(g.get("permanently_disallowed") or 0))
            except (TypeError, ValueError):
                continue
            if kept > 0.005 and g.get("symbol"):
                out.setdefault(str(g["symbol"]), []).append(
                    (str(g.get("date") or "")[:10], kept))
    return out


def report(root: Path, cfg: Dict[str, Any],
           account: Any = None, *,
           undated: bool = True, hints: bool = True) -> Dict[str, Any]:
    """`tjs renames`: every rename event with its date, source and
    the position / book cost it carried per account; every late trade
    in an old ticker with its resolution; the undated ticker.map renames
    (with the dated form when a broker event gives the date).
    `account`: the accounts reported (None | a name | names:
    lib/account_list.names_of); None for every account."""
    root = Path(root)
    only = names_of(account)
    tmap, ren = _ticker_map(root)
    # The rename events the declarations make — .tt RENAME lines (the
    # form of record) and legacy dated ticker.map lines, merged as the
    # run merges them (lib/dated_events.resolve_renames).
    from taxjson.lib.dated_events import project_renames
    dated = project_renames(root, accounts_of(cfg), tmap)
    rows = _book_rows(root, cfg)
    base_cur = settings_of(cfg).base_currency or ""
    events = rename_events(rows)
    by_acct: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_acct.setdefault(r["_acct"], []).append(r)
    snaps: Dict[int, Tuple[float, float]] = {}
    unknown: set = set()
    _country = _project_country(cfg)
    for acct, rs in by_acct.items():
        # With the units held before the data (the .tt OPENING
        # cost=unknown lines the gains stages open): a rename carries
        # them too (backlog TJ-5042).
        walked = rs + _unknown_openings(root, rs)
        snaps.update(_walk_states(walked, _country,
                                  _assign_costs(rs, _country)))
        unknown |= _unknown_at_renames(walked)
    accounts = accounts_of(cfg)
    # The view's note only: the late-trade checks (hints=False: the
    # run's, edge-cases') read the gains files mid-run, before the
    # blended pass rebuilds them, and warned they were stale.
    denied = _denied_into_cost(root, cfg) if hints else {}
    # The accounts whose option contracts a change moved, by the
    # underlyings: an account holding only contracts carries the stock's
    # row with no units, which is no line of the view (TJ-5008 review).
    by_contract: Dict[Tuple[str, str], set] = {}
    for e in events:
        under = underlying_change(e["old"], e["new"])
        if under:
            by_contract.setdefault(under, set()).update(e["accounts"])
    folds = _booked_as_new(root, accounts)
    out_events = []
    for e in events:
        if only is not None and not set(only) & set(e["accounts"]):
            continue
        carried = []
        for r in e["rows"]:
            q, c = snaps.get(id(r), (0.0, 0.0))
            acct = r["_acct"]
            if not q and acct in by_contract.get((e["old"], e["new"]), ()):
                continue
            if only is not None and acct not in only:
                # The account asked for only (or those listed): another
                # account's holding and cost were in its report (TJ-0851).
                continue
            carried.append({
                "account": acct,
                "sheltered": account_of(accounts, acct).type
                != "taxable",
                "qty": M.units(q, 6),
                "qty_after": M.units(q * (e["ratio"] or 1.0), 6),
                "book_cost": M.shown(c, 2),
                # Units opened at an unknown cost among them (a .tt
                # OPENING cost=unknown line): book_cost leaves them out.
                **({"cost_unknown": True} if id(r) in unknown else {})})
        lines = [w for dr in matching_lines(dated, e, ren)
                 for w in (dr.where,) + tuple(dr.also)]
        ids = e.get("source_ids") or []
        out_events.append({
            "date": e["date"], "old": e["old"], "new": e["new"],
            "ratio": e["ratio"], "sources": e["sources"],
            "source": next((x for x in (SOURCE_TT, SOURCE_MAP,
                                        SOURCE_IB_CONID, "broker")
                            if x in ids), "broker"),
            "ticker_map_lines": lines,
            "accounts": (e["accounts"] if only is None
                         else [a for a in e["accounts"] if a in only]),
            "carried": carried, "currency": base_cur,
            # Denied losses on the old symbol by the rename date that
            # the books add to a replacement's cost: not in book_cost.
            "denied_not_in_cost": M.shown(sum(
                a for d, a in denied.get(e["old"], [])
                if d and d <= e["date"]), 2),
            "late": declared_late(dated, e, ren),
            # The late rows under the old symbol the run booked as NEW
            # against this event (a moved contract still held; an
            # assignment's share leg): _fold_late_rows.
            "booked_as_new": [
                x for x in folds
                if x["symbol"] == e["old"] and x["booked_as"] == e["new"]
                and x["date"] >= e["date"]
                and (only is None or x["account"] in only)]})
    late = []
    for r, e in late_rows(rows, events, _project_country(cfg)):
        if only is not None and r["_acct"] not in only:
            continue
        choice = declared_late(dated, e, ren, account=r["_acct"],
                               held=r["_acct"] in e["accounts"])
        late.append({
            "account": r["_acct"], "date": str(r.get("date") or "")[:10],
            "action": r.get("action"), "symbol": r.get("symbol"),
            "qty": float(r.get("quantity") or 0.0),
            "renamed_to": e["new"], "rename_date": e["date"],
            "resolution": choice or "unresolved"})
    want_undated, undated = undated, []
    if tmap is not None and want_undated:
        raw: List[Dict[str, Any]] = []
        for acct in sorted(accounts):
            if only is not None and acct not in only:
                continue
            for r in _raw_rename_rows(root, acct):
                r = dict(r)
                r["_acct"] = acct
                raw.append(r)
        raw_events = rename_events(raw)
        undated_rn = set(getattr(tmap, "undated_rename", ()) or ())
        # GLOBAL (and undated RENAME) only: TOBASE / JOURNAL join two
        # listings of one security, they are not ticker changes.
        for frm, to in sorted(tmap.glob.items()):
            hint = [ev["date"] for ev in raw_events
                    if ev["old"] == frm and ev["new"] == to]
            undated.append({"rule": ("RENAME" if frm in undated_rn
                                     else "GLOBAL"),
                            "old": frm, "new": to,
                            "source": UNDATED_SOURCE,
                            "broker_dates": sorted(set(hint))})
    unresolved = sum(1 for x in late if x["resolution"] == "unresolved")
    suggested = (rename_hints(root, cfg, events, only) if hints
                 else [])
    unused = []
    for dr in unused_declarations(dated, events, ren):
        if only is not None and dr.account and dr.account not in only:
            continue
        unused.append({"date": dr.date, "old": dr.old, "new": dr.new,
                       "late": dr.late, "source": dr.source or SOURCE_MAP,
                       "where": [dr.where] + list(dr.also),
                       "line": dr.tt_line()})
    return {"renames": out_events, "late": late, "undated": undated,
            "suggested": suggested, "unused": unused,
            "unresolved": unresolved,
            "pending": unresolved + len(suggested) + len(unused)}


def late_of(x: Dict[str, Any], e: Dict[str, Any]) -> bool:
    """Late trade `x` of report()'s `late` is one of event `e`'s: the
    rename's date and new symbol, and its symbol the event's old one (or
    an option on it). The date and new symbol alone joined an unrelated
    rename to the same symbol that day (backlog TJ-0687)."""
    return (x.get("rename_date") == e["date"]
            and x.get("renamed_to") == e["new"]
            and names_symbol(str(x.get("symbol") or ""), e["old"]))


def pending_renames(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """report()'s rename events with an unresolved late trade (`tjs
    renames --pending`)."""
    bad = [x for x in doc["late"] if x["resolution"] == "unresolved"]
    return [e for e in doc["renames"] if any(late_of(x, e) for x in bad)]


def unused_declarations(dated: Iterable[DatedRename],
                        events: List[Dict[str, Any]],
                        mapping: Optional[Dict[str, str]] = None
                        ) -> List[DatedRename]:
    """The declared renames (`dated`, merged events) no rename event of
    the books carries (matching_lines: OLD through the undated renames,
    the date within WINDOW_DAYS): a typo of the symbol, a date after the
    last OLD row, an account of the other kind — booked nowhere."""
    used = set()
    for e in events:
        for dr in matching_lines(dated, e, mapping):
            used.add(id(dr))
    return [dr for dr in dated if id(dr) not in used]


def unresolved_late(root: Path, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The late trades no ticker.map line declares (`run --strict`)."""
    return [x for x in report(root, cfg, undated=False,
                              hints=False)["late"]
            if x["resolution"] == "unresolved"]


def _hang(d, text: str, indent: str = "", hang: str = "  ") -> None:
    """A paragraph of `d` (lib/out.Doc) with a hanging indent."""
    from taxjson.lib.out import wrap
    for ln in wrap(text, d.w, indent, hang):
        d.line(ln)


def render(doc: Dict[str, Any], width_: Optional[int] = None,
           pending: bool = False) -> List[str]:
    """The renames in the house layout (docs/output-style.md): a table of
    the dated renames with their source, then each one with the
    positions it carried and its late trades, the look-alike renames
    the exports show (suggested, with the `.tt` line that books each),
    the undated ticker.map renames; the lines to copy never wrapped;
    the last line says whether a declaration is needed. `pending`: only
    the unresolved late trades and the suggestions."""
    from taxjson.lib.out import Doc
    evs, late, undated = doc["renames"], doc["late"], doc["undated"]
    hints = doc.get("suggested") or []
    unused = doc.get("unused") or []
    if pending:
        evs = pending_renames(doc)
        undated = []
    d = Doc(f"RENAMES ({len(evs)})" if not pending else
            f"RENAMES — pending: {len(evs)} with an undeclared late trade, "
            f"{len(hints)} suggested"
            + (f", {len(unused)} declared but not booked" if unused else ""),
            width_=width_)
    d.blank()
    if not evs and not pending:
        d.para("None in the books.")
    if evs:
        body = []
        for e in evs:
            ratio = "1" if abs((e["ratio"] or 1.0) - 1.0) < 1e-12 else \
                f"{e['ratio']:g}"
            src = ", ".join(e["sources"])
            if e["ticker_map_lines"] and not any(
                    x == "ticker.map line" or x.startswith(".tt line")
                    for x in e["sources"]):
                src += f" (also {', '.join(e['ticker_map_lines'])})"
            body.append([e["date"], f"{e['old']} -> {e['new']}", ratio,
                         src, ", ".join(e["accounts"])])
        d.table(["DATE", "RENAME", "RATIO", "SOURCE", "ACCOUNTS"], body,
                aligns="<<><<", drop=(2, 4), key=(0, 1))
    for e in evs:
        d.blank()
        ratio = "" if abs((e["ratio"] or 1.0) - 1.0) < 1e-12 else \
            f" x{e['ratio']:g}"
        _hang(d, f"{e['date']}  {e['old']} -> {e['new']}{ratio}", "", "  ")
        for c in e["carried"]:
            cost = ("" if c["sheltered"] else
                    f"; book cost {M.shown(c['book_cost'], 2):,.2f} {e['currency']} "
                    f"carried") + _UNKNOWN_AMONG * bool(c.get("cost_unknown"))
            d.item(f"{c['account']}: held {c['qty']:g} {e['old']} "
                   f"-> {c['qty_after']:g} {e['new']}{cost}", "  ")
        for a in e["accounts"]:
            # (an account holding only option contracts on OLD: report)
            if a not in {c["account"] for c in e["carried"]}:
                d.item(f"{a}: no {e['old']} held; its option contracts "
                       f"on it follow the change (their own lines)", "  ")
        _dn = float(e.get("denied_not_in_cost") or 0)
        if _dn > 0.005 and any(not c["sheltered"] for c in e["carried"]):
            # The book cost is the trades' replay: a denied loss the
            # books add to the replacement's cost is not in it (backlog
            # TJ-0357), so it can differ from `tjs list`.
            _hang(d, f"Book cost is as bought: the {M.shown(_dn, 2):,.2f} of denied "
                     f"losses on {e['old']} by {e['date']} is in the "
                     f"replacement shares' cost in the books, not here "
                     f"(`tjs list` shows the adjusted cost).", "  ", "  ")
        took = e.get("booked_as_new") or []
        if took:
            _hang(d, f"{len(took)} row(s) under {e['old']} after the change "
                     f"booked as {e['new']} whatever late= says (the "
                     f"contract was still held; declared at "
                     f"{took[0]['declared']}):", "  ", "    ")
            for x in took:
                d.line(f"    {x['date']}  {x['account']:<8} "
                       f"{x['action']:<8} {x['symbol']} {x['qty']:+g}"
                       + (f"  ({x['file']})" if x["file"] else ""))
        mine = [x for x in late if x["symbol"] and late_of(x, e)]
        if mine:
            # (late= is per account: each row says its own when the
            # accounts chose differently)
            kinds = {x["resolution"] for x in mine}
            res = mine[0]["resolution"] if len(kinds) == 1 else (
                "unresolved" if "unresolved" in kinds else "mixed")
            word = {"fold": "declared the renamed shares (late=fold)",
                    "separate": "declared another security "
                                "(late=separate)",
                    "mixed": "declared per account"}.get(res, "UNRESOLVED")
            _hang(d, f"{len(mine)} trade(s) in {e['old']} on or "
                   f"after {e['date']}: {word}", "  ", "    ")
            for x in mine:
                d.line(f"    {x['date']}  {x['account']:<8} "
                       f"{x['action']:<8} {x['symbol']} {x['qty']:+g}"
                       + (f"  ({x['resolution']})" if len(kinds) > 1
                          else ""))
            if res == "unresolved":
                _hang(d, "Declare one in a .tt file of the account — the "
                       f"broker still books the renamed shares as "
                       f"{e['old']} (late=fold), or another company now "
                       f"uses {e['old']} (late=separate):", "  ", "    ")
                d.line(f"    RENAME {e['date']} {e['old']} {e['new']} "
                       f"late=fold")
                d.line(f"    RENAME {e['date']} {e['old']} {e['new']} "
                       f"late=separate")
                _hang(d, "Until then they are a separate security and "
                       "`tjs run --strict` stops.", "  ", "    ")
    if unused:
        d.section(f"DECLARED, NOT BOOKED ({len(unused)})")
        d.para("No account's books hold the old symbol before the date "
               "(in an account of the line's kind: securities or crypto), "
               "so the line books nothing. Check the symbols (a typo?) and "
               "the date, or delete the line.", "  ")
        for u in unused:
            d.blank()
            d.item(f"{u['old']} -> {u['new']} on {u['date']} "
                   f"({', '.join(u['where'])})", "  ")
            d.line(f"      {u['line']}")
    if hints:
        d.section(f"SUGGESTED ({len(hints)}): look-alike renames the "
                  f"exports show")
        d.para("Not booked: the old symbol stops with shares still open "
               "and the new one starts with a sale, under one security "
               "name. If it is one security, add the .tt line to a .tt file "
               "in the account's inputs/ folder (a ticker change is a dated "
               "event) — the date is the new symbol's first row; use the "
               "broker's change date if you know it — then re-run "
               "`tjs run`.", "  ")
        for h in hints:
            d.blank()
            d.item(f"{h['old']} -> {h['new']} ({h['account'] or '?'}, "
                   f"{h['source']}; {h['where']})", "  ")
            d.line(f"      {h['line']}")
    if undated:
        d.section(f"UNDATED RENAMES IN ticker.map ({len(undated)})")
        d.para(f"Source: {UNDATED_SOURCE}. Every row of the old symbol, at "
               f"any date, is the new one.", "  ")
        for u in undated:
            d.line(f"  {u['rule']} {u['old']} {u['new']}")
            for dd in u["broker_dates"]:
                _hang(d, f"the broker books this change on {dd}; the dated "
                       f"form (a .tt line, in place of the ticker.map "
                       f"line) is:", "    ", "      ")
                d.line(f"      RENAME {dd} {u['old']} {u['new']}")
    d.blank()
    n = doc["unresolved"]
    msg = (f"{n} trade(s) in an old ticker after its rename need a "
           f"declaration (a .tt RENAME line with late=)." if n else
           "No unresolved trade in an old ticker after its rename.")
    if hints:
        msg += f" {len(hints)} look-alike rename(s) to settle."
    if unused:
        msg += f" {len(unused)} declared rename(s) book nothing."
    d.para(msg)
    return d.lines()
