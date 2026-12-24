"""Written options that straddle a tax-year boundary — the data behind
`tjs option-boundary`.

Walks the taxable books' option rows FIFO per account and symbol (the
same order the engine's grant-timing pre-scan uses) and returns one row per WRITE lot
whose close (buy-back, expiry or assignment) falls in a later year than
the write, or that is still open at the end of the project year. Each
row says where the premium and any later amount land under the timing
in force, and what — if anything — the filer has to do about a year
that was already filed (ITA s.49(1), (3), (3.1), (4),
https://laws-lois.justice.gc.ca/eng/acts/I-3.3/section-49.html;
IT-479R paras 23–32 — the writer's grant-year gain and later buy-back
loss: para 29 for calls, para 32 for puts).

Two findings are ATTENTION rather than information (`attention: True`):
  * a lot written in a year that is LOCKED (filed/<year>.json) but that
    this project keeps on transition close timing (written before
    `option_grant_timing_since`) — if that year was filed under grant
    timing the premium is taxed twice, once there and again at the close;
  * a lot still open although its expiry date has passed — within the
    year, or after it but on or before the last date the books cover
    (S075-00: a January expiry in books that run into February) — and
    before today (an expiry later than the run date is simply open):
    the export is missing the expiry/assignment row;
  * a lot this project puts on grant timing although the write year's
    lock records CLOSE timing — that return never reported the premium
    and this project does not report it either;
  * a written contract whose write is not in the books (a short opening
    balance held before the data, or one received by TRANSFER): its
    premium and write year are unknown, so nothing can be placed;
  * a written contract TRANSFERRED out of the account: the close is in
    other books (2026-10-24 audit A26, A27).
"""
from __future__ import annotations


from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Set, Tuple

from taxjson.project.accounts import typed_accounts
from taxjson.project.settings import as_settings, settings_of
from taxjson.engine.readers import (
    make_assign_underlying_resolver as _make_assign_underlying_resolver,
)
from taxjson.model.transaction import TaxTransaction
from taxjson.lib.option_symbols import is_option_symbol, parse_option_expiry
from taxjson.lib.corporate_timeline import dedupe_split_events, event_sort_key
from taxjson.lib.unbacked_close import CloseWalk
from taxjson.model import money as M


def _sort_date(t: TaxTransaction) -> str:
    """The settlement date (Canada's default tax-year basis)."""
    return t.date_settle if getattr(t, "date_settle", "") else t.date


def _trade_date(t: TaxTransaction) -> str:
    return t.date or getattr(t, "date_settle", "") or ""


def date_basis_of(tax_date: Optional[str]):
    """The row date a write or close is dated by: the project's
    [settings] tax_date, as the gains engine dates it (S075-05: a
    trade-basis project's Dec-31 write settling in January straddles
    2025/2026 in the engine but read as a 2026 write here)."""
    return _trade_date if str(tax_date or "settle").lower() == "trade" \
        else _sort_date


def _assignment_cite(symbol: str) -> str:
    """s.49(3) for an exercised call (premium into the writer's
    proceeds), s.49(3.1) for an exercised put (premium out of the
    writer's cost) — R1-39/R1-180: s.49(2) is the expiry rule for a
    corporation's options on its own shares."""
    from taxjson.lib.option_symbols import parse_option_right
    right = parse_option_right(symbol)
    if right == "P":
        return "s.49(3.1)"
    if right == "C":
        return "s.49(3)"
    return "s.49(3)/(3.1)"


def _buyback_cite(symbol: str) -> str:
    """IT-479R para 29 (calls) / para 32 (puts): the writer's grant-year
    gain and the later closing purchase's loss."""
    from taxjson.lib.option_symbols import parse_option_right
    right = parse_option_right(symbol)
    return {"C": "IT-479R para 29", "P": "IT-479R para 32"}.get(
        right, "IT-479R paras 29/32")


def _expired_test(transactions, year: int, today: Optional[date], date_of):
    """expired(expiry) -> True when a contract with that expiry date
    can no longer be open: it expired by the year end (or by the last
    date the books cover, S075-00) AND before `today`. On the expiry
    day itself the contract still trades and the broker posts the
    expiry row afterwards (A2-1112; the run's own expired-options
    warning skips that day too), while a Dec 31 expiry of a past year
    is past."""
    last = max((date_of(t) for t in transactions if date_of(t)),
               default="")
    bound = max(f"{year}-12-31", last[:10])
    now = (today or date.today()).isoformat()

    def expired(expiry: Optional[str]) -> bool:
        return bool(expiry) and expiry <= bound and expiry < now
    return expired


@dataclass
class Close:
    date: str
    kind: str            # buy-back | expiry | assignment | cash-settled | transferred
    units: float         # contracts, in the denomination of the close's moment
    paid: float          # amount paid to close (0 for expiry/assignment)
    # The lot's premium these units carried: its per-contract premium
    # in that moment's denomination (after a 2-for-1 split each
    # contract carries half; the as-written per-unit doubled the
    # premium of a post-split close, 2026-10-24 audit A23).
    premium: float = 0.0
    # The series at the close and the row's trade and settlement dates:
    # what a lock files its gain under (reported_premiums, TJ-1046).
    series: str = ''
    dates: Tuple[str, ...] = ()


# Where a WriteLot came from: a write in the books (the premium is
# known), a short OPENING_BALANCE (held before the data) or a TRANSFER
# in — the premium of either is not in this account's books.
ORIGIN_WRITE = 'write'
ORIGIN_BEFORE_DATA = 'before-data'
ORIGIN_TRANSFER = 'transfer'
# A close that moved the contracts out of the account (no money, no
# close here).
TRANSFERRED = 'transferred'


@dataclass
class WriteLot:
    symbol: str          # the series as it stands (a SPLIT rename moves it)
    account: str
    write_date: str
    write_year: int
    units: float         # contracts as written
    premium: float       # net premium received for these units (0: unknown)
    closes: List[Close] = field(default_factory=list)
    open_units: float = 0.0     # contracts open now, in today's denomination
    # The broker coded the sale that "wrote" this lot CLOSING (IB code
    # C) with no long position in the data to close: it sold a long
    # bought before the data — not a write (audit S013-00).
    broker_closing: bool = False
    broker_basis: str = ''
    # The split ratios since the write (today's units = units * factor).
    factor: float = 1.0
    # The replay ordinal of the write: FIFO within a series, kept when a
    # rename merges two series' queues (2026-10-24 audit A25).
    seq: int = 0
    origin: str = ORIGIN_WRITE
    # The series as written (before a SPLIT renamed it): what the write
    # year's lock reports the premium under (TJ-0085).
    written_as: str = ''
    # The write row's trade and settlement dates (TJ-1046).
    dates: Tuple[str, ...] = ()

    @property
    def unknown_premium(self) -> bool:
        """The write is not in the books: its premium is unknown."""
        return self.origin != ORIGIN_WRITE

    @property
    def per_unit(self) -> float:
        """The premium per contract in today's denomination."""
        u = self.units * self.factor
        return self.premium / u if u else 0.0


