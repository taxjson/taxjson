"""Authoritative split/rename arithmetic — the SplitTimeline.

Five audit cycles kept finding the same bug class regenerating: split
dedup keys, the (from, to] boundary for cumulative ratios, and rename-chain
following were each hand-implemented at ~7 sites (both engines, the missing-history
walks, the wash radar), and the copies drifted. This module is the single
definition; the call sites delegate.

Two grouping semantics coexist BY DESIGN — they preserve the engines'
existing (and deliberately different) behaviors:

- `factor(symbol, ...)` — MIGRATED schedule (US engine semantics): a
  SPLIT-rename moves the symbol's accumulated events onto the rename
  target at the split's position in the input sequence; queries under the
  old name afterwards see no events. Build order therefore matters — pass
  transactions in the same order the engine iterates them.

- `alias_factor(symbol, ...)` — ALIAS-CLASS events (Canada engine
  semantics): all events of a rename-connected component answer for every
  member symbol, mirroring the engine's `alias_of(t.symbol) == loss_alias`
  filter.

Boundary convention, shared by both engines: the cumulative ratio over
(from_date, to_date] — a split ON from_date is already baked into
quantities denominated at from_date; a split ON to_date is included
(matching main-pass ordering, where SPLIT sorts before same-date trades).
Backward conversions use the reciprocal, guarded so a zero product falls
back to 1.0 (preserving both engines' `if f else` guards).
"""

from __future__ import annotations

from taxjson.lib.once import said_set
from taxjson.lib.stage_msg import emit_line
import re
from enum import IntEnum
from math import isclose
from typing import (
    Any, Callable, Dict, FrozenSet, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple,
)
from taxjson.model import money as M


# --------------------------------------------------------------- ordering
#
# Event ordering IS tax semantics here — it decides what is pre/post split,
# whether the opening balance gets scaled, and which lot FIFO consumes.
# It used to be defined by five hand-maintained sort keys (Canada main
# pass, Canada balance walks, US engine, missing-history walks); two historical
# bugs (the OB/SPLIT 00:00:00 tie, the settle-lagged phase) were drift
# between those copies. `event_sort_key` is the single definition; the
# per-engine DIFFERENCES are explicit profiles, not implicit drift:
#
#   ca_main      (date, phase, trade date, time, priority) — settle-basis
#                                                  dates; rows settling the
#                                                  same day go in trade order
#   ca_balance   (date, phase, trade date, time) — no priority (unchanged
#                                                  legacy behavior of the
#                                                  running-balance walks)
#   us_main      (date, time, priority)         — trade-basis dates; note
#                                                  priority sorts AFTER
#                                                  time, so a noon SPLIT
#                                                  follows a 09:30 BUY —
#                                                  the Canada phase ladder
#                                                  orders the same pair
#                                                  SPLIT-first. Deliberate
#                                                  divergence, pinned in
#                                                  tests.
#                                                  A rename the target
#                                                  trades ahead of is moved
#                                                  to the open first
#                                                  (renames_at_open).
#   plain_walk   (date, time)                   — the missing-history walks'
#                                                  bare ordering.
#
# The key is the MOMENT and its rung; rows tied on it keep their input
# order (a stable sort). The engines take each input book with its
# accounts' rows in NAME order (`account_tie`,
# engine/rows._by_account_name), so rows of two accounts at one moment
# never depend on the order the books were merged in (issue #31) — while
# "same moment" stays a moment, whatever the accounts' names.

class Phase(IntEnum):
    """Canada execution-order phase at a shared sort date. A row that
    SETTLES later than it traded belongs, economically, to its execution:
    at the settle date it must come BEFORE a same-date SPLIT (its shares
    pre-exist the split and get scaled), while rows actually executed on
    the split's effective date are post-split. Splits are effective at
    market OPEN, so same-day executions are post-split regardless of the
    row's clock time."""
    PRE_EXISTING = 0        # OPENING_BALANCE, or settle-lagged execution
    SPLIT = 1
    EXECUTED_TODAY = 2


class WalkPriority(IntEnum):
    """Missing-history-walk tie-break rung. The walks replay position on TRADE
    dates, where every row 'executed today' — so, matching the engines'
    split-effective-at-market-open semantics, a SPLIT precedes same-date
    executions regardless of its clock stamp (IB stamps corp actions
    ~20:25; the old bare (date, time) ordering put those splits AFTER the
    day's trades, disagreeing with the engine replay that later consumes
    the walk's output). OPENING_BALANCE strictly first, same rationale as
    the engines — which is what lets a synthetic opening anchor ON its
    chain's first activity date instead of a fabricated day earlier."""
    OPENING_BALANCE = -1
    SPLIT = 0
    OTHER = 1
    # A trade that settles after its trade date, on a day its symbol does
    # not split, in a walk that books it on its settlement date (Canada:
    # lib/country walk_settle_lag "settle"): after the day's other rows.
    SETTLE_LAGGED = 2


class CaPriority(IntEnum):
    """Canada same-(date, phase, time) tie-break ladder. The OPTION
    leg of an assignment sorts before its STOCK leg: the option leg
    stages the premium the stock leg consumes, and with one shared
    rung a same-timestamp pair's order was input order — stock-first
    silently dropped the premium (2026-09 US-engine audit).

    Plain trades — buys AND sells — share ONE rung, so trades at the
    same moment keep the order the rows arrive in, which is the
    export's row order (tax-logic CA-DATE-14 / US-DATE-13; the US
    ladder never split them). Webull prints no clock time and
    Questrade stamps 00:00:00, so a day's trades tie; a separate BUY
    rung ahead of SELL turned a write listed before its same-day
    buy-back into a long round trip (audit R1-30, owner decision D7)."""
    OPENING_BALANCE = -1    # pre-window position: a same-timestamp SPLIT
    #                         must scale it (parsers stamp splits 00:00:00,
    #                         the OB anchor time)
    DISALLOW = 0
    ASSIGN_OPTION = 1
    ASSIGN_STOCK_OR_SPLIT = 2
    TRADE = 3               # buys and sells: input (export) order
    ADJUST = 4              # after the trades
    OTHER = 5


class UsPriority(IntEnum):
    """US same-(date, time) tie-break ladder. ASSIGN before BUYSELL,
    and the option-leg ASSIGN before the stock-leg ASSIGN (see
    CaPriority). ADJUST after trades, mirroring the Canada convention
    — without a rung, a same-timestamp ADJUST-vs-trade order was
    input order."""
    OPENING_BALANCE = -1
    ASSIGN_OPTION = 0
    ASSIGN_STOCK = 1
    SPLIT = 2
    OTHER = 3
    ADJUST = 4


def _is_option_leg(tx: Any) -> bool:
    """The premium-staging leg of an assignment: an option, or a warrant
    exercise leg the parser marked (`exercise_of`) — it must sort before
    its stock leg like an option's."""
    # Lazy: core imports this module at load time.
    from taxjson.lib.option_symbols import exercise_target, is_option_symbol
    return (is_option_symbol(getattr(tx, 'symbol', '') or '')
            or bool(exercise_target(tx)))


def _settle_first(tx: Any) -> str:
    return tx.date_settle if getattr(tx, 'date_settle', '') else tx.date


def _trade_date(tx: Any) -> str:
    return tx.date


def _at_its_close(tx: Any) -> bool:
    """The opening of a CLOSE row's unbacked units (lib/unbacked_close
    OPENING_KIND): it carries its close row's dates and time and
    takes that row's place in every rung, so the two tie and stay in the
    order the engine put them, the opening first (CA-OPT-12)."""
    return (tx.action == 'OPENING_BALANCE'
            and (getattr(tx, 'type', '') or '') == 'unbacked_close')


def _ca_phase(tx: Any, sort_date: str) -> int:
    if tx.action == 'OPENING_BALANCE' and not _at_its_close(tx):
        return Phase.PRE_EXISTING
    if tx.action == 'SPLIT':
        return Phase.SPLIT
    if tx.date and tx.date < sort_date:
        return Phase.PRE_EXISTING           # settle-lagged: executed earlier
    return Phase.EXECUTED_TODAY


def _ca_exec_date(tx: Any) -> str:
    """Execution-order component of the Canada keys, after the phase.
    Two settle-lagged rows that settle on the SAME day (a Friday trade
    and the next trading day's trade both settling Tuesday over a
    settlement holiday) are taken in TRADE-date order, then clock time:
    a Monday 09:45 buy is not applied before the previous Friday's 15:00
    sale (A2-0067). An opening balance or a split sorts first in its
    phase ('' — they carry no execution of their own)."""
    if tx.action in ('OPENING_BALANCE', 'SPLIT') and not _at_its_close(tx):
        return ''
    return tx.date or ''


def _ca_priority(tx: Any) -> int:
    if _at_its_close(tx):
        return CaPriority.TRADE
    if tx.action == 'OPENING_BALANCE':
        return CaPriority.OPENING_BALANCE
    if tx.action == 'DISALLOW':
        return CaPriority.DISALLOW
    if tx.action == 'ASSIGN' and _is_option_leg(tx):
        return CaPriority.ASSIGN_OPTION
    if tx.action in ('ASSIGN', 'SPLIT'):
        return CaPriority.ASSIGN_STOCK_OR_SPLIT
    if tx.action == 'ADJUST':
        # Tested BEFORE the quantity signs: an ADJUST carrying a
        # nonzero quantity (nothing emits one today, but the schema
        # doesn't forbid it) must still ledger as an ADJUST, not
        # masquerade as a BUY/SELL in the tie-break.
        return CaPriority.ADJUST
    if tx.quantity:
        return CaPriority.TRADE
    return CaPriority.OTHER


def _walk_rest(tx: Any, settle_lag: str = 'first',
               split_day: bool = True) -> Tuple:
    """Missing-history-walk key after the trade date: (group, time, rung).

    group -1: OPENING_BALANCE. group 0: SPLITs, and trades that SETTLE
    after their trade date — ordered among themselves by clock, so a
    trade executed before an evening-batch split (IB 20:25) comes first,
    exactly the trades the engine re-denominates through the split
    (engine/ca/taxrules.py settle-lag rule; audit S021-00: the walk
    applied the split first and invented a short). group 1: every other
    same-day execution (post-split: splits are effective at market open).
    On a day its symbol does not split (`split_day` False) a settle-lagged
    trade is placed as the country's engine books it (`settle_lag`,
    lib/country walk_settle_lag; backlog TJ-5264): "settle" (Canada,
    which books it on its settlement date) after the day's other rows,
    in settlement-date order (group 2); "clock" (the US, trade date and
    clock) with them, by clock (group 1). "first", a walk with no
    country: group 0 always, as before — a T+1 sale ahead of a same-day
    reinvestment listed above it read 5 units short that both engines
    booked long.
    Rung: at one moment a SPLIT first, then buys before sells, so no
    walk depends on the order of tied rows (audit S075-12 / S076-04).
    DELIBERATE divergence from the engines, which take tied trades in
    the export's row order (CA-DATE-14 / US-DATE-13): these walks ask
    whether history is MISSING, and a same-moment sell + buy is no
    evidence of that in either order — reading it buys first never
    invents a false short (or a larger synthesized opening) out of
    two rows that net to nothing."""
    act = tx.action
    if act == 'OPENING_BALANCE':
        return (WalkPriority.OPENING_BALANCE, tx.time or '00:00:00', 0)
    if act == 'SPLIT':
        return (WalkPriority.SPLIT, tx.time or '00:00:00', 0)
    q = float(getattr(tx, 'quantity', 0) or 0)
    rung = 1 if q > 0 else 2
    if act == 'TRANSFER' and getattr(tx, 'type', '') == 'lot_move' and q > 0:
        # The in leg of a move between two of your own accounts
        # (row_types.LOT_MOVE_TYPE) reads the units held from the start of
        # its day, as the books do: a sale of them that day settling
        # later is no short (backlog TJ-0093). The out leg keeps its
        # place after the day's trades — never a false short either.
        return (WalkPriority.SPLIT, tx.time or '00:00:00', rung)
    ds = getattr(tx, 'date_settle', '') or ''
    lagged = (act in ('BUYSELL', 'ASSIGN') and bool(ds) and bool(tx.date)
              and ds > tx.date)
    if lagged and not split_day and settle_lag == 'settle':
        return (WalkPriority.SETTLE_LAGGED, f"{ds} {tx.time or '00:00:00'}",
                rung)
    if lagged and not split_day and settle_lag == 'clock':
        lagged = False
    return ((WalkPriority.SPLIT if lagged else WalkPriority.OTHER),
            tx.time or '00:00:00', rung)


