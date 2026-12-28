"""Corporate splits and renames: repeated splits dropped, per-account rename
ratios folded into one event.

Moved from lib/core.py (PLAN step 10).
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import replace as _dc_replace

from taxjson.lib.stage_msg import emit_line
from typing import (Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Protocol,
                    Sequence, Set, Tuple, TypeAlias)

from taxjson.lib.corporate_timeline import (
    DELIVERED_ELECTIONS, DELIVERED_MOMENTS, DELIVERED_RATIOS, SPLIT_COPIES, SPLIT_COPY_TIMES,
    SPLIT_DATES, SPLIT_OWN_TIMES, SplitTimeline, event_sort_key, holder_moments, own_copy_times,
    lag_timed_copies, moved_copies, normalize_symbol_new, note_split_time_conflict,
    rename_keeps_own_date, renamed_later,
    split_events_across_books, split_in_settle_lag, split_seen, split_dates_key,
    SPLIT_DATE_WINDOW_DAYS,
)

from taxjson.model import money as M
from taxjson.model.transaction import TaxTransaction

from taxjson.engine.assign import _day_gap

# A rename-SPLIT row of one corporate event: (list index, row index, row)
# in the (taxable, sheltered, affiliated) lists; an event's key: (symbol,
# earliest date, rename target).
_RenameRow: TypeAlias = Tuple[int, int, TaxTransaction]
_RenameKey: TypeAlias = Tuple[str, str, str]


def _dedupe_corporate_splits(txs: List[TaxTransaction],
                             seen: Set[Tuple[Any, ...]]) -> List[TaxTransaction]:
    """Drop repeated SPLIT rows for the same corporate event.

    A stock split is a property of the SECURITY, not of an account: every
    brokerage parser emits its own SPLIT row per account, and their ids differ
    (account/description feed compute_id), so `--dedup` can't collapse them.
    On merged multi-account input — one account fed by several brokers, or the
    combined sheltered context file — the same event then arrives N times and
    the engines' symbol-global pools/walks get scaled by ratio**N (e.g. two
    accounts holding one stock through its split doubled the pool).

    Keyed on (symbol, date, ratio, symbol_new); `seen` is shared across the
    taxable/sheltered/affiliated lists so a split present in more than one
    list is still applied exactly once. Limitation: two brokers reporting
    slightly different ratios for the same event (rounding) won't collapse.

    Delegates to SplitTimeline.dedupe — the one definition of split-event
    identity (see lib/corporate_timeline.py).
    """
    return SplitTimeline.dedupe(txs, seen)


def _own_elections(kept: TaxTransaction, copies: Iterable[TaxTransaction]
                   ) -> Dict[str, str]:
    """{account: the election its own copy of `kept`'s event names}, where
    one names another than `kept` ({} where none does): booked once on
    `kept`, the event keeps each account's (DELIVERED_ELECTIONS; a
    registered account's merger acquires the shares it received, CA-SL-07,
    beside a taxable row that names none: backlog TJ-6030)."""
    own: Dict[str, str] = {}
    for c in copies:
        own.setdefault(c.account, c.corp_election or '')
    return own if set(own.values()) - {kept.corp_election or ''} else {}


def _at_copy(t: TaxTransaction, first: TaxTransaction,
             copies: Optional[Dict[Any, Tuple[str, str]]] = None) -> TaxTransaction:
    """`t` at `first`'s moment: its date (trade and settle date alike: a
    split's moment is its date) and time, its id, ratio, account and
    election kept, with its delivered ratios, elections and moments
    (DELIVERED_RATIOS, DELIVERED_ELECTIONS, DELIVERED_MOMENTS), the
    loader's marks (its file and index, its .tt line: lib/tx_load
    TT_LINES_MARK, which a word names) and the copies it stands for
    (SPLIT_COPIES, with `copies`: {row id: own (date, time)}). A row
    already on `first`'s date keeps its own time."""
    from taxjson.lib.tx_load import TT_LINES_MARK
    moved = (_dc_replace(t, date=first.date, date_settle=first.date, time=first.time)
             if t.date != first.date else _dc_replace(t))
    for k in (DELIVERED_RATIOS, DELIVERED_ELECTIONS, DELIVERED_MOMENTS, '_row_ctx', TT_LINES_MARK):
        if hasattr(t, k):
            setattr(moved, k, getattr(t, k))
    stands = {**(getattr(t, SPLIT_COPIES, None) or {}), **(copies or {})}
    if stands:
        setattr(moved, SPLIT_COPIES, stands)
    return moved