def kept_transfers(rows: List[TaxTransaction]) -> Set[int]:
    """ids of the TRANSFER rows of `rows` the gains run keeps: a
    zero-net cluster of one account's TRANSFER rows (a custody move out
    and back within days, a cancel and rebook) is a no-op there
    (pipeline._drop_self_cancelling_transfers), so the option walks
    read it as one too; the rest move contracts out of the account or
    in (2026-10-24 audit A06, A27)."""
    if not any(t.action == 'TRANSFER' for t in rows):
        return set()
    from taxjson.lib.pipeline import _drop_self_cancelling_transfers
    kept, _dropped = _drop_self_cancelling_transfers(list(rows))
    return {id(t) for t in kept if t.action == 'TRANSFER'}


def _row_dates(t: TaxTransaction) -> Tuple[str, ...]:
    """The dates a lock keys a row's gain by (reported_premiums)."""
    return tuple(sorted({str(t.date or "")[:10],
                         str(t.date_settle or "")[:10]} - {""}))


def write_lots(transactions: List[TaxTransaction],
               tax_date: Optional[str] = None,
               long_sales: Optional[Set[Tuple[str, str, int]]] = None
               ) -> List[WriteLot]:
    """FIFO walk of the option rows, per account and symbol. Follows
    the engine (src/taxjson/engine/) on these points it used to miss
    (R1-179, S075-09, 2026-10-24 audit A23-A27, A47):
      * a SPLIT on an option symbol re-denominates the open position
        (quantity = ratio) and, with `symbol_new`, renames it — a lot
        written under the old symbol is closed by the buy-back under the
        new one, and the lot's symbol is the new series; two series'
        queues merge in write order; a close after the split carries the
        premium per post-split contract;
      * an ASSIGN whose underlying never trades as stock for that account
        is CASH-SETTLED (index options): no share leg, no s.49(3) fold;
      * a short OPENING_BALANCE (a written contract held before the
        data) or a short arriving by TRANSFER is queued as a lot whose
        premium is unknown (`unknown_premium`), so the next buy-back
        closes it, not a later write; a TRANSFER out closes the oldest
        contracts, kind `transferred` (a zero-net transfer cluster is a
        no-op, `kept_transfers`);
      * positions are per account: one account's purchase never closes
        another's write (handoff hands several accounts' books in).
    Premiums and buy-back costs keep their sign (a write whose commission
    exceeds the premium nets a loss). Writes and closes are dated on
    `tax_date` (settle, the default, or trade). `long_sales` (a set, when
    given) receives (series, date, year) of each sale of long contracts:
    a lock's figure holds its gain, and this walk keeps no long cost
    (backlog TJ-1152)."""
    _date_of = date_basis_of(tax_date)
    # The engine's own pairing of an assignment with its share leg
    # (A2-0114, A2-0328): the option root is matched to the account's
    # stock line by class / futures-month spelling (SAMPLD for SAMPLD.B.TO,
    # SAMPLCB for SAMPLC.B.US) — an exact (account, root) test called those
    # physically settled assignments cash-settled. No stock line in the
    # option's account (an index option) -> None -> cash-settled.
    resolve_underlying = _make_assign_underlying_resolver(
        transactions, _date_of, quiet=True)
    rows = sorted((t for t in transactions
                   if t.action in ("BUYSELL", "ASSIGN", "SPLIT",
                                   "OPENING_BALANCE", "TRANSFER")
                   and is_option_symbol(t.symbol or "")),
                  key=lambda x: event_sort_key(x, profile="ca_main", date_of=_date_of))
    # One split reported twice is ONE event (split_copies, CA-CORP-12);
    # positions here are keyed by account and symbol, so the event is too.
    rows = dedupe_split_events(rows, per_account=True)
    transfers = kept_transfers(rows)
    pos: Dict[Tuple[str, str], float] = {}
    lots: Dict[Tuple[str, str], List[WriteLot]] = {}
    out: List[WriteLot] = []
    closes = CloseWalk()
    for seq, t in enumerate(rows):
        q = float(t.quantity or 0.0)
        sym = t.symbol
        acct = t.account or ""
        key = (acct, sym)
        if t.action == "SPLIT":
            ratio = q if q > 0 else 1.0
            new = (getattr(t, "symbol_new", "") or "").strip() or sym
            p_old = pos.pop(key, 0.0) * ratio
            moved = lots.pop(key, [])
            for lot in moved:
                lot.open_units *= ratio
                lot.factor *= ratio
                # The lot is the renamed series now: its expiry, its
                # name in the rows (the old series' expiry flagged a
                # contract moved to a later one, 2026-10-24 audit A24).
                lot.symbol = new
            nk = (acct, new)
            pos[nk] = pos.get(nk, 0.0) + p_old
            if moved:
                # Renamed into a series with open writes of its own: the
                # queue stays first in, first out, by write order
                # (appended behind, a moved older write closed after the
                # destination's newer one, 2026-10-24 audit A25).
                dest = lots.setdefault(nk, [])
                dest.extend(moved)
                dest.sort(key=lambda lot: lot.seq)
            continue
        transfer = t.action == "TRANSFER"
        if transfer and id(t) not in transfers:
            continue
        p = pos.get(key, 0.0)
        # (a marked CLOSE's units past the position open nothing: no write, no long)
        unbacked = closes.read(key, t, p).unbacked if t.action == "BUYSELL" else 0.0
        if t.action == "OPENING_BALANCE":
            # A missing-history opening (a .tt OPENING cost=unknown line,
            # --include-options). Long: the contracts were held before
            # the history starts, so the sale that follows closes them —
            # it is not a write (S044-09; the engine books it the same
            # way). Short: a written contract held before the data — a
            # lot with no premium in the books, first in the queue (with
            # no lot, the next buy-back closed a later write and the
            # unknown contract stayed open for ever, 2026-10-24 audit A26).
            if q < -1e-9:
                lot = WriteLot(symbol=sym, account=acct, write_date=_date_of(t),
                               write_year=int(_date_of(t)[:4]), units=-q,
                               premium=0.0, open_units=-q, seq=seq,
                               origin=ORIGIN_BEFORE_DATA)
                lots.setdefault(key, []).append(lot); out.append(lot)
            pos[key] = p + q
            continue
        # A transfer moves no money: the premium is in the books the
        # contract came from.
        net = 0.0 if transfer else float(t.net_amount or 0.0)
        if q < 0:
            opening = -q - min(-q, max(p, 0.0)) - unbacked
            if long_sales is not None and not transfer and p > 1e-9:
                long_sales.update((sym, _d, int(_date_of(t)[:4]))
                                  for _d in _row_dates(t))
            if opening > 1e-9:
                # Base books store net magnitudes with the direction on
                # the quantity: a SELL's net is the premium received, and
                # a negative net (commission > premium) is a loss — kept.
                lot = WriteLot(symbol=sym, account=acct, write_date=_date_of(t),
                               write_year=int(_date_of(t)[:4]), units=opening,
                               premium=net * (opening / -q),
                               open_units=opening, seq=seq,
                               written_as=sym, dates=_row_dates(t),
                               origin=(ORIGIN_TRANSFER if transfer
                                       else ORIGIN_WRITE),
                               broker_basis=str(getattr(t, "broker_basis", "")
                                                or ""))
                lots.setdefault(key, []).append(lot); out.append(lot)
        elif q > 0 and p < -1e-9:
            rem = min(q, -p)
            # A buy-back's cost is the money paid: parser books carry it
            # positive, a .tt book negative (money out, A2-1111).
            per_paid = abs(net) / q if q else 0.0
            if transfer:
                kind = TRANSFERRED
            elif t.action == "ASSIGN":
                kind = ("assignment" if resolve_underlying(t)
                        else "cash-settled")
            elif abs(float(t.price or 0.0)) < 1e-12 and abs(net) < 1e-9:
                kind = "expiry"
            else:
                kind = "buy-back"
            for lot in lots.get(key, []):
                if rem <= 1e-9:
                    break
                take = min(rem, lot.open_units)
                if take > 1e-9:
                    lot.closes.append(Close(date=_date_of(t), kind=kind, units=take,
                                            paid=(per_paid * take
                                                  if kind in ("buy-back", "cash-settled")
                                                  else 0.0),
                                            premium=lot.per_unit * take,
                                            series=sym, dates=_row_dates(t)))
                    lot.open_units -= take; rem -= take
            lots[key] = [l for l in lots.get(key, []) if l.open_units > 1e-9]
        pos[key] = p + q + (unbacked if q < 0 else -unbacked)
    return out