def walk_sort_key(rows: Iterable[Any], settle_lag: str = 'first'
                  ) -> Callable[[Any], Tuple]:
    """The missing-history walks' key (profile 'missing_history_walk')
    over the book `rows`, a settle-lagged trade placed by `settle_lag`
    (_walk_rest) on the days its symbol has no SPLIT row in `rows`."""
    days = ({(t.symbol, t.date) for t in rows if t.action == 'SPLIT'}
            if settle_lag != 'first' else set())

    def key(t: Any) -> Tuple:
        return (t.date,) + _walk_rest(
            t, settle_lag, settle_lag == 'first' or (t.symbol, t.date) in days)
    return key


def _us_priority(tx: Any) -> int:
    if _at_its_close(tx):
        return UsPriority.OTHER
    if tx.action == 'OPENING_BALANCE':
        return UsPriority.OPENING_BALANCE
    if tx.action == 'ASSIGN':
        return (UsPriority.ASSIGN_OPTION if _is_option_leg(tx)
                else UsPriority.ASSIGN_STOCK)
    if tx.action == 'SPLIT':
        return UsPriority.SPLIT
    if tx.action == 'ADJUST':
        return UsPriority.ADJUST
    return UsPriority.OTHER


class RadarPriority(IntEnum):
    """Wash-radar replay tie-break at a shared timestamp. DELIBERATE
    divergence from CaPriority: the radar applies ADJUST rows (transferred
    basis, ROC) BEFORE the day's trades so the pool a trade sees is
    already adjusted, while the engine ledgers ADJUST after BUY/SELL.
    Radar's historical semantics, unchanged — hosting the ladder here just
    means ordering definitions live in ONE file (the radar's fix history
    was dominated by engine ordering fixes never mirrored into its copy).
    Trades share one rung, as in the engines: tied trades replay in the
    export's row order (CA-DATE-14 / US-DATE-13)."""
    ADJUST = 0
    ASSIGN_OR_SPLIT = 1
    TRADE = 2


def radar_priority(tx: Any) -> int:
    """Tie-break rung for the wash-radar pool replay (sorted on
    (epoch, radar_priority) — the radar keys on numeric epochs, so it
    consumes the ladder directly rather than event_sort_key)."""
    action = (tx.action or '').upper()
    if action == 'ADJUST':
        return RadarPriority.ADJUST
    if action in ('ASSIGN', 'SPLIT'):
        return RadarPriority.ASSIGN_OR_SPLIT
    return RadarPriority.TRADE


def account_tie(tx: Any) -> str:
    """A row's account name, the key the engines (and the walks that
    replay them: the wash radar, t1135) stable-sort each input book by
    before ordering it by event_sort_key: rows of DIFFERENT accounts at
    one moment (same date, time and rung) then go in the accounts' NAME
    order, rows of one account keep the export's row order (CA-DATE-14 /
    US-DATE-13). It used to be the accounts' order in taxjson.toml,
    which a reordered file changed without any input changing (issue
    #31), and which every recompute had to rebuild by hand (A2-0497,
    A2-0502). Rows with no account (a single book) tie as one."""
    a = getattr(tx, 'account', '') if not isinstance(tx, dict) \
        else tx.get('account', '')
    return str(a or '')


def event_sort_key(tx: Any, *, profile: str,
                   date_of: Optional[Callable[[Any], str]] = None) -> Tuple:
    """The one event-ordering definition. `date_of` selects the date basis
    (Canada passes its settle-first accessor, the US engine trade date);
    profiles select the ladder — see the module comment for the table."""
    if profile == 'plain_walk':
        return (tx.date, tx.time or '00:00:00')
    if profile in ('missing_history_walk', 'phantom_walk'):  # old name kept
        return (tx.date,) + _walk_rest(tx)
    # Default date basis per profile: Canada's ladders settle-first, the
    # US ladder the TRADE date — a US caller that omitted date_of got
    # Canada's settle-date ordering (partition ENGINE-13).
    d = (date_of or (_trade_date if profile == 'us_main'
                     else _settle_first))(tx)
    if profile == 'ca_main':
        return (d, _ca_phase(tx, d), _ca_exec_date(tx), tx.time,
                _ca_priority(tx))
    if profile == 'ca_balance':
        return (d, _ca_phase(tx, d), _ca_exec_date(tx), tx.time)
    if profile == 'us_main':
        return (d, tx.time, _us_priority(tx))
    raise ValueError(f"unknown sort profile {profile!r}")


def renames_at_open(lists: Iterable[List[Any]]) -> List[List[Any]]:
    """The US engine's rename rule (US-DATE-13, backlog TJ-1126): a row of
    a rename's target earlier in the day than the rename's stamp cannot
    come before it, since the new ticker does not trade until the rename,
    so that rename takes effect at the day's open. Returned as copies with
    the time changed, ids kept.

    A row of the OLD ticker earlier in the day is the evening stamp (IB
    20:25) doing its job: it stays before the rename, and a day with no
    earlier row of the target keeps the clock order, as a plain split
    does. A day with earlier rows of both tickers cannot be told apart:
    the stamp is kept and the person is told. A copy keeps the loader's
    marks `replace` leaves behind (the row's file and index, its .tt line:
    lib/tx_load `TT_LINES_MARK`), which a warning names (backlog TJ-5971)."""
    from dataclasses import replace
    from taxjson.lib.tx_load import TT_LINES_MARK
    lists = [list(rows) for rows in lists]
    earliest: Dict[Tuple[str, str], str] = {}
    for rows in lists:
        for t in rows:
            if t.action in ('BUYSELL', 'ASSIGN', 'TRANSFER'):
                k = (t.date, t.symbol)
                earliest[k] = min(earliest.get(k, t.time), t.time)
    for rows in lists:
        for i, t in enumerate(rows):
            if t.action != 'SPLIT':
                continue
            new = normalize_symbol_new(t.symbol, t.symbol_new)
            target = earliest.get((t.date, new))
            if not new or target is None or target >= t.time:
                continue
            if earliest.get((t.date, t.symbol), t.time) < t.time:
                _note_rename_stamp_kept(t, new)
                continue
            rows[i] = replace(t, time='00:00:00')
            for k in ('_row_ctx', TT_LINES_MARK):
                if hasattr(t, k):
                    setattr(rows[i], k, getattr(t, k))
    return lists


def _note_rename_stamp_kept(t: Any, new: str) -> None:
    import sys
    k = ('rename-stamp', t.symbol, new, t.date)
    if k in _SPLIT_DATE_NOTES:
        return
    _SPLIT_DATE_NOTES.add(k)
    emit_line(f"Warning: the rename {t.symbol} -> {new} on {t.date} is "
              f"stamped {t.time}, and both tickers trade earlier that day. "
              "It is taken at its stamp, so the earlier trades of "
              f"{new} do not reach the renamed position. If they should, "
              "put the rename's time before them in a .tt SPLIT line.",
              file=sys.stderr)


def normalize_symbol_new(symbol: str, symbol_new: Any) -> str:
    """Canonical spelling of a SPLIT's rename target: IB stamps
    symbol_new equal to the symbol for a plain split while RBC/Questrade
    leave it '' — same event, different spelling. '' means "no rename"."""
    new_sym = (symbol_new or '').strip()
    return '' if new_sym == symbol else new_sym


# A merger whose accounts received different ratios is folded into one row
# at the holdings-weighted ratio for the symbol-wide pool
# (engine/splits `_fold_per_account_rename_ratios`, CA-CORP-13); the row
# keeps each account's own delivered ratio under this attribute,
# {account: ratio}, for the holders that are not the pool.
DELIVERED_RATIOS = '_delivered_ratios'


def delivered_ratio(row: Any, account: str) -> float:
    """The ratio `account` received in `row`'s event: its own delivered
    ratio when `row` is a folded merger and the account had a row of its
    own (CA-SL-07: the units actually received; backlog TJ-5996), else the
    row's ratio."""
    own = getattr(row, DELIVERED_RATIOS, None) or {}
    return float(own.get(account, row.quantity) or 0)


# The copies of one corporate event are booked once, on the taxable book's
# row (engine/splits `_dedupe_corporate_splits_across`, `_folded_row`): where
# another account's own row names another election, the row keeps each
# account's under this attribute, {account: election} (backlog TJ-6030).
DELIVERED_ELECTIONS = '_delivered_elections'


def delivered_election(row: Any, account: str) -> str:
    """The election `account`'s own row of `row`'s event names; the row's
    own where it names none or the account had no row (backlog TJ-6030)."""
    own = getattr(row, DELIVERED_ELECTIONS, None) or {}
    return own.get(account) or getattr(row, 'corp_election', '') or ''


# A rename or merger booked once on the taxable book's row, applied on the
# event's earliest date (CA-CORP-12): a registered or affiliated account whose
# own rows trade the old ticker from that date and before its own row's day
# exchanges its shares at its own row's moment, the exception the taxable book's
# own rows make (`renamed_later`, `held_before_own_row`). The row keeps each such account's
# moment under this attribute, {account: (date, clock time)} (engine/splits
# `_folded_row`, `_dedupe_corporate_splits_across`; backlog TJ-6099).
DELIVERED_MOMENTS = '_delivered_moments'


def delivered_moment(row: Any, account: str) -> Optional[Tuple[str, str]]:
    """The (date, clock time) `account`'s own row dates its exchange in
    `row`'s event, where it is not the row's own (DELIVERED_MOMENTS); None
    otherwise (backlog TJ-6099)."""
    own = getattr(row, DELIVERED_MOMENTS, None) or {}
    return own.get(account)


def held_before_own_row(t: Any, first: str, own: str) -> bool:
    """Is `t`, a row of an event's old ticker, traded from `first` (the
    event's date) and before `own` (its account's own row's date), or
    settling after `first` and before `own`: shares the account still held
    under the old ticker? The bounds `renamed_later` reads a taxable
    account's rows by: a row on or after the account's own row's day is
    its late row, the event taking effect at the open (CA-DATE-14;
    backlog TJ-6099)."""
    d = str(_field(t, 'date') or '')[:10]
    ds = str(_field(t, 'date_settle') or '')[:10]
    return first <= d < own or bool(ds and first < ds < own)