def _dedupe_corporate_splits_across(taxable: List[TaxTransaction],
                                    sheltered: List[TaxTransaction],
                                    affiliated: List[TaxTransaction], *,
                                    clock: bool = False
                                    ) -> Tuple[List[TaxTransaction], List[TaxTransaction],
                                               List[TaxTransaction]]:
    """The three books with each corporate split once (CA-CORP-12 /
    US-CORP-13): the copies of one event are found as the books were
    always deduped (taxable first; the first book's copy is kept: the
    taxable book's own row), and the kept copy is applied on the EARLIEST
    date of all the event's copies, whichever book reported it (backlog
    TJ-5991: a registered account's copy dated before the taxable copy
    was dropped, and the split applied on the taxable copy's later date),
    unless it is a rename the taxable book still trades under the old
    ticker in between (corporate_timeline `split_events_across_books`,
    `rename_keeps_own_date`, `renamed_later`). The kept row records the
    taxable copies an account's own walk would date otherwise
    (SPLIT_COPIES, `moved_copies`: for the gains files' `split_dates`);
    `clock` (the US engine, which takes a day by the clock): or time
    otherwise, the kept row's moment (`_at_copy`); without it (Canada, a
    split at the open): each account's trades read in the settle-lag test
    at its own earliest copy's time of the day, else the kept copy's
    (SPLIT_OWN_TIMES, corporate_timeline `own_copy_times`; backlog
    TJ-6082), and a copy recorded where an account's own walk would read
    that test otherwise, at the time it is read (`lag_timed_copies`,
    SPLIT_COPY_TIMES; TJ-6061), the event said once with a trade still
    read otherwise (`note_split_time_conflict`). A copy of another
    account that names another election is kept on the row
    (`_own_elections`; backlog TJ-6030), and without `clock` the moment of
    a registered or affiliated account's own copy of a rename where its
    own rows trade the old ticker before it (corporate_timeline
    `holder_moments`; backlog TJ-6099). Order kept."""
    books = (taxable, sheltered, affiliated)
    drop, events = split_events_across_books(books, note=True)
    in_taxable = {id(t) for t in taxable}
    in_book = {id(t): li for li, book in enumerate(books) for t in book}
    now: Dict[int, TaxTransaction] = {}
    for kept, copies, at in events:
        when = at if kept.date != at.date else kept         # (`_at_copy`)
        mine = [c for c in copies if id(c) in in_taxable]
        stands = moved_copies(mine, at.date, (when.time or '00:00:00') if clock else None)
        moments: Dict[str, Tuple[str, str]] = {}
        own_times: Dict[str, str] = {}
        lag_at: Dict[Any, str] = {}
        if not clock:
            lagged, lag_at = lag_timed_copies(mine, at.date, when.time or '00:00:00', taxable)
            stands.update(lagged)
            note_split_time_conflict(when, mine, taxable)
            own_times = own_copy_times(copies, at.date, when.time or '00:00:00')
            moments = holder_moments([(in_book[id(c)], c) for c in copies], at, books)
        elections = _own_elections(kept, copies)
        if kept.date != at.date or stands or elections or moments or own_times:
            now[id(kept)] = _at_copy(kept, at, stands)
        if own_times:
            setattr(now[id(kept)], SPLIT_OWN_TIMES, own_times)
        if lag_at:
            setattr(now[id(kept)], SPLIT_COPY_TIMES, lag_at)
        if elections:
            setattr(now[id(kept)], DELIVERED_ELECTIONS,
                    {**elections, **(getattr(kept, DELIVERED_ELECTIONS, None) or {})})
        if moments:
            setattr(now[id(kept)], DELIVERED_MOMENTS,
                    {**moments, **(getattr(kept, DELIVERED_MOMENTS, None) or {})})
    out = [[now.get(id(t), t) for t in book if id(t) not in drop] for book in books]
    return out[0], out[1], out[2]


