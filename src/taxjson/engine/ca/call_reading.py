"""The other reading of a call series (CA-SL-08; backlog TJ-6246, TJ-6298).

The denial pass books every call row at its own size and date and each
account's rows where they are (`denial._sl_call_units`, `_sl_window_walk`).
CA-SL-08 can read a call another way: a series some account had open
through a split, merger or rename of its shares is one series, each
contract delivering what its first one does; a call bought under a root
renamed away is the same contracts under the broker's old text; and a
move between two of your accounts carries its contracts, as it carries
shares, to the account that holds them at day 30. This module computes
that reading beside the booked one and says where the two give a loss
another denial, another part lost for good or another replacement: one
Warning per loss sale, after the solve (`OtherReading.emit`). It books
nothing: every figure, line and refusal is the denial pass's.

The Warning's shapes: A, the two readings deny other units (A0: the other
denies none); B, the same units, another part lost for good or another
replacement; C, a call under a root renamed away ("up to"); D, a move of
calls between your accounts; E, the check could not run. A sale under a
filing position (CA-SL-18) is not read: the line books its denial either way.

It reads the pass's own state and writes only its own (`_SLIndexes.other`),
with two memo fills the engine's next call for the same loss makes with the
same value: the booked allocation (`denial._sl_sale_alloc`, its order and
sold-out memos) and the pass's balance rows (`denial._sl_class_balances`).
A fault in its own code, or in the base code it calls, never stops or
changes the run: the check is left off and one Warning says it could not
run (shape E).
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from dataclasses import field as _dc_field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from taxjson.model import money as M
from taxjson.rules.corporate import is_share_exchange
from taxjson.lib.corporate_timeline import normalize_symbol_new, split_ratios_close
from taxjson.lib.option_symbols import _FUTURES_PREFIX_RE, is_option_symbol, parse_option_expiry, parse_option_right
from taxjson.lib.contract_size import OPTION_CONTRACT_SHARES
from taxjson.lib.option_symbols import parse_option_underlying
from taxjson.lib.row_types import OWN_MOVE_TYPE, is_opening_row
from taxjson.lib.pool_eps import pool_qty_eps, qty_noise
from taxjson.lib.report_fmt import fmt_money
from taxjson.lib.stage_msg import emit_line
from taxjson.lib.out import END_OF_RUN_MARK
from taxjson.engine.assign import class_root_aliases
from taxjson.engine.consts import _MICRO, _ZERO
from taxjson.engine.rows import not_a_purchase
from taxjson.engine.ca.indexes import _DatedRows, _own_move_held
from taxjson.engine.ca.run_helpers import _sl_holder, _sl_call_und, _sl_pkey, _sl_opening_qty, _ca_ev_key, _ca_opt_root
from taxjson.engine.ca.denial import (
    _call_factor, _sl_avail_native, _sl_class_balances, _sl_pre_exists, _sl_sale_alloc, _sl_trigger_holder,
)

if TYPE_CHECKING:
    from decimal import Decimal

    from taxjson.engine.rows import RowId
    from taxjson.lib.corporate_timeline import SplitTimeline
    from taxjson.model.transaction import TaxTransaction
    from taxjson.engine.ca.holders import _CanadaRun, _SLHeld, _SLLoss, _SLPass

# The Warning's topic (lib/out ATTENTION_TOPICS) after the end-of-run mark:
# the run's closing block lists it (lib/first_run `parser_warnings`).
CALL_SERIES_TOPIC = "call series: "
CALL_SERIES_HEAD = f"warning: ATTENTION: {END_OF_RUN_MARK}{CALL_SERIES_TOPIC}"
# Shape E's first words (lib/readiness `CALL_SERIES_FAILED` reads them), and the most of the fault it gives.
CALL_SERIES_FAILED = "the check for another reading of your call series could not run"
FAULT_CHARS = 200
_FAULT_SAFE = str.maketrans({"`": "'", '"': "'", "\\": "/"})
_WIDTH = 110            # a later line's width, broken by hand
_CALL_POSITION_ACTIONS = ('BUYSELL', 'ASSIGN', 'TRANSFER', 'OPENING_BALANCE')
_NO_SETTLE_LINE = "No line is offered for the second figure."      # (shape D's settle line)
# Shapes A and B: contracts kept as they were (no line offered, TJ-6327).
_KEPT_NO_LINE = "Contracts kept as they were: that reading denies the second figure; no line is offered for it."
_Event = Tuple[str, str, str, float, bool]


@dataclass(slots=True)
class _CallRuns:
    """Each call series' kept runs, found once per run (`_sl_call_runs`). A
    series is an option symbol with the symbols its own SPLIT rows renamed it
    to; a row under a symbol dated after its own SPLIT row renamed it away is
    another series (the text reused: `series`). A run starts at a series'
    first row and goes on through each event of the shares it delivers (a
    split, a rename at a ratio or none) on whose date some account has the
    series open, or its own SPLIT row restates it; on the date of an event
    where none has, the run ends and the next row starts another. `anchor`: a
    row's run's first row; `kept`: by that first row's id, the events its run
    went on through, as (sort date, the shares before, after, the ratio, an
    own SPLIT row that day); `flagged`: the rows of a run under a root that
    names a ticker the books renamed away before its first row, as (old,
    new, the rename's trade date), with that rename's sort date
    (`flagged_on`) and the rows in book order (`flagged_rows`); `cross`: by
    row id, for an account that trades two texts of a series with no SPLIT
    row of its own, the row's change of its bought contracts over the series
    (`_sl_cross_accounts`); `rows`: each series' rows, every account's, by
    trade date. Built only where a share event is in the books."""
    anchor: Dict[RowId, TaxTransaction] = _dc_field(default_factory=dict)
    kept: Dict[RowId, List[_Event]] = _dc_field(default_factory=dict)
    series: Dict[RowId, str] = _dc_field(default_factory=dict)
    flagged: Dict[RowId, Tuple[str, str, str]] = _dc_field(default_factory=dict)
    flagged_on: Dict[RowId, str] = _dc_field(default_factory=dict)
    flagged_rows: List[TaxTransaction] = _dc_field(default_factory=list)
    cross: Dict[RowId, float] = _dc_field(default_factory=dict)
    rows: Dict[str, List[TaxTransaction]] = _dc_field(default_factory=dict)


@dataclass(slots=True)
class _Finding:
    """One loss sale's other reading, kept for the Warning (`_warning`): the
    sale's first fill, its units sold and its loss (every fill's, summed as
    they are read); the units denied as booked and read the other way, and
    shape C's "up to" figure where its rows add units; the takes either way
    as (trigger, units); and what explains it: the series' events (series,
    its open text, the accounts that had it open, the event), the moves of
    calls between your accounts (symbol, from, to, date) and the calls
    bought under a root renamed away (symbol, account, dates, old, new,
    date)."""
    tx: TaxTransaction
    sold: float
    loss: Decimal
    booked: float
    other: float
    upto: Optional[float] = None
    extra: Optional[TaxTransaction] = None
    got: List[Tuple[TaxTransaction, float, bool]] = _dc_field(default_factory=list)
    alt: List[Tuple[Any, ...]] = _dc_field(default_factory=list)
    events: List[Tuple[str, str, List[str], _Event]] = _dc_field(default_factory=list)
    moves: List[Tuple[str, str, str, str]] = _dc_field(default_factory=list)
    renamed: List[Tuple[str, str, List[str], str, str, str]] = _dc_field(default_factory=list)


@dataclass(slots=True)
class OtherReading:
    """The detector's one object, `run._sl_idx.other`, set by the engine's
    run whose denial is filed (`CanadaTaxRules.compute_gains`: not an
    account's own pass of several the pass across accounts pools, nor a
    registered account's own book). `runs`, `kept_idx`: the call series'
    runs and the call purchases by the class of the shares their contracts
    deliver, read as kept, found once; `idle`: no series open through an
    event, no call under a root renamed away and no move of calls between
    your accounts in the books, so every loss returns at once; `pas` and
    `by_sale`: the pass the findings are of and each sale's (by its
    disposition group: None, nothing to say), replaced by each new pass;
    `failed`: the fault that left the check off; `sizes`, `factors`: each
    call text's contract size and each underlying's lineage factor to a
    loss from a trade date, found once in the run (they repeat for every
    loss the series' rows are read for)."""
    runs: Optional[_CallRuns] = None
    kept_idx: Optional[Dict[str, _DatedRows]] = None
    idle: Optional[bool] = None
    pas: Any = None
    by_sale: Dict[int, Optional[_Finding]] = _dc_field(default_factory=dict)
    findings: List[_Finding] = _dc_field(default_factory=list)
    failed: str = ''
    said: Set[Any] = _dc_field(default_factory=set)
    sizes: Dict[Tuple[str, float, str], float] = _dc_field(default_factory=dict)
    factors: Dict[Tuple[Any, ...], float] = _dc_field(default_factory=dict)

    def read(self, *, held: Optional[_SLHeld], pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> None:
        """The other reading of loss `rec` (`held`: the day-30 walk's, None
        for a loss with no trigger), called by the denial pass before it
        allocates, with the state the booked allocation starts from. Kept
        for the pass; nothing of the engine's changes."""
        if self.failed:
            return
        try:
            _collect(self, held=held, pas=pas, rec=rec, run=run)
        # Any fault of the second reading's own code, or of the base code it calls (taxjson's own error
        # classes derive from Exception): the check is left off and shape E says so (TJ-6246).
        except Exception as e:  # noqa: BLE001 — the second reading must never stop or change the books
            self.failed = _fault(e)
            self.findings.clear()

    def emit(self, run: _CanadaRun, gains: Iterable[Dict[str, Any]]) -> None:
        """After the solve: each finding of the converged pass whose sale is
        still a loss in the books (`gains`), one Warning each; where the
        check failed, shape E once and nothing else."""
        if not self.failed:
            try:
                losses = {g.get('tx_id', g.get('id')) for g in gains if g.get('gain', 0) < 0}
                texts = [_warning(f, self, run) for f in self.findings if f.tx.id in losses]
            except Exception as e:  # noqa: BLE001 — the second reading must never stop or change the books
                self.failed = _fault(e)
            else:
                for text in texts:
                    emit_line(text)
                return
        emit_line(f"{CALL_SERIES_HEAD}{CALL_SERIES_FAILED} ({self.failed}).\n  The books are the same as "
                  "without it. Please report it: docs/troubleshooting.md, \"Reporting a bug\".")


def _fault(e: BaseException) -> str:
    """Shape E's words for fault `e`: its class, then its message on one
    line, whitespace collapsed, in double quotes, at most FAULT_CHARS
    characters in all. A message of several lines, or one that starts like
    a marked line, never reads as a line of its own in a .diag; quoted,
    with no backtick, no line it names reads as one the run suggests
    (lib/ticker_map_suggest `from_diag` skips a quoted span; TJ-6246)."""
    head = f"{type(e).__name__}: "
    msg = " ".join(str(e).split()).translate(_FAULT_SAFE)
    return f'{head}"{msg[:max(0, FAULT_CHARS - len(head) - 2)]}"'


# --- The series and their runs (CA-SL-08) ---------------------------------


def _sl_call_runs(st: OtherReading, run: _CanadaRun) -> _CallRuns:
    """The call series' kept runs (`_CallRuns`), found once per run on first
    use; a book with no share event pays one look at its SPLIT rows. The
    events are the timeline's the count reads (an elected exchange is no
    event of the old shares), each on its sort date; a series' rows are
    every account's, a taxable account's written ones too."""
    if st.runs is not None:
        return st.runs
    out = st.runs = _CallRuns()
    rows = ([x for x in run.all_txs if not is_share_exchange(x)]
            if any(is_share_exchange(x) for x in run.all_txs) else run.all_txs)
    # One event per day, symbol and target: the copies of it (an account's
    # own row of a merger, TJ-6030) give its date, the first its ratio.
    seen: Dict[Tuple[str, str, str], Tuple[str, str, str, float, str]] = {}
    for x in rows:
        if x.action == 'SPLIT' and not is_option_symbol(x.symbol):
            e = (run.get_sort_date(x), x.symbol, normalize_symbol_new(x.symbol, x.symbol_new),
                 float(x.quantity or 0.0) or 1.0, str(x.date or ''))
            seen.setdefault(e[:3], e)
    events = sorted(seen.values())
    if not events:
        return out
    cls_root = class_root_aliases(t.symbol for t in run.all_txs)
    own: Dict[str, Set[str]] = {}          # an option's own SPLIT rows' dates
    away: Dict[str, List[str]] = {}        # ... those that renamed it away
    for x in run.all_txs:
        if x.action == 'SPLIT' and is_option_symbol(x.symbol):
            own.setdefault(x.symbol, set()).add(run.get_sort_date(x))
            if normalize_symbol_new(x.symbol, x.symbol_new):
                away.setdefault(x.symbol, []).append(run.get_sort_date(x))
    series = out.rows
    for t in run.all_txs:
        if t.action not in _CALL_POSITION_ACTIONS or parse_option_right(t.symbol) != 'C':
            continue
        gone = [d for d in away.get(t.symbol, ()) if not _sl_before(t, d, run=run)]
        if gone:
            out.series[t.id] = f"{t.symbol}@{max(gone)}"
        series.setdefault(out.series.get(t.id) or _ca_opt_root(run, t.symbol), []).append(t)
    for srows in series.values():      # by trade date, a day's opening balance first
        srows.sort(key=lambda t: (str(t.date or ''), t.action != 'OPENING_BALANCE', run.get_sort_date(t)))
        _sl_series_runs(srows, events, own, cls_root, out, run=run)
    _sl_cross_accounts(out, run=run)
    return out


def _sl_cross_accounts(out: _CallRuns, *, run: _CanadaRun) -> None:
    """`_CallRuns.cross`: for each account that trades two texts of a series
    (a symbol and those an own SPLIT row of another account renamed it to)
    with no SPLIT row of its own, each of its rows' change of its bought
    contracts over the series, as the account's own position decides for one
    text (CA-OPT-12): a purchase covers its written contracts first, a sale
    past its bought ones writes, an opening balance is a position of its own,
    never netted; in the row's contracts. An account with a move or an
    assignment row of the series keeps its rows' own pools."""
    own = {(x.account, x.symbol) for x in run.all_txs if x.action == 'SPLIT' and is_option_symbol(x.symbol)}
    for srows in out.rows.values():
        texts = {t.symbol for t in srows}
        if len(texts) < 2:
            continue
        by_acct: Dict[Optional[str], List[TaxTransaction]] = {}
        for t in srows:
            by_acct.setdefault(t.account, []).append(t)
        for acct, rows in sorted(by_acct.items(), key=str):
            if (len({t.symbol for t in rows}) < 2 or any((acct, x) in own for x in texts)
                    or any(t.action in ('TRANSFER', 'ASSIGN') for t in rows)):
                continue
            long = short = 0.0
            for t in sorted(rows, key=lambda t: _ca_ev_key(run, t)):
                q = _sl_end_contracts(t, t.quantity, run=run)
                if t.action == 'OPENING_BALANCE' or is_opening_row(t):
                    d = max(q, 0.0)
                    short, long = short - min(q, 0.0), long + d
                elif q > 0:
                    d = q - min(q, short)
                    short, long = short - (q - d), long + d
                else:
                    d = -min(-q, long)
                    long, short = long + d, short - q + d
                out.cross[t.id] = d / _sl_end_contracts(t, 1.0, run=run)


def _sl_series_runs(pending: List[TaxTransaction], events: List[Tuple[str, str, str, float, str]],
                    own: Dict[str, Set[str]], cls_root: Dict[str, str], out: _CallRuns, *,
                    run: _CanadaRun) -> None:
    """One series' rows (every account's, by trade date) cut into kept runs
    (`_CallRuns`). At each event of the shares a run's first row delivers,
    after that row: the run goes on when some account's contracts of it from
    the rows there before the event's date (`_sl_before`, in its last terms)
    are not zero and it has not expired, or its own SPLIT row restates it
    that day (one dated after it, before the next event, is the same
    restatement); else its rows are closed business and the first row after
    the event starts another run. Where a run's first row names a ticker the
    books renamed away before it, the rows whose own text names it are
    flagged, never sized here (shape C reads them); the rest are read as any
    series."""
    syms = {t.symbol for t in pending}
    while pending:
        first = pending[0]
        und = _sl_call_und(cls_root, first.symbol)
        if und is None:
            return
        day = str(first.date or run.get_sort_date(first))
        moved = [(td, new, d) for d, sym, new, _r, td in events
                 if sym == und and new and not _sl_before(first, d, run=run)]
        if moved:
            td, new, on = max(moved)
            gone = [t for t in pending if _sl_call_und(cls_root, t.symbol) == und]
            out.flagged.update((t.id, (und, new, td)) for t in gone)
            out.flagged_on.update((t.id, on) for t in gone)
            out.flagged_rows.extend(gone)
            out.anchor.update((t.id, first) for t in gone)
            pending = [t for t in pending if _sl_call_und(cls_root, t.symbol) != und]
            continue
        kept: List[_Event] = []
        rest: List[TaxTransaction] = []
        evs = _sl_share_events(events, und, day, _sl_before(first, day, run=run))
        for i, (when, before, after, ratio) in enumerate(evs):
            pre = [t for t in pending if _sl_before(t, when, run=run)]
            if not pre:
                continue
            if any(when in own.get(s, ()) for s in syms) or _sl_open_on(pre, when, run=run):
                # Restated: its own SPLIT row that day or after it, before the next event.
                nxt = evs[i + 1][0] if i + 1 < len(evs) else '9999'
                kept.append((when, before, after, ratio,
                             any(when <= d < nxt for s in syms for d in own.get(s, ()))))
                continue
            rest = [t for t in pending if not _sl_before(t, when, run=run)]
            pending = pre
            break
        out.kept[first.id] = kept
        out.anchor.update((t.id, first) for t in pending)
        pending = rest


def _sl_share_events(events: List[Tuple[str, str, str, float, str]], und: str, day: str,
                     inclusive: bool) -> List[Tuple[str, str, str, float]]:
    """The events of `und`'s shares after `day` (on it too when `inclusive`),
    along their lineage as `SplitTimeline` follows it (an event applies when
    it names the shares' symbol then; one day's chain whatever its order):
    (sort date, the symbol before, after, the day's ratio)."""
    out: List[Tuple[str, str, str, float]] = []
    sym = und
    by_day: Dict[str, List[Tuple[str, str, float]]] = {}
    for d, s, new, r, _td in events:
        if d > day or (d == day and inclusive):
            by_day.setdefault(d, []).append((s, new, r))
    for d in sorted(by_day):
        todo, before, ratio = list(by_day[d]), sym, 1.0
        while True:
            hit = next((e for e in todo if e[0] == sym), None)
            if hit is None:
                break
            todo.remove(hit)
            ratio *= hit[2]
            if hit[1]:
                sym = hit[1]
        if todo != by_day[d]:
            out.append((d, before, sym, ratio))
    return out


def _sl_open_on(rows: List[TaxTransaction], when: str, *, run: _CanadaRun) -> bool:
    """Whether some account has a call series open on date `when`, from its
    rows that pre-exist it (`rows`): its contracts there, bought or written,
    in the series' last terms, not zero, and the contract not expired before
    `when`."""
    if not rows:
        return False
    pos: Dict[Any, float] = {}
    for t in rows:
        if (parse_option_expiry(t.symbol) or '9999') < when:
            continue
        pos[t.account] = pos.get(t.account, 0.0) + _sl_end_contracts(t, t.quantity, run=run)
    return any(abs(v) > pool_qty_eps(rows[0].symbol) for v in pos.values())


def _sl_before(t: TaxTransaction, d: str, *, run: _CanadaRun) -> bool:
    """Whether call row `t`'s position is there before date `d`, read by its
    trade date (a settle-lagged row traded before `d` is, one traded on it
    is not): an OPENING_BALANCE from its own date, on `d` too unless a SPLIT
    on `d` created its symbol (`denial._sl_pre_exists`), never before it."""
    if t.action == 'OPENING_BALANCE' and t.date == d:
        return _sl_pre_exists(t, d, run=run)
    return bool(t.date and t.date < d)


def _sl_end_contracts(t: TaxTransaction, q: float, *, run: _CanadaRun) -> float:
    """`q` contracts of `t`'s series in its lineage's last series' terms: a
    series and the series a SPLIT row of its own replaced it with are one
    contract (`end_factor`: one C10 contract is two C5 ones, TJ-0716)."""
    d = run.get_sort_date(t)
    tl = run._sl_idx.exchange_identity or run.split_timeline
    return q * tl.end_factor(t.symbol, d, inclusive=_sl_pre_exists(t, d, run=run))


def _sl_kept_since(t: TaxTransaction, runs: _CallRuns, *, run: _CanadaRun) -> List[_Event]:
    """The events of its shares that call row `t`'s series was kept through
    between its run's first row and `t` (those `t` is not there before,
    `_sl_before`); none for a row of no run or before the run's first
    event."""
    first = runs.anchor.get(t.id)
    if first is None:
        return []
    return [e for e in runs.kept.get(first.id, ()) if not _sl_before(t, e[0], run=run)]


def _sl_series(runs: _CallRuns, run: _CanadaRun, t: TaxTransaction) -> str:
    """Call row `t`'s series: its lineage's root, or for a row under a text
    its own SPLIT row renamed away before it, that text and date."""
    return runs.series.get(t.id) or _ca_opt_root(run, t.symbol)


def _sl_key(runs: _CallRuns, run: _CanadaRun, t: TaxTransaction) -> Tuple[str, Any, str]:
    """A call row's key in the other reading's day-30 count: per holder and
    series (CA-SL-08)."""
    return ('call', _sl_holder(run, t), _sl_series(runs, run, t))


def _sl_call_shares(t: TaxTransaction, cls_root: Dict[str, str], runs: _CallRuns, *, run: _CanadaRun
                    ) -> Tuple[Optional[str], Any]:
    """The shares call row `t`'s contracts deliver, as the symbol and trade
    date the identity test and the kept index read: its run's first row's
    where its series was kept through an event of them since (a row under the
    old root after a merger is a call on the renamed shares), else its own
    underlying on its own date."""
    first = runs.anchor.get(t.id)
    if first is not None and _sl_kept_since(t, runs, run=run):
        return _sl_call_und(cls_root, first.symbol), first.date
    return _sl_call_und(cls_root, t.symbol), t.date


# --- A row's size and the loss's calls, read as kept ------------------------


def _quiet_size(t: TaxTransaction, st: Optional[OtherReading] = None) -> float:
    """`lib/contract_size.option_contract_size(t)` without its once-per-root
    note that the size is assumed: the other reading sizes rows the booked
    count may not, and its notes are the run's own. A test pins the two
    equal. With `st`, found once a text, size and basis in the run (the
    ticker.map's MULT lines are the run's)."""
    m = float(getattr(t, 'multiplier', 0.0) or 0.0)
    key = (str(t.symbol or ''), m, str(getattr(t, 'contract_size_basis', '') or ''))
    if st is not None and key in st.sizes:
        return st.sizes[key]
    sym = key[0]
    if _FUTURES_PREFIX_RE.match(sym):
        size = 1.0
    else:
        # (asked here: lib/markets reads the project's settings, and importing
        # the engine loads no project module, TJ-4069)
        from taxjson.lib import markets
        ovr = markets.option_contract_size(sym, parse_option_underlying(sym) or '')
        size = (float(ovr) if ovr else m if m > 0 and key[2] != 'assumed'
                else m if m > 0 else OPTION_CONTRACT_SHARES)
    if st is not None:
        st.sizes[key] = size
    return size


def _sl_kept_units(t: TaxTransaction, q: float, *, st: OtherReading, pas: _SLPass, rec: _SLLoss,
                   run: _CanadaRun) -> float:
    """`q` contracts of call row `t` read as kept, in the loss's units: a row
    of a series kept through an event of its shares since its run's first row
    delivers what that first row's contracts do (its size, the shares'
    lineage from its trade date, in `t`'s own terms: `_sl_end_contracts`); a
    row of a run with no event the booked size (`denial._call_factor`); any
    other row of a run its own size from its own trade date."""
    tl = run._sl_idx.exchange_identity or run.split_timeline
    runs = _sl_call_runs(st, run)
    first = runs.anchor.get(t.id)
    if first is None or not runs.kept.get(first.id):
        return q * _quiet_size(t, st) * _call_factor(t, tl, pas=pas, rec=rec, run=run)
    if _sl_kept_since(t, runs, run=run):
        return (q * _quiet_size(first, st) * _sl_trade_factor(first, tl, st=st, pas=pas, rec=rec, run=run)
                * _sl_end_contracts(t, 1.0, run=run) / _sl_end_contracts(first, 1.0, run=run))
    return q * _quiet_size(t, st) * _sl_trade_factor(t, tl, st=st, pas=pas, rec=rec, run=run)


def _sl_trade_factor(t: TaxTransaction, timeline: SplitTimeline, *, st: OtherReading, pas: _SLPass, rec: _SLLoss,
                     run: _CanadaRun) -> float:
    """The underlying's split lineage from call row `t` to the loss, from its
    trade date, as a kept run reads its rows (`_sl_before`); found once in the
    run for each underlying, date and loss (`OtherReading.factors`)."""
    d = str(t.date or run.get_sort_date(t))
    _und = _sl_call_und(pas._cls_root, t.symbol)
    assert _und is not None, "a call row's underlying parses (_SLIndexes.build_calls)"
    inclusive = _sl_before(t, d, run=run)
    key = (id(timeline), _und, d, inclusive, rec.tx.symbol, rec.loss_sort, rec.loss_pre)
    if key not in st.factors:
        st.factors[key] = timeline.lineage_factor(_und, d, rec.tx.symbol, rec.loss_sort,
                                                  from_inclusive=inclusive, ref_inclusive=rec.loss_pre)
    return st.factors[key]


def _sl_kept_index(st: OtherReading, pas: _SLPass, run: _CanadaRun) -> Dict[str, _DatedRows]:
    """The long-call purchases on each class, as `_SLIndexes.build_calls`
    finds them, by the class of the shares their contracts deliver read as
    kept (`_sl_call_shares`), found once."""
    if st.kept_idx is None:
        runs = _sl_call_runs(st, run)
        of: Dict[str, List[TaxTransaction]] = {}
        for t in run.all_txs:
            if (t.action != 'BUYSELL' or t.quantity <= 0 or not_a_purchase(t)
                    or parse_option_right(t.symbol) != 'C'):
                continue
            und, day = _sl_call_shares(t, pas._cls_root, runs, run=run)
            if und and not _FUTURES_PREFIX_RE.match(und):
                of.setdefault(run.split_timeline.class_at(und, day), []).append(t)
        st.kept_idx = {c: _DatedRows(r, run.get_sort_date) for c, r in of.items()}
    return st.kept_idx


def _sl_kept_opening(t: TaxTransaction, runs: _CallRuns, *, pas: _SLPass) -> float:
    """What call row `t` opens read as kept: its own pool's, or for a row of
    an account that trades two texts of its series with no SPLIT row of its
    own (`_CallRuns.cross`) no more than it opens over the series."""
    d = runs.cross.get(t.id)
    o = _sl_opening_qty(pas, t)
    return o if d is None else min(o, max(0.0, d))


def _sl_kept_triggers(st: OtherReading, *, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> List[TaxTransaction]:
    """The long calls the loss's window holds on its shares read as kept, a
    buy-to-close never: a row of a series kept through an event of its shares
    since its run's first row is on the shares that row's contracts deliver;
    a flagged row is no call on the shares its old root became."""
    runs = _sl_call_runs(st, run)
    rows = _sl_kept_index(st, pas, run).get(rec.loss_alias)
    out = []
    for t in (rows.within(rec.loss_date.toordinal(), 30) if rows is not None else ()):
        if t.id == rec.tx.id or _sl_kept_opening(t, runs, pas=pas) <= float(_MICRO):
            continue          # a buy-to-close acquires nothing
        _mv = runs.flagged.get(t.id)
        _und, _day = _sl_call_shares(t, pas._cls_root, runs, run=run)
        assert _und is not None, "a call row's underlying parses (_SLIndexes.build_calls)"
        if rec.same(_und, _day, None) and not (_mv and rec.same(_mv[0], _mv[2], None)):
            out.append(t)
    return out


def _sl_calls_at_end(of: List[TaxTransaction], *, st: OtherReading, pas: _SLPass, rec: _SLLoss,
                     run: _CanadaRun) -> Tuple[Dict[Any, float], Dict[Any, List[TaxTransaction]]]:
    """Per holder and series of the calls `of` read as kept: the units still
    held at the end of day 30, in the loss's units, each row at its run's
    size (`_sl_kept_units`), and the rows read. A call that expires by day 30
    is not held at its end. A flagged row is no call on the renamed shares,
    but what it wrote or sold nets its account's other contracts of the
    series. An account trading two texts with no SPLIT row of its own holds
    no more than it holds over the series (`_CallRuns.cross`)."""
    runs = _sl_call_runs(st, run)
    keys = {_sl_series(runs, run, t) for t in of}
    roots = {_ca_opt_root(run, t.symbol) for t in of}
    walk = sorted({sym for r in roots for sym in run._opt_lineage.get(r, (r,))})
    _expired = {sym for sym in walk if (parse_option_expiry(sym) or '9999') <= rec.end_window_date}
    units: Dict[Any, float] = {}
    read: Dict[Any, List[TaxTransaction]] = {}
    text_u: Dict[Any, List[float]] = {}     # an account trading two texts with no SPLIT row of its own
    own_u: Dict[Any, List[float]] = {}      # an account with a flagged row: its units, contracts, the flagged ones
    for t in (t for sym in walk for t in pas._sl_bal_sym.get(sym, ())
              if t.symbol not in _expired and run.get_sort_date(t) <= rec.end_window_date):
        if _sl_series(runs, run, t) not in keys:
            continue
        moved = runs.flagged.get(t.id)
        k = _sl_key(runs, run, t)
        if moved is not None and rec.same(moved[0], moved[2], None):
            if t.id not in runs.cross:
                own_u.setdefault((k, t.account), [0.0, 0.0, 0.0])[2] += _sl_end_contracts(t, t.quantity, run=run)
            continue
        u = _sl_kept_units(t, t.quantity, st=st, pas=pas, rec=rec, run=run)
        n = _sl_end_contracts(t, t.quantity, run=run)
        read.setdefault(k, []).append(t)
        e = (text_u.setdefault((k, t.account), [0.0, 0.0, 0.0, 0.0]) if t.id in runs.cross
             else own_u.setdefault((k, t.account), [0.0, 0.0, 0.0]) if runs.flagged else None)
        if t.id not in runs.cross:
            units[k] = units.get(k, 0.0) + u
        if e is not None:
            e[0] += u
            e[1] += n
    for (k, _a), (u, n, g) in sorted(own_u.items(), key=str):
        # A flagged row is never sized, but what it wrote or sold nets the
        # account's other contracts of the series, and they close what it
        # bought first.
        m = max(0.0, n + g) if g < 0 < n else min(0.0, n + g) if n < 0 < g else n
        if m != n:
            units[k] += u * (m - n) / n
    for t in (t for s in sorted(keys) for t in runs.rows.get(s, ()) if t.id in runs.cross
              and (parse_option_expiry(t.symbol) or '9999') > rec.end_window_date
              and run.get_sort_date(t) <= rec.end_window_date):
        moved = runs.flagged.get(t.id)
        if moved is None or not rec.same(moved[0], moved[2], None):
            text_u.setdefault((_sl_key(runs, run, t), t.account), [0.0, 0.0, 0.0, 0.0])[2] += _sl_kept_units(
                t, runs.cross[t.id], st=st, pas=pas, rec=rec, run=run)
    for (k, _a), (u, _n, lu, _ln) in sorted(text_u.items(), key=str):
        units[k] = units.get(k, 0.0) + min(u, lu)
    return units, read


def _sl_calls_moved(held: Dict[Any, float], rows: Dict[Any, List[TaxTransaction]], kept: List[TaxTransaction],
                    *, st: OtherReading, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> List[str]:
    """A call moved between two of your accounts in the window (an own move's
    balance-only TRANSFER legs, `_own_move_held`) carries its contracts as
    shares are carried: those bought in the window still count where they
    are held at day 30, for the holder that bought them, older ones never, a
    sale or a move taking the older first (CA-SL-08, backlog TJ-6298). Per
    series of the count's `rows`, each row at its run's size, the calls read
    as kept (`kept`): `held`, per holder and series, replaced where such a
    move lies in the window. Returns the series whose units it changed."""
    series: Dict[str, List[TaxTransaction]] = {}
    for k, ts in rows.items():
        series.setdefault(k[2], []).extend(ts)
    runs = _sl_call_runs(st, run)

    def units(t: TaxTransaction, q: float) -> float:
        return _sl_kept_units(t, q, st=st, pas=pas, rec=rec, run=run)
    eps = pool_qty_eps(rec.tx.symbol)
    changed = []
    for s, ts in series.items():
        ts.sort(key=lambda t: pas._sl_book_pos.get(id(t), 0))
        moved = _own_move_held(rec.loss_date, rec.end_window_date, [(t, units(t, t.quantity)) for t in ts],
                               [t for t in kept if _sl_series(runs, run, t) == s], set(),
                               lambda t: False, units, pas=pas, run=run, outside=False)
        for h, n in (moved[0] if moved is not None else {}).items():
            v = max(0.0, n - rec._grp_claim.get(('call', h, s), 0.0))
            if abs(v - held.get(('call', h, s), 0.0)) > eps and s not in changed:
                changed.append(s)
            held[('call', h, s)] = v
    return changed


# --- The compare ------------------------------------------------------------


def _takes(ordered: List[TaxTransaction], sold: float, held_h: Dict[Any, float], total: float,
           per: Callable[[TaxTransaction], Tuple[float, Any]],
           avail: Callable[[TaxTransaction], Tuple[float, float]], *, zero: float
           ) -> List[Tuple[TaxTransaction, float]]:
    """The allocation loop of `denial._sl_sale_alloc` over triggers already in
    its order, as a pure function: the least of `sold` and `total` (the
    units held at day 30) denied over `ordered`, each take capped at what
    the trigger has left (`avail`: its native units left and opened), at its
    holder's units held at day 30 (`held_h`, by the key `per` gives with its
    units per native unit), the refusals and the rest as there (`zero`: the
    pool's own). A test pins it against that function on the booked
    state."""
    rem = min(sold, total)
    cap = dict(held_h)
    noise = min(zero, qty_noise(rem))
    out = []
    for trg in ordered:
        u, h = per(trg)
        left, opened = avail(trg)
        bounds = ((rem, noise), (u * left, min(zero, qty_noise(u * opened))),
                  (cap.get(h, 0.0), min(zero, qty_noise(held_h.get(h, 0.0)))))
        take = min(b for b, _n in bounds)
        if any(take == b and b > n for b, n in bounds):
            out.append((trg, take))
            cap[h] -= take
            rem -= take
        if rem <= noise:
            break
    if out and 0 < rem <= zero:
        out[-1] = (out[-1][0], out[-1][1] + rem)
    return out


def _base_call_rows(*, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> Dict[Any, List[TaxTransaction]]:
    """The booked day-30 walk's call rows, per holder and lineage (as
    `denial._sl_window_walk` reads them): for the lines a row of either
    reading explains."""
    roots = {_ca_opt_root(run, sym) for sym in rec._call_syms}
    walk = sorted({sym for r in roots for sym in run._opt_lineage.get(r, (r,))})
    out: Dict[Any, List[TaxTransaction]] = {}
    for sym in walk:
        if (parse_option_expiry(sym) or '9999') <= rec.end_window_date:
            continue
        for t in pas._sl_bal_sym.get(sym, ()):
            if run.get_sort_date(t) <= rec.end_window_date:
                out.setdefault(('call', _sl_holder(run, t), _ca_opt_root(run, t.symbol)), []).append(t)
    return out


def _kept_reading(held_h: Dict[Any, float], rows: Dict[Any, List[TaxTransaction]], kt: List[TaxTransaction], *,
                  st: OtherReading, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> Tuple[Any, ...]:
    """The other reading of a loss whose booked count is `held_h` (`rows`, its
    walk's call rows), its calls read as kept (`kt`), a move of your own
    carried (`_sl_calls_moved`): each holder's units, the share pools' as
    booked; the booked call triggers' units a contract and keys read so
    (none for one no call read so); a call only read so that backs units;
    the events a row of either reading was kept through; the series a move
    changed."""
    runs = _sl_call_runs(st, run)
    acq: Dict[Any, float] = {}
    for t in kt:
        k = _sl_key(runs, run, t)
        acq[k] = acq.get(k, 0.0) + _sl_kept_units(t, _sl_kept_opening(t, runs, pas=pas), st=st, pas=pas,
                                                  rec=rec, run=run)
    end, kept_rows = _sl_calls_at_end(kt, st=st, pas=pas, rec=rec, run=run) if kt else ({}, {})
    alt_h = {k: n for k, n in held_h.items() if k[:1] != ('call',)}
    alt_h.update((k, max(0.0, min(a, end.get(k, 0.0)) - rec._grp_claim.get(k, 0.0))) for k, a in acq.items())
    moved = _sl_calls_moved(alt_h, kept_rows, kt, st=st, pas=pas, rec=rec, run=run)
    ids = {t.id for t in kt}
    per = {t.id: ((_sl_kept_units(t, 1.0, st=st, pas=pas, rec=rec, run=run), _sl_key(runs, run, t))
                  if t.id in ids else (0.0, ('call', _sl_holder(run, t), _ca_opt_root(run, t.symbol))))
           for t in rec.call_triggers}
    eps = pool_qty_eps(rec.tx.symbol)
    extra = next((t for t in kt if t.id not in rec._call_ids and alt_h.get(_sl_key(runs, run, t), 0.0) > eps), None)
    read = {t.id: t for ts in (*rows.values(), *kept_rows.values()) for t in ts}
    events: Dict[Tuple[str, str], Tuple[TaxTransaction, _Event]] = {}
    for t in sorted(read.values(), key=lambda t: (t.action != 'BUYSELL', t.quantity < 0)):
        if t.action in ('BUYSELL', 'TRANSFER') and t.quantity:
            for e in _sl_kept_since(t, runs, run=run):
                if e[1] != e[2] or not split_ratios_close(e[3], 1.0):
                    events.setdefault((_sl_series(runs, run, t), e[0]), (t, e))
    moves = _call_moves(moved, kept_rows, runs, rec=rec, run=run)
    return alt_h, per, extra, _named_events(events, runs, run=run), moves


def _named_events(events: Dict[Tuple[str, str], Tuple[TaxTransaction, _Event]], runs: _CallRuns, *,
                  run: _CanadaRun) -> List[Tuple[str, str, List[str], _Event]]:
    """Each (series, event) a row was kept through: the series, its text
    open on the event's date (its run's first row's), the accounts whose
    rows had it open then, the event."""
    out = []
    for (s, _when), (t, e) in events.items():
        first = runs.anchor.get(t.id, t)
        pos: Dict[str, float] = {}
        for x in runs.rows.get(s, ()):
            if _sl_before(x, e[0], run=run) and (parse_option_expiry(x.symbol) or '9999') >= e[0]:
                pos[str(x.account)] = pos.get(str(x.account), 0.0) + _sl_end_contracts(x, x.quantity, run=run)
        accts = sorted(a for a, v in pos.items() if abs(v) > pool_qty_eps(t.symbol)) or [str(t.account)]
        out.append((s, first.symbol, accts, e))
    return out


def _call_moves(changed: List[str], rows: Dict[Any, List[TaxTransaction]], runs: _CallRuns, *, rec: _SLLoss,
                run: _CanadaRun) -> List[Tuple[str, str, str, str]]:
    """The moves of calls between your accounts in the loss's window of the
    series whose units a move changed: (symbol, from, to, date), the out leg
    paired with an in leg of the symbol, the closest date."""
    start = (rec.loss_date - timedelta(days=30)).strftime('%Y-%m-%d')
    legs = [t for ts in rows.values() for t in ts
            if t.action == 'TRANSFER' and getattr(t, 'type', '') == OWN_MOVE_TYPE
            and _sl_series(runs, run, t) in changed and start <= run.get_sort_date(t) <= rec.end_window_date]
    out = []
    for o in sorted((t for t in legs if t.quantity < 0), key=run.get_sort_date):
        ins = [i for i in legs if i.quantity > 0 and i.symbol == o.symbol and i.account != o.account]
        if ins:
            i = min(ins, key=lambda i: (abs(_ordinal(run.get_sort_date(i)) - _ordinal(run.get_sort_date(o))),
                                        run.get_sort_date(i)))
            out.append((o.symbol, str(o.account), str(i.account), str(o.date)))
    return out


def _ordinal(d: str) -> int:
    from datetime import date
    return date.fromisoformat(d[:10]).toordinal()


def _renamed_calls(st: OtherReading, *, pas: _SLPass, rec: _SLLoss, run: _CanadaRun
                   ) -> Tuple[float, List[Tuple[str, str, List[str], str, str, str]]]:
    """Shape C: the calls bought in the loss's window under a root that names
    a ticker the books renamed away before them, the old ticker at the rename
    the loss's shares (`_CallRuns.flagged`), which neither reading counts.
    Read as the same contracts under the broker's old text, each holder and
    text adds the least of the contracts those rows open in the window and
    the contracts of that text it holds at the end of day 30, at the row's
    size through the rename: the units they add, and the rows named (text,
    account, dates, old, new, the rename's date)."""
    runs = _sl_call_runs(st, run)
    if not runs.flagged_rows:
        return 0.0, []
    start = (rec.loss_date - timedelta(days=30)).strftime('%Y-%m-%d')
    tl = run._sl_idx.exchange_identity or run.split_timeline
    opened: Dict[Tuple[Any, str], List[Any]] = {}
    for t in runs.flagged_rows:
        if (t.action != 'BUYSELL' or t.quantity <= 0 or not_a_purchase(t) or t.id in rec._call_ids
                or not start <= run.get_sort_date(t) <= rec.end_window_date
                or (parse_option_expiry(t.symbol) or '9999') <= rec.end_window_date):
            continue
        old, _new, td = runs.flagged[t.id]
        q = _sl_opening_qty(pas, t)
        if q > float(_MICRO) and rec.same(old, td, None):
            e = opened.setdefault((_sl_holder(run, t), t.symbol), [0.0, t, []])
            e[0] += q
            e[2].append(str(t.date))
    if not opened:
        return 0.0, []
    _sl_class_balances(pas, run, rec.loss_alias)        # the pass's balance rows, as the walk builds them
    add = 0.0
    named = []
    for (h, sym), (q, t, dates) in sorted(opened.items(), key=str):
        old, new, td = runs.flagged[t.id]
        end = sum(x.quantity for x in pas._sl_bal_sym.get(sym, ())
                  if _sl_holder(run, x) == h and run.get_sort_date(x) <= rec.end_window_date)
        factor = tl.lineage_factor(old, runs.flagged_on[t.id], rec.tx.symbol, rec.loss_sort,
                                   from_inclusive=True, ref_inclusive=rec.loss_pre)
        n = min(q, max(0.0, end)) * (_quiet_size(t, st) * factor)
        if n > 0:
            add += n
            named.append((sym, str(t.account), dates, old, new, td))
    return add, named


def _idle(st: OtherReading, run: _CanadaRun) -> bool:
    """Nothing to read another way in the books: no call series open through
    an event, no call under a root renamed away, no move of calls between
    your accounts."""
    runs = _sl_call_runs(st, run)
    return (not any(runs.kept.values()) and not runs.flagged_rows
            and not any(t.action == 'TRANSFER' and getattr(t, 'type', '') == OWN_MOVE_TYPE
                        and parse_option_right(t.symbol) == 'C' for t in run.all_txs))


def _collect(st: OtherReading, *, held: Optional[_SLHeld], pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> None:
    """One loss's part in its sale's finding (`OtherReading.read`): the
    sale's first fill reads it, a later fill adds its loss."""
    if st.pas is not pas:
        st.pas, st.by_sale, st.findings = pas, {}, []
    if rec.loss.get('direction', 'LONG') != 'LONG' or is_option_symbol(rec.tx.symbol):
        return
    if st.idle is None:
        st.idle = _idle(st, run)
    if st.idle:
        return
    if rec._gid in st.by_sale:
        f = st.by_sale[rec._gid]
        if f is not None:
            f.loss += rec.loss['loss_amount']
        return
    if rec.tx.id in run._ov_plan.row_of:
        # A filing position on the sale (CA-SL-18, every fill's): it books no denial whichever way the calls
        # are read, so the line settles it (TJ-6246).
        st.by_sale[rec._gid] = None
        return
    f = st.by_sale[rec._gid] = _finding(st, held=held, pas=pas, rec=rec, run=run)
    if f is not None:
        st.findings.append(f)


def _finding(st: OtherReading, *, held: Optional[_SLHeld], pas: _SLPass, rec: _SLLoss, run: _CanadaRun
             ) -> Optional[_Finding]:
    """The sale's finding, or None where both readings give every holder and
    replacement the same units and no call under a renamed root adds any."""
    kt = _sl_kept_triggers(st, pas=pas, rec=rec, run=run)
    sold = pas._grp_units.get(rec._gid, rec.loss['qty'])
    eps = pool_qty_eps(rec.tx.symbol)
    f = _Finding(tx=rec.tx, sold=sold, loss=rec.loss['loss_amount'], booked=0.0, other=0.0)
    if held is not None and min(sold, held.held_substituted) > pool_qty_eps(rec.tx.symbol, sold):
        f.booked = min(sold, held.held_substituted)       # (the denial's formula, `denial._sl_fill_denied`)
    differs = False
    if held is None and kt:
        _sl_class_balances(pas, run, rec.loss_alias)        # the pass's balance rows, as the walk builds them
        alt_h, _per, _extra, f.events, f.moves = _kept_reading({}, {}, kt, st=st, pas=pas, rec=rec, run=run)
        f.other = min(sold, sum(alt_h.values()))
        differs = f.other > eps
    elif held is not None and (kt or rec.call_triggers):
        rows = _base_call_rows(pas=pas, rec=rec, run=run) if rec.call_triggers else {}
        alt_h, per, extra, f.events, f.moves = _kept_reading(held._held_h, rows, kt, st=st, pas=pas,
                                                             rec=rec, run=run)
        differs = _compare(f, held, alt_h, per, extra, pas=pas, rec=rec, run=run)
    if not differs or not (f.events or f.moves):
        f.events, f.moves, f.other = [], [], f.booked     # (nothing said of it: no row explains it)
    upto, f.renamed = _renamed_calls(st, pas=pas, rec=rec, run=run)
    upto = min(sold, f.other + upto)
    if f.renamed and upto - f.other > eps and abs(upto - f.booked) > eps:   # (not where it is the booked units)
        f.upto = upto      # (provisional: owner question, TJ-6332)
    else:
        f.renamed = []
    return f if f.events or f.moves or f.upto is not None else None


def _compare(f: _Finding, held: _SLHeld, alt_h: Dict[Any, float], per: Dict[Any, Tuple[float, Any]],
             extra: Optional[TaxTransaction], *, pas: _SLPass, rec: _SLLoss, run: _CanadaRun) -> bool:
    """The booked allocation (`denial._sl_sale_alloc`, with the engine's own
    arguments) against the other reading's (`_takes`, from the same order and
    state): whether the units denied, a registered or affiliated holder's
    part, or a taxable replacement's part differ (a call only the other
    reading counts changes none of them alone). Fills `f`'s figures and
    takes."""
    last = pas._disp_last.get(pas._disp_of.get(id(rec.tx), id(rec.tx)), rec.tx)
    pkey = _sl_pkey(run, pas._pos, last)
    got = rec._grp_state['alloc'] if 'alloc' in rec._grp_state else _sl_sale_alloc(
        held=held, loss_pkey=pkey, pas=pas, rec=rec, run=run)
    assert run._sl_idx.ordered is not None, "built by the first pass (_SLIndexes.build)"
    ordered = run._sl_idx.ordered[(rec._gid, _sl_pkey(run, pas._pos, rec.tx)[0], pkey[0])]

    def base_per(trg: TaxTransaction) -> Tuple[float, Any]:
        h, _hh, u = _sl_trigger_holder(trg, pas=pas, rec=rec, run=run)
        return per.get(trg.id, (u, h))
    alt = _takes(ordered, f.sold, alt_h, sum(alt_h.values()), base_per,
                 lambda t: (_sl_avail_native(t, pas=pas, rec=rec), _sl_opening_qty(pas, t)),
                 zero=pool_qty_eps(rec.tx.symbol, f.sold))
    eps = pool_qty_eps(rec.tx.symbol)
    denies = min(f.sold, held.held_substituted) > pool_qty_eps(rec.tx.symbol, f.sold)
    f.got = [(t, n, _sl_holder(run, t)[0] == 'other') for t, n in got] if denies else []
    f.alt = [(t, n, _sl_holder(run, t)[0] == 'other') for t, n in alt]
    f.booked = sum(n for _t, n, _o in f.got)
    f.other = min(f.sold, sum(alt_h.values()))
    # What the other reading's count holds that no booked trigger takes (a call
    # only it reads): its holders' units left, the most first, to the units it
    # denies (for the Warning's words only).
    left = dict(alt_h)
    for t, n in alt:
        k = base_per(t)[1]
        left[k] = left.get(k, 0.0) - n
    rest = f.other - sum(n for _t, n in alt)
    for k in sorted(left, key=lambda k: (-left[k], str(k))):
        n = min(rest, left[k])
        if n > eps:
            h = k[1] if k[0] == 'call' else k
            f.alt.append((None, n, h[0] == 'other', h[1] if h[0] == 'other' else ''))
            rest -= n

    def keyed(takes: List[Tuple[TaxTransaction, float]]) -> Dict[Any, float]:
        out: Dict[Any, float] = {}
        for t, n in takes:
            k = _sl_trigger_holder(t, pas=pas, rec=rec, run=run)[0]
            k = (k, t.id) if _sl_holder(run, t)[0] != 'other' else k
            out[k] = out.get(k, 0.0) + n
        return out
    a, b = keyed(got), keyed(alt)
    f.extra = extra
    # (a call only the other reading counts changes no figure: not said alone, TJ-6325)
    return (abs(f.booked - f.other) > eps
            or any(abs(a.get(i, 0.0) - b.get(i, 0.0)) > eps for i in set(a) | set(b)))


# --- The Warning --------------------------------------------------------------


def _amount(f: _Finding, units: float) -> str:
    """The denied amount of `units` of the sale: its loss x units / units
    sold (CA-SL-08)."""
    return fmt_money(abs(M.of(units) * f.loss / M.of(f.sold))) if f.sold else fmt_money(_ZERO)


def _first_line(f: _Finding, run: _CanadaRun) -> str:
    """The Warning's first line: the units denied as booked and read the other
    way (shapes A, A0, C, D), or the same units on another replacement (shape
    B), then the sale: the figures first, so a line the console cuts keeps
    them (TJ-6246)."""
    return f"{_loss_figures(f)}: {f.tx.symbol} loss of {f.tx.date} ({f.tx.account})."


def _loss_figures(f: _Finding) -> str:
    booked = (f"{f.booked:g} units denied ({_amount(f, f.booked)}) as booked" if f.booked
              else "0 units denied as booked")
    if f.upto is not None:
        return f"{booked}, up to {f.upto:g} ({_amount(f, f.upto)}) read the other way"
    eps = pool_qty_eps(f.tx.symbol)
    if abs(f.booked - f.other) > eps:
        return f"{booked}, {f.other:g} ({_amount(f, f.other)}) read the other way"
    either = f"{f.booked:g} units denied ({_amount(f, f.booked)}) either way, "
    p0 = sum(x[1] for x in f.got if x[2])
    p1 = sum(x[1] for x in f.alt if x[2])
    if abs(p0 - p1) > eps:
        return f"{either}lost for good {_amount(f, p0)} as booked, {_amount(f, p1)} read the other way"
    # Another replacement takes them: the one that gives up the most units, the one that takes the most.
    moved: Dict[Tuple[str, str, str, str], float] = {}
    for sign, takes in ((1.0, f.got), (-1.0, f.alt)):
        for t, n, o, *acct in takes:
            k = (('perm', str(t.account if t is not None else acct[0]), '', '') if o
                 else ('cost', t.symbol, str(t.account), str(t.date)) if t is not None else ('none', '', '', ''))
            moved[k] = moved.get(k, 0.0) + sign * n
    gave = max(sorted(moved), key=lambda k: moved[k])
    took = min(sorted(moved), key=lambda k: moved[k])
    if gave[0] == took[0] == 'perm' and gave != took:
        return f"{either}{moved[gave]:g} of them lost for good in {gave[1]} as booked, in {took[1]} read the other way"
    if gave[0] == took[0] == 'cost' and gave[1] != took[1]:
        return f"{either}{moved[gave]:g} of them raise the cost of {gave[1]} as booked, of {took[1]} read the other way"
    if gave[0] == took[0] == 'cost' and gave != took:
        return (f"{either}{moved[gave]:g} of them raise the cost of {gave[1]} bought {gave[3]} as booked, of the one "
                f"bought {took[3]} read the other way")
    if f.extra is not None:
        return f"{either}read the other way, {f.extra.symbol} ({f.extra.account}, bought {f.extra.date}) backs them too"
    return f"{either}read the other way, another replacement takes them"


def _event_word(e: _Event) -> str:
    """An event of the shares as the Warning names it."""
    return "split" if e[1] == e[2] else "merger" if not split_ratios_close(e[3], 1.0) else "rename"


def _event_parts(f: _Finding, short: bool) -> Tuple[List[str], List[str]]:
    """Shapes A and B: the explanation, and the settle lines (none when
    `short`)."""
    explain = []
    groups: Dict[_Event, List[Tuple[str, List[str]]]] = {}
    for _s, text, accts, e in f.events:
        groups.setdefault(e, []).append((text, accts))
    for e, named in sorted(groups.items())[:2]:
        what = f"split {e[3]:g}" if e[1] == e[2] else f"became {e[2]} at {e[3]:g}"
        who = " and ".join(f"{t} ({', '.join(a)})" for t, a in named[:2])
        more = f" and {len(named) - 2} more" if len(named) > 2 else ""
        verb = "was" if len(named) == 1 else "were"
        rest = ("and its own SPLIT row there restates it" if e[4]
                else "and no row restates it" if len(named) == 1 else "and no row restates them")
        explain.append(f"{who}{more} {verb} open on {e[0]}, when {e[1]} {what}, {rest}.")
    if short:
        return explain, []
    e = sorted(groups)[0]
    explain.append(f"Booked: each call row at its own size and date. Other reading (CA-SL-08): one series "
                   f"through the {_event_word(e)}, each contract delivering what its first one does.")
    # No line to write is offered (TJ-6327): an ALLOWLOSS line (A0) cannot be told right from reading the
    # notice (provisional: owner question, TJ-6332); a .tt RENAME line late=fold reaches every late row
    # under the old ticker, shares too, so it books other figures than the second; and an offered line is read
    # by the base's own readers of a .diag (lib/ticker_map_suggest `from_diag`: `tjs ticker-map --suggest`, the
    # checklist's step) as a line the run suggests.
    return explain, [f"Settle it from the option's adjustment notice for {e[0]}.", _KEPT_NO_LINE]


def _move_parts(f: _Finding, short: bool) -> Tuple[List[str], List[str]]:
    """Shape D: a call moved between two of your accounts in the window."""
    explain = [f"{sym} moved from {a} to {b} on {d}, inside the loss's window." for sym, a, b, d in f.moves[:2]]
    if short:
        return explain, []
    explain.append("Booked: each account's call rows where they are. Other reading (CA-SL-08): a move between "
                   "your accounts carries its contracts, as it carries shares, to the account that holds them "
                   "at day 30.")
    return explain, [_NO_SETTLE_LINE]


def _renamed_parts(f: _Finding, short: bool) -> Tuple[List[str], List[str]]:
    """Shape C: a call bought under a root renamed away (provisional: owner
    question, TJ-6332)."""
    explain = []
    for sym, acct, dates, old, new, td in f.renamed[:2]:
        when = " and ".join(sorted(set(dates))[:2]) + (" and others" if len(set(dates)) > 2 else "")
        explain.append(f"{sym} ({acct}, bought {when}) names {old}, which became {new} on {td}.")
    if short:
        return explain, []
    _sym, _a, _d, old, new, td = f.renamed[0]
    explain[-1] += (f" Booked: no call on {new}. Other reading (CA-SL-08): the same contracts, still under the "
                    "broker's old text.")
    # (no .tt RENAME line is offered: it folds every late row under the old ticker, shares too; TJ-6327)
    return explain, ["Settle it from the broker's statement for those purchases. A series of its own: nothing to "
                     "add. The same contracts: no line is offered for them."]


def _wrapped(paras: List[str]) -> List[str]:
    """Paragraphs broken by hand at `_WIDTH`: a text between \u00ab and \u00bb
    (a line to copy) is never broken."""
    out = []
    for p in paras:
        atoms = p.split("\u00ab")
        text = atoms[0] + "".join(a.split("\u00bb", 1)[0].replace(" ", "\x00") + a.split("\u00bb", 1)[1]
                                  for a in atoms[1:])
        out += [ln.replace("\x00", " ") for ln in
                textwrap.wrap(text, _WIDTH, break_long_words=False, break_on_hyphens=False)]
    return out


def _warning(f: _Finding, st: OtherReading, run: _CanadaRun) -> str:
    """The sale's Warning, as the engine's other ATTENTION lines are
    captured: its first line one logical line, the later ones two spaces in;
    the explanation and the settle lines once per series and event (or move,
    or renamed text) in a run, a later loss of the same its first two lines."""
    keys = ([('event', s, e[0]) for s, _t, _a, e in f.events] + [('move', m) for m in f.moves]
            + [('renamed', r[0], r[5]) for r in f.renamed])
    short = all(k in st.said for k in keys)
    st.said.update(keys)
    explain: List[str] = []
    settle: List[str] = []
    for part, on in ((_event_parts, f.events), (_move_parts, f.moves), (_renamed_parts, f.renamed)):
        if on:
            x, y = part(f, short)
            explain += x
            settle += y
    if short:
        later = _wrapped(explain[:1])
    elif settle and settle[-1] == _NO_SETTLE_LINE:      # (shape D: its last line merged with the end line)
        later = _wrapped(explain + settle[:-1] + [_NO_SETTLE_LINE[:-1] + "; `tjs wash-sales --explain` shows the booked units."])
    else:
        later = _wrapped(explain + settle + ["`tjs wash-sales --explain` shows the booked units."])
    return f"{CALL_SERIES_HEAD}{_first_line(f, run)}" + "".join(f"\n  {ln}" for ln in later)