def _another_event(own: Any, lo: str, hi: str, books: Iterable[Iterable[Any]]) -> bool:
    """Does another corporate event of the old or the new ticker of `own`, an account's
    row of a rename or merger, have a row in any of `books` that one superficial-loss
    window (61 days) can hold beside the event (`lo`) or `own` (`hi`): a split of either,
    a second rename or merger, another ticker merged into the same one? Which of the two
    the shares went through first is then each broker's booking order, not a date, and
    a chain read half by the event's dates and half by an account's own is neither
    (backlog TJ-6375, TJ-6381). A plain split's row dated before the event is before it
    in every book, and counts for nothing here."""
    import datetime

    def tickers(t: Any) -> Tuple[str, str]:
        sym = str(_field(t, 'symbol') or '')
        return sym, normalize_symbol_new(sym, _field(t, 'symbol_new')) or sym

    def moved(day: str, days: int) -> str:
        return (datetime.date.fromisoformat(day) + datetime.timedelta(days=days)).isoformat()
    this, first, last = tickers(own), moved(lo, -61), moved(hi, 61)
    return any(_field(u, 'action') == 'SPLIT' and tickers(u) != this
               and not {*this}.isdisjoint(tickers(u))
               and any((lo if len({*tickers(u)}) == 1 else first)
                       <= str(_field(u, f) or '')[:10] <= last for f in ('date', 'date_settle'))
               for b in books for u in b)


def holder_moments(rows: Iterable[Any], at: Any, books: Sequence[Iterable[Any]]
                   ) -> Dict[str, Tuple[str, str]]:
    """{account: its own row's (date, clock time)} of each registered or
    affiliated account (`rows`: (list index, row) pairs of one rename's or
    merger's rows, list 1 or 2 of `books`) whose earliest own row is dated
    after `at`, the row the event is applied at, where its own rows of
    `books` trade the old ticker from `at`'s date and before its own row's
    day (`held_before_own_row`, the bounds of the taxable book's exception,
    `renamed_later`): its exchange is dated at its own row (CA-CORP-12;
    backlog TJ-6099). None for any account where another event of either ticker
    is near (`_another_event`): the event
    stays on its earliest date for them all, their trades between said as late
    rows (TJ-6375)."""
    books = [list(b) for b in books]
    first: Dict[str, Tuple[int, Any]] = {}
    for li, t in rows:
        a = str(_field(t, 'account') or '')
        if li in (1, 2) and (a not in first or str(_field(t, 'date') or '')
                             < str(_field(first[a][1], 'date') or '')):
            first[a] = (li, t)
    out: Dict[str, Tuple[str, str]] = {}
    lo = str(_field(at, 'date') or '')[:10]
    for a, (li, t) in first.items():
        sym = str(_field(t, 'symbol') or '')
        hi = str(_field(t, 'date') or '')[:10]
        if not normalize_symbol_new(sym, _field(t, 'symbol_new')) or not lo < hi:
            continue
        if any(str(_field(u, 'account') or '') == a and _field(u, 'symbol') == sym
               and _field(u, 'action') != 'SPLIT' and held_before_own_row(u, lo, hi)
               for u in books[li]):
            if _another_event(t, lo, hi, books):
                return {}
            out[a] = _moment(t)
    return out


def split_in_settle_lag(trade_date: Any, trade_time: Any, trade_settle: Any,
                        split_date: Any, split_time: Any) -> bool:
    """Whether a split dated `split_date` (its sort date: the settle date
    when set) falls inside a trade's settle lag: after the execution
    moment and before the settle date. Canada's engine orders by settle
    date, so such a trade is re-denominated through the split, and the
    trade history replays it the same way (backlog TJ-1072)."""
    if not (trade_date and trade_settle and split_date
            and trade_date < trade_settle):
        return False
    return ((trade_date, trade_time or '00:00:00')
            < (split_date, split_time or '00:00:00')
            and split_date < trade_settle)


def split_event_key(symbol: str, date: str, ratio: Any, symbol_new: Any,
                    account: Optional[str] = None) -> Tuple:
    """Identity of one corporate split event, for dedup. Global by default
    (a split is a property of the security); pass `account` for the
    per-account walks (missing-history detection, radar pools) where the same
    event must apply once per account pool. Known limitation (documented
    at the original core site): two brokers reporting slightly different
    ratios for the same event won't collapse."""
    new_sym = normalize_symbol_new(symbol, symbol_new)
    rounded = M.units(float(ratio or 0), 9)
    if account is None:
        return (symbol, date, rounded, new_sym)
    return (symbol, account, date, rounded, new_sym)


# Brokers date one corporate split differently: IB can book a 10:1 split on
# one day and Questrade the same split a few days later. A key on the exact date kept both copies and
# scaled the pool by ratio**2 (2026-09 audit). Copies of the same split
# (symbol, ratio, rename target[, account]) within this many calendar
# days are ONE event — use `split_seen`, not a bare `key in seen`. Two
# genuine splits of one security at the same ratio a week apart do not
# happen.
SPLIT_DATE_WINDOW_DAYS = 7

# Events already noted, so the note prints once per event (lib/once).
_SPLIT_DATE_NOTES = said_set()


def _shift_date(date: str, days: int) -> Optional[str]:
    from datetime import datetime, timedelta
    try:
        d = datetime.strptime((date or '')[:10], '%Y-%m-%d')
    except ValueError:
        return None
    return (d + timedelta(days=days)).strftime('%Y-%m-%d')


def split_seen(seen: Set, symbol: str, date: str, ratio: Any,
               symbol_new: Any, account: Optional[str] = None,
               *, window: int = SPLIT_DATE_WINDOW_DAYS,
               note: bool = True) -> Optional[str]:
    """Split-event membership with a date tolerance. Returns None and
    records the event when no copy of it is in `seen` yet; returns the
    date of the copy already recorded (possibly `date` itself) when this
    row repeats an event within `window` days. `seen` is a plain set of
    split_event_key tuples, so shared-set call sites keep working.
    `note=False`: the caller says the rounded-ratio note itself (it knows
    the ratio and date it applies)."""
    key = split_event_key(symbol, date, ratio, symbol_new, account=account)
    if key in seen:
        return date
    for off in range(1, window + 1):
        for sign in (-1, 1):
            other = _shift_date(date, sign * off)
            if other is not None and split_event_key(
                    symbol, other, ratio, symbol_new,
                    account=account) in seen:
                return other
    # A copy whose ratio was ROUNDED (a hand-typed .tt line 2.333333, or
    # convert-tt's 8 decimals, next to the parser's 2.333333333) is the
    # same event too: it scaled the pool twice (A2-0070).
    prior = _near_ratio_copy(seen, key, account is not None, window)
    if prior is not None:
        if note:
            note_split_ratio_conflict(symbol, prior[0], date, prior[1],
                                      float(ratio or 0))
        return prior[0]
    seen.add(key)
    return None


def _field(t: Any, name: str) -> Any:
    """A row's field, whether the row is a dict (base-book JSON) or a
    TaxTransaction-like object (engine rows)."""
    return t.get(name) if isinstance(t, dict) else getattr(t, name, None)


def split_copies(rows: Iterable[Any], seen: Optional[Set] = None, *,
                 per_account: bool = False, note: bool = False,
                 account_of: Optional[Callable[[Any], str]] = None
                 ) -> Set[int]:
    """id() of every SPLIT row in `rows` that repeats a corporate event
    already counted — THE one dedup rule for split events (tax-logic
    CA-CORP-12 / US-CORP-13). Every walk that applies split ratios —
    the engines, the record-date holding of a [[distributions]] row, the
    settle-lag re-denomination of a trade straddling a split, the
    per-account views — asks this, for dict rows and engine rows alike,
    so no walk can count a duplicate the others drop (GitHub #92: the
    settle-lag factor multiplied by both copies of one split).

    Copies are one event when split_seen says so (same symbol, ratio up
    to rounding and rename target, dated within SPLIT_DATE_WINDOW_DAYS);
    the EARLIEST copy is kept, whatever the rows' order. `per_account`
    keys the event per account, for walks whose pools are per account
    (each account's own copy applies to its own shares); the engines and
    the settle-lag test key it per security. Pass a shared `seen` to
    dedupe across several lists; `note` prints the one-line note that a
    split was booked on two dates; `account_of` reads a walk's own
    account key (default: the row's `account`)."""
    if seen is None:
        seen = set()
    drop: Set[int] = set()
    splits = [t for t in rows if _field(t, 'action') == 'SPLIT']
    for t in sorted(splits, key=lambda t: str(_field(t, 'date') or '')):
        sym = _field(t, 'symbol') or ''
        date = str(_field(t, 'date') or '')
        ratio = _field(t, 'quantity')
        try:
            float(ratio or 0)
        except (TypeError, ValueError):
            continue                    # malformed: the walk reports it
        prior = split_seen(
            seen, sym, date, ratio, _field(t, 'symbol_new') or '',
            account=((str(account_of(t) if account_of
                          else _field(t, 'account') or ''))
                     if per_account else None))
        if prior is not None:
            drop.add(id(t))
            if note:
                note_split_date_conflict(sym, prior, date, ratio)
    return drop


def dedupe_split_events(rows: Iterable[Any], seen: Optional[Set] = None, *,
                        per_account: bool = False, note: bool = False,
                        account_of: Optional[Callable[[Any], str]] = None
                        ) -> List[Any]:
    """`rows` without the SPLIT rows `split_copies` names (order kept)."""
    rows = list(rows)
    drop = split_copies(rows, seen, per_account=per_account, note=note,
                        account_of=account_of)
    return [t for t in rows if id(t) not in drop]


def split_events_across_books(books: Iterable[Iterable[Any]], *, note: bool = False
                              ) -> Tuple[Set[int], List[Tuple[Any, List[Any], Any]]]:
    """`split_copies` over an engine's books together (taxable, sheltered,
    affiliated: that order), keyed per security. Which copies are one
    event is decided as the books were always deduped: book by book,
    taxable first, one shared `seen`, so the copy kept is the first book's
    earliest (the taxable book's own row: the one its pool scales by and
    whose election is read) and a copy joins the event within the week of
    that kept copy. The event is then applied once, on the EARLIEST date
    of all its copies, whichever book holds it (CA-CORP-12 / US-CORP-13;
    backlog TJ-5991: the taxable copy kept its own later date), except a
    rename or merger that the taxable book's own rows still trade under
    the old ticker between that date and its own (`rename_keeps_own_date`:
    those rows say when it was renamed there), or between that date and a
    later taxable copy's (`renamed_later`). Returns (id() of each copy
    to drop, [(the kept copy, every copy of its event, the copy whose date
    the event is applied on)]): the engine moves the kept copy to that
    date. `note` says each copy's other date or rounded ratio, naming the
    ratio and the date applied."""
    books = [list(book) for book in books]
    seen: Set = set()
    events: Dict[Tuple, List[Any]] = {}     # recorded key -> [kept, [its copies]]
    drop: Set[int] = set()
    for book in books:
        splits = [t for t in book if _field(t, 'action') == 'SPLIT']
        for t in sorted(splits, key=lambda t: str(_field(t, 'date') or '')):
            sym = _field(t, 'symbol') or ''
            date = str(_field(t, 'date') or '')
            ratio, new = _field(t, 'quantity'), _field(t, 'symbol_new') or ''
            try:
                float(ratio or 0)
            except (TypeError, ValueError):
                continue                    # malformed: the walk reports it
            prior = split_seen(seen, sym, date, ratio, new, note=False)
            if prior is None:
                events[split_event_key(sym, date, ratio, new)] = [t, [t]]
                continue
            drop.add(id(t))
            ev = _recorded_event(events, sym, prior, ratio, new)
            if ev is not None:
                ev[1].append(t)
    taxable = books[0] if books else []
    in_taxable = {id(t) for t in taxable}
    out: List[Tuple[Any, List[Any], Any]] = []
    for kept, copies in events.values():
        first = min(copies, key=lambda c: str(_field(c, 'date') or ''))
        at = (kept if rename_keeps_own_date(kept, first, taxable) else first)
        at = renamed_later(at, [c for c in copies if id(c) in in_taxable], taxable, note=note)
        if note:
            _note_copies(kept, copies, str(_field(at, 'date') or ''))
        out.append((kept, copies, at))
    return drop, out