def _rename_ratio_groups(lists: Sequence[Sequence[TaxTransaction]]
                         ) -> Dict[_RenameKey, List[_RenameRow]]:
    """The rename-SPLIT rows of each corporate event, keyed (symbol,
    earliest date, target) -> [(list index, row index, row)]. One merger
    booked by two brokers on different dates (IB 06-11, RBC 06-15) is
    ONE event: rows of a (symbol, target) pair within
    SPLIT_DATE_WINDOW_DAYS of each other form one group (audit S071-01
    — an exact-date key left the second broker's row to find an empty
    pool and drop its extra share)."""
    by_pair: Dict[Tuple[str, str], List[_RenameRow]] = {}
    for li, lst in enumerate(lists):
        for i, t in enumerate(lst):
            if t.action != 'SPLIT' or not t.date:
                continue
            new = normalize_symbol_new(t.symbol, getattr(t, 'symbol_new', ''))
            if not new:
                continue
            by_pair.setdefault((t.symbol, new), []).append((li, i, t))
    groups: Dict[_RenameKey, List[_RenameRow]] = {}
    for (sym, new), rows in by_pair.items():
        rows.sort(key=lambda r: r[2].date)
        cluster: List[_RenameRow] = []
        for r in rows:
            if cluster:
                gap = _day_gap(cluster[-1][2].date, r[2].date)
                if gap is None or gap > SPLIT_DATE_WINDOW_DAYS:
                    groups[(sym, cluster[0][2].date, new)] = cluster
                    cluster = []
            cluster.append(r)
        if cluster:
            groups[(sym, cluster[0][2].date, new)] = cluster
    return groups


def _multi_ratio_rename_groups(lists: Sequence[Sequence[TaxTransaction]]
                               ) -> Dict[_RenameKey, List[_RenameRow]]:
    """The events of _rename_ratio_groups whose rows carry more than one
    ratio: a merger's per-account EMPIRICAL deliveries (12 -> 12 and
    40 -> 42; corp_actions._emit_basis_carryover_rename)."""
    return {k: rows for k, rows in _rename_ratio_groups(lists).items()
            if len({M.units(float(r[2].quantity or 0), 9) for r in rows}) > 1}


def _fold_base(rows: List[_RenameRow], taxable: Sequence[TaxTransaction]
               ) -> Tuple[_RenameRow, TaxTransaction]:
    """The row a multi-ratio merger folds into, and the row whose moment
    it takes: the taxable book's first row when it has one (the pool's own
    row and election: the earliest row of any book, a registered
    account's, left the taxable book none and its pool unrenamed; backlog
    TJ-5990), else the earliest row; at the event's earliest row
    (CA-CORP-12), unless the taxable book still trades the old ticker
    between that row and its own (corporate_timeline
    `rename_keeps_own_date`): then at its own; or at a later taxable row's,
    where an account trades the old ticker up to it, before its own row
    (`renamed_later`; a row on or after its own is its late row)."""
    first = rows[0][2]
    base = next((r for r in rows if r[0] == 0), rows[0])
    at = (base[2] if base[0] == 0 and rename_keeps_own_date(base[2], first, taxable)
          else first)
    return base, renamed_later(at, [r[2] for r in rows if r[0] == 0], taxable, note=True)


def _applied_moments(lists: Sequence[Sequence[TaxTransaction]],
                     folds: Dict[_RenameKey, Tuple[List[_RenameRow], TaxTransaction]]
                     ) -> Dict[int, TaxTransaction]:
    """The splits as the engine applies them, for a merger's weights: {id()
    of a row: the row at the moment it is applied}, a split's kept copy on
    the moment the books' dedupe gives it (`_dedupe_corporate_splits_across`:
    corporate_timeline `split_events_across_books`; the weights' replay
    drops its other copies as the dedupe does, `split_seen`), and a merger's
    rows folded on their folded row's (`folds`: {event: (its rows, the row
    whose moment it takes)}). The weights replayed the taxable rows on their
    own dates, the engine a split on another copy's earlier date (backlog
    TJ-6087)."""
    def _at(t: TaxTransaction, at: TaxTransaction) -> TaxTransaction:
        return _dc_replace(t, date=at.date, date_settle=at.date, time=at.time)
    folded = {id(r[2]) for rows, _at_row in folds.values() for r in rows}
    _drop, events = split_events_across_books(lists)
    moment = {id(kept): _at(kept, at) for kept, _copies, at in events
              if id(kept) not in folded and kept.date != at.date}
    moment.update((id(r[2]), _at(r[2], at)) for rows, at in folds.values() for r in rows)
    return moment