def reported_premiums(doc: Any) -> Optional[Dict[Tuple[str, str], float]]:
    """{(option symbol, date): gain} — what a close-year lock's return
    reported for each written option (its `filed_dispositions` when the
    return was filed with another tool, else its `dispositions`), keyed
    by the trade and the settlement date both; None when the lock
    records no disposition list. After an amendment re-closed without a
    premium the assignment folded into the shares, the lock no longer
    reports it, and no T1-ADJ is left to make (backlog TJ-0085)."""
    if not isinstance(doc, dict):
        return None
    rows = doc.get("filed_dispositions")
    if not isinstance(rows, list):
        rows = doc.get("dispositions")
    if not isinstance(rows, list):
        return None
    out: Dict[Tuple[str, str], float] = {}
    for d in rows:
        if not isinstance(d, dict):
            continue
        sym = str(d.get("symbol") or "")
        g = d.get("gain")
        if parse_option_expiry(sym) is None or isinstance(g, bool) \
                or not isinstance(g, (int, float)):
            continue
        for k in {str(d.get("date") or "")[:10],
                  str(d.get("date_settle") or "")[:10]} - {""}:
            out[(sym, k)] = out.get((sym, k), 0.0) + float(g)
    return out


def filed_locks(root, settings: Optional[Dict[str, Any]] = None,
                warn=None, premiums: Optional[Dict[int, Any]] = None,
                labels: Optional[Dict[int, str]] = None):
    """Every filed-year lock this project can see — filed_locks.
    project_locks: its own ``filed/<year>.json`` files plus the previous
    year's record named by ``[settings] prior_year_record`` — as
    ``(years, timing)``: the locked years, and for each lock that
    records it the option timing its return used
    (``option_premium_timing``, ``option_grant_since``) — what
    `straddling` takes as ``filed_years`` and ``filed_timing``.
    ``warn(text)`` is called for a lock that cannot be read (its timing
    is then unknown). ``premiums`` (a dict, when given) receives each
    lock's ``reported_premiums``, what `straddling` takes as
    ``filed_premiums``; ``labels`` (a dict, when given) each lock's name
    in messages (filed_locks.lock_label: ``filed/<year>.json``, or the
    path a ``prior_year_record`` gives), what `straddling` takes as
    ``filed_labels`` (backlog TJ-0225). A ``prior_year_record`` that is not a path string
    is skipped here (every config reader refuses it). Shared by
    option-boundary's twin edge-cases, so the two give one verdict on
    the same contract (audit A2-0390, A2-1205, A2-0360)."""
    from pathlib import Path as _Path
    from taxjson.lib import filed_locks as _tfl
    from taxjson.lib.country import CountryError, settings_country
    root = _Path(root)
    settings = as_settings(settings)
    try:
        locks = _tfl.project_locks(root, settings)
    except _tfl.PriorRecordError:
        locks = [(y, p, "local") for y, p in _tfl.list_snapshots(root)]
    # The lock's country is judged against a project that has one.
    try:
        settings_country(settings)
        _judge = settings
    except CountryError:
        _judge = None
    years: set = set()
    timing: Dict[int, Dict[str, Any]] = {}
    for fy, f, _where in locks:
        years.add(fy)
        _lbl = _tfl.lock_label(root, f)
        if labels is not None:
            labels[fy] = _lbl
        try:
            # The one check every reader of a lock applies (read_lock;
            # backlog TJ-0069): a damaged or other-country lock's timing
            # and dispositions are not taken.
            doc = _tfl.read_lock(f, _judge, label=_lbl,
                                 prior=_where != "local")
        except _tfl.LockProblem as e:
            doc = None
            if warn:
                warn(f"cannot read {_lbl} as a close-year lock ({e}) — its "
                     f"recorded option timing is unknown; `tjs "
                     f"check-filed` checks the lock.")
        ot = doc.get("option_timing") if isinstance(doc, dict) else None
        if isinstance(ot, dict):
            timing[fy] = ot
        if premiums is not None:
            rp = reported_premiums(doc)
            if rp is not None:
                premiums[fy] = rp
    return years, timing