def _note_copies(kept: Any, copies: List[Any], day: str) -> None:
    """The one-line notes of an event booked by several copies: each copy
    whose ratio differs only by rounding, or whose date differs, against
    the ratio applied (the kept copy's) and the date applied (`day`)."""
    sym = _field(kept, 'symbol') or ''
    ratio = float(_field(kept, 'quantity') or 0)
    own = str(_field(kept, 'date') or '')
    rounded = [c for c in copies if c is not kept
               and M.units(float(_field(c, 'quantity') or 0), 9) != M.units(ratio, 9)]
    for c in rounded:
        note_split_ratio_conflict(sym, own, str(_field(c, 'date') or ''), ratio,
                                  float(_field(c, 'quantity') or 0), on=day)
    said = {id(c) for c in rounded}
    for c in copies:
        if id(c) not in said and str(_field(c, 'date') or '') != day:
            note_split_date_conflict(sym, day, str(_field(c, 'date') or ''), ratio)


def rename_keeps_own_date(row: Any, first: Any, taxable: Iterable[Any]) -> bool:
    """Is `row`, a rename or merger copy (a new symbol other than its own)
    dated after `first`, still the moment of its event because the taxable
    book trades the old ticker in between: a row of it (any but a SPLIT)
    traded on or after `first`'s date, or settling after it, up to `row`'s
    own date? Those rows show the account still held the old ticker there:
    moved to `first`'s date, the rename stranded them under the old ticker
    and the sale of the new one went short. A plain split is moved
    whatever trades between (CA-CORP-12, US-CORP-13)."""
    sym = _field(row, 'symbol') or ''
    if not normalize_symbol_new(sym, _field(row, 'symbol_new')):
        return False
    lo = str(_field(first, 'date') or '')[:10]
    hi = str(_field(row, 'date') or '')[:10]
    if not lo < hi:
        return False
    for t in taxable:
        if _field(t, 'symbol') != sym or _field(t, 'action') == 'SPLIT':
            continue
        d = str(_field(t, 'date') or '')[:10]
        ds = str(_field(t, 'date_settle') or '')[:10]
        if lo <= d <= hi or (ds and lo < ds <= hi):
            return True
    return False


def renamed_later(at: Any, copies: Iterable[Any], taxable: Iterable[Any], *,
                  note: bool = False) -> Any:
    """The copy whose moment a rename or merger (a new symbol other than
    its own) is applied at, given `at`, the one chosen so far, and the
    taxable book's copies of the event: where the taxable book trades the
    old ticker from `at`'s date on, up to a later taxable copy's date
    (traded on or after `at`'s date, or settling after it, the bounds of
    `rename_keeps_own_date`), the earliest taxable copy on or after the
    last such row. Those rows say the shares were not renamed yet: on
    `at`'s date the rename stranded them under the old ticker and a sale
    of the new one went short (backlog TJ-5991). Only a row dated before
    its own account's earliest copy counts (its trade date for the trade
    bound, its settlement for the settle bound; every row of an account
    with no copy): a row on or after the account's own rename row is that
    account's late row, which a RENAME line's `late=` governs (a separate
    security while undeclared), not evidence. Where the taxable book
    also trades the NEW ticker from `at`'s date on, before that copy's
    (it was renamed there already), the evidence conflicts: `at` stands,
    and with `note` an ATTENTION line says so (the run shows it).
    Anything else: `at`."""
    sym = _field(at, 'symbol') or ''
    new = normalize_symbol_new(sym, _field(at, 'symbol_new'))
    if not new:
        return at

    def day(t: Any) -> str:
        return str(_field(t, 'date') or '')[:10]
    lo = day(at)
    copies = list(copies)
    later = sorted((c for c in copies if day(c) > lo), key=day)
    if not later:
        return at
    taxable = list(taxable)
    own: Dict[str, str] = {}            # account -> its earliest copy's date
    for c in copies:
        a = str(_field(c, 'account') or '')
        own[a] = min(own.get(a, day(c)), day(c))
    hi = day(later[-1])
    last = ''
    for a, d, ds in _trade_days(taxable, sym):
        before = own.get(a)
        if lo <= d <= hi and (before is None or d < before):
            last = max(last, d)
        if ds and lo < ds <= hi and (before is None or ds < before):
            last = max(last, ds)
    if not last:
        return at
    to = next(c for c in later if day(c) >= last)
    if any(lo <= d < day(to) or (ds and lo <= ds < day(to))
           for _a, d, ds in _trade_days(taxable, new)):
        if note:
            note_rename_evidence_conflict(sym, new, at, to)
        return at
    return to


def _trade_days(rows: Iterable[Any], symbol: str) -> List[Tuple[str, str, str]]:
    """(account, trade date, settle date) of each row of `symbol` in
    `rows` (any but a SPLIT)."""
    return [(str(_field(t, 'account') or ''), str(_field(t, 'date') or '')[:10],
             str(_field(t, 'date_settle') or '')[:10])
            for t in rows
            if _field(t, 'symbol') == symbol and _field(t, 'action') != 'SPLIT']


def note_rename_evidence_conflict(symbol: str, new: str, at: Any, later: Any) -> None:
    """One ATTENTION line per event (said once): a rename booked on two
    dates by the taxable accounts, with both tickers traded between them,
    is applied on the earlier date."""
    d1, d2 = str(_field(at, 'date') or '')[:10], str(_field(later, 'date') or '')[:10]
    k = ('rename-evidence', symbol, new, d1, d2)
    if k in _SPLIT_DATE_NOTES:
        return
    _SPLIT_DATE_NOTES.add(k)

    def acct(t: Any) -> str:
        a = _field(t, 'account') or ''
        return f" ({a})" if a else ""
    emit_line(f"warning: ATTENTION: split: {symbol}: the rename to {new} is booked on {d1}{acct(at)} "
              f"and on {d2}{acct(later)}, and the taxable accounts trade both {symbol} and {new} "
              f"between: applied on {d1}\n  The {symbol} rows after {d1} stay a separate security "
              f"from {new}, and a sale of {new} can go short. Check the two rename rows and the "
              f"trades between them against the broker's statements: one is misdated, or a trade "
              f"carries the other ticker.")


def _moment(t: Any) -> Tuple[str, str]:
    """A row's (date, clock time): 00:00:00 where it has none."""
    return str(_field(t, 'date') or ''), str(_field(t, 'time') or '') or '00:00:00'


def moved_copies(copies: Iterable[Any], day: str, time: Optional[str] = None
                 ) -> Dict[Any, Tuple[str, str]]:
    """{row id: its own (date, clock time)} of the taxable `copies` of an
    event applied on `day` that an account's own walk would place
    otherwise: every copy of an account whose earliest copy is not on
    `day` (an account's walk keeps its earliest copy; one whose earliest
    is on `day` needs no record, and its later copies none either).
    `time`, the clock time applied, for the US engine, which takes a day
    by the clock (US-CORP-13): a copy at another time of `day` is placed
    otherwise too (Canada takes a split at the day's open, CA-DATE-14: such
    a copy only where the settle-lag test reads its time,
    `lag_timed_copies`)."""
    copies = list(copies)

    def at(c: Any) -> Tuple[str, str]:
        d, tm = _moment(c)
        return (d, tm) if time is not None else (d, '')
    applied = (day, time or '00:00:00') if time is not None else (day, '')
    first: Dict[str, Tuple[str, str]] = {}
    for c in copies:
        a = str(_field(c, 'account') or '')
        first[a] = min(first.get(a, at(c)), at(c))
    return {_field(c, 'id'): _moment(c) for c in copies
            if at(c) != applied and first[str(_field(c, 'account') or '')] != applied}


# The clock time each account's trades read a plain split at, where it is
# not the kept copy's: {account: the time of its own earliest copy on the day
# applied} (engine/splits `_dedupe_corporate_splits_across`; Canada,
# CA-CORP-12, the settle lag CA-DATE-14; backlog TJ-6082).
SPLIT_OWN_TIMES = '_split_own_times'


def _lag_copy(c: Any, day: str) -> bool:
    """Is `c` a copy of a plain split, of a ratio that scales, dated `day`:
    one whose clock time the settle-lag test reads?"""
    return (_moment(c)[0] == day and not normalize_symbol_new(
        _field(c, 'symbol') or '', _field(c, 'symbol_new'))
            and float(_field(c, 'quantity') or 0) not in (0.0, 1.0))


def own_copy_times(copies: Iterable[Any], day: str, time: str) -> Dict[str, str]:
    """{account: the clock time of its earliest copy (the earliest stamp) of
    a plain split applied on `day`} for each account whose earliest copy on
    `day` is stamped at another time than `time`, the kept copy's. A trade
    executed that day and settling after it is tested against its own
    account's copy (CA-CORP-12, CA-DATE-14): its broker's record of the
    split; an account with no copy that day reads the kept copy's (backlog
    TJ-6082)."""
    first: Dict[str, str] = {}
    for c in copies:
        if _lag_copy(c, day):
            a = str(_field(c, 'account') or '')
            first[a] = min(first.get(a, _moment(c)[1]), _moment(c)[1])
    return {a: tm for a, tm in first.items() if tm != time}


def split_time_for(split: Any, account: Any) -> str:
    """The clock time `account`'s trades read `split` at in the settle-lag
    test: its own copy's (SPLIT_OWN_TIMES), else the row's (backlog
    TJ-6082)."""
    own = getattr(split, SPLIT_OWN_TIMES, None) or {}
    return own.get(str(account or '')) or str(_field(split, 'time') or '') or '00:00:00'


def _reads_otherwise(t: Any, day: str, tm: str, other: str) -> bool:
    """Does the settle-lag test take trade `t` through a split on `day` at
    `tm` and not at `other`, or the other way?"""
    def lag(at: str) -> bool:
        return split_in_settle_lag(_field(t, 'date'), _field(t, 'time'),
                                   _field(t, 'date_settle'), day, at)
    return lag(tm) != lag(other)


def _lag_trades(rows: Iterable[Any], symbol: str) -> List[Any]:
    """The BUYSELL and ASSIGN rows of `symbol`."""
    return [t for t in rows
            if _field(t, 'action') in ('BUYSELL', 'ASSIGN') and _field(t, 'symbol') == symbol]


def lag_timed_copies(copies: Iterable[Any], day: str, time: str, rows: Iterable[Any]
                     ) -> Tuple[Dict[Any, Tuple[str, str]], Dict[Any, str]]:
    """The taxable `copies` of a plain split applied on `day` (the kept
    copy's clock time `time`) a walk of an account's own rows must place at
    another time than its own, for that walk to read the settle-lag test as
    the engine does (`own_copy_times`: each trade at its own account's
    earliest copy's time, else the kept copy's): ({row id: its own (date,
    time)}, {row id: the time placed at, where not `time`}). A copy of an
    account with another copy at its earliest copy's time, where one of the
    account's trades (of `rows`) is read otherwise at the two: at that
    time. An account with no copy reads the kept copy, the one every walk
    of its rows is lent (lib/positions_check `pool_splits`: the first
    account's by name, as the engine keeps it). Canada takes a split at the
    open whatever its stamp (CA-DATE-14), so a copy's time is read in that
    test alone (backlog TJ-6061, TJ-6082). A rename's copies: none (a
    rename inside a settle lag is refused)."""
    copies = [c for c in copies if _lag_copy(c, day)]
    rows = list(rows)
    own = own_copy_times(copies, day, time)
    placed: Dict[Any, Tuple[str, str]] = {}
    at: Dict[Any, str] = {}
    for c in copies:
        a = str(_field(c, 'account') or '')
        ref = own.get(a, time)
        mine = [t for t in rows if str(_field(t, 'account') or '') == a]
        if lag_read_trades(c, day, ref, mine):
            placed[_field(c, 'id')] = _moment(c)
            if ref != time:
                at[_field(c, 'id')] = ref
    return placed, at