def _settle_lag_units(rows: List[TaxTransaction]) -> List[TaxTransaction]:
    """`rows`, a merger's weights' replay in the Canadian engine's
    settle-first order, with each trade executed before a split of its
    symbol and settling after it in post-split units, as the engine books
    it (engine/ca/taxrules `_prepare`: corporate_timeline
    `split_in_settle_lag`, CA-CORP-12): the weights counted its executed,
    pre-split units after the split (backlog TJ-6087); at the time of its own
    account's copy of that day, where it has one (its first in this order,
    which takes a day's copies by clock time: the earliest stamp; TJ-6082)."""
    plain = [t for t in rows if t.action == 'SPLIT' and not
             normalize_symbol_new(t.symbol, t.symbol_new)]
    splits = SplitTimeline.dedupe(plain, set())
    own: Dict[Tuple[str, str, str], str] = {}
    for sp in plain:
        own.setdefault((sp.symbol, sp.date_settle or sp.date, sp.account), sp.time or '00:00:00')

    def _factor(t: TaxTransaction) -> float:
        f = 1.0
        for sp in splits:
            day = sp.date_settle or sp.date
            if sp.symbol == t.symbol and split_in_settle_lag(
                    t.date, t.time, t.date_settle, day,
                    own.get((sp.symbol, day, t.account), sp.time)):
                f *= float(sp.quantity or 0) or 1.0
        return f
    return [_dc_replace(t, quantity=float(t.quantity or 0) * _factor(t))
            if t.action in ('BUYSELL', 'ASSIGN') and _factor(t) != 1.0 else t for t in rows]


def _folded_row(base: _RenameRow, at: TaxTransaction, rows: List[_RenameRow],
                r_eff: float, ratio_of: Dict[str, float], clock: bool = False,
                lists: Sequence[Sequence[TaxTransaction]] = ()) -> TaxTransaction:
    """The folded row: `base`'s, at `at`'s moment (`_fold_base`), at the
    holdings-weighted ratio, keeping each account's delivered ratio
    (DELIVERED_RATIOS: a registered holder receives its own units,
    CA-SL-07; backlog TJ-5996) and election where one differs
    (`_own_elections`, TJ-6030), and the taxable rows it stands for dated
    otherwise (SPLIT_COPIES; `clock`, the US engine's: or timed otherwise).
    Without `clock`, the moment of a registered or affiliated account's
    own row where its own rows of `lists` (the three books) trade the old
    ticker between `at` and that row (DELIVERED_MOMENTS, corporate_timeline
    `holder_moments`; backlog TJ-6099)."""
    t = base[2]
    row = TaxTransaction(**{**t.to_dict(), 'quantity': r_eff, 'id': t.id,
                            'date': at.date, 'date_settle': at.date, 'time': at.time})
    setattr(row, DELIVERED_RATIOS, dict(ratio_of))
    elections = _own_elections(t, [r[2] for r in rows])
    if elections:
        setattr(row, DELIVERED_ELECTIONS, elections)
    moments = {} if clock or not lists else holder_moments([(r[0], r[2]) for r in rows], at, lists)
    if moments:
        setattr(row, DELIVERED_MOMENTS, moments)
    stands = moved_copies([r[2] for r in rows if r[0] == 0], at.date,
                          (at.time or '00:00:00') if clock else None)
    if stands:
        setattr(row, SPLIT_COPIES, stands)
    return row