def expired_test(transactions: List[TaxTransaction], year: int,
                 today: Optional[date] = None,
                 tax_date: Optional[str] = None):
    """The one "this contract can no longer be open" predicate
    (`_expired_test`: expired by the later of the year end and the last
    date the books cover, and before today) for straddling, expired_open
    and `tjs run`'s per-account warning (audit A2-1210, A2-1112)."""
    return _expired_test(transactions, year, today, date_basis_of(tax_date))

def _filed_on_close(wy: int, filed_timing: Optional[Dict[int, Dict[str, Any]]]) -> Optional[bool]:
    """True/False when the filed/<wy>.json lock RECORDS the timing its
    return used (close-year writes it) — True if a lot written in `wy`
    was on close timing there; None when the lock predates the record."""
    rec = (filed_timing or {}).get(wy) or {}
    if not rec or "option_premium_timing" not in rec:
        return None
    if str(rec.get("option_premium_timing") or "close").lower() != "grant":
        return True
    since = rec.get("option_grant_since")
    return since is not None and wy < int(since)


def _unknown_rows(lot: WriteLot, later: List[Close], still_open: bool,
                  expired, grant_mode: bool,
                  since: Optional[int]) -> List[Dict[str, Any]]:
    """The rows of a lot whose write is not in the books (a short
    opening balance, a TRANSFER in): its premium and write year are
    unknown, so no amount is placed and each row says what to add
    (2026-10-24 audit A26). `expired(expiry)`: the missing-row test."""
    wy = lot.write_year
    grant = grant_mode and (since is None or wy >= since)
    if lot.origin == ORIGIN_TRANSFER:
        held = f"received by transfer on {lot.write_date}"
        add = ("add the books of the account it came from, or the "
               "export covering the write")
    else:
        held = f"held before the data ({lot.write_date})"
        add = ("add the export covering the write (`tjs "
               "find-missing-history`)")
    out: List[Dict[str, Any]] = []

    def _row(units: float, closed: str, kind: str, cy: Optional[int],
             paid: float, where: str, action: str) -> Dict[str, Any]:
        return {"symbol": lot.symbol, "account": lot.account,
                "written": lot.write_date, "write_year": wy,
                "units": units, "premium": None, "closed": closed,
                "close_kind": kind, "close_year": cy, "paid": M.shown(paid, 2),
                "timing": "grant" if grant else "close",
                "where": where, "action": action, "attention": True,
                "question": False}
    for c in later:
        cy = int(c.date[:4])
        out.append(_row(
            c.units, c.date, c.kind, cy, c.paid,
            f"written contract {held}: the premium and the write year "
            f"are not in the books; {c.kind} in {cy}",
            f"ATTENTION: {add} — until then the premium's amount and "
            f"year are unknown"))
    if still_open:
        expiry = parse_option_expiry(lot.symbol)
        gone = expired(expiry)
        out.append(_row(
            lot.open_units, "", "expired?" if gone else "open", None, 0.0,
            f"written contract {held}: the premium and the write year "
            f"are not in the books; "
            + (f"expired {expiry} but no expiry/assignment row — check "
               f"the export" if gone else "open"),
            f"ATTENTION: {add}"
            + (f"; import the expiry, assignment or buy-back row for "
               f"{lot.open_units:g} unit(s)" if gone else "")
            + " — until then the premium's amount and year are unknown"))
    return out