def lag_read_trades(copy: Any, day: str, time: str, rows: Iterable[Any]) -> List[Any]:
    """The trades of `rows` (a BUYSELL or ASSIGN of the split's security)
    the settle-lag test reads otherwise at `copy`'s clock time than at
    `time`, where `copy` is a plain split on `day` stamped at another time
    (`lag_timed_copies`); [] otherwise."""
    d, tm = _moment(copy)
    if not _lag_copy(copy, day) or tm == time:
        return []
    return [t for t in _lag_trades(rows, str(_field(copy, 'symbol') or ''))
            if _reads_otherwise(t, d, tm, time)]


def note_split_time_conflict(kept: Any, copies: Iterable[Any], rows: Iterable[Any]) -> None:
    """One ATTENTION block per event (said once): a plain split booked on
    one day at two or more clock times (`copies`, the taxable ones; `kept`,
    the copy kept, CA-CORP-12: the first taxable account's) where a trade
    of `rows` that day settling later is still read otherwise at another
    copy's time (the settle lag, CA-DATE-14). A trade is read at its own
    account's earliest copy's time, else the kept copy's (`own_copy_times`),
    so the block says the trade of an account with copies at two times or
    with none, its units under each reading and the line that decides it
    (backlog TJ-6061, TJ-6082)."""
    def who(t: Any) -> str:
        return str(_field(t, 'account') or '') or 'an account'
    sym = str(_field(kept, 'symbol') or '')
    day, at = _moment(kept)
    ratio = float(_field(kept, 'quantity') or 0)
    copies = [c for c in copies if _lag_copy(c, day)]
    own = own_copy_times(copies, day, at)
    times: Dict[str, List[str]] = {}
    for c in copies:
        times.setdefault(_moment(c)[1], []).append(who(c))
    has = {who(c) for c in copies}
    said: List[Tuple[Any, str, List[str]]] = []     # (trade, the time read, those read otherwise)
    for t in _lag_trades(rows, sym):
        ref = own.get(who(t), at)
        alt = [tm for tm, names in times.items()
               if (who(t) in names or who(t) not in has) and _reads_otherwise(t, day, tm, ref)]
        if alt:
            said.append((t, ref, alt))
    others = {tm: names for tm, names in times.items() if tm != at}
    k = ('split-time', sym, day, at, tuple(others))
    if not others or not said or k in _SPLIT_DATE_NOTES:
        return
    _SPLIT_DATE_NOTES.add(k)

    def units(t: Any, tm: str) -> str:
        q = abs(float(_field(t, 'quantity') or 0))
        if split_in_settle_lag(_field(t, 'date'), _field(t, 'time'), _field(t, 'date_settle'),
                               day, tm):
            return f"before it at {tm} ({q * ratio:g} units)"
        return f"after it at {tm} ({q:g} units)"
    lines, held = [], []
    for t, ref, alt in said:
        q = abs(float(_field(t, 'quantity') or 0))
        lines.append(f"{who(t)}'s trade of {q:g} executed {_field(t, 'date')} "
                     f"{_field(t, 'time') or '00:00:00'}, settling {_field(t, 'date_settle')}, read "
                     + ("at its earliest copy's time" if who(t) in has else
                        "at the kept copy's time: it has none")
                     + ": " + ", ".join(units(t, tm) for tm in [ref, *alt]))
        # The trade as the reading the books do not take gives it: a purchase
        # or a sale of so many units (a statement holds no units of a sale).
        lag = split_in_settle_lag(_field(t, 'date'), _field(t, 'time'),
                                  _field(t, 'date_settle'), day, ref)
        held.append(f"{who(t)}'s {'sale' if float(_field(t, 'quantity') or 0) < 0 else 'purchase'} "
                    f"of {_field(t, 'time') or '00:00:00'} as {q if lag else q * ratio:g} units")
    lone = sorted({who(t) for t, _r, _a in said if who(t) not in has})
    two = sorted({who(t) for t, _r, _a in said if who(t) in has})
    fix = ([f"a copy of the split in {_names(lone, 'and')}'s books, at its broker's time (a .tt "
            f"SPLIT line), decides its trades"] if lone else []) + (
           [f"keep the one copy of {_names(two, 'and')}'s books its broker's statement gives"]
           if two else [])
    emit_line(f"warning: ATTENTION: split: {sym} x{ratio:g} is booked on {day} at {at} "
              f"({who(kept)}, the copy kept) and at "
              + " and at ".join(f"{tm} ({_names(names, 'and')})" for tm, names in others.items())
              + ": applied ONCE, each trade of the day settling later read at its own account's "
                "copy's time\n  " + "\n  ".join(lines)
              + "\n  Where a statement reads " + ", or ".join(held) + ", the books do not: "
              + "; ".join(fix) + ".")


def _names(names: Iterable[str], word: str = "or") -> str:
    """`a`, `a or b`, `a, b or c` (each once, in order; `word` for "or")."""
    out = list(dict.fromkeys(names))
    return ", ".join(out[:-1]) + (f" {word} " if len(out) > 1 else "") + (out[-1] if out else "")

# The rows of an event the engine applied on another copy's date: each
# kept SPLIT row carries {row id: its own (date, time)} of the copies it
# stands for (engine/splits `_at_copy`, `_folded_row`), and the gains files
# keep {row id: the moment applied} of those placed otherwise
# (`split_dates_key`).
SPLIT_COPIES = '_split_copies'
SPLIT_DATES = 'split_dates'
# A copy placed at another clock time than the kept row's: {row id: that
# time} (Canada: its own account's copy's, `lag_timed_copies`; TJ-6082).
SPLIT_COPY_TIMES = '_split_copy_times'

_DATE_RE = re.compile(r'\d{4}-\d{2}-\d{2}')
_TIME_RE = re.compile(r'\d{2}:\d{2}:\d{2}')


def split_dates_key(rows: Iterable[Any]) -> Dict[str, Dict[str, Dict[str, str]]]:
    """The result's `split_dates` (a key of the gains files, written only
    with such a row): {id of a SPLIT copy: {"date", "time"}, the moment
    the engine applied its event at (the kept row's date and clock time
    after `_at_copy`)} for each copy of the taxable book's events the
    engine's preamble recorded as placed otherwise (SPLIT_COPIES): dated
    otherwise (CA-CORP-12 / US-CORP-13: the earliest copy's), and timed
    otherwise on that date, every such copy in the US, whose engine takes a
    day by the clock (`moved_copies`), and in Canada one whose time the
    settle-lag test reads (`lag_timed_copies`). A walk of one account's own
    rows reads it (`at_split_dates`) and places the copy as the pool did
    (backlog TJ-5991, TJ-6029, TJ-6061); a copy the record places at its own
    account's copy's time, at that time (SPLIT_COPY_TIMES, TJ-6082)."""
    out: Dict[str, Dict[str, str]] = {}
    for t in rows:
        if _field(t, 'action') != 'SPLIT':
            continue
        day, tm = _moment(t)
        times = getattr(t, SPLIT_COPY_TIMES, None) or {}
        for rid, (own, own_tm) in (getattr(t, SPLIT_COPIES, None) or {}).items():
            if (own, own_tm) != (day, times.get(rid, tm)):
                out[str(rid)] = {"date": day, "time": times.get(rid, tm)}
    return {SPLIT_DATES: dict(sorted(out.items()))} if out else {}


def split_moments(dates: Any) -> Dict[str, Dict[str, str]]:
    """The entries of a gains file's `split_dates` that name a moment:
    {row id: {"date": YYYY-MM-DD, "time": HH:MM:SS}}. Anything else (not
    a mapping, a value without a date, an older file's bare date) is left
    out, and that copy is walked on its own row's date."""
    if not isinstance(dates, dict):
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for rid, v in dates.items():
        if not isinstance(v, dict):
            continue
        d, tm = v.get("date"), v.get("time")
        if not (isinstance(d, str) and _DATE_RE.fullmatch(d)):
            continue
        out[str(rid)] = {"date": d, "time": tm if isinstance(tm, str)
                         and _TIME_RE.fullmatch(tm) else "00:00:00"}
    return out


def at_split_dates(rows: Optional[List[Dict[str, Any]]], dates: Any
                   ) -> Optional[List[Dict[str, Any]]]:
    """`rows` (dict rows) with each SPLIT copy the gains file names in its
    `split_dates` (`split_moments`) placed at the moment the engine
    applied it (its trade and settle date, and its clock time): an
    account's walk then splits its shares when the pool did."""
    moments = split_moments(dates)
    if rows is None or not moments:
        return rows
    return [dict(t, date=moments[str(t.get('id'))]["date"],
                 date_settle=moments[str(t.get('id'))]["date"],
                 time=moments[str(t.get('id'))]["time"])
            if t.get('action') == 'SPLIT' and str(t.get('id')) in moments else t
            for t in rows]


def _recorded_event(events: Dict[Tuple, List[Any]], symbol: str, date: str,
                    ratio: Any, symbol_new: Any) -> Optional[List[Any]]:
    """The event `split_seen` matched a copy to: recorded on `date` (the
    date it returned) for the same symbol and rename target, at the same
    ratio or one that differs only by rounding."""
    new_sym = normalize_symbol_new(symbol, symbol_new)
    rounded = M.units(float(ratio or 0), 9)
    close = None
    for (s, d, r, n), ev in events.items():
        if s != symbol or d != date or n != new_sym:
            continue
        if r == rounded:
            return ev
        if close is None and split_ratios_close(r, rounded):
            close = ev
    return close


# Two copies of one split agree on the ratio to this RELATIVE tolerance
# (rounding to 6 decimals or more); genuine distinct splits differ by far
# more.
SPLIT_RATIO_REL_TOL = 1e-6


def split_ratios_close(a: Any, b: Any) -> bool:
    a, b = float(a or 0), float(b or 0)
    return abs(a - b) <= SPLIT_RATIO_REL_TOL * max(abs(a), abs(b))


# A ratio printed to this many places or more is read as rounded to them
# (1.15385 for 1.153846154) by the other reading of a project's splits
# (lib/split_identity, lib/split_readings): a copy at it is the same split
# there (`split_ratios_match`), and the units it leaves over a count are its
# precision's. No split the books apply reads it (`split_ratios_close`).
SPLIT_ROUNDED_PLACES = 4


def split_ratio_places(r: Any) -> int:
    """The places a ratio prints to (its shortest repr)."""
    text = repr(float(r or 0))
    return len(text.split('.')[1]) if '.' in text and 'e' not in text else 0


def split_ratio_precision(r: Any) -> float:
    """Half the last place of a ratio read as rounded
    (`SPLIT_ROUNDED_PLACES`), else 0 (a ratio such as 1.5 is exact)."""
    p = split_ratio_places(r)
    return 0.5 * 10 ** -p if p >= SPLIT_ROUNDED_PLACES else 0.0