def _fold_per_account_rename_ratios(taxable: List[TaxTransaction],
                                    sheltered: List[TaxTransaction],
                                    affiliated: List[TaxTransaction],
                                    *, profile: str = 'ca_balance',
                                    date_of: Optional[Callable[[TaxTransaction], str]] = None,
                                    moves: Sequence[TaxTransaction] = (),
                                    clock: bool = False
                                    ) -> Tuple[List[TaxTransaction], List[TaxTransaction],
                                               List[TaxTransaction]]:
    """One merger, per-account EMPIRICAL ratios -> one corporate event.

    corp_actions emits a rename-SPLIT per account with the ratio the
    broker actually delivered (qty_received / qty_disposed, so a snapped
    fractional entitlement leaves no dust). Two accounts of one merger
    can therefore carry different ratios (12 ABC -> 12 ABD, 40 -> 42).
    Canada pools are symbol-global (s.47), so those rows neither dedupe
    (the ratio is part of the event key) nor scale their own account:
    the first renamed the WHOLE pool at its account's ratio and the
    second found no pool — shares went missing and the gain moved
    (2026-09 engine audit: fewer shares booked than were held).

    Rows of one event (same symbol, date and rename target) with more
    than one ratio are folded into ONE row whose ratio is the
    balance-weighted mean sum(q_a * r_a) / sum(q_a) over the TAXABLE
    accounts' holdings just before the event (all scopes when the
    taxable book holds none), each split replayed on the moment the
    engine applies it (`_applied_moments`; backlog TJ-6087) — the pool
    lands on exactly the shares the broker delivered in total, cost
    preserved (the walk checks the pool's delivery against the accounts',
    engine/ca/walk `_say_folded_delivery`). Accounts holding the
    symbol without a row of their own weigh at the first row's ratio, as
    before. The folded row is the taxable book's own when it has one,
    dated to the event's earliest row (`_folded_row`). The pool takes the
    weighted ratio; a registered or affiliated holder its own account's
    delivered ratio, which the row keeps (DELIVERED_RATIOS; the holders'
    walk, engine/ca/share_exchange `replacement_balances`), and one with
    no row of its own the weighted ratio (backlog TJ-6030).

    `profile` / `date_of` order the balance walk: the Canada engine's
    settle-first ladder (the default); a US book whose lots are
    symbol-wide (no per-account basis) and the T1135 cost walk pass
    their own. `moves`: the legs of the moves between two of your
    taxable accounts that the caller's book no longer holds (the Canada
    engine books none: one ACB pool, _own_move_view): they move the
    TAXABLE balances the weights read, and are never returned (backlog
    TJ-0280: a merger after such a move weighed the holdings without
    it). `clock`: the US engine's (`_folded_row`)."""
    lists = (taxable, sheltered, affiliated)
    todo = _multi_ratio_rename_groups(lists)
    if not todo:
        return taxable, sheltered, affiliated

    def _sd(t: TaxTransaction) -> str:
        return t.date_settle or t.date

    settle_first = date_of is None         # (the Canadian engine's: `_settle_lag_units`)
    if date_of is None:
        date_of = _sd
    drop: Set[Tuple[int, int]] = set()
    replace: Dict[Tuple[int, int], TaxTransaction] = {}
    bases = {k: _fold_base(rows, taxable) for k, rows in todo.items()}
    moment = _applied_moments(lists, {k: (rows, bases[k][1]) for k, rows in todo.items()})
    for (sym, d, new), rows in todo.items():
        first = rows[0][2]
        base, at = bases[(sym, d, new)]
        split_key = event_sort_key(at, profile=profile, date_of=date_of)
        ratio_of: Dict[str, float] = {}
        for _li, _i, t in rows:
            ratio_of.setdefault(t.account, float(t.quantity or 0))
        r0 = float(first.quantity or 0)
        own = {id(r[2]) for r in rows}

        def _weights(scopes: Tuple[int, ...]) -> Dict[str, float]:
            # Every symbol's balance per account up to the event, the
            # renames replayed: shares bought under an earlier ticker
            # and renamed INTO `sym` weigh too (reading only `sym`'s
            # own rows found no weights after a prior rename, and the
            # first row then migrated the whole pool: 2026-10 audit
            # R01). An own-account move (TRANSFER) moves them.
            # The event's own rows are not replayed before it: applied on
            # a later row's moment (`_fold_base`), an earlier row of the
            # event renamed the weights away.
            bal: Dict[str, Dict[str, float]] = {}
            seen_plain: Set[Tuple[Any, ...]] = set()
            seen_rename = set()
            # Each split on the moment the engine applies it (TJ-6087).
            src = [moment.get(id(t), t) for li in scopes
                   for t in list(lists[li]) + (list(moves) if li == 0 else [])
                   if id(t) not in own]
            src = [t for t in src
                   if event_sort_key(t, profile=profile, date_of=date_of) < split_key]
            src.sort(key=lambda t: event_sort_key(
                t, profile=profile, date_of=date_of))
            for t in (_settle_lag_units(src) if settle_first else src):
                if t.action in ('BUYSELL', 'ASSIGN', 'OPENING_BALANCE',
                                'TRANSFER'):
                    b = bal.setdefault(t.symbol, {})
                    b[t.account] = (b.get(t.account, 0.0)
                                    + float(t.quantity or 0))
                elif t.action == 'SPLIT':
                    tgt = normalize_symbol_new(t.symbol, t.symbol_new)
                    if not tgt:
                        if split_seen(seen_plain, t.symbol, t.date,
                                      t.quantity, '') is not None:
                            continue
                        for a in bal.get(t.symbol, {}):
                            bal[t.symbol][a] *= float(t.quantity or 0)
                        continue
                    ev_key = (t.symbol, t.date, tgt)
                    if ev_key in seen_rename:
                        continue
                    seen_rename.add(ev_key)
                    # One rename event: each account's own ratio where
                    # it has a row, else the first row's.
                    ev_ratio: Dict[str, float] = {}
                    for u in src:
                        if (u.action == 'SPLIT' and u.symbol == t.symbol
                                and u.date == t.date
                                and normalize_symbol_new(
                                    u.symbol, u.symbol_new) == tgt):
                            ev_ratio.setdefault(u.account,
                                                float(u.quantity or 0))
                    r_first = float(t.quantity or 0)
                    moved = bal.pop(t.symbol, {})
                    dst = bal.setdefault(tgt, {})
                    for a, q in moved.items():
                        dst[a] = dst.get(a, 0.0) + q * ev_ratio.get(a, r_first)
            return {a: q for a, q in bal.get(sym, {}).items() if q > 1e-9}

        w = _weights((0,)) or _weights((0, 1, 2))
        tot = sum(w.values())
        if tot <= 1e-9:
            continue
        r_eff = sum(q * ratio_of.get(a, r0) for a, q in w.items()) / tot
        replace[(base[0], base[1])] = _folded_row(base, at, rows, r_eff, ratio_of, clock, lists)
        drop.update((li, i) for li, i, _t in rows if (li, i) != (base[0], base[1]))
        emit_line(f"NOTE: {sym} -> {new} on {at.date}: per-account merger ratios "
              f"{sorted(set(M.units(v, 6) for v in ratio_of.values()))} "
              f"applied to the symbol-wide pool as one event at the "
              f"holdings-weighted ratio {r_eff:.6g}.")
    out = []
    for li, lst in enumerate(lists):
        out.append([replace.get((li, i), t) for i, t in enumerate(lst)
                    if (li, i) not in drop])
    return out[0], out[1], out[2]