def straddling(transactions: List[TaxTransaction], year: int, timing: str,
               since: Optional[int], filed_years: Optional[set] = None,
               filed_timing: Optional[Dict[int, Dict[str, Any]]] = None,
               today: Optional[date] = None,
               tax_date: Optional[str] = None,
               filed_labels: Optional[Dict[int, str]] = None,
               filed_premiums: Optional[Dict[int, Dict[Tuple[str, str],
                                                      float]]] = None
               ) -> List[Dict[str, Any]]:
    """Rows for `tjs option-boundary`: every write lot with a close in a
    later year than the write, or still open at the end of `year`.
    `filed_timing` maps a locked year to the option timing its lock
    recorded (`option_premium_timing`, `option_grant_since`). `today`
    (default: the run date) bounds the missing-expiry check: during the
    year a contract expiring after today is open, not missing a row.
    `tax_date` is the project's date basis (settle|trade).
    `filed_labels` names each locked year's lock in the advice (default
    filed/<year>.json; a lock reached through [settings]
    prior_year_record is named by its path, A2-0036).
    `filed_premiums` ({locked year: reported_premiums}): a lock that no
    longer reports an assigned contract's premium is the amended
    return — no T1-ADJ is asked for (TJ-0085)."""
    filed_years = set(filed_years or set()) | set((filed_timing or {}).keys())

    def _lk(y: int) -> str:
        return (filed_labels or {}).get(y) or f"filed/{y}.json"
    grant_mode = (timing or "close").lower() == "grant"
    # The missing-expiry cutoff is the EARLIER of the year end and today
    # (R1-36/R1-174/R1-190: comparing with Dec 31 alone flagged every
    # open write expiring later in the current year as a missing row).
    # S075-00: the books may run past Dec 31 (January of the next year
    # is part of a frozen year's inputs) — a contract that expired by
    # the LAST date the books cover cannot still be open either.
    _date_of = date_basis_of(tax_date)
    _expired = _expired_test(transactions, year, today, _date_of)
    rows: List[Dict[str, Any]] = []
    _long_sales: Set[Tuple[str, str, int]] = set()
    _lots = write_lots(transactions, tax_date=tax_date, long_sales=_long_sales)
    # A lock reports the premiums of one series written on one day as
    # one figure (reported_premiums: by symbol and date), so the
    # already-amended test compares it with the whole day's lots: what
    # they still report once every assignment is out (`retained`), and
    # the premium of the units assigned in a later year (`assigned`,
    # signed: a write whose commission exceeds its premium nets a loss).
    # Per lot, a second same-day write's premium read as an assigned
    # premium still reported (backlog TJ-0679, TJ-0680). The figure also
    # holds what else the lock files under that series and date: a
    # buy-back of any write of the series, and a row of the day before
    # or after whose other date it is. Left out, a lock still reporting
    # the assigned premium read as amended (backlog TJ-1046). A lock holds
    # only the rows that land in its own year, so the figure is per year:
    # a row trading Dec 31 and settling Jan 2 is not in the lock of the
    # year its other date falls in (backlog TJ-1176).
    _day: Dict[Tuple[str, str, int], List[float]] = {}
    for lot in _lots:
        if lot.broker_closing:
            continue
        _lot_grant = grant_mode and (since is None or lot.write_year >= since)
        for c in lot.closes:
            if c.kind in ("buy-back", "cash-settled"):
                # The premium was the write's gain under grant timing;
                # on close timing it is in the close's own.
                _gain = (0.0 if _lot_grant else c.premium) - c.paid
                for _d in c.dates or (c.date[:10],):
                    _day.setdefault((c.series or lot.symbol, _d,
                                     int(c.date[:4])),
                                    [0.0, 0.0])[0] += _gain
        if lot.unknown_premium:
            continue
        _all = sum(c.premium for c in lot.closes if c.kind == "assignment")
        _late = sum(c.premium for c in lot.closes if c.kind == "assignment"
                    and int(c.date[:4]) > lot.write_year)
        for _d in lot.dates or (lot.write_date[:10],):
            acc = _day.setdefault((lot.written_as or lot.symbol, _d,
                                   lot.write_year),
                                  [0.0, 0.0])
            acc[0] += lot.premium - _all
            acc[1] += _late
    for lot in _lots:
        later = [c for c in lot.closes if int(c.date[:4]) > lot.write_year]
        still_open = lot.open_units > 1e-9 and lot.write_year <= year
        if not later and not still_open:
            continue
        if lot.unknown_premium:
            rows.extend(_unknown_rows(lot, later, still_open, _expired,
                                      grant_mode, since))
            continue
        if lot.broker_closing:
            # Not a write at all (audit S013-00): the broker says the
            # sale CLOSED a long the data never bought. Asking for an
            # expiry row, or placing a premium in a year, is wrong
            # advice — the missing purchase is the fix.
            rows.append({
                "symbol": lot.symbol, "account": lot.account,
                "written": lot.write_date, "write_year": lot.write_year,
                "units": lot.units, "premium": M.shown(lot.premium, 2),
                "closed": "", "close_kind": "broker-closing",
                "close_year": None, "paid": 0.0, "timing": "",
                "broker_closing": True,
                "where": (f"broker says closing (IB code C"
                          + (f", IB Basis {lot.broker_basis}"
                             if lot.broker_basis else "")
                          + "): the sale closed a LONG position bought "
                            "before the data — not a written option"),
                "action": ("ATTENTION: add the missing purchase "
                           "(`tjs find-missing-history "
                           "--write-missing-history`, then `tjs run`); "
                           "until "
                           "then the books treat the sale as a write "
                           "whose premium is a gain"),
                "attention": True, "question": False})
            continue
        grant = grant_mode and (since is None or lot.write_year >= since)
        wy = lot.write_year
        # Under grant timing, a lot written before `since` is deliberately
        # left on close timing (the transition) — say so instead of
        # suggesting the switch that is already on.
        transition = grant_mode and since is not None and wy < since
        # ...unless the transition year is itself LOCKED: a year filed
        # under grant timing (a project's default `since` is its own
        # year) already taxed the premium, and close timing here taxes
        # it again at the close (2026-09 audit: consecutive default
        # projects reported +399 then +298 for a 298 economic gain).
        filed_close = _filed_on_close(wy, filed_timing)
        # What the wy lock's return reported for this write: its
        # dispositions name the premium as a gain of the write date
        # under grant timing (None: the lock records no list).
        _rep = (filed_premiums or {}).get(wy)
        _rep_key = (lot.written_as or lot.symbol, lot.write_date[:10])
        reported = (None if _rep is None
                    else _rep.get(_rep_key, 0.0) > 0.005)
        # Explicit close timing (option_premium_timing = "close") is the
        # same double count when the wy return reported the premium:
        # its lock records grant timing, or its dispositions show the
        # premium (backlog TJ-0396). A lock whose dispositions are known
        # and leave it out never reported it; one that records close
        # timing is taken at its word (a same-day close of another lot
        # of the series shares the write date).
        close_double = (not grant_mode and wy in filed_years
                        and filed_close is not True
                        and (reported if reported is not None
                             else filed_close is False))
        double = ((transition and wy in filed_years
                   and filed_close is not True) or close_double)
        _rec_since = ((filed_timing or {}).get(wy) or {}).get(
            "option_grant_since")
        # The cutoff the wy return used (its lock's), else wy itself.
        since_hint = (_rec_since if isinstance(_rec_since, int)
                      and not isinstance(_rec_since, bool)
                      and _rec_since <= wy else wy)
        # The mirror case (S075-10): this project puts the lot on GRANT
        # timing (premium in wy, ITA s.49(1)) but the wy lock records
        # that wy was filed on CLOSE timing — the wy return never
        # reported the premium, and this project's later year does not
        # report it at the close either: it lands in no return.
        missed = grant and filed_close is True

        def _missed_text(prem_text: str) -> str:
            return (f"ATTENTION: {_lk(wy)} records CLOSE timing, so "
                    f"the {wy} return did not report the {prem_text} "
                    f"premium, and this project (grant timing from "
                    f"{since}) puts it in {wy} too — it is in no return. "
                    f"Either set option_grant_timing_since = {wy + 1} "
                    f"(keep {wy}'s contracts on close timing, as filed) or "
                    f"T1-ADJ {wy} to ADD the {prem_text} premium "
                    f"(s.49(1))")

        def _double_text(prem_text: str, cy: Optional[int]) -> str:
            known = filed_close is False
            where_now = f"again in {cy}" if cy else "again when it closes"
            if close_double:
                return (f"ATTENTION: {wy} is locked ({_lk(wy)}) and "
                        + (f"its lock records grant timing, so the {wy} "
                           f"return reported the {prem_text} premium; "
                           if known else
                           f"its lock reports the {prem_text} premium as a "
                           f"{wy} gain; ")
                        + f"this project is on close timing "
                          f"(option_premium_timing = \"close\") and taxes "
                          f"it {where_now}. Stay on the timing the {wy} "
                          f"return used: option_premium_timing = \"grant\" "
                          f"with option_grant_timing_since = {since_hint} "
                          f"(s.49(1)); keep close timing only if {wy} is "
                          f"amended to remove the premium (T1-ADJ {wy})")
            return (f"ATTENTION: {wy} is locked ({_lk(wy)}) and "
                    + (f"its lock records grant timing, so the {wy} return "
                       f"reported the {prem_text} premium; " if known else
                       f"a {wy} project on grant timing (the default, "
                       f"since = its own year) reported the {prem_text} "
                       f"premium there; ")
                    + f"this project keeps the contract on close timing "
                      f"(option_grant_timing_since = {since}) and taxes it "
                    + where_now
                    + f". Set option_grant_timing_since = {wy} (the first "
                      f"year filed under grant timing) and keep it in "
                      f"every later project"
                    + ("" if known else
                       f" (if {wy} was in fact filed on close timing the "
                       f"transition is right and this can be ignored)"))

        # The wy lock's return no longer reports the premium of the
        # units assigned later (an amendment re-closed without it, as
        # docs/filing.md step 6 has it): what it still reports for the
        # day's writes is at most the premium of the units not assigned
        # (TJ-0085; signed, and for the whole day, TJ-0679, TJ-0680).
        _retained, _assigned = _day.get(_rep_key + (wy,), (0.0, 0.0))
        # A long of the series sold that day is in the lock's figure too,
        # at a gain this walk cannot compute: said, not guessed (TJ-1152).
        amend_unsure = (grant and wy in filed_years and _rep is not None
                        and abs(_assigned) > 0.005
                        and _rep_key + (wy,) in _long_sales)
        amended = (grant and wy in filed_years and _rep is not None
                   and abs(_assigned) > 0.005 and not amend_unsure
                   and (_rep.get(_rep_key, 0.0) - _retained)
                   * (1.0 if _assigned > 0 else -1.0) <= 0.01)

        def _switch(prem_text: str) -> str:
            if transition:
                return (f"kept on close timing by option_grant_timing_since = {since} (transition): "
                        f"lower it to {wy} only if the {wy} return reported the premium ({prem_text}) as a {wy} gain")
            return f"enable grant timing with option_grant_timing_since = {wy} to correct"

        # A transition contract CLOSED in the project year (bought back,
        # expired or cash-settled — an assignment folds the premium into
        # the shares under either timing): this year's gain now holds
        # its premium, which is right only if the write year's return
        # did not report it. Nothing in the files says which (no lock
        # records that year's timing), and a new project's default
        # `since` is its own year: asked, not assumed (CA-OPT-11).
        ask = (transition and not double and filed_close is not True
               and wy not in filed_years)

        def _question(prem_text: str) -> str:
            return (f"QUESTION: did your {wy} return report the {prem_text} "
                    f"premium when the contract was written? If yes, set "
                    f"option_grant_timing_since = {wy} in [settings] (the "
                    f"premium then stays in {wy} and only the close is "
                    f"this year's); if not, the transition is right — "
                    f"confirm with `tjs checklist --done "
                    f"option-boundary`")
        for c in later:
            prem = c.premium
            cy = int(c.date[:4])
            if c.kind == TRANSFERRED:
                # The contracts left the account with their premium:
                # nothing closed here (2026-10-24 audit A27).
                if grant:
                    where = (f"premium {M.shown(prem, 2):,.2f} recognised in {wy}; "
                             f"transferred out in {cy}: the close is in "
                             f"the receiving account's books")
                    action = ("no amendment here; the receiving account's "
                              "books close the contract")
                else:
                    where = (f"transferred out in {cy}: nothing in {wy} "
                             f"(close timing), and the close is not in "
                             f"this account's books")
                    action = (f"ATTENTION: close timing taxes the "
                              f"{M.shown(prem, 2):,.2f} premium when the contract "
                              f"closes, and the close is in the receiving "
                              f"account's books — check they carry the "
                              f"contract with its premium")
                rows.append({"symbol": lot.symbol, "account": lot.account,
                             "written": lot.write_date, "write_year": wy,
                             "units": c.units, "premium": M.shown(prem, 2),
                             "closed": c.date, "close_kind": c.kind,
                             "close_year": cy, "paid": 0.0,
                             "timing": "grant" if grant else "close",
                             "where": where, "action": action,
                             "attention": action.startswith("ATTENTION"),
                             "question": False})
                continue
            if c.kind == "assignment":
                if grant and missed:
                    where = f"folded into the share leg in {cy} ({_assignment_cite(lot.symbol)}); the books show no {wy} gain"
                    action = (f"no amendment — {_lk(wy)} records close timing, so the {wy} "
                              f"return never reported the {M.shown(prem, 2):,.2f} premium; the fold in {cy} is right")
                elif grant and amended:
                    where = f"folded into the share leg in {cy} ({_assignment_cite(lot.symbol)}); the books show no {wy} gain"
                    action = (f"no amendment — {_lk(wy)} no longer reports the {M.shown(prem, 2):,.2f} premium for {wy} "
                              f"(the amended return, s.49(4))")
                elif grant and amend_unsure:
                    where = f"folded into the share leg in {cy} ({_assignment_cite(lot.symbol)}); the books show no {wy} gain"
                    action = (f"ATTENTION: {_lk(wy)}'s figure for {lot.written_as or lot.symbol} on {lot.write_date[:10]} also holds "
                              f"a sale of long contracts of the series that day, so taxjson cannot tell whether the {wy} return still "
                              f"reports the {M.shown(prem, 2):,.2f} premium. If it does, T1-ADJ {wy} to remove it (s.49(4)); if it was amended, nothing")
                elif grant:
                    where = f"folded into the share leg in {cy} ({_assignment_cite(lot.symbol)}); the books show no {wy} gain"
                    action = (f"T1-ADJ {wy}: remove the {M.shown(prem, 2):,.2f} premium reported for {wy} (s.49(4)) — the {wy} return was filed with it"
                              if wy in filed_years else
                              f"if {wy} was filed with the {M.shown(prem, 2):,.2f} premium as a gain, amend {wy} to remove it (s.49(4)); otherwise nothing")
                else:
                    where = f"folded into the share leg in {cy}; nothing in {wy} (close timing)"
                    action = f"same as the Act's post-amendment state; if {wy} was filed with the premium as a gain, amend {wy} (s.49(4))"
                    if close_double:
                        # The lock says the wy return reported it: the
                        # amendment is a fact, not a condition (TJ-0396).
                        action = (f"T1-ADJ {wy}: remove the {M.shown(prem, 2):,.2f} premium reported for {wy} (s.49(4)) — "
                                  f"{_lk(wy)} " + ("records grant timing" if filed_close is False
                                                   else "reports it as a gain"))
                    elif double:
                        action = (f"ATTENTION: {wy} is locked ({_lk(wy)}); if it was filed under grant timing "
                                  f"with the {M.shown(prem, 2):,.2f} premium as a gain, T1-ADJ {wy} to remove it (s.49(4))")
            elif c.kind == "expiry":
                if grant:
                    where = f"premium {M.shown(prem, 2):,.2f} recognised in {wy}; nothing in {cy}"
                    action = _missed_text(f"{M.shown(prem, 2):,.2f}") if missed else "no amendment"
                else:
                    where = f"premium {M.shown(prem, 2):,.2f} recognised in {cy} (close timing)"
                    action = (_double_text(f"{M.shown(prem, 2):,.2f}", cy) if double else
                              f"the Act puts it in {wy} (s.49(1)) — " + _switch(f"{M.shown(prem, 2):,.2f}") + (f"; {wy} was filed: T1-ADJ {wy}" if wy in filed_years and not transition else ""))
                    if ask and cy == year:
                        action += "; " + _question(f"{M.shown(prem, 2):,.2f}")
            else:
                # A buy-back, or a cash-settled assignment (S075-09: an
                # index option — the underlying never trades as stock, so
                # there is no share leg to fold into; the settlement is a
                # loss of the close year, exactly as the engine books it).
                what = ("cash settlement" if c.kind == "cash-settled"
                        else "buy-back")
                if grant:
                    where = f"premium {M.shown(prem, 2):,.2f} in {wy}; {what} loss {M.shown(c.paid, 2):,.2f} in {cy}"
                    action = (_missed_text(f"{M.shown(prem, 2):,.2f}") if missed
                              else f"no amendment ({_buyback_cite(lot.symbol)})")
                else:
                    where = f"net {M.shown(prem - c.paid, 2):,.2f} in {cy} (close timing)"
                    action = (_double_text(f"{M.shown(prem, 2):,.2f}", cy) if double else
                              f"the Act puts +{M.shown(prem, 2):,.2f} in {wy} and -{M.shown(c.paid, 2):,.2f} in {cy} — " + _switch(f"{M.shown(prem, 2):,.2f}")
                              + (f"; {wy} was filed: T1-ADJ {wy}" if wy in filed_years and not transition else ""))
                    if ask and cy == year:
                        action += "; " + _question(f"{M.shown(prem, 2):,.2f}")
            rows.append({"symbol": lot.symbol, "account": lot.account, "written": lot.write_date, "write_year": wy,
                         "units": c.units, "premium": M.shown(prem, 2), "closed": c.date, "close_kind": c.kind,
                         "close_year": cy, "paid": M.shown(c.paid, 2), "timing": "grant" if grant else "close",
                         "where": where, "action": action,
                         "attention": action.startswith("ATTENTION"),
                         "question": "QUESTION:" in action})
        if still_open:
            prem = lot.per_unit * lot.open_units
            expiry = parse_option_expiry(lot.symbol)
            if _expired(expiry):
                # Past its expiry date within (or before) the tax year yet
                # never closed in the books: the export dropped the
                # expiry / assignment row. Not "open" — unknown.
                rows.append({"symbol": lot.symbol, "account": lot.account, "written": lot.write_date,
                             "write_year": wy, "units": lot.open_units, "premium": M.shown(prem, 2),
                             "closed": "", "close_kind": "expired?", "close_year": None, "paid": 0.0,
                             "timing": "grant" if grant else "close",
                             "where": f"expired {expiry} but no expiry/assignment row — check the export",
                             "action": (f"ATTENTION: import the expiry, assignment or buy-back row for "
                                        f"{lot.open_units:g} unit(s) (the broker export is missing it); "
                                        f"until then the {M.shown(prem, 2):,.2f} premium's year is unknown"),
                             "attention": True, "question": False})
                continue
            if grant:
                where = f"premium {M.shown(prem, 2):,.2f} recognised in {wy}; open"
                action = (_missed_text(f"{M.shown(prem, 2):,.2f}") if missed else
                          f"if assigned in a later year after {wy} is filed: T1-ADJ {wy} to remove it (s.49(4)); if bought back: loss in that year; if it expires: nothing")
            else:
                where = f"nothing in {wy} while open (close timing)"
                action = (_double_text(f"{M.shown(prem, 2):,.2f}", None) if double else
                          f"the Act puts {M.shown(prem, 2):,.2f} in {wy} (s.49(1)) — " + _switch(f"{M.shown(prem, 2):,.2f}"))
            rows.append({"symbol": lot.symbol, "account": lot.account, "written": lot.write_date, "write_year": wy,
                         "units": lot.open_units, "premium": M.shown(prem, 2), "closed": "", "close_kind": "open",
                         "close_year": None, "paid": 0.0, "timing": "grant" if grant else "close",
                         "where": where, "action": action,
                         "attention": action.startswith("ATTENTION"),
                         "question": False})
    rows.sort(key=lambda r: (r["write_year"], r["symbol"], r["written"]))
    return rows