def split_ratios_match(a: Any, b: Any) -> bool:
    """Whether two copies' ratios are one split's on the other reading
    (lib/split_identity): equal up to rounding (`split_ratios_close`), or
    the one printed to fewer places, read as rounded, is the other to them
    (a line typed at 1.15385 beside a row of 1.153846154)."""
    a, b = float(a or 0), float(b or 0)
    if split_ratios_close(a, b):
        return True
    lo, hi = (a, b) if split_ratio_places(a) <= split_ratio_places(b) else (b, a)
    tol = split_ratio_precision(lo)
    return bool(tol) and abs(hi - lo) <= tol * (1 + 1e-9)


def _near_ratio_copy(seen: Set, key: Tuple, per_account: bool,
                     window: int) -> Optional[Tuple[str, float]]:
    """(date, ratio) of a recorded copy of `key`'s event whose ratio
    differs only by rounding, within `window` days; None otherwise."""
    from datetime import datetime
    if per_account:
        sym, acct, date, ratio, new = key
    else:
        sym, date, ratio, new = key
        acct = None
    try:
        d0 = datetime.strptime((date or '')[:10], '%Y-%m-%d')
    except ValueError:
        d0 = None
    best = None
    for k in seen:
        if not isinstance(k, tuple) or len(k) != len(key):
            continue
        if per_account:
            ks, ka, kd, kr, kn = k
            if ka != acct:
                continue
        else:
            ks, kd, kr, kn = k
        if ks != sym or kn != new or kr == ratio \
                or not split_ratios_close(kr, ratio):
            continue
        if kd != date:
            try:
                dk = datetime.strptime((kd or '')[:10], '%Y-%m-%d')
            except ValueError:
                continue
            if d0 is None or abs((dk - d0).days) > window:
                continue
        if best is None or kd < best[0]:
            best = (kd, kr)
    return best


def note_split_ratio_conflict(symbol: str, kept: str, dropped: str,
                             kept_ratio: float, dropped_ratio: float,
                             stream=None, *, on: Optional[str] = None) -> None:
    """One stderr note per event: the same split was booked twice with
    ratios that differ only by rounding, and is applied once, at the kept
    copy's ratio, on `on` (default: the kept copy's date)."""
    import sys
    k = ('ratio', symbol, M.units(kept_ratio, 6), min(kept, dropped),
         max(kept, dropped))
    if k in _SPLIT_DATE_NOTES:
        return
    _SPLIT_DATE_NOTES.add(k)
    when = (f"on {kept}" if kept == dropped
            else f"on {min(kept, dropped)} and {max(kept, dropped)}")
    emit_line(f"note: split {symbol} is booked twice {when} with ratios "
              f"{kept_ratio:.9g} and {dropped_ratio:.9g} (one rounded) — one "
              f"corporate event; applied ONCE, x{kept_ratio:.9g} on "
              f"{on or kept}.", file=stream or sys.stderr)


def note_split_date_conflict(symbol: str, kept: str, dropped: str,
                             ratio: Any, stream=None) -> None:
    """One stderr note per event: the same split was booked on two dates
    and is applied once, on `kept`."""
    import sys
    if kept == dropped:
        return
    k = (symbol, M.units(float(ratio or 0), 9), min(kept, dropped),
         max(kept, dropped))
    if k in _SPLIT_DATE_NOTES:
        return
    _SPLIT_DATE_NOTES.add(k)
    emit_line(f"note: split {symbol} x{float(ratio or 0):g} is booked on two "
              f"dates ({min(kept, dropped)} and {max(kept, dropped)}) — one "
              f"corporate event reported by two sources; applied ONCE, on "
              f"{kept}.", file=stream or sys.stderr)


def cumulative_factor(events: List[Tuple[str, float]],
                      from_date: str, to_date: str) -> float:
    """Cumulative split ratio converting a quantity denominated at
    `from_date` into `to_date` units: multiply by every ratio in
    (min, max]; going backwards returns the reciprocal (1.0 when the
    product is zero — a zero ratio must not divide)."""
    if from_date == to_date:
        return 1.0
    lo, hi = ((from_date, to_date) if from_date < to_date
              else (to_date, from_date))
    f = 1.0
    for d, r in events:
        if lo < d <= hi:
            f *= r
    if from_date < to_date:
        return f
    return 1.0 / f if f else 1.0


class Handovers(NamedTuple):
    """The tickers renamed away and given to another name on one day
    (`same_day_handovers`): (ticker, trade date, its shares' new name, the
    name whose shares took it)."""
    sure: Tuple[Tuple[str, str, str, str], ...] = ()
    unsure: Tuple[Tuple[str, str, str, str], ...] = ()

    def days(self) -> FrozenSet[Tuple[str, str]]:
        return frozenset((sym, day) for sym, day, _new, _old in self.sure)


_HELD = 1e-6        # (units: more are shares held)


def same_day_handovers(rows: Iterable[Any]) -> Handovers:
    """The days a ticker is both renamed away (B to C) and another's new name
    (A to B), from a book's rows in the order its walk applies them (backlog
    TJ-6410). By the day alone that is one company renamed twice (A to B to
    C) or two: B's shares now C, and another company's, A, now B.

    `sure`, two companies: the walk takes B away before it gives it to A, and
    an account held B through the rename's split window up to the day: shares
    of its own, not A's new ticker booked early. B traded at some other time
    says nothing of the day (one company's two rows may be listed the wrong
    way round, B another company's the year before). Plain renames only: with
    a split of B that day, an election on either row or an option on one of
    the three (its reading goes by the day) it is `unsure`, as is a day whose
    order and rows disagree; the books read that as one company, and the
    engine names a loss it changes. Neither: A is given B first, and nothing
    was B before."""
    from taxjson.lib.option_symbols import is_option_symbol, parse_option_underlying

    def root(sym: str) -> str:
        return sym.split('.')[0]
    away: Dict[Tuple[str, str], Tuple[int, str]] = {}
    given: Dict[Tuple[str, str], Tuple[int, str]] = {}
    booked: Dict[str, List[str]] = {}       # each ticker's days: traded, given,
    left: Dict[str, List[str]] = {}         # and those it was renamed away on
    units: Dict[str, Dict[str, Tuple[float, str]]] = {}     # {ticker: {account: (held, since)}}
    kept: Set[Tuple[str, str]] = set()      # (ticker, day): held up to it
    mixed: Set[Tuple[str, str]] = set()     # (ticker, day): split or elected
    optioned: Set[str] = set()              # the option rows' roots
    for i, t in enumerate(rows):
        day = str(t.date or '')[:10]
        qty = float(t.quantity or 0.0)
        if t.action != 'SPLIT':
            booked.setdefault(t.symbol, []).append(day)
            if is_option_symbol(t.symbol):
                optioned.add(root(parse_option_underlying(t.symbol) or ''))
            elif t.action in ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE'):
                _hold(units, t.symbol, t.account, qty, day)
            continue
        new = normalize_symbol_new(t.symbol, getattr(t, 'symbol_new', ''))
        if not new or getattr(t, 'corp_election', '') or getattr(t, DELIVERED_ELECTIONS, None):
            mixed |= {(t.symbol, day), (new, day)}
        held = units.pop(t.symbol, {})
        for account, (n, since) in held.items():
            _hold(units, new or t.symbol, account, n * (qty or 1.0), since if not new else day)
        if new:
            away.setdefault((t.symbol, day), (i, new))
            given.setdefault((new, day), (i, t.symbol))
            left.setdefault(t.symbol, []).append(day)
            booked.setdefault(new, []).append(day)
            if any(n > _HELD and since < _split_window_start(day) for n, since in held.values()):
                kept.add((t.symbol, day))

    def before(sym: str, day: str) -> bool:
        last = max((d for d in left.get(sym, ()) if d < day), default='')
        return any(last < d < day for d in booked.get(sym, ()))
    sure, unsure = [], []
    for (sym, day), (i, new) in away.items():
        if (sym, day) not in given:
            continue
        j, old = given[(sym, day)]
        own = before(sym, day)
        if old == new and not (own and before(new, day)):
            continue                        # (renamed and back; two swapped are unsure)
        if (i < j and old != new and (sym, day) in kept and (sym, day) not in mixed
                and optioned.isdisjoint(map(root, (sym, new, old)))):
            sure.append((sym, day, new, old))
        elif i < j or own:
            unsure.append((sym, day, new, old))
    return Handovers(tuple(sure), tuple(unsure))


def read_as_two(rows: Iterable[Any]) -> Handovers:
    """`same_day_handovers` with each day it leaves open read as two companies':
    the other reading, walked beside the books (engine/ca/share_exchange)."""
    found = same_day_handovers(rows)
    return Handovers(found.sure + found.unsure)


def _hold(units: Dict[str, Dict[str, Tuple[float, str]]], sym: str, account: str,
          qty: float, day: str) -> None:
    """`qty` more of `sym` in `account`: (units, the day they were last none)."""
    mine = units.setdefault(sym, {})
    n, since = mine.get(account, (0.0, day))
    mine[account] = (n + qty, since if n > _HELD else day)


def _split_window_start(day: str) -> str:
    """The first day of the split window before `day` (a broker books a
    rename's new ticker up to that early); a day no date reads: itself."""
    from datetime import datetime, timedelta
    try:
        return (datetime.strptime(day[:10], '%Y-%m-%d')
                - timedelta(days=SPLIT_DATE_WINDOW_DAYS)).strftime('%Y-%m-%d')
    except ValueError:
        return day[:10]