class SplitBooks(NamedTuple):
    """The three books as an engine's preamble leaves them for its walk
    (`TaxRules._books_preamble`): the rows named by account, the moves
    between your own accounts read, the ids made distinct, a merger's
    per-account ratios folded and each corporate split once, on the date
    the engine applies it. `moves`: the legs of a move between your own
    accounts a book of one account keeps (Canada, CA-ACB-OWN-MOVE);
    `acct_ratios`: a merger's ratios per account (US per-account basis,
    US-CORP-14)."""
    taxable: List[TaxTransaction]
    sheltered: List[TaxTransaction]
    affiliated: List[TaxTransaction]
    moves: List[TaxTransaction]
    acct_ratios: Dict[Any, Any]


class _Preamble(Protocol):
    """An engine (engine/taxrules `TaxRules`): its preamble over the books."""

    def _books_preamble(self, transactions: List[TaxTransaction],
                        sheltered_transactions: List[TaxTransaction],
                        affiliated_transactions: List[TaxTransaction], *,
                        per_account_basis: bool = False) -> SplitBooks: ...


def applied_split_dates(rules: _Preamble, taxable: Iterable[TaxTransaction],
                        sheltered: Optional[Iterable[TaxTransaction]],
                        affiliated: Optional[Iterable[TaxTransaction]], *,
                        per_account_basis: bool = False) -> Dict[str, Dict[str, str]]:
    """{id of a taxable SPLIT copy: {"date", "time"}, the moment the engine
    applies its event at} for each copy placed otherwise (dated otherwise,
    or timed otherwise on that date: in the US every one, `split_clock`; in
    Canada one whose time the settle-lag test reads, backlog TJ-6061): the
    `split_dates` a gains run of these books writes (corporate_timeline
    `split_dates_key`), from the
    country's own preamble (`rules`, the engine/by_country `get_tax_rules`
    engine: its `_books_preamble`, the one `_prepare` runs), so a reader
    that sizes on these books before the gains run (the [[distributions]]
    record-date count) places a split as the engine does (CA-CORP-12 /
    US-CORP-13; backlog TJ-6029). `per_account_basis`: as the gains run is
    given it (US). What the preamble says is the gains run's to say:
    nothing is printed here, and nothing is marked said."""
    from taxjson.lib import once
    with once.nested(), contextlib.redirect_stderr(io.StringIO()):
        books = rules._books_preamble(list(taxable), list(sheltered or []),
                                      list(affiliated or []),
                                      per_account_basis=per_account_basis)
    return dict(split_dates_key(books.taxable).get(SPLIT_DATES) or {})