def expired_open(transactions: List[TaxTransaction], year: int,
                 today: Optional[date] = None,
                 tax_date: Optional[str] = None,
                 country: Optional[str] = None) -> List[Dict[str, Any]]:
    """Option positions — LONG or written — still open in the books
    although the contract's expiry has passed (by the year end, or by
    the last date the books cover, and before `today`): the export is
    missing the expiry, exercise or assignment row. A data check, not a
    tax rule: in either country the missing row keeps a written
    premium or a long option's cost out of the year it belongs to
    (S066-15 — a US project had no such check at all). A trade the broker
    marks CLOSE with nothing it closes opens no position in Canadian or
    US books (lib/unbacked_close, CA-OPT-12, US-BASIS-04)."""
    from taxjson.lib.country import marked_close_decides, is_usa
    by_position = country is not None and not marked_close_decides(country)
    profile = 'us_main' if country is not None and is_usa(country) else 'ca_main'
    _date_of = date_basis_of(tax_date)
    rows = sorted((t for t in transactions
                   if t.action in ("BUYSELL", "ASSIGN", "SPLIT",
                                   "OPENING_BALANCE", "TRANSFER")
                   and is_option_symbol(t.symbol or "")),
                  key=lambda x: event_sort_key(x, profile=profile,
                                               date_of=_date_of))
    # One split reported twice is ONE event per account (CA-CORP-12).
    rows = dedupe_split_events(rows, per_account=True)
    # A contract transferred out is not open past its expiry here
    # (the walk skipped TRANSFER rows and asked for its expiry row,
    # 2026-10-24 audit A27); a zero-net transfer cluster is a no-op.
    transfers = kept_transfers(rows)
    pos: Dict[Any, float] = {}
    # Positions the broker says were opened before the data (a sale
    # coded IB C with no long held, a buy coded C with no short): the
    # missing row is the PURCHASE (or the write), not the expiry.
    closing: Dict[Any, bool] = {}
    closes = CloseWalk()
    for t in rows:
        key = (t.account or "", t.symbol)
        q = float(t.quantity or 0.0)
        if t.action == "SPLIT":
            ratio = q if q > 0 else 1.0
            new = (getattr(t, "symbol_new", "") or "").strip() or t.symbol
            p = pos.pop(key, 0.0) * ratio
            nk = (t.account or "", new)
            pos[nk] = pos.get(nk, 0.0) + p
            if closing.pop(key, False):
                closing[nk] = True
            continue
        if t.action == "TRANSFER" and id(t) not in transfers:
            continue
        _p = pos.get(key, 0.0)
        # (a marked CLOSE's unbacked units open nothing: lib/unbacked_close)
        _u = closes.read(key, t, _p).unbacked if t.action == "BUYSELL" else 0.0
        if by_position and _u > 1e-9:
            closing[key], _u = True, 0.0
        pos[key] = _p + q + (_u if q < 0 else -_u)
        if abs(pos[key]) < 1e-9:
            closing.pop(key, None)
    _expired = _expired_test(transactions, year, today, _date_of)
    out = []
    for (acct, sym), q in sorted(pos.items()):
        if abs(q) < 1e-9:
            continue
        expiry = parse_option_expiry(sym)
        if _expired(expiry):
            out.append({"account": acct, "symbol": sym, "quantity": q,
                        "expiry": expiry,
                        "side": "written" if q < 0 else "long",
                        "broker_closing": bool(closing.get((acct, sym)))})
    return out