class SplitTimeline:
    """Split schedule + rename equivalence for one transaction universe."""

    def __init__(self) -> None:
        self._schedule: Dict[str, List[Tuple[str, float]]] = {}
        self._parent: Dict[str, str] = {}
        self._class_events: Optional[Dict[str, List[Tuple[str, float]]]] = None
        # Raw event rows in input order — (date, symbol, ratio, new_sym)
        # with new_sym == '' for a plain split. Unlike _schedule (which
        # migrates events onto class roots) this keeps each event
        # attached to the symbol whose shares it actually scales, which
        # is what lineage_factor needs: a rename-split A->B scales A
        # shares only, never B shares already outstanding.
        self._events: List[Tuple[str, str, float, str]] = []
        self._events_sorted: Optional[
            List[Tuple[str, str, float, str]]] = None
        # The US wash walk also needs the actual event coordinate and
        # account coverage. Date-only consumers retain _events above.
        self._timed_events: List[
            Tuple[str, str, str, float, str, Optional[Callable[[str], bool]], str]] = []
        # Rename events on TRADE dates — (date, old, new) — for the
        # dated identity classes (class_at). Built lazily.
        self._renames: List[Tuple[str, str, str]] = []
        self._away: Optional[Dict[str, List[str]]] = None
        self._eparent: Dict[str, str] = {}
        # Each kept rename (old, date) -> [(new, the first day of new's
        # split window before the date)], for `identical` (a source
        # renamed into two targets on one date lists both: TJ-3296).
        self._target: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
        # The tickers renamed away and given to another name on one day (the
        # Canadian readings' alone, TJ-6410), and the sure ones' (ticker,
        # trade date): the ticker is another company's from that day on.
        self.handovers = Handovers()
        self._handovers: FrozenSet[Tuple[str, str]] = frozenset()
        # The same by the events' own date basis, for the lineage factors.
        self._handover_events: Set[Tuple[str, str]] = set()

    # ------------------------------------------------------------ build

    @classmethod
    def from_transactions(cls, txs: Iterable[Any], *,
                          date_of: Optional[Callable[[Any], str]] = None,
                          event_covers: Optional[Callable[
                              [Any], Optional[Callable[[str], bool]]]] = None,
                          handovers: Handovers = Handovers()
                          ) -> "SplitTimeline":
        """Build from transactions IN THE GIVEN ORDER (migration semantics
        are positional). `date_of` selects the date basis per row — the US
        engine passes nothing (trade date), the Canada engine passes its
        settle-aware sort-date accessor. Assumes the caller already deduped
        corporate events where required (both engines dedupe at entry).
        `handovers`: the tickers renamed away and given to another name on
        one day (`same_day_handovers`), the sure ones read as two companies'."""
        tl = cls()
        tl.handovers = handovers
        tl._handovers = handovers.days()
        date_of = date_of or (lambda t: t.date)
        for t in txs:
            if getattr(t, 'action', None) != 'SPLIT':
                continue
            sym = t.symbol
            ratio = t.quantity
            tl._events.append((
                date_of(t), sym, float(ratio or 0.0),
                normalize_symbol_new(sym,
                                     getattr(t, 'symbol_new', ''))))
            tl._timed_events.append((
                date_of(t), ('' if getattr(t, 'no_clock', '') else
                             str(getattr(t, 'time', '') or '')), sym,
                float(ratio or 0.0),
                normalize_symbol_new(sym, getattr(t, 'symbol_new', '')),
                event_covers(t) if event_covers else None,
                str(getattr(t, 'time', '') or '')))
            if ratio:
                tl._schedule.setdefault(sym, []).append(
                    (date_of(t), float(ratio)))
            target = (getattr(t, 'symbol_new', '') or '').strip()
            if (sym, str(t.date or '')[:10]) in tl._handovers:
                tl._handover_events.add((sym, date_of(t)))
            if target and target != sym:
                tl._renames.append((str(t.date or date_of(t) or ''),
                                    sym, target))
                # Union for the alias-class view. Rename applies even when
                # the ratio is falsy (both engines behave this way).
                ra, rb = tl._find(sym), tl._find(target)
                if ra != rb:
                    tl._parent[ra] = rb
                    # The absorbed root may already carry schedule
                    # events (same-day chains processed out of input
                    # order: B->C before A->B leaves A's ratio parked
                    # under B) — merge them onto the surviving root.
                    if ra in tl._schedule:
                        tl._schedule.setdefault(rb, []).extend(
                            tl._schedule.pop(ra))
                # Migrate the accumulated schedule onto the CLASS ROOT
                # (US semantics — later queries under the old name see
                # nothing). The literal target may itself have been
                # renamed already; migrating to it positionally made
                # factor() input-order-dependent for same-day chained
                # renames, corrupting §1091 unit conversion.
                root = tl._find(target)
                if sym != root and sym in tl._schedule:
                    tl._schedule.setdefault(root, []).extend(
                        tl._schedule.pop(sym))
        return tl

    # ------------------------------------------------------------ renames

    def _find(self, s: str) -> str:
        while self._parent.get(s, s) != s:
            s = self._parent[s]
        return s

    def canonical(self, symbol: str) -> str:
        """Equivalence-class representative across SPLIT-rename chains
        (identity for symbols never renamed). DATE-BLIND: every row of a
        renamed symbol is in the class, even rows after the rename —
        use class_at for identical-property matching."""
        return self._find(symbol)

    # ------------------------------------------------------ dated classes
    #
    # A rename is a DATED event (owner decision on audit A2-0197): OLD
    # up to the rename date and NEW after it are one security; OLD after
    # the date is NOT automatically that security (the broker
    # may still book the renamed shares under OLD, or another company
    # may now use the ticker — `tjs renames` lists such rows and the
    # user declares which in ticker.map). Each symbol therefore has one
    # identity per "epoch": epoch 0 before its first rename away, epoch
    # k after its k-th. A rename at date d joins OLD's identity just
    # before d with NEW's identity at d — NEW's rows before d included:
    # the class is the coarse grouping (the US engine's wash-sale key,
    # the radar, the Canadian pass's indexes). The Canadian pass then
    # asks `identical` row by row (owner ruling 2026-11-11, backlog
    # TJ-2699): NEW's own rows before d are another security (shares
    # held before a merger brought OLD into them), except within the
    # split window before d (a broker booking the new ticker early).

    def _epoch_build(self) -> None:
        if self._away is not None:
            return
        from datetime import datetime
        kept: List[Tuple[str, str, str]] = []
        last: Dict[Tuple[str, str], str] = {}
        # Copies of one rename (two brokers, two dates within the split
        # window) are one event, on the earliest date.
        for d, o, n in sorted(set(self._renames)):
            p = last.get((o, n))
            if p is not None:
                try:
                    gap = (datetime.strptime(d[:10], '%Y-%m-%d')
                           - datetime.strptime(p[:10], '%Y-%m-%d')).days
                except ValueError:
                    gap = None
                if gap is not None and gap <= SPLIT_DATE_WINDOW_DAYS:
                    continue
            last[(o, n)] = d
            kept.append((d, o, n))
        away: Dict[str, List[str]] = {}
        for d, o, _n in kept:
            away.setdefault(o, [])
            if d not in away[o]:
                away[o].append(d)
        for k in away:
            away[k].sort()
        self._away = away
        for d, o, n in kept:
            early = _split_window_start(d)
            if (n, early) not in self._target.setdefault((o, d), []):
                self._target[(o, d)].append((n, early))
        for d, o, n in kept:
            ra = self._efind(self._node(o, self._epoch(o, d, before=True)))
            rb = self._efind(self._node(n, self._epoch(n, d)))
            if ra != rb:
                self._eparent[ra] = rb

    def _epoch(self, sym: str, date: Optional[str], *,
               before: bool = False) -> int:
        import bisect
        dates = (self._away or {}).get(sym)
        if not dates:
            return 0
        if date is None:
            return len(dates)
        d = str(date)[:10]
        # A row ON the rename date is still the renamed security (the
        # broker books the change on that day; a trade under the old
        # ticker the same day is no reuse — S069-14): only rows AFTER
        # the date are a new identity. Where another company took the
        # ticker over that very day (`_handovers`), the day's rows are its
        # own: a rename is applied before every row traded that day (the
        # ladder's SPLIT phase). `before`: the identity a SPLIT acts on.
        if not before and (sym, d) in self._handovers:
            return bisect.bisect_right(dates, d)
        return bisect.bisect_left(dates, d)

    def _node(self, sym: str, epoch: int) -> str:
        if epoch <= 0:
            return sym
        return f"{sym}@{(self._away or {})[sym][epoch - 1]}"

    def _efind(self, s: str) -> str:
        while self._eparent.get(s, s) != s:
            s = self._eparent[s]
        return s

    def class_at(self, symbol: str, date: Optional[str] = None, *,
                 before: bool = False) -> str:
        """Identical-property class of `symbol` as of `date` (a TRADE
        date; None = now, after every event). A row ON a rename date is
        still the renamed security; only a row AFTER the date is a new
        identity, or one ON the date where another company took the
        ticker over that day (`_handovers`). `before=True`: the identity a
        SPLIT row dated `date` acts on, before either. Equals the date-blind
        canonical() class for every row of a book in which no renamed
        ticker trades again after its rename date."""
        self._epoch_build()
        return self._efind(self._node(
            symbol, self._epoch(symbol, date, before=before)))

    def class_of_row(self, t: Any) -> str:
        """class_at for a transaction row: its trade date; a SPLIT row
        belongs to the identity whose shares it acts on (just before
        its date)."""
        return self.class_at(getattr(t, 'symbol', '') or '',
                             (getattr(t, 'date', '') or
                              getattr(t, 'date_settle', '') or None),
                             before=getattr(t, 'action', '') == 'SPLIT')

    def _chain(self, sym: str, date: str) -> List[Tuple[str, str, str]]:
        """The renames the shares `sym` booked on `date` (a trade date) go
        through: (rename date, target, the first day of the target's
        split window), every target of a source on one date followed
        (TJ-3296). A rename at d carries the rows dated on or before d
        (class_at's boundary); a chain (A to B, then B to C) is followed,
        a rename and back too (the guard is the step, a symbol and its
        rename date: TJ-3291)."""
        self._epoch_build()
        out: List[Tuple[str, str, str]] = []
        seen: Set[Tuple[str, str]] = set()
        todo = [(sym, str(date or '')[:10])]
        while todo:
            cur, since = todo.pop()
            dates = (self._away or {}).get(cur, [])
            i = self._epoch(cur, since)
            if i >= len(dates) or (cur, dates[i]) in seen:
                continue
            d = dates[i]
            seen.add((cur, d))
            for n, early in self._target.get((cur, d), ()):
                out.append((d, n, early))
                todo.append((n, d))
        return out

    def identical(self, sym_a: str, date_a: Any, sym_b: str,
                  date_b: Any) -> bool:
        """Whether the shares `sym_a` booked on `date_a` and `sym_b` on
        `date_b` (trade dates) are identical property in the Canadian
        reading of a ticker change (CA-ACB-RENAME; owner ruling
        2026-11-11, backlog TJ-2699), the superficial-loss pass's test
        over a class's rows: rows of one symbol in one epoch are; a
        row of a rename's source (dated on or before the rename) and a
        row of its target are, unless the target's row is dated before
        the split window of the rename (its own shares before a merger
        brought the source into them — another security; one inside
        the window is the broker booking the new ticker early); two
        sources of one target are not. A chain is followed, so a
        target's target counts as a target. `class_at` is the coarser
        grouping this test refines."""
        self._epoch_build()
        a, b = str(date_a or '')[:10], str(date_b or '')[:10]
        if sym_a == sym_b and self._epoch(sym_a, a) == self._epoch(sym_b, b):
            return True
        # Both chains, whatever the order of the arguments: a symbol
        # renamed away and back joins its own later epoch (TJ-3291).
        return (self._reaches(sym_a, a, sym_b, b)
                or self._reaches(sym_b, b, sym_a, a))

    def _reaches(self, src: str, date: str, tgt: str, when: str) -> bool:
        """Whether `src`'s shares of `date` become `tgt` by a rename whose
        target rows on `when` are the same security (on or after the
        split window's first day, in the target's epoch of the rename)."""
        return any(n == tgt and when >= early
                   and self._epoch(n, when) == self._epoch(n, d)
                   for d, n, early in self._chain(src, date))

    def renamed_away(self) -> Dict[str, List[str]]:
        """{old symbol: [rename dates]} (trade dates, copies merged)."""
        self._epoch_build()
        return {k: list(v) for k, v in (self._away or {}).items()}

    # ------------------------------------------------------------ factors

    def factor(self, symbol: str, from_date: str, to_date: str) -> float:
        """(from, to] cumulative ratio using the MIGRATED schedule — the
        events live under the rename target once a rename is processed.
        This is the US §1091 semantics: replacement records stay in their
        own trade-date units forever and convert at match time."""
        return cumulative_factor(self._schedule.get(symbol, []),
                                 from_date, to_date)

    def alias_factor(self, symbol: str, from_date: str, to_date: str) -> float:
        """(from, to] cumulative ratio over ALL events of `symbol`'s
        rename-equivalence class — the Canada engine's semantics, where a
        loss on the pre-rename ticker measures windows across the whole
        chain."""
        if self._class_events is None:
            grouped: Dict[str, List[Tuple[str, float]]] = {}
            for sym, events in self._schedule.items():
                grouped.setdefault(self._find(sym), []).extend(events)
            self._class_events = grouped
        events = self._class_events.get(self._find(symbol), [])
        return cumulative_factor(events, from_date, to_date)

    def _lineage_end_state(self, symbol: str, from_date: str, *,
                           inclusive: bool = False
                           ) -> Tuple[float, str]:
        """Forward-simulate ONE share of `symbol`, denominated at
        `from_date`, through every later corporate event that touches
        its lineage: an event applies only when the symbol it NAMES is
        the share's current symbol at that point (so a rename-split
        A->B never scales shares already trading as B). Returns
        (factor, final_symbol) after the last event in the book.
        Boundary matches cumulative_factor's (from, to] convention —
        an event ON from_date is already baked into a quantity
        denominated at that date; pass inclusive=True for rows that
        PRE-EXIST their sort date (opening balances, settle-lagged
        executions), whose shares a same-date event does scale."""
        if self._events_sorted is None:
            self._events_sorted = sorted(
                self._events, key=lambda e: e[0])
        qty, sym = 1.0, symbol
        evs = self._events_sorted
        i = 0
        while i < len(evs):
            d = evs[i][0]
            j = i
            while j < len(evs) and evs[j][0] == d:
                j += 1
            day = evs[i:j]
            i = j
            if d < from_date or (d == from_date and not inclusive):
                continue
            # One day's events follow the share's chain, not the input
            # order: A->B and B->C on one day take an A share to C
            # whichever row is listed first, as factor() and
            # alias_factor() already do (A2-0983 / S021-04). Each event
            # applies at most once; a plain split leaves the symbol, so
            # it is applied on its own pass. A share given the ticker of
            # another company's that left it that day stops there
            # (`_handover_events`).
            used = [False] * len(day)
            moved = True
            while moved:
                moved = False
                for k, (_d, e_sym, ratio, new_sym) in enumerate(day):
                    if used[k] or e_sym != sym:
                        continue
                    used[k] = True
                    moved = True
                    if ratio:
                        qty *= ratio
                    if new_sym:
                        sym = new_sym
                        moved = (new_sym, d) not in self._handover_events
                        break
        return qty, sym

    def end_factor(self, symbol: str, from_date: str, *,
                   inclusive: bool = False) -> float:
        """Factor taking a quantity of `symbol` denominated at
        `from_date` into the units it has after every later event in
        the book (the wash radar compares quantities from different
        dates in these 'today' units — audit A2-0382)."""
        f, _sym = self._lineage_end_state(symbol, from_date,
                                          inclusive=inclusive)
        return f or 1.0

    def created_on(self, symbol: str, date: str) -> bool:
        """Whether a SPLIT row placed on `date` (the date basis this timeline
        was built with) created `symbol`: a rename's or an option split's
        target, normalized. A balance stated in it that day is the restated
        post-event position, not one the day opened with (the Canadian
        denial pass's phase boundary, backlog TJ-2314); a symbol created
        twice (two sources renamed into it) is created on each day."""
        return any(d == date and target == symbol
                   for d, _sym, _ratio, target in self._events)

    def lineage_factor(self, symbol: str, from_date: str,
                       ref_symbol: str, ref_date: str, *,
                       from_inclusive: bool = False,
                       ref_inclusive: bool = False) -> float:
        """Factor converting a quantity of `symbol` denominated at
        `from_date` into `ref_symbol`'s `ref_date` denomination,
        applying ONLY events that actually scale shares along each
        side's own lineage path. This is the per-raw-symbol
        replacement for alias_factor in the Canada balance walks:
        alias_factor pools every ratio of the rename class, so a
        rename-split A->B (ratio r) into a symbol that ALREADY TRADES
        divided native B shares — which the event never scaled — by r
        as well (2026-09 adversarial audit, finding 1).

        Both sides are projected forward through the whole event book;
        when the lineages converge on the same final symbol, the ratio
        of the projections is the exact path factor (shared future
        events cancel). For lineages that never converge (rename
        classes connected only through a dead branch — malformed
        books) this falls back to the legacy class-wide alias_factor
        rather than guessing a path."""
        f_a, s_a = self._lineage_end_state(symbol, from_date,
                                           inclusive=from_inclusive)
        # ref_inclusive: the REFERENCE quantity (a settle-lagged loss
        # sale processed in the pre-existing phase) is denominated
        # BEFORE a same-date event, so the ref projection must apply
        # that event too — otherwise a SPLIT dated exactly on the loss
        # settle date is baked into one side only and the denial
        # scales by the split ratio (2026-09 round-four audit,
        # finding 3: a 2:1 split on the settle date doubled the
        # denied amount).
        f_r, s_r = self._lineage_end_state(ref_symbol, ref_date,
                                           inclusive=ref_inclusive)
        if s_a != s_r or not f_a or not f_r:
            return self.alias_factor(symbol, from_date, ref_date)
        return f_a / f_r

    def lineage_factor_at(self, symbol: str, from_date: str,
                          ref_symbol: str, ref_date: str, *,
                          from_time: str, ref_time: str,
                          from_account: str = '', ref_account: str = '',
                          book_order: bool = False,
                          from_priority: Optional[int] = None,
                          ref_priority: Optional[int] = None) -> float:
        """Lineage conversion at known execution/event coordinates.

        This opt-in US view preserves the date/phase behavior of existing
        consumers. Each side uses the corporate rows covering its own
        account; native surviving-company shares never follow a source
        company's conversion. Missing/equal clocks are not invented:
        every possible boundary must give the same quantity ratio.
        ``book_order`` reproduces already-booked FIFO units using the US
        walk's stamps and fixed priorities. It is only for capacity and
        recorded-chunk bookkeeping, never evidence for loss matching.
        """
        if not self._timed_events:
            return 1.0
        if self.canonical(symbol) != self.canonical(ref_symbol):
            # No SPLIT row links the two tickers (a listing journal's lots,
            # US-XLIST-01): no event order to read, so the date-only
            # conversion stands, as before this view existed.
            return self.lineage_factor(symbol, from_date, ref_symbol, ref_date)
        def clock(value: str) -> str:
            if book_order:
                return '@' + value  # keep even a placeholder's exact sort position
            if value in ('', '00:00', '00:00:00'):
                return ''
            return value + ':00' if len(value) == 5 else value

        # Node: clock, source, ratio, target, account coverage, endpoint, priority
        # (0: corporate event, 1: replacement, 2: reference disposition).
        node_type = Tuple[str, str, float, str, Optional[Callable[[str], bool]], int, Optional[int]]
        days: Dict[str, List[node_type]] = {}
        roots = {self.canonical(symbol), self.canonical(ref_symbol)}
        for day, tm, sym, ratio, target, covers, book_time in self._timed_events:
            if day < min(from_date, ref_date) or self.canonical(sym) not in roots:
                continue
            if covers is not None and not (covers(from_account) or covers(ref_account)):
                continue
            days.setdefault(day, []).append((clock(book_time if book_order else tm),
                sym, ratio, target, covers, 0, int(UsPriority.SPLIT) if book_order else None))
        days.setdefault(from_date, []).append((clock(from_time), symbol, 1, '', None, 1,
                                              from_priority if book_order else None))
        days.setdefault(ref_date, []).append((clock(ref_time), ref_symbol, 1, '', None, 2,
                                             ref_priority if book_order else None))
        state_type = Tuple[float, str, bool, float, str, bool]
        states: Set[state_type] = {(1.0, symbol, False, 1.0, ref_symbol, False)}
        for day in sorted(days):
            if states and all(aa and ar and sa == sr
                              for _qa, sa, aa, _qr, sr, ar in states):
                break
            nodes = days[day]
            before = [0] * len(nodes)
            for i, a in enumerate(nodes):
                for j, b in enumerate(nodes):
                    if i == j:
                        continue
                    if a[0] and b[0] and (a[0] < b[0] or
                            (a[0] == b[0] and a[6] is not None and b[6] is not None
                             and a[6] < b[6])):
                        before[j] |= 1 << i
                    elif (not a[5] and not b[5] and a[3] == b[1]
                          and (not a[0] or not b[0] or a[0] == b[0])):
                        # A->B->C is a directed conversion chain even
                        # when its rows share a stamp. Never reverse a
                        # distinct known clock to impose that chain.
                        before[j] |= 1 << i
            full = (1 << len(nodes)) - 1
            pending: Dict[int, Set[state_type]] = {0: states}
            states = set()
            work = 0
            while pending:
                work += 1
                if work > 4096 or sum(map(len, pending.values())) > 4096:
                    raise ValueError(
                        "US wash-sale unit conversion has too many unresolved "
                        f"corporate-event orders on {day}. Supply actual trade "
                        "and SPLIT execution times, or review the affected "
                        "loss manually; the engine will not choose an order.")
                used = min(pending)
                current = pending.pop(used)
                if used == full:
                    states.update(current)
                    continue
                for i, node in enumerate(nodes):
                    bit = 1 << i
                    if used & bit or before[i] & used != before[i]:
                        continue
                    dest = pending.setdefault(used | bit, set())
                    _tm, source, ratio, target, covers, endpoint, _priority = node
                    for qa, sa, active_a, qr, sr, active_r in current:
                        if active_a and active_r and sa == sr:
                            # They already share a denomination. A later
                            # account-specific empirical delivery must not
                            # change their earlier conversion ratio.
                            dest.add((qa, sa, active_a, qr, sr, active_r))
                        elif endpoint == 1:
                            dest.add((qa, sa, True, qr, sr, active_r))
                        elif endpoint == 2:
                            dest.add((qa, sa, active_a, qr, sr, True))
                        else:
                            a_hit = active_a and sa == source and (
                                covers is None or covers(from_account))
                            r_hit = active_r and sr == source and (
                                covers is None or covers(ref_account))
                            dest.add((qa * (ratio or 1.0) if a_hit else qa,
                                      target or sa if a_hit else sa, active_a,
                                      qr * (ratio or 1.0) if r_hit else qr,
                                      target or sr if r_hit else sr, active_r))
        factors = [qa / qr for qa, _sa, _aa, qr, _sr, _ar in states if qa and qr]
        if factors and not all(isclose(factors[0], f, rel_tol=1e-12,
                                       abs_tol=1e-12) for f in factors):
            raise ValueError(
                f"US wash-sale unit conversion for {symbol} on {from_date} "
                f"and {ref_symbol} on {ref_date} needs the actual trade and "
                "SPLIT execution order. Missing or equal times can change "
                "the replacement quantity. Supply the actual times in "
                "the .tt rows; if unavailable, review this loss manually "
                "rather than inventing times.")
        # Unlike the date-only fallback, do not silently apply another
        # source's ratio to two paths that never meet at a known order.
        if not any(sa == sr for _qa, sa, _aa, _qr, sr, _ar in states):
            raise ValueError(
                f"US wash-sale unit conversion cannot connect {symbol} on "
                f"{from_date} to {ref_symbol} on {ref_date} at the supplied "
                "SPLIT times. Check the corporate-event order and tickers "
                "in the .tt rows.")
        return factors[0] if factors else 1.0

    # ------------------------------------------------------------ dedup

    @staticmethod
    def dedupe(txs: List[Any], seen: Optional[Set] = None, *,
               per_account: bool = False) -> List[Any]:
        """Drop repeated SPLIT rows for the same corporate event (each
        brokerage parser emits its own copy per account with distinct ids,
        so --dedup can't collapse them). Pass a shared `seen` to dedupe
        across several lists (the engines share one across the
        taxable/sheltered/affiliated inputs); `per_account=True` keys the
        event per account for the walks whose pools are per-account."""
        # Earliest copy first: a split booked on two dates by two
        # brokers (split_seen's window) is applied on the EARLIER date,
        # so post-split trades in between never meet a pre-split pool.
        # The rule itself is split_copies — shared with the dict walks.
        return dedupe_split_events(txs, seen, per_account=per_account,
                                   note=True)