# The checklist step whose mark answers the transition question
# (lib/checklist; `tjs checklist --done option-boundary`).
QUESTION_STEP = "option-boundary"


def project_question_rows(root, cfg: Dict[str, Any],
                          today: Optional[date] = None
                          ) -> List[Dict[str, Any]]:
    """The `straddling` rows of a project's taxable books that ask the
    transition question (CA-OPT-11, row "question"): contracts written
    before `option_grant_timing_since` and closed — bought back, expired
    or cash-settled — in the project year, with no filed-year lock that
    records how their write year was filed. Canada on grant timing only
    (a US premium is taxed at the close in every year, US-OPT-07); []
    when the project cannot be read. Reads files only (the run's
    warning, the checklist's option-boundary answers)."""
    import json as _json
    from pathlib import Path as _Path
    from taxjson.lib.country import CountryError, is_usa, settings_tax_date
    from taxjson.lib.pipeline import option_timing_from_settings
    root = _Path(root)
    settings = settings_of(cfg)
    accounts = (cfg or {}).get("accounts") or {}
    year = settings.year
    if not isinstance(year, int) or isinstance(year, bool):
        return []
    try:
        if is_usa(settings.country):
            return []
        kw = option_timing_from_settings(settings)
        tax_date = settings_tax_date(settings)
    except (CountryError, ValueError):
        return []
    if str(kw.get("option_premium_timing") or "close") != "grant":
        return []
    since = kw.get("option_grant_since")
    if since is None:
        return []
    labels: Dict[int, str] = {}
    try:
        years, timing = filed_locks(root, settings, labels=labels)
    except Exception:                                   # noqa: BLE001
        years, timing = set(), {}
    mh_pairs = None
    try:
        from taxjson.lib.missing_history import project_missing_history
        mh_pairs = project_missing_history(root) or None
    except Exception:                                   # noqa: BLE001
        mh_pairs = None
    fields = TaxTransaction.__dataclass_fields__
    out: List[Dict[str, Any]] = []
    for name, acfg in sorted(typed_accounts(accounts).items()):
        if not acfg.taxable or acfg.crypto:
            continue
        base = root / "work" / f"{name}_base.json"
        try:
            doc = _json.loads(base.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        raw = doc.get("transactions") if isinstance(doc, dict) else doc
        txs = []
        for r in raw if isinstance(raw, list) else []:
            if not isinstance(r, dict):
                continue
            try:
                txs.append(TaxTransaction(**{k: v for k, v in r.items()
                                             if k in fields}))
            except TypeError:
                continue
        if mh_pairs is not None:
            from taxjson.lib.missing_history import synthesize_openings
            try:
                # Quiet: the run's gains stage already said each line's
                # ATTENTION (short again, stale); said again here it was
                # a second copy on the run's console and the checklist's.
                txs, _log = synthesize_openings(txs, mh_pairs,
                                                flag_stale=False)
            except Exception:                           # noqa: BLE001
                pass
        for r in straddling(txs, year, "grant", since, years,
                            filed_timing=timing, today=today,
                            tax_date=tax_date, filed_labels=labels):
            if r.get("question"):
                r["account"] = r["account"] or name
                out.append(r)
    return out


def question_message(rows: List[Dict[str, Any]], year: int,
                     since: Optional[int]) -> Tuple[str, List[str]]:
    """(headline, details) of the run's Warning for the transition
    question rows (project_question_rows)."""
    total = sum(float(r.get("premium") or 0.0) for r in rows)
    wys = sorted({int(r["write_year"]) for r in rows})
    syms = sorted({r["symbol"] for r in rows})
    shown = ", ".join(syms[:4]) + (f" +{len(syms) - 4} more"
                                   if len(syms) > 4 else "")
    n = len(rows)
    yrs = " and ".join(str(y) for y in wys)
    head = (f"{n} option contract{'s' if n != 1 else ''} you wrote in "
            f"{yrs} and closed in {year} {'are' if n != 1 else 'is'} on "
            f"transition close timing: {M.shown(total, 2):,.2f} of premium is taxed "
            f"in {year}")
    if len(wys) == 1:
        wy = wys[0]
        ask = (f"Did your {wy} return report these premiums when the "
               f"contracts were written? If yes, set "
               f"option_grant_timing_since = {wy} in [settings]: the "
               f"premiums then stay in {wy} and only the closes are "
               f"{year}'s (ITA s.49(1)).")
    else:
        ask = (f"Did your {yrs} returns report these premiums when the "
               f"contracts were written? If yes, set "
               f"option_grant_timing_since in [settings] to the first of "
               f"those years whose return did: those premiums then stay "
               f"in their write year and only the closes are {year}'s "
               f"(ITA s.49(1)).")
    return head, [
        f"{shown} (option_grant_timing_since = {since} keeps contracts "
        f"written before {since} on close timing).",
        ask,
        "If not, the transition is right: confirm it with `tjs "
        "checklist --done option-boundary`. `tjs option-boundary` "
        "lists each contract."]


def question_detail(rows: List[Dict[str, Any]], year: int) -> str:
    """One line for the checklist: the contracts, the
    premium at stake and the question."""
    total = sum(float(r.get("premium") or 0.0) for r in rows)
    wys = sorted({int(r["write_year"]) for r in rows})
    yrs = " and ".join(str(y) for y in wys)
    n = len(rows)
    first = wys[0]
    return (f"{n} contract{'s' if n != 1 else ''} written in {yrs} and "
            f"closed in {year} on transition close timing ({M.shown(total, 2):,.2f} "
            f"of premium taxed in {year}): did your {yrs} return report "
            f"these premiums when written? If yes set "
            f"option_grant_timing_since = {first}; if not, `tjs "
            f"checklist --done option-boundary`")
