"""Corporate-action normalization + country-specific election rules.

Three layers:

1. Broker extractors (`parse_ib_corporate_actions`,
   `parse_questrade_corporate_actions`) read each broker's CSV and emit
   a normalized list of `CorporateAction` events. IB-side handling
   collapses cross-listing journals (multi-hop, with cycle guard),
   drops `Code=Ca` cancellations, and uses ISIN country prefixes for
   market suffixes. Questrade-side handles spinoff DIS-row sequences
   (warrant→rights conversions netting to one logical event). RBC
   Direct's (`parse_rbc_corporate_actions`) is lib/rbc_corp_actions: it
   reads the RBC parser's rows with the RBC reorganization rules here.

2. `RULES_BY_COUNTRY[country][action_type]` maps `(event, election_choice)`
   to a list of taxjson transaction dicts. Currently implemented:
   - canada/merger: `taxable_disposition`, `rollover_s_85_1_5`
   - canada/spinoff: `taxable_deemed_dividend`, `rollover_s_86_1`
   - usa/merger: `taxable_exchange`, `reorg_368`, `reorg_368_boot`
   - usa/spinoff: `taxable_distribution_301`, `tax_free_355`
   - both: `rename` (auto-elected)
   `IGNORE_ELECTION` is universal (skips emit for IB-noise rows). Every
   lookup canonicalises the country through lib/country (an alias such
   as "us" works; an unknown country raises instead of offering only
   `ignore`).

3. `Manifest` (JSON on disk, atomic save) records the user's election
   decision per `event_id`. Re-running with the same manifest is
   deterministic and produces the same taxjson rows; that file is the
   audit artifact for why a given event was treated as a rollover vs.
   a disposition vs. ignored. event_id normalizes the date before
   hashing so IB timezone-suffix drift doesn't orphan elections.
"""

from __future__ import annotations

from taxjson.project.settings import as_settings
from taxjson.lib.once import said_set

from taxjson.lib.stage_msg import emit_line
import csv
import hashlib
import io
import json
import math
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Mapping, Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from taxjson.lib.privacy import mask_id
from taxjson.lib.ib_listing import (_IB_CURRENCY_TAGS, _ib_currency_ext,
                                    _ib_listing_ext)
from taxjson.model import evidence as _evidence
from taxjson.model import money as M


# --- Event schema ----------------------------------------------------------


@dataclass
class CorporateAction:
    """Normalized corporate-action event, broker-agnostic.

    The `event_id` is a stable hash of the identifying fields so re-running
    extraction produces the same id and the elections manifest stays valid
    across re-runs (the manifest is keyed by event_id).
    """
    date: str
    time: str
    action_type: str        # 'merger' | 'spinoff' | 'split' | 'name_change'
    source_symbol: str      # e.g. 'ABG.TO'
    source_isin: str
    target_symbol: str      # e.g. 'ABH.US'
    target_isin: str
    ratio_new: float        # "1 for 16" → 1
    ratio_old: float        # "1 for 16" → 16
    qty_disposed: float
    qty_received: float
    fmv: float              # source-currency FMV of the disposition leg
    currency: str           # disposition currency (drives source suffix)
    target_currency: str    # acquisition currency (drives target suffix)
    account: str
    raw_descriptions: List[str] = field(default_factory=list)
    event_id: str = ""
    # Acquisition-side FMV in the target currency. Critical when the
    # merger crosses currencies (ABG.TO CAD → ABH.US USD): the BUY
    # leg's new-basis is the USD value, not the source-side CAD figure.
    # Defaults to 0 for back-compat / unknown — rules that need it
    # should fall back to `fmv` rather than emit a zero-value row.
    target_fmv: float = 0.0
    # Cash-in-lieu the broker paid for the fractional target share a
    # merger ratio leaves over (RBC's `CIL` rows). Booked as a small
    # disposition of the fractional share; 0 when the ratio divided
    # cleanly or the broker reported no cash-in-lieu.
    cash_in_lieu: float = 0.0
    cash_in_lieu_currency: str = ""
    # A spin-off's cash in lieu (Questrade / RBC CIL row): the fraction
    # paid in cash ON TOP of `qty_received` (0: not stated), the day the
    # cash was paid, and whether the brokerage parser books that fraction
    # itself (Questrade's same-day $0 pair). The s.86.1 rollover sells
    # the fraction at the cash (CA-CORP-05). NOT part of the event id.
    fraction_in_lieu: float = 0.0
    cash_in_lieu_date: str = ""
    cil_broker_booked: bool = False
    # The cash in lieu by the day it was paid, [(day, fraction, cash)],
    # when it was paid on MORE than one day: two broker accounts of one
    # taxjson account (`combine_broker_copies`), or an RBC account's
    # cash-in-lieu rows of two days. `cash_in_lieu` and
    # `fraction_in_lieu` stay the totals and `cash_in_lieu_date` the
    # first day; the emitters sell each day's fraction on its own day
    # (`_cil_sale_parts`; backlog TJ-5057: one sale on the first day
    # moved a January payment into December). Empty: one day.
    # NOT part of the event id.
    cash_in_lieu_parts: List[Tuple[str, float, float]] = field(
        default_factory=list)
    # True when the broker actually DELIVERS fractional shares (IB):
    # qty_received is the exact delivered quantity, so emitters must
    # not snap a real 0.5-share delivery to whole+cash-in-lieu — that
    # manufactured a phantom -0.5 short the moment the user sold their
    # actual fractional (e.g. a 1-for-2 split-up of an odd lot).
    # False (default): unknown broker semantics — snap as before.
    fractional_delivery: bool = False
    # The shares a cross-listing journal moved on from the delivered
    # listing, when it moved fewer than the merger delivered (IB journals
    # 120 of a delivered 120.0041), in this statement or another of the
    # account's: the delivered listing is IB's intermediate one, and a
    # fraction under _FRACTIONAL_DUST is its rounding residue, snapped as
    # before (`_snap_received`; TJ-5537). 0: no journal, or one that moved
    # them all, and the delivered fraction is kept. NOT part of the event
    # id.
    journal_qty: float = 0.0
    # Currency `target_fmv` is denominated in, when it differs from
    # `target_currency`: a cross-listing chain keeps the value of the
    # ECONOMIC merger hop (ABH.CAD in-leg, CAD) while the position
    # lands on the final hop's listing (ABH.US, USD). '' = the target
    # currency.
    target_fmv_currency: str = ''
    # The broker account the event was read from (IB statement account,
    # Questrade 'Account #', RBC 'Account'); '' when the export does not
    # say. NOT part of the event id — one election covers the event in
    # every broker account of a taxjson account — but it tells an
    # overlapping statement of ONE broker account (same event, emit once)
    # from a second broker account holding the same security (its
    # shares must be booked too). See `combine_broker_copies`.
    broker_account: str = ''
    # The record date the broker states for a distribution (Questrade's
    # "REC mm/dd/yy"): the parent shares bought on or after it are not
    # entitled to it. '' when not stated. NOT part of the event id.
    record_date: str = ''
    # The shares paid on over two broker accounts of one chain, each
    # stating its own count (Questrade's "ON n SHS"); `ratio_old` is one
    # account's, and is in the event id. 0: `ratio_old` says it (TJ-1290).
    parent_qty_all_accounts: float = 0.0
    # The id the event had as the export spelled it, when the identifying
    # fields hold a symbol with a lower-case letter that lib/corp_extract
    # respelled (`rehash`): an election saved under it follows the event
    # (`aliases`, Manifest.migrate_legacy; backlog TJ-4616). '' otherwise.
    # NOT part of the event id.
    read_event_id: str = ''
    # The key of the cash-in-lieu row(s) of a spin-off (lib/brokerages/
    # base `row_key`: the first row's export and line, a hash of the
    # rows' cells): the UNBOOKED line of a fraction no row sells names it,
    # and a .tt line that sells it by hand carries it (`row=`; backlog
    # TJ-5663). '' when the extractor names none. NOT part of the event id.
    cil_row_key: str = ''
    # The same rows' key in each export holding them (overlapping
    # downloads: the same hash, another file and line), `cil_row_key`
    # among them: a .tt line may carry any (warn_unsold_spinoff_cil).
    cil_row_copies: Tuple[str, ...] = ()
    # The cash in lieu by currency ("15.00 CAD and 10.00 USD") when the
    # rows leave it paid in two: one sale cannot hold it, so no row of the
    # event sells it (`fraction_in_lieu` 0) and it is said (`cil_standing`;
    # TJ-6429, TJ-6430). NOT part of the event id.
    cil_mixed: str = ''
    # Broker accounts (masked) whose cash in lieu was all taken back, in a
    # merger's event added from several (`_copies_added`): the ratio's
    # fraction holds theirs too, sold for the others' cash (`_say_taken_back`).
    cil_taken_back: str = ''
    # Whether the export states a merger's ratio. False (RBC wording with
    # no "NEW = OLD" phrase): `ratio_new` and `ratio_old` are 1 and 1 for
    # the event id alone, and the fraction paid in cash is the one the
    # cash-in-lieu rows state (`fraction_in_lieu`) or the election's
    # `new_per_old` (`_merger_fraction`; TJ-6483). NOT part of the event id.
    ratio_stated: bool = True
    # The broker accounts whose holdings the event adds up
    # (`combine_broker_copies`): each is paid cash for less than one share.
    holdings: int = 1
    # The export's rows of a share exchange, each what it moves and its row
    # key in each export that holds it: the stage leaves them UNBOOKED where
    # it must not book the event (lib/exchanges_by_hand, TJ-6644). NOT part
    # of the event id.
    exchange_rows: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()

    def __post_init__(self):
        # The emitters date a second leg one second AFTER the event
        # (`_bump_time`): an event at 23:59:59 (or with no time) put
        # both legs on one second, so a same-symbol exchange's new BUY
        # could pool before the SELL of the old shares (audit S074-02).
        # Leave room for the bump. Not part of the event id.
        self.time = _clamp_time(self.time, _LATEST_EVENT_TIME)
        if not self.event_id:
            self.event_id = self._compute_id()

    @property
    def old_count(self) -> float:
        """The old shares `ratio_new` was paid on: over every broker account
        of a chain, as `ratio_new` is (TJ-1323)."""
        return self.parent_qty_all_accounts or self.ratio_old

    @property
    def ratio(self) -> float:
        return self.ratio_new / self.old_count if self.old_count else 0.0

    def summary(self) -> str:
        if self.action_type == 'unsupported':
            return (f"{self.date} UNSUPPORTED corporate action: "
                    f"{self.source_symbol} -> {self.target_symbol} — "
                    f"taxjson cannot book it; record it by hand in a .tt "
                    f"file, then elect `ignore`")
        if not self.ratio_stated:
            # (The head as `_SUMMARY_RE` reads it.)
            return (
                f"{self.date} {self.action_type}: "
                f"{self.source_symbol} → {self.target_symbol} "
                f"({self.ratio_new}-for-{self.old_count} assumed: the export "
                f"states no ratio; {self.qty_received:g} new for "
                f"{self.qty_disposed:g} old, "
                f"FMV {M.shown(self.fmv, 2):.2f} {self.currency})")
        return (
            f"{self.date} {self.action_type}: "
            f"{self.source_symbol} → {self.target_symbol} "
            f"({self.ratio_new}-for-{self.old_count}, ratio {self.ratio:.6g}, "
            f"FMV {M.shown(self.fmv, 2):.2f} {self.currency})"
        )

    @staticmethod
    def _normalize_date(s: str) -> str:
        """Reduce a date string to ISO `YYYY-MM-DD`. IB occasionally
        appends timezone hints (`"2025-10-22 EST"`, `"2025-10-22, 20:25"`)
        that would otherwise change the hashed `event_id` between runs
        and orphan the user's saved election in the manifest. Strip
        anything after the first 10 chars; if those 10 don't look like
        a date, fall through and let the hash use the raw string (a
        wrong-format input is a separate problem the caller should
        surface)."""
        if not s:
            return ''
        head = s[:10]
        if len(head) == 10 and head[4] == '-' and head[7] == '-':
            return head
        return s

    def _hash(self, n: int, *, account_salted: bool = False) -> str:
        """Hash of the event's identifying fields. The taxjson account
        name is NOT one of them (R1-301): the manifest is stored per
        account, so the name added no uniqueness, and renaming
        [accounts.rrsp] to retireA orphaned every election. Ids made
        before that fix were salted with the account name —
        `account_salted=True` reproduces them for migration."""
        parts = (
            self._normalize_date(self.date),
            self.action_type, self.source_isin, self.target_isin,
            f"{self.ratio_new}-for-{self.ratio_old}",
        ) + ((self.account,) if account_salted else ())
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:n]

    @staticmethod
    def _sym_root(symbol: str) -> str:
        """Lowercased symbol with its market suffix and punctuation
        stripped: ABG.TO -> abg, ABH.CAD.TO -> abhcad, SAMPLC.B.US ->
        brkb. Used only for the readable part of the event id."""
        parts = (symbol or '').rsplit('.', 1)
        if len(parts) == 2 and parts[1].upper() in set(
                _CURRENCY_SUFFIX.values()):
            symbol = parts[0]
        root = re.sub(r'[^A-Za-z0-9]', '', symbol).lower()
        return root or 'x'

    def _compute_id(self, *, account_salted: bool = False) -> str:
        """Human-legible id: `YYYYMMDD-src-tgt-hhhh`, e.g.
        `20250317-abg-abh-1a2b`. The readable part carries date and
        symbols; the 4-hex suffix (hashed from the FULL identifying
        fields: ISINs, ratio — not the account name) keeps ids unique
        when the readable part collides. Older manifests used the bare
        12-hex hash, or this form salted with the account name —
        `Manifest.migrate_legacy` rekeys both automatically."""
        date = self._normalize_date(self.date).replace('-', '')
        return (f"{date}-{self._sym_root(self.source_symbol)}-"
                f"{self._sym_root(self.target_symbol)}-"
                f"{self._hash(4, account_salted=account_salted)}")

    def rehash(self) -> None:
        """Recompute the id after the identifying fields were respelled
        (lib/corp_extract.extract_events), keeping the id as read in
        `read_event_id`."""
        new = self._compute_id()
        if new != self.event_id:
            self.read_event_id = self.read_event_id or self.event_id
            self.event_id = new

    def aliases(self) -> Tuple[str, ...]:
        """The other ids an election for this event may be saved under:
        the id as the export spelled it (`read_event_id`), the
        account-salted id, the pre-2026-07 opaque hash."""
        return tuple(a for a in (self.read_event_id,
                                 self.legacy_event_id(),
                                 self.account_salted_event_id()) if a)

    def account_salted_event_id(self) -> str:
        """The id this event had before R1-301 (4-hex suffix salted
        with the taxjson account name) — the alias every manifest
        written by that scheme is keyed by."""
        return self._compute_id(account_salted=True)

    def legacy_event_id(self) -> str:
        """The pre-2026-07 opaque id (12-hex content hash, which was
        salted with the account name) — kept so existing manifests
        migrate instead of orphaning elections."""
        return self._hash(12, account_salted=True)

    def to_dict(self) -> dict:
        return asdict(self)


# --- IB extractor ----------------------------------------------------------


# Matches an IB "Merged(Acquisition)" Corporate Action description, e.g.:
#   ABG(CA0000000001) Merged(Acquisition) WITH US0000000002 1 for 16 (ABH.CAD, ABH GOLD INC, US0000000002)
# The trailing parenthetical block also carries a target ticker (which may be
# the cross-listing intermediate like "ABH.CAD") that we use to chain the
# subsequent .CAD→.US journal into a single logical event.
#
# Tickers may carry a class-share space ('SAMPLC B') and ratios a decimal
# ('1.025 for 1'); both shapes used to fall through every regex and the
# merger was booked by nobody (2026-09 audit). Spaces become dots, the
# way the statement parser spells the same ticker.
_IB_TICKER = r'[A-Z0-9][A-Z0-9.]*(?:\s[A-Z0-9][A-Z0-9.]*)?'
_IB_NUM = r'\d+(?:\.\d+)?'
_IB_MERGER_RE = re.compile(
    rf'^\s*({_IB_TICKER})\(([A-Z0-9]+)\)\s+Merged\(Acquisition\)\s+WITH\s+'
    rf'([A-Z0-9]+)\s+({_IB_NUM})\s+for\s+({_IB_NUM})\s*'
    rf'\(({_IB_TICKER}),\s*[^,]+,\s*([A-Z0-9]+)\)',
    re.IGNORECASE,
)

# Multi-counterparty variant — a SPLIT-UP / separation, e.g. (synthetic):
#   SAMPLE(US0000000101) Merged(Acquisition) WITH SAMPLEV 1 for 2,
#   US0000000102 1 for 2 (SAMPLEA, SAMPLE AEROSPACE, US0000000103)
# One old share is exchanged for shares of TWO (or more) successor
# companies. IB reports one out-leg (the old position) and one in-leg
# per successor, all under the same description. The single-target
# regex above can't match the comma-separated WITH clause, so these
# events were silently dropped — leaving phantom positions (the old
# symbol never disposed / the successors never acquired).
_IB_MULTI_MERGER_RE = re.compile(
    rf'^\s*({_IB_TICKER})\(([A-Z0-9]+)\)\s+Merged\(Acquisition\)\s+WITH\s+'
    rf'((?:[A-Z0-9.]+\s+{_IB_NUM}\s+for\s+{_IB_NUM})'
    rf'(?:\s*,\s*[A-Z0-9.]+\s+{_IB_NUM}\s+for\s+{_IB_NUM})+)\s*'
    rf'\(({_IB_TICKER}),\s*[^,]+,\s*([A-Z0-9]+)\)',
    re.IGNORECASE,
)
_IB_WITH_PAIR_RE = re.compile(
    rf'([A-Z0-9.]+)\s+({_IB_NUM})\s+for\s+({_IB_NUM})', re.IGNORECASE)

# A cash takeover: the shares are bought out for cash, no new shares.
#   SAMPMV(US0000000555) Merged(Acquisition) FOR USD 30.00 PER SHARE (SAMPMV, SAMPLE CO, US0000000555)
# A plain disposition at the cash amount — the statement parser books it
# as a sale (ib_extractor, Corporate Actions branch); no election.
_IB_CASH_MERGER_RE = re.compile(
    rf'^\s*({_IB_TICKER})\s*\(([^)]*)\)\s+Merged\([^)]*\)\s+FOR\s+'
    rf'([A-Z]{{3}})\s+([\d,]*\.?\d+)\s+PER\s+SHARE\b', re.IGNORECASE)

# Any other merger-shaped row (a stock + cash offer 'WITH <id> 1 for 2
# AND USD 5.00', an unfamiliar layout): neither booked by the parser nor
# understood here. It becomes an `unsupported` event that stops the run
# until the user books it by hand and marks it `ignore`.
_IB_ANY_MERGER_RE = re.compile(r'\bMerged\(', re.IGNORECASE)

# IB spin-off row (the new shares arrive with a Value, no cash):
#   PARNT(CA0000000777) Spinoff  1 for 5 (SPNCO, SPINCO CORP, CA0000000778)
_IB_SPINOFF_TARGET_RE = re.compile(
    r'\bSpinoff\b.*?\(([A-Z0-9][A-Z0-9 .]*?)\s*,(?:[^,]*,\s*([A-Z0-9]+)\s*\))?',
    re.IGNORECASE)
_IB_SPINOFF_PARENT_RE = re.compile(
    rf'^\s*({_IB_TICKER})\s*\(([A-Z0-9]*)\)\s+Spinoff\b', re.IGNORECASE)
_IB_SPINOFF_RATIO_RE = re.compile(
    rf'\bSpinoff\s+({_IB_NUM})\s+for\s+({_IB_NUM})', re.IGNORECASE)


def _ib_ticker(tok: str) -> str:
    return re.sub(r'\s+', '.', (tok or '').strip())


def ib_spinoff_parts(description: str) -> Optional[Dict[str, Any]]:
    """The parts of an IB Corporate Actions spin-off row, or None when
    `description` is not one. Shared with the statement parser, which
    leaves exactly these rows to taxjson-corp-actions (the spin-off is a
    tax election: a dividend in kind at FMV, or s.86.1) — so the two
    stages can never disagree on who books a row."""
    d = description or ''
    mt = _IB_SPINOFF_TARGET_RE.search(d)
    if not mt:
        return None
    mp = _IB_SPINOFF_PARENT_RE.match(d)
    mr = _IB_SPINOFF_RATIO_RE.search(d)
    return {
        'target': _ib_ticker(mt.group(1)),
        'target_isin': (mt.group(2) or '').strip(),
        'parent': _ib_ticker(mp.group(1)) if mp else '',
        'parent_isin': (mp.group(2) or '').strip() if mp else '',
        'ratio_new': float(mr.group(1)) if mr else 0.0,
        'ratio_old': float(mr.group(2)) if mr else 0.0,
    }


def ib_cash_merger(description: str) -> Optional[Tuple[str, str, float]]:
    """(ticker, currency, cash per share) when `description` is an IB
    cash takeover row, else None."""
    m = _IB_CASH_MERGER_RE.match(description or '')
    if not m:
        return None
    return (_ib_ticker(m.group(1)), m.group(3).upper(),
            _num_text(m.group(4), where=description[:60]))


def ib_merger_owned(description: str) -> bool:
    """True when taxjson-corp-actions takes responsibility for this IB
    Corporate Actions row: a stock merger it books after an election, or
    an unsupported merger shape it turns into a blocking event. Cash
    takeovers and tender journals are the statement parser's."""
    d = description or ''
    if ib_cash_merger(d) or _IB_TENDER_RE.match(d):
        return False
    return bool(_IB_ANY_MERGER_RE.search(d))

# Tender / voluntary-offer share journals. IB books a tendered position
# as a pair of zero-proceeds legs that move the shares onto a `.TEN`
# placeholder line, then — on allocation — either journals them back
# with a `Merged(Voluntary Offer Allocation)` pair or settles them:
#   SAMPMW(CA0000000001) Tendered to 12345678 1 FOR 1 (SAMPMW.TEN, SAMPLE GOLD CORP - TENDER, CA0000000001)
#   SAMPMW.TEN(12345678) Merged(Voluntary Offer Allocation) WITH CA0000000001 1 for 1 (SAMPMW, SAMPLE GOLD CORP, CA0000000001)
# Neither is a merger the election machinery should ask about: the
# zero-proceeds round trip is a no-op journal and a cash settlement is
# a plain disposition. Both are handled by the statement parser
# (ib_extractor's Corporate Actions branch, via `ib_tender_root`);
# recognized here so the merger regexes can never be widened onto them
# by accident and so `parse_ib_corporate_actions` skips them on purpose.
_IB_TENDER_RE = re.compile(
    r'^\s*([A-Z0-9][A-Z0-9\s.]*?)\s*\(([^)]*)\)\s+'
    r'(?:Tendered\s+to\b|Merged\(Voluntary\s+Offer\s+Allocation\))',
    re.IGNORECASE)


def ib_tender_root(description: str) -> Optional[str]:
    """The underlying ticker (`.TEN` placeholder suffix stripped) when
    `description` is an IB tender / voluntary-offer journal row, else
    None. Both the out-leg (`SAMPMW(...) Tendered to ...`) and the
    placeholder leg (`SAMPMW.TEN(...) Merged(Voluntary Offer ...)`)
    resolve to the same root so a statement parser can net them."""
    m = _IB_TENDER_RE.match(description or '')
    if not m:
        return None
    root = m.group(1).strip().replace(' ', '.')
    if root.upper().endswith('.TEN'):
        root = root[:-4]
    return root

# Currency -> listing suffix: the market data's table (lib/markets).
from taxjson.lib.markets import currency_suffixes as _cur_sfx  # noqa: E402
_CURRENCY_SUFFIX = _cur_sfx()


def _f(x: str, where: str = '') -> float:
    """A numeric cell; blank or '-' is 0. Anything else goes through the
    strict parser: a decimal comma ('1234,56') is REFUSED — stripping
    every comma read it 100x too large."""
    s = (x or '').strip()
    if s in ('', '-'):
        return 0.0
    from taxjson.lib.brokerages.base import parse_strict_number
    return parse_strict_number(s, where=where)


def _num_text(s: str, where: str = '') -> float:
    """A number captured from description text ('1,234.50'): thousands
    commas only; a decimal comma is refused."""
    from taxjson.lib.brokerages.base import check_comma_grouping
    check_comma_grouping(s, where=where)
    return float(s.replace(',', ''))


# The Corporate Actions columns read by name (S072-22).
_IB_CA_COLUMNS = ('Currency', 'Date/Time', 'Description', 'Quantity',
                  'Value')


def _read_ib_corporate_actions(csv_path: Path) -> Dict[str, Any]:
    """The Corporate Actions rows of one IB statement, sorted into merger
    rows, spin-off rows (and their `Ca` cancellations) and merger-shaped
    rows nothing understands. Every row carries the statement's account
    (`stmt`) so rows read from another statement keep their own."""
    rows: List[Dict[str, str]] = []
    # Spin-off rows; `Ca` cancellations of ANY corporate-action row are
    # kept apart and matched against the originals of every statement
    # of the account (`_ib_apply_cancellations`): a cancelled event must
    # not be offered for election.
    spin_rows: List[Dict[str, Any]] = []
    cancels: List[Dict[str, Any]] = []
    # Merger-shaped rows neither regex understands (see _IB_ANY_MERGER_RE).
    odd_rows: List[Dict[str, Any]] = []
    # Financial Instrument Information listing venues, in the statement
    # parser's `fii` shape, so merger legs follow its listing rule.
    fii: Dict[tuple, Dict[str, str]] = {}
    statement_account = ''
    # Decoded the way the IB transaction parser reads the same file
    # (base.decode_broker_text): a UTF-16 re-save, or a UTF-8 BOM, is
    # read, not refused (audit A2-0101). A legacy encoding still raises
    # UnicodeDecodeError, which the CLI reports in one line.
    _raw = Path(csv_path).read_bytes()
    _text = (_raw.decode('utf-16') if _raw[:2] in (b'\xff\xfe', b'\xfe\xff')
             else _raw.decode('utf-8-sig'))
    with io.StringIO(_text.replace('\r\n', '\n').replace('\r', '\n')) as f:
        reader = csv.reader(f)
        header_map: Dict[str, int] = {}
        info_header: Dict[str, int] = {}
        fii_header: Dict[str, int] = {}
        for raw_row in reader:
            if (raw_row and raw_row[0] == 'Financial Instrument Information'
                    and len(raw_row) > 1):
                if raw_row[1] == 'Header':
                    fii_header = {c: i for i, c in enumerate(raw_row)}
                elif raw_row[1] == 'Data' and fii_header:
                    def _g(col):
                        i = fii_header.get(col)
                        return (raw_row[i] if i is not None
                                and i < len(raw_row) else '').strip()
                    cat = _g('Asset Category')
                    if cat in ('Stocks', 'Warrants'):
                        for t in _g('Symbol').split(','):
                            t = t.strip()
                            for k in (re.sub(r'\s+', ' ', t),
                                      re.sub(r'\s+', '.', t)):
                                if k:
                                    fii.setdefault(
                                        (cat, k), {'exch': _g('Listing Exch')})
                continue
            if (raw_row and raw_row[0] == 'Account Information'
                    and len(raw_row) > 1):
                if raw_row[1] == 'Header':
                    info_header = {c: i for i, c in enumerate(raw_row)}
                elif raw_row[1] == 'Data' and not statement_account:
                    fn = raw_row[info_header.get('Field Name', 2)] \
                        if info_header.get('Field Name', 2) < len(raw_row) else ''
                    fi = info_header.get('Field Value', 3)
                    if fn == 'Account' and fi < len(raw_row):
                        statement_account = (raw_row[fi].split() or [''])[0]
                continue
            if not raw_row or raw_row[0] != 'Corporate Actions':
                continue
            if raw_row[1] == 'Header':
                header_map = {c: i for i, c in enumerate(raw_row)}
                # Columns by NAME only: the fixed-position fallback fit
                # the single-account layout, and in the consolidated
                # (Account-column) layout it read Report Date as the
                # event date — or matched no merger at all (S072-22).
                missing = [c for c in _IB_CA_COLUMNS if c not in header_map]
                if missing:
                    from taxjson.lib.brokerages.base import \
                        BrokerageParseError
                    raise BrokerageParseError(
                        f"{Path(csv_path).name}: Corporate Actions header "
                        f"is missing column(s) {', '.join(missing)} — "
                        f"refusing to guess them by position")
                continue
            if raw_row[1] != 'Data':
                continue
            if not header_map:
                from taxjson.lib.brokerages.base import BrokerageParseError
                raise BrokerageParseError(
                    f"{Path(csv_path).name}: a Corporate Actions Data row "
                    f"comes before any Corporate Actions Header row — its "
                    f"columns are unknown (IB's two layouts differ); "
                    f"re-download the statement")

            def cell(col, default=None):
                i = header_map.get(col)
                return raw_row[i] if i is not None and i < len(raw_row) else ''
            currency = cell('Currency')
            if currency in ('', 'Total', 'Total in CAD'):
                continue
            desc = cell('Description') or ''
            row_account = cell('Account') if 'Account' in header_map \
                else ''
            # Cancellation rows undo a previous entry: kept apart and
            # matched to their original (same description, negated
            # quantity) across the account's statements. The Code cell
            # is tokenised the way the statement parser does ('Ca;P',
            # 'Ca,P', 'Ca P'): a ';'-only split read 'Ca,P' as a live
            # row (A2-0970).
            code = raw_row[header_map.get('Code', len(raw_row) - 1)] if 'Code' in header_map else ''
            is_cancel = 'Ca' in re.split(r'[;,\s]+', code or '')
            date_time = _ib_norm_date_time(cell('Date/Time'))
            if is_cancel:
                cancels.append({
                    'currency': currency, 'date_time': date_time,
                    'description': desc, 'qty': _f(cell('Quantity')),
                    'value': _f(cell('Value')), 'account': row_account})
                continue
            spin = ib_spinoff_parts(desc)
            if spin is not None:
                spin_rows.append({
                    'currency': currency, 'date_time': date_time,
                    'description': desc, 'qty': _f(cell('Quantity')),
                    'value': _f(cell('Value')), 'parts': spin,
                    'account': row_account})
                continue
            # Tender / voluntary-offer journals are NOT mergers (see
            # _IB_TENDER_RE): the statement parser nets the zero-
            # proceeds round trip and books a cash settlement as a
            # sale. Skipped explicitly so a widened merger regex can
            # never turn the `.TEN` placeholder into an election.
            if _IB_TENDER_RE.match(desc):
                continue
            # A cash takeover is a sale the statement parser books.
            if ib_cash_merger(desc):
                continue
            rec = {
                'currency': currency,
                'date_time': date_time,
                'description': desc,
                'quantity': cell('Quantity'),
                'value': cell('Value'),
                'account': row_account,
            }
            if (_IB_ANY_MERGER_RE.search(desc)
                    and not _IB_MERGER_RE.match(desc.strip())
                    and not _IB_MULTI_MERGER_RE.match(desc.strip())):
                odd_rows.append(rec)
                continue
            rows.append(rec)
    for r in rows + spin_rows + cancels + odd_rows:
        r['stmt'] = statement_account
    return {'rows': rows, 'spin_rows': spin_rows,
            'cancels': cancels, 'odd_rows': odd_rows, 'fii': fii,
            'statement_account': statement_account}


def _ib_leg_symbol(sym: str, currency: str, fii: Dict[tuple, Any],
                   tsx_unit: bool = False) -> str:
    """An IB corporate-action leg's symbol under the statement parser's
    listing rule (`_ib_listing_ext`): a USD unit of a TSX-listed fund
    (QZAA.U) is the Canadian listing SAMPMD.U.TO, not a fictional `.US`
    security — the currency-only suffix left the real position open and
    disposed of a pool that never existed (A2-0209, A2-0219, the S010-06
    twin). `tsx_unit`: the other leg is such a unit, so a `.U` successor
    with no instrument row of its own is one too."""
    ext = _ib_listing_ext('Stocks', sym, currency, fii)
    if (ext != 'TO' and tsx_unit and re.search(r'[.\s][Uu]$', sym or '')
            and (currency or '').upper() == 'USD'):
        ext = 'TO'
    return _apply_suffix(sym, ext)


def _ib_warn_currency_tags(events: List[CorporateAction]) -> None:
    """Say once per symbol when an event's leg is an IB currency/venue
    tagged line (ABH.CAD): booked as a security of its own, apart from
    the plain listing. The statement parser's R1-59 warning never saw a
    symbol that appears only in a merger or spin-off (A2-0556)."""
    seen = set()
    for ev in events:
        for sym in (ev.source_symbol, ev.target_symbol):
            root = (sym or '').rsplit('.', 1)[0]
            if '.' not in root or root in seen:
                continue
            base, tag = root.rsplit('.', 1)
            if tag.upper() not in _IB_CURRENCY_TAGS:
                continue
            seen.add(root)
            emit_line(f"warning: IB corporate action {ev.event_id or ev.date}: "
                      f"symbol {root!r} ends in the currency/venue tag .{tag} "
                      f"— booked as {sym}, a security of its own apart from "
                      f"{base}. If it is the same security, join it in "
                      f"ticker.map with the listing that holds it (e.g. "
                      f"`GLOBAL {sym} {base}.US` or `{base}.TO`).")


def _ib_norm_date_time(s: str) -> str:
    """IB's 'YYYY-MM-DD, H:MM:SS' with the hour zero-padded, so the
    raw strings sort and compare as times: '9:30:00' sorted after
    '20:25:00' and a merger took its later leg's time (A2-0984)."""
    m = re.match(r'^(\d{4}-\d{2}-\d{2})(\s*[,;]\s*)(\d{1,2})(:\d{2}.*)$',
                 (s or '').strip())
    if not m:
        return (s or '').strip()
    return f"{m.group(1)}{m.group(2)}{int(m.group(3)):02d}{m.group(4)}"


def _ib_row_ident(r: Dict[str, Any]) -> tuple:
    """One IB Corporate Actions row, as repeated by overlapping
    statements of the same broker account."""
    qty = r['qty'] if 'qty' in r else _f(r.get('quantity'))
    val = r['value'] if isinstance(r.get('value'), float) else _f(
        r.get('value'))
    return (r.get('stmt', ''), r.get('account', ''), r['currency'],
            r['date_time'], r['description'], qty, val)


def _ib_union(own_rows: List[Dict[str, Any]],
              other_rows: List[List[Dict[str, Any]]]
              ) -> List[Dict[str, Any]]:
    """The rows of every statement of the account, each marked `own`
    when this statement holds it. A row the statements repeat
    (overlapping downloads) counts once — the most copies any one
    statement holds."""
    own_ids = {_ib_row_ident(r) for r in own_rows}
    union: Dict[tuple, Tuple[Dict[str, Any], int]] = {}
    sources: Dict[tuple, set] = defaultdict(set)
    for si, src_rows in enumerate([own_rows] + list(other_rows)):
        counts: Dict[tuple, int] = defaultdict(int)
        firsts: Dict[tuple, Dict[str, Any]] = {}
        for r in src_rows:
            i = _ib_row_ident(r)
            counts[i] += 1
            firsts.setdefault(i, r)
        for i, n in counts.items():
            sources[i].add(si)
            if i not in union or union[i][1] < n:
                union[i] = (firsts[i], n)
    # The same row in two statements with another Value (a corrected
    # statement beside the original): the value is in the identity, so
    # both copies were booked and the event disposed of the shares twice
    # (found checking the 2026-10 critique's #104 path). When each
    # statement holds only one of the values, it is one row: the larger
    # value is kept, whatever the order, and said.
    by_row: Dict[tuple, List[tuple]] = defaultdict(list)
    for i in union:
        by_row[i[:-1]].append(i)
    for key, idents in by_row.items():
        if len(idents) < 2:
            continue
        srcs = [sources[i] for i in idents]
        if any(a & b for x, a in enumerate(srcs) for b in srcs[x + 1:]):
            continue        # one statement holds both: distinct rows
        keep = max(idents, key=lambda i: (abs(i[-1]), i[-1]))
        vals = sorted(abs(i[-1]) for i in idents)
        # One line per event: its out- and in-leg rows (the description
        # less its trailing "(SYMBOL, NAME, ISIN)") disagree together.
        event = re.sub(r"\s*\([^()]*\)\s*$", "", str(key[4]))
        said = (key[0], key[1], key[3], event)
        if said not in _IB_VALUE_CONFLICTS_SAID:
            _IB_VALUE_CONFLICTS_SAID.add(said)
            acct = key[1] or key[0]
            emit_line(f"warning: ATTENTION: corporate action '{event}' on "
                      f"{str(key[3])[:10]}: two statements of broker "
                      f"account {_mask_account(acct)} disagree on its "
                      f"value ({' vs '.join(f'{M.shown(v, 2):.2f}' for v in vals)}); "
                      f"kept {M.shown(abs(keep[-1]), 2):.2f}. Keep only the current "
                      f"statement in the account folder.",
                      file=sys.stderr)
        n = max(union[i][1] for i in idents)
        for i in idents:
            if i != keep:
                if i in own_ids:
                    own_ids.add(keep)
                del union[i]
        union[keep] = (union[keep][0], n)
    out = []
    for i, (r, n) in union.items():
        for _ in range(n):
            out.append(dict(r, own=i in own_ids))
    return out


# (row, values) of the value conflicts said (lib/once): the IB
# extractor reads every statement of the account once per statement.
_IB_VALUE_CONFLICTS_SAID = said_set()


def _ib_apply_cancellations(cancels: List[Dict[str, Any]],
                            *pools: List[Dict[str, Any]]) -> None:
    """Remove from `pools` (in place) the original of every `Ca` row:
    same description, negated quantity, same row account and currency
    (a spin-off delivered on two listings: a Ca of the CAD leg used to
    cancel the USD one, A2-0518) — the row account being the statement's
    declared account when the row has no Account cell (TJ-0752) — dated
    on or
    before the cancellation (same date preferred, else the latest) —
    the statement parser's `ca_undo` rule. The cancellation and its
    original may sit in different statements of the account. Only the
    spin-off branch used to pair them, within one statement: a
    cancelled merger, a merger shape taxjson cannot book, or a spin-off
    cancelled in the next statement was still offered for election
    (A2-0018/0019/0020/0068/0069/0212/0220/0971)."""
    def _qty(r):
        return r['qty'] if 'qty' in r else _f(r.get('quantity'))
    for ca in sorted(cancels, key=lambda c: c['date_time']):
        cands = [(pool, r) for pool in pools for r in pool
                 if r['description'] == ca['description']
                 and _ib_same_broker_account(r, ca)
                 and (r.get('currency') or '') == (ca.get('currency') or '')
                 and abs(_qty(r) + ca['qty']) < 1e-9
                 and r['date_time'][:10] <= ca['date_time'][:10]]
        if not cands:
            continue
        # A row of the cancellation's own known account first; a
        # statement that declares no account matches any.
        exact = [c for c in cands
                 if _ib_broker_account(c[1]) == _ib_broker_account(ca)]
        cands = exact or cands
        same = [c for c in cands
                if c[1]['date_time'][:10] == ca['date_time'][:10]]
        pool, r = max(same or cands, key=lambda c: c[1]['date_time'])
        pool.remove(r)


def _ib_broker_account(r: Dict[str, Any]) -> str:
    """The broker account an IB Corporate Actions row belongs to: the
    row's own Account cell (a consolidated statement), else the account
    its statement declares. Matching a `Ca` row on the Account cell
    alone read two single-account statements as one account, and one
    account's cancellation removed the other's live merger (TJ-0752)."""
    return r.get('account') or r.get('stmt') or ''


def _ib_same_broker_account(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Two IB rows of one broker account, as far as is known: equal
    accounts, or one of them (a statement with no Account Information)
    unknown."""
    x, y = _ib_broker_account(a), _ib_broker_account(b)
    return x == y or not x or not y


def _ib_dt_days(a: str, b: str) -> int:
    return _rbc_days(a[:10], b[:10])


def parse_ib_corporate_actions(csv_path: Path, account: str = 'IB',
                               context_files: Optional[List[Path]] = None,
                               ) -> List[CorporateAction]:
    """Extract merger events from an IB Activity Statement CSV.

    `account` is stamped onto every emitted CorporateAction so downstream
    tools key the right pool (Margin / RRSP / TFSA / LIRA). Defaults to
    'IB' to keep the historical behaviour for callers that pre-date the
    multi-account refactor.

    `context_files` — every statement of the account (this one
    included). A merger whose out-leg and in-leg sit in two statements
    (a year-end event split across the yearly downloads) is paired
    across them; it used to be dropped from both with no warning (audit
    S020-00). An event is emitted by each statement holding one of its
    legs; `combine_broker_copies` keeps it once.

    Handles two flavours of noise that show up in real statements:

    * `Code=Ca` rows are IB cancellations — each removes its original
      (same description, negated quantity) in whichever statement of
      the account holds it, so a cancelled event is never offered.
    * Cross-listing journals (a CAD-side merger entry immediately followed
      by a 1-for-1 CAD→US "Merged(Acquisition) WITH ..." that's really
      just IB moving the position from the .TO sub-account to the .US one)
      get collapsed into the original ABG→ABH.US event.
    """
    own = _read_ib_corporate_actions(csv_path)
    statement_account = own['statement_account']
    others: List[Dict[str, Any]] = []
    for other in context_files or []:
        if Path(other).resolve() == Path(csv_path).resolve():
            continue
        try:
            others.append(_read_ib_corporate_actions(Path(other)))
        except (OSError, csv.Error, UnicodeError, ValueError):
            continue

    # Rows of EVERY statement of the account (a merger's legs, a spin-off
    # and its cancellation can sit in two yearly downloads); a row the
    # statements repeat counts once. Each `Ca` row then removes its
    # original wherever it sits, and only events this statement holds a
    # row of are emitted (`combine_broker_copies` keeps one copy).
    def _all(key):
        return _ib_union(own[key], [o[key] for o in others])
    rows, spin_rows, odd_rows = _all('rows'), _all('spin_rows'), \
        _all('odd_rows')
    fii: Dict[tuple, Any] = {}
    for src in [own] + others:
        for k, v in src.get('fii', {}).items():
            fii.setdefault(k, v)
    _ib_apply_cancellations(_all('cancels'), rows, spin_rows, odd_rows)

    def _acct(recs) -> str:
        per_row = sorted({r.get('account') or '' for r in recs} - {''})
        if per_row:
            return ','.join(per_row)
        stmts = sorted({r.get('stmt') or '' for r in recs} - {''})
        return ','.join(stmts) if stmts else statement_account

    # Group rows that describe the same merger. IB emits two rows per
    # event but uses inconsistent target tickers in each leg's parenthetical
    # — the in-leg names the acquirer (e.g. ABH.CAD), the out-leg re-names
    # the source itself (e.g. ABG). The one invariant across both legs is
    # the "WITH <ISIN>" — the merger counterparty. Key on that.
    grouped: Dict[tuple, Dict[str, Any]] = {}
    multi_grouped: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        desc = r['description'].strip()
        m = _IB_MERGER_RE.match(desc)
        if not m:
            mm = _IB_MULTI_MERGER_RE.match(desc)
            if mm:
                src_sym, src_isin, clause, leg_sym, leg_isin = mm.groups()
                src_sym, leg_sym = _ib_ticker(src_sym), _ib_ticker(leg_sym)
                mkey = (r['date_time'], src_isin, clause)
                mb = multi_grouped.setdefault(mkey, {
                    'date_time': r['date_time'],
                    'src_sym': src_sym, 'src_isin': src_isin, 'recs': [],
                    'pairs': [(tok, float(rn), float(ro)) for tok, rn, ro
                              in _IB_WITH_PAIR_RE.findall(clause)],
                    'qty_out': 0.0, 'val_out': 0.0,
                    'currency': r['currency'],
                    'in_legs': [], 'descriptions': [],
                })
                mb['descriptions'].append(desc)
                mb['recs'].append(r)
                qty, val = _f(r['quantity']), _f(r['value'])
                if qty < 0:
                    mb['qty_out'] += qty
                    mb['val_out'] += val
                    mb['currency'] = r['currency']
                else:
                    # Each in-leg's parenthetical names ITS successor.
                    # One leg per successor and currency: the rows of
                    # two broker accounts (or two deliveries) of one
                    # successor are added. Kept apart, the second
                    # account's continuing company was read as a
                    # spin-off of itself (BETA -> BETA) and the
                    # successors' quantities were split (TJ-0753).
                    same = next((l for l in mb['in_legs']
                                 if (l['sym'], l['isin'], l['currency'])
                                 == (leg_sym, leg_isin, r['currency'])),
                                None)
                    if same is not None:
                        same['qty'] += qty
                        same['val'] += val
                        continue
                    mb['in_legs'].append({
                        'sym': leg_sym, 'isin': leg_isin, 'qty': qty,
                        'val': val, 'currency': r['currency']})
            continue
        src_sym, src_isin, with_isin, ratio_new, ratio_old, tgt_sym, tgt_isin = m.groups()
        src_sym, tgt_sym = _ib_ticker(src_sym), _ib_ticker(tgt_sym)
        # Cross-listing journals split their two legs across currencies
        # (CAD out, USD in), so currency can't be part of the key — the
        # in/out pair would never reunite. (src_isin, with_isin, date_time)
        # is enough: IB doesn't run two unrelated mergers with the same
        # source on the same timestamp.
        key = (r['date_time'], src_isin, with_isin)
        bucket = grouped.setdefault(key, {
            'date_time': r['date_time'],
            'src_sym': src_sym, 'src_isin': src_isin,
            'with_isin': with_isin,
            'ratio_new': float(ratio_new), 'ratio_old': float(ratio_old),
            'legs': [],
        })
        bucket['legs'].append({
            'rec': r, 'qty': _f(r['quantity']), 'val': _f(r['value']),
            'sym': tgt_sym, 'isin': tgt_isin, 'currency': r['currency'],
        })

    def _side(b) -> str:
        outs = any(l['qty'] < 0 for l in b['legs'])
        ins = any(l['qty'] > 0 for l in b['legs'])
        return 'full' if outs and ins else ('out' if outs else 'in')

    # Legs of one merger stamped on different Date/Times (or reported in
    # two statements a day apart) formed two half-events that were both
    # skipped silently (audit S072-23): an out-only half pairs with the
    # nearest in-only half of the same source and counterparty within a
    # week.
    buckets = list(grouped.values())
    for b in [b for b in buckets if _side(b) == 'out']:
        cands = [c for c in buckets
                 if c is not b and not c.get('merged') and _side(c) == 'in'
                 and (c['src_isin'], c['with_isin'])
                 == (b['src_isin'], b['with_isin'])
                 and _ib_dt_days(c['date_time'], b['date_time']) <= 7]
        if not cands:
            continue
        c = min(cands, key=lambda c: (_ib_dt_days(c['date_time'],
                                                  b['date_time']),
                                      c['date_time']))
        c['merged'] = True
        b['legs'].extend(c['legs'])
        b['date_time'] = min(b['date_time'], c['date_time'])
    buckets = [b for b in buckets if not b.get('merged')]

    events: List[CorporateAction] = []
    blocked: List[Tuple[str, List[Dict[str, Any]]]] = []
    for bucket in buckets:
        recs = [l['rec'] for l in bucket['legs']]
        if not any(r.get('own') for r in recs):
            continue                # another statement's event
        side = _side(bucket)
        if side != 'full':
            emit_line(f"warning: IB merger leg(s) "
                      f"{bucket['legs'][0]['rec']['description'][:100]!r} on "
                      f"{bucket['date_time'][:10]} have no matching "
                      f"{'in' if side == 'out' else 'out'}-leg in any statement "
                      f"of this account — the merger cannot be booked. Add the "
                      f"statement holding the other leg (IB sometimes reports "
                      f"it in the next period), or book the exchange by hand "
                      f"and mark the event `ignore`.")
            blocked.append(('half', recs))
            continue
        src_isin, with_isin = bucket['src_isin'], bucket['with_isin']
        # A merger of a SHORT position inverts the legs: the positive leg
        # names the source (the short being removed), the negative one
        # the acquirer. Read as long it became OLDC -> OLDC with phantom
        # positions on both tickers (audit S072-24). Refused loudly.
        if src_isin != with_isin and any(
                (l['qty'] > 0 and l['isin'] == src_isin)
                or (l['qty'] < 0 and l['isin'] == with_isin)
                for l in bucket['legs']):
            emit_line(f"warning: IB merger "
                      f"{bucket['legs'][0]['rec']['description'][:100]!r} on "
                      f"{bucket['date_time'][:10]} is a merger of a SHORT "
                      f"position — taxjson cannot book it. Record the cover of "
                      f"the old short and the new short by hand in a .tt file, "
                      f"then mark the event `ignore`.")
            blocked.append(('short', recs))
            continue
        # The same merger held in TWO listings of the source (TSX and
        # NYSE lines of one issuer): IB reports each listing's legs in
        # its own currency. Summed into one event, the other listing's
        # shares were never converted (audit S020-07) — one event per
        # listing. A cross-listing journal (CAD out, USD in) is one
        # listing and stays one event.
        out_curs = sorted({l['currency'] for l in bucket['legs']
                           if l['qty'] < 0})
        in_curs = {l['currency'] for l in bucket['legs'] if l['qty'] > 0}
        if len(out_curs) > 1 and in_curs <= set(out_curs):
            parts = [(cur, [l for l in bucket['legs']
                            if l['currency'] == cur]) for cur in out_curs]
        else:
            parts = [('', bucket['legs'])]
        for listing_cur, legs in parts:
            outs = [l for l in legs if l['qty'] < 0]
            ins = [l for l in legs if l['qty'] > 0]
            if not outs or not ins:
                blocked.append(('half', [l['rec'] for l in legs]))
                continue
            cur = outs[-1]['currency']
            tgt = ins[-1]
            src_symbol = _ib_leg_symbol(bucket['src_sym'], cur, fii)
            tgt_symbol = _ib_leg_symbol(
                tgt['sym'], tgt['currency'], fii,
                tsx_unit=(src_symbol.endswith('.U.TO')
                          and tgt['currency'] == cur))
            date_part, _, time_part = bucket['date_time'].partition(',')
            events.append(CorporateAction(
                date=date_part.strip(),
                time=(time_part.strip() or '20:25:00'),
                action_type='merger',
                source_symbol=src_symbol,
                # One id per listing when a merger is split by listing.
                source_isin=(f"{src_isin}@{listing_cur}" if listing_cur
                             else src_isin),
                target_symbol=tgt_symbol, target_isin=tgt['isin'],
                ratio_new=bucket['ratio_new'], ratio_old=bucket['ratio_old'],
                qty_disposed=abs(sum(l['qty'] for l in outs)),
                qty_received=abs(sum(l['qty'] for l in ins)),
                fmv=abs(sum(l['val'] for l in outs)),
                target_fmv=abs(sum(l['val'] for l in ins)),
                currency=cur,
                target_currency=tgt['currency'],
                account=account,
                raw_descriptions=[l['rec']['description'] for l in legs],
                fractional_delivery=True,      # IB delivers real fractions
                broker_account=_acct([l['rec'] for l in legs]),
            ))

    # Split-ups: decompose into events the rules already know. The
    # continuing entity (in-leg whose ticker matches the source, else
    # whose ISIN appears in the WITH clause, else the first) is a
    # MERGER old→new; every other successor is a SPINOFF from the
    # continuing entity. That mirrors the tax shape (Canada: s. 85.1(5)
    # question on the exchange, s. 86.1 question on the distribution).
    for mb in multi_grouped.values():
        if not any(r.get('own') for r in mb['recs']):
            continue                    # another statement's event
        if mb['qty_out'] >= 0 or not mb['in_legs']:
            # Need both sides to emit safely — and say so: a silent skip
            # left the old shares alive and the successors unbooked.
            emit_line(f"warning: IB split-up {mb['descriptions'][0][:100]!r} "
                      f"on {mb['date_time'][:10]} has no matching "
                      f"{'out' if mb['qty_out'] >= 0 else 'in'}-leg in any "
                      f"statement of this account — it cannot be booked. Add "
                      f"the statement holding the other leg(s), or book it by "
                      f"hand and mark the event `ignore`.")
            blocked.append(('half', mb['recs']))
            continue
        legs = mb['in_legs']
        cont = next((l for l in legs if l['sym'] == mb['src_sym']), None)
        if cont is None:
            toks = {p[0] for p in mb['pairs']}
            cont = next((l for l in legs if l['isin'] in toks), legs[0])
        used: set = set()

        def _pair_for(leg):
            for i, (tok, rn, ro) in enumerate(mb['pairs']):
                if i not in used and tok in (leg['isin'], leg['sym']):
                    used.add(i)
                    return rn, ro
            for i, (tok, rn, ro) in enumerate(mb['pairs']):
                if i not in used:
                    used.add(i)
                    return rn, ro
            return 1.0, 1.0

        src_symbol = _ib_leg_symbol(mb['src_sym'], mb['currency'], fii)
        unit = src_symbol.endswith('.U.TO')
        cont_symbol = _ib_leg_symbol(
            cont['sym'], cont['currency'], fii,
            tsx_unit=unit and cont['currency'] == mb['currency'])
        date_part, _, time_part = mb['date_time'].partition(',')
        date = date_part.strip()
        # One second below the event clamp: the spin-off legs below sit
        # one second after this merger (S074-02).
        time = _clamp_time(time_part.strip() or '20:25:00', '23:59:57')
        cn, co = _pair_for(cont)
        events.append(CorporateAction(
            date=date, time=time, action_type='merger',
            source_symbol=src_symbol, source_isin=mb['src_isin'],
            target_symbol=cont_symbol, target_isin=cont['isin'],
            ratio_new=cn, ratio_old=co,
            qty_disposed=abs(mb['qty_out']),
            qty_received=cont['qty'],
            fmv=abs(mb['val_out']), target_fmv=cont['val'],
            currency=mb['currency'], target_currency=cont['currency'],
            account=account, raw_descriptions=mb['descriptions'],
            fractional_delivery=True, broker_account=_acct(mb['recs'])))
        for leg in legs:
            if leg is cont:
                continue
            rn, ro = _pair_for(leg)
            leg_symbol = _ib_leg_symbol(
                leg['sym'], leg['currency'], fii,
                tsx_unit=unit and leg['currency'] == mb['currency'])
            events.append(CorporateAction(
                # +1s: the spinoff's rows must sort AFTER the merger's
                # rename so the parent pool exists to allocate from.
                date=date, time=_bump_time(time, 1),
                action_type='spinoff',
                source_symbol=cont_symbol, source_isin=cont['isin'],
                target_symbol=leg_symbol, target_isin=leg['isin'],
                ratio_new=rn, ratio_old=ro,
                qty_disposed=0.0, qty_received=leg['qty'],
                fmv=leg['val'], target_fmv=leg['val'],
                currency=leg['currency'], target_currency=leg['currency'],
                account=account, raw_descriptions=mb['descriptions'],
                fractional_delivery=True, broker_account=_acct(mb['recs'])))

    events.extend(_ib_spinoff_events(spin_rows, account, _acct, fii))
    events.extend(_ib_unsupported_events(
        [r for r in odd_rows if r.get('own')], account, _acct))
    # Half / short mergers: a blocking `unsupported` event (the run stops
    # until the user books it by hand and marks it `ignore`) — never a
    # silent skip that leaves the old shares alive.
    events.extend(_ib_unsupported_events(
        [r for _why, recs in blocked for r in recs], account, _acct,
        quiet=True))
    events = _journal_evidence(_collapse_cross_listing_chains(events), buckets, _acct)
    _ib_warn_currency_tags(events)
    return events


def _ib_journal_moves(buckets, acct_of) -> List[Tuple[str, str, str, float,
                                                      str]]:
    """(date, ISIN, currency of the listing left, shares moved, broker
    account) of each 1-for-1 listing journal among `buckets` (a security
    "merged" with itself, both legs: IB moving it between its listings),
    of any statement of the account (TJ-5537)."""
    out = []
    for b in buckets:
        outs = [leg for leg in b['legs'] if leg['qty'] < 0]
        if ((b['ratio_new'], b['ratio_old']) != (1.0, 1.0) or not outs
                or b['src_isin'] != b['with_isin']
                or not any(leg['qty'] > 0 for leg in b['legs'])):
            continue
        out.append((b['date_time'].partition(',')[0].strip(), b['src_isin'],
                    outs[-1]['currency'], abs(sum(leg['qty'] for leg in outs)),
                    acct_of([leg['rec'] for leg in b['legs']])))
    return out


def _journal_evidence(events: List[CorporateAction], buckets,
                      acct_of) -> List[CorporateAction]:
    """`events`, each merger given `journal_qty` from a listing journal of
    the shares it delivered that the chain collapse did not fold in
    (another statement's, or one moving one broker account's shares of
    several; `_ib_journal_moves` of `buckets`, every statement's): on or
    after it, out of the delivered listing (its ISIN and currency), of
    its broker account, moving fewer shares than it delivered (TJ-5537).
    The rest as they are."""
    import dataclasses
    journals = _ib_journal_moves(buckets, acct_of)
    out = []
    for ev in events:
        mine = set(filter(None, (ev.broker_account or '').split(',')))
        moved = [q for d, isin, cur, q, acct in journals
                 if ev.fractional_delivery and not ev.journal_qty
                 and ev.action_type == 'merger'
                 and isin == ev.target_isin and cur == ev.target_currency
                 and d >= ev.date and 0.0 < q < abs(ev.qty_received) - 1e-9
                 and (not mine or not acct or set(acct.split(',')) <= mine)]
        out.append(dataclasses.replace(ev, journal_qty=max(moved))
                   if moved else ev)
    return out


parse_ib_corporate_actions.accepts_context = True


def _ib_ext(currency: str) -> str:
    """The statement parser's currency -> market suffix (so an event's
    symbols are the ones its trades are booked under)."""
    return _ib_currency_ext(currency)


def _ib_spinoff_events(spin_rows, account, acct_of, fii=None
                       ) -> List[CorporateAction]:
    """IB `Spinoff` rows -> spin-off events. The statement parser used
    to book every one as a dividend at IB's Value with no election
    (s.86.1 never offered, and a Canadian butterfly spin-off taxed as
    income). IB's Value is carried as the broker FMV, which the
    `taxable_deemed_dividend` default uses. `spin_rows` are the live
    rows of every statement of the account (cancellations already
    removed); a group this statement holds no row of is another
    statement's event."""
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    # One event per day, description and currency: deliveries of one
    # spin-off stamped at two times of the day made two events with one
    # event id, and the combiner kept one as if they were two copies of
    # one statement (TJ-0758). Their quantities and values are added;
    # the event takes the earliest time.
    for r in spin_rows:
        if r['qty'] <= 0:
            continue
        groups.setdefault((r['date_time'][:10], r['description'],
                           r['currency']), []).append(r)
    events = []
    for (_day, desc, currency), recs in groups.items():
        if not any(r.get('own', True) for r in recs):
            continue
        date_time = min(r['date_time'] for r in recs)
        parts = recs[0]['parts']
        qty = sum(r['qty'] for r in recs)
        val = abs(sum(r['value'] for r in recs))
        date_part, _, time_part = date_time.partition(',')
        parent = (_ib_leg_symbol(parts['parent'], currency, fii or {})
                  if parts['parent'] else '(unknown parent)')
        target = _ib_leg_symbol(parts['target'], currency, fii or {},
                                tsx_unit=parent.endswith('.U.TO'))
        if not parts['parent']:
            emit_line(f"warning: IB spin-off row names no parent ticker "
                      f"({desc[:90]!r}) — a tax-deferred spin-off's parent "
                      f"cost reduction has nowhere to land.")
        events.append(CorporateAction(
            date=date_part.strip(), time=(time_part.strip() or '20:25:00'),
            action_type='spinoff',
            source_symbol=parent,
            source_isin=parts['parent_isin'] or parts['parent'],
            target_symbol=target,
            target_isin=parts['target_isin'] or parts['target'],
            ratio_new=parts['ratio_new'] or qty,
            ratio_old=parts['ratio_old'] or 1.0,
            qty_disposed=0.0, qty_received=qty,
            fmv=val, target_fmv=val,
            currency=currency, target_currency=currency,
            account=account, raw_descriptions=[desc],
            fractional_delivery=True, broker_account=acct_of(recs)))
    return events


def _ib_unsupported_events(odd_rows, account, acct_of, quiet: bool = False
                           ) -> List[CorporateAction]:
    """Merger-shaped IB rows nothing can book (a stock + cash offer, an
    unfamiliar layout). They used to vanish into a .sum NOTE with the
    old shares left in inventory and the new ones never arriving. Each
    becomes an `unsupported` event: the run stops until the user books
    the exchange by hand (a .tt file) and marks the event `ignore`."""
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in odd_rows:
        m = re.match(r'^\s*([A-Z0-9][A-Z0-9 .]*?)\s*\(([^)]*)\)',
                     r['description'])
        key = (r['date_time'], m.group(2) if m else r['description'])
        groups.setdefault(key, []).append(r)
    events = []
    for (date_time, ident), recs in groups.items():
        outs = [r for r in recs if _f(r['quantity']) < 0]
        ins = [r for r in recs if _f(r['quantity']) > 0]
        head = (outs or recs)[0]
        m = re.match(r'^\s*([A-Z0-9][A-Z0-9 .]*?)\s*\(', head['description'])
        src = _ib_ticker(m.group(1)) if m else '?'
        cur = head['currency']
        tgt = '?'
        if ins:
            mt = re.search(r'\(([A-Z0-9][A-Z0-9 .]*?),[^()]*\)\s*$',
                           ins[0]['description'])
            if mt:
                tgt = f"{_ib_ticker(mt.group(1))}.{_ib_ext(ins[0]['currency'])}"
        date_part, _, time_part = date_time.partition(',')
        if not quiet:
            emit_line(f"warning: IB corporate action taxjson cannot book: "
                      f"{head['description'][:120]!r} on {date_part.strip()} "
                      f"— neither the old shares' disposal nor the new "
                      f"position is booked. Record the exchange by hand in a "
                      f".tt file, then mark the event `ignore`.")
        events.append(CorporateAction(
            date=date_part.strip(), time=(time_part.strip() or '20:25:00'),
            action_type='unsupported',
            source_symbol=f"{src}.{_ib_ext(cur)}", source_isin=ident,
            target_symbol=tgt, target_isin=tgt,
            ratio_new=0.0, ratio_old=0.0,
            qty_disposed=abs(sum(_f(r['quantity']) for r in outs)),
            qty_received=sum(_f(r['quantity']) for r in ins),
            fmv=abs(sum(_f(r['value']) for r in outs)),
            target_fmv=abs(sum(_f(r['value']) for r in ins)),
            currency=cur, target_currency=(ins[0]['currency'] if ins
                                           else cur),
            account=account,
            raw_descriptions=[r['description'] for r in recs],
            broker_account=acct_of(recs)))
    return events


# Elections whose tax deferral is only valid if the user FILES the
# election with their return — consumed by `tjs run`'s end-of-run
# reminder and the `elections` listing (the option text says this at
# choose time, but a March election is forgotten by filing season).
#
# NOT the s.85.1 share-for-share rollover: it applies automatically
# unless the vendor reports the gain in its return (s.85.1(1)(a) and
# (5)); there is no election form (audit R1-138).
#
# s.86.1 covers a FOREIGN parent's eligible distribution: a Canadian
# parent's tax-deferred spin-off (a butterfly, an s.86 reorganization),
# which docs/limits.md books with the same election, has no election of
# the holder's to file — the reminder says which it applies to
# (backlog TJ-0441: "file the s. 86.1 election" for every one).
FILING_REQUIRED_ELECTIONS: Dict[str, str] = {
    'rollover_s_86_1': "if the parent is a foreign corporation: file the "
                       "s. 86.1 election with your return (the spin-off "
                       "must be on CRA's eligibility list); a Canadian "
                       "parent's tax-deferred spin-off (a butterfly, an "
                       "s. 86 reorganization) has no election of yours "
                       "to file",
    # No US entry: §354/§355 non-recognition applies by law when the
    # transaction qualifies, and the Reg. §1.368-3 / §1.355-5 statement
    # is due only from a significant holder — omitting it does not undo
    # the deferral. The reminder told every holder "the deferral is only
    # valid with the paperwork" (audit S073-00, the US mirror of R1-138);
    # the option text says who files.
}

# Who attaches the US reorganization statement (Reg. §1.368-3(c),
# §1.355-5(c)): a holder of at least 5% of a publicly traded company's
# stock, 1% of a non-public one, or securities with a basis of $1M or
# more.
# The thresholds as constants: tax-logic US-CORP-04 renders the same
# figures (one source).
US_SIGNIFICANT_HOLDER_PUBLIC = .05     # of a publicly traded company's stock
US_SIGNIFICANT_HOLDER_PRIVATE = .01    # of a non-public company's stock
US_SIGNIFICANT_HOLDER_BASIS = 1_000_000.0


def us_significant_holder_test() -> str:
    """'at least 5% of a public company's stock, 1% of a private one,
    or a basis of $1,000,000 or more' from the constants."""
    from taxjson.lib.tax_estimate import fmt_pct
    return (f"at least {fmt_pct(US_SIGNIFICANT_HOLDER_PUBLIC)} of a "
            f"public company's stock, "
            f"{fmt_pct(US_SIGNIFICANT_HOLDER_PRIVATE)} of a private one, "
            f"or a basis of ${M.shown(US_SIGNIFICANT_HOLDER_BASIS, 0):,.0f} or more")


_US_SIGNIFICANT_HOLDER = (
    "Only a significant holder (" + us_significant_holder_test().replace(
        "{", "{{").replace("}", "}}") + ") attaches the Reg. §{reg} "
    "statement to the return; others file nothing.")

# Universal election available alongside every country/event-type rule.
# Useful for IB's cross-listing replay-noise rows that look like real
# events but aren't (the position never economically changed). Letting
# the user mark them ignored in the manifest is more general than baking
# heuristic filters into the source.
IGNORE_ELECTION = (
    'ignore',
    "Skip this event — taxjson emits nothing, as if it never happened. "
    "ONLY for broker noise (IB duplicate rows, internal sub-account "
    "journals). WARNING: ignoring a REAL merger/spinoff leaves the old "
    "position alive in your books and the new shares with no cost "
    "basis — your taxes will be silently wrong.",
)


def _apply_suffix(symbol: str, suffix: str) -> str:
    """Append `.SUFFIX` unless the symbol already carries one of the
    *known market* suffixes. The old check `if '.' in symbol` was too
    broad — class-share tickers like `SAMPLC.B`, `SAMPLC.A`, `QZR.A` would
    never get a market suffix appended, fragmenting their pool from
    the .TO / .US-suffixed equivalents downstream tools expect."""
    # Every known listing suffix (lib/markets_data): X.V used to become
    # X.V.TO (only TO/US/AX/L were known here).
    from taxjson.lib.markets_data import known_suffixes
    parts = symbol.rsplit('.', 1)
    if len(parts) == 2 and parts[1].upper() in known_suffixes():
        return symbol
    return f"{symbol}.{suffix}"


def _journal_continues(prev: CorporateAction, hop: CorporateAction) -> bool:
    """`hop` (a 1-for-1 listing journal) moves the shares `prev`
    delivered: dated on or after it, the same quantity less under one
    share (IB journals 120 of a delivered 120.0041), and the same
    broker account when both name one. A journal months earlier, of
    other shares, was folded into a later merger and its own event
    deleted (TJ-0754)."""
    if hop.date < prev.date:
        return False
    if abs(hop.qty_disposed - prev.qty_received) >= 1.0:
        return False
    return (not prev.broker_account or not hop.broker_account
            or prev.broker_account == hop.broker_account)


def _journal_left(merger: CorporateAction, last: CorporateAction) -> float:
    """The shares the chain's last journal (`last`) moved on to the final
    listing when it moved fewer than `merger` delivered (IB journals 120
    of a delivered 120.0041: the rest is the broker's rounding residue on
    the intermediate listing), else 0: `CorporateAction.journal_qty`
    (TJ-5537)."""
    moved = abs(last.qty_received)
    return moved if 0.0 < moved < abs(merger.qty_received) - 1e-9 else 0.0


def _collapse_cross_listing_chains(events: List[CorporateAction]) -> List[CorporateAction]:
    """Fold IB's cross-listing journals into the upstream merger.

    Pattern (example):
        Event A: ABG.TO  → ABH.CAD  (16-for-1, the actual merger)
        Event B: ABH.CAD → ABH     (1-for-1, IB's currency-side journal
                                       reported again as Merged(Acquisition))

    The user's economic position is `ABG.TO → ABH at 16-for-1`. The
    .CAD intermediate is bookkeeping. We walk forward through every
    1-for-1 journal we can find rooted at the current target until
    exhausted — this handles deeper chains (A→B→C→D) without a separate
    pass and without dropping any leg's audit descriptions.

    Match condition for each hop: ratio is 1-for-1, source_symbol of
    the candidate equals current.target_symbol, and target_isin matches
    the upstream event's target_isin (same underlying security across
    the journal — only the currency-side wrapper differs), and the hop
    moves the shares the previous step delivered (`_journal_continues`).
    """
    # Index by source_symbol so we can find a chain rooted at any event's
    # target.
    by_src_sym: Dict[str, List[CorporateAction]] = {}
    for ev in events:
        by_src_sym.setdefault(ev.source_symbol, []).append(ev)

    # Walk chain ROOTS first (events whose source is no other event's
    # target), then the rest; output keeps the input order. Walking in
    # row order let a journal hop listed before its merger (IB groups
    # Corporate Actions by currency) be emitted standalone AND folded
    # into the merger (audit S074-03).
    targets = {ev.target_symbol for ev in events}
    walk = sorted(range(len(events)),
                  key=lambda i: (events[i].source_symbol in targets, i))
    placed: Dict[int, CorporateAction] = {}
    consumed: set = set()
    for idx in walk:
        ev = events[idx]
        if ev.event_id in consumed:
            continue
        # Walk every applicable 1-for-1 hop downstream of ev's target.
        # Each successful hop bumps `current` forward; descriptions
        # accumulate so the manifest summary preserves the full audit
        # trail. Loop terminates when no further hop matches or when
        # we revisit a target symbol we've already passed through
        # (cycle guard — IB shouldn't ever emit one but a malformed
        # statement could loop A→B→A and the walk would otherwise
        # spin).
        current = ev
        descriptions = list(ev.raw_descriptions)
        visited_targets = {ev.source_symbol, ev.target_symbol}
        while True:
            downstream = by_src_sym.get(current.target_symbol, [])
            chain = next(
                (
                    d for d in downstream
                    if d.event_id != current.event_id
                    and d.event_id not in consumed
                    and d.ratio_new == 1 and d.ratio_old == 1
                    and d.target_isin == current.target_isin
                    and d.target_symbol not in visited_targets
                    and _journal_continues(current, d)
                ),
                None,
            )
            if chain is None:
                break
            consumed.add(chain.event_id)
            descriptions.extend(chain.raw_descriptions)
            visited_targets.add(chain.target_symbol)
            current = chain

        if current is ev:
            placed[idx] = ev
        else:
            collapsed = CorporateAction(
                date=ev.date, time=ev.time,
                action_type=ev.action_type,
                source_symbol=ev.source_symbol, source_isin=ev.source_isin,
                target_symbol=current.target_symbol,
                target_isin=current.target_isin,
                ratio_new=ev.ratio_new, ratio_old=ev.ratio_old,
                qty_disposed=ev.qty_disposed, qty_received=ev.qty_received,
                fmv=ev.fmv, currency=ev.currency,
                # The final hop names the market the position ends up
                # in (suffix, BUY-row currency); the VALUE stays the
                # economic merger's own in-leg, in that leg's currency.
                # Taking the final hop's value dated a later journal's
                # figure (once a row IB then cancelled and rebooked)
                # back to the merger and valued the exchange twice
                # (2026-09 audit).
                target_currency=current.target_currency,
                target_fmv=(ev.target_fmv if ev.target_fmv > 0
                            else current.target_fmv),
                target_fmv_currency=(
                    (ev.target_fmv_currency or ev.target_currency)
                    if ev.target_fmv > 0
                    else (current.target_fmv_currency
                          or current.target_currency)),
                broker_account=ev.broker_account,
                # The journal hops are bookkeeping — delivery semantics
                # and any cash-in-lieu belong to the economic merger and
                # must survive the collapse. Omitting them reverted
                # fractional_delivery to False and re-snapped a genuinely
                # delivered 7.5-share position to 7 + fictitious CIL,
                # regressing the phantom-short fix (dataclass docstring).
                fractional_delivery=(ev.fractional_delivery
                                     or current.fractional_delivery),
                cash_in_lieu=ev.cash_in_lieu or current.cash_in_lieu,
                cash_in_lieu_currency=(ev.cash_in_lieu_currency
                                       or current.cash_in_lieu_currency),
                journal_qty=_journal_left(ev, current),
                account=ev.account,
                raw_descriptions=descriptions,
            )
            placed[idx] = collapsed

    return [placed[i] for i in sorted(placed)
            if placed[i].event_id not in consumed
            or placed[i] is not events[i]]


# --- Questrade extractor ---------------------------------------------------


# Questrade encodes corp actions in the "Action=DIS" rows (Activity Type
# = "Dividends"): which rows are a chain's legs, how they group into a chain
# and where its units are booked are the parser's helpers
# (lib/brokerages/questrade.py `qt_ca_leg`, `qt_chain_groups`,
# `qt_chain_target`, with the patterns `_QT_CA_LEG_RE`, `_QT_PARENT_RE`,
# `_QT_ON_SHS_RE`, `_QT_REC_PAY_RE`): the parser leaves the legs to this
# stage, and its position plan counts them where this stage books them
# (TJ-5900, TJ-5901). One reading in both.


def _parse_qt_date(s: str) -> str:
    """Questrade date column is `YYYY-MM-DD 12:00:00 AM`; strip the
    time fluff and return ISO date."""
    s = (s or '').split(' ', 1)[0]
    return s


def parse_questrade_corporate_actions(
    csv_path: Path, account: str = 'Questrade',
    context_files: Optional[List[Path]] = None,
    renames: Optional[Dict[str, str]] = None,
    symbol_codes: Optional[Path] = None,
    booked: Optional[Set[Tuple[str, str]]] = None,
) -> List[CorporateAction]:
    """Extract spinoff events from a Questrade activity CSV. (`booked`: the
    account's .tt row keys, `_qt_chain_key`.)

    Spinoff bookkeeping in Questrade often spans 2-3 DIS rows because
    they record warrants→rights conversions as intermediate moves. We
    net by (target_symbol, parent_code) so the three-row pattern
    `+100 / -100 / +100` collapses to a single `qty_received=100` event.

    `symbol_codes`: the account's work/<acct>_symbol_codes.state (lib/
    symbol_codes, written by `tjs run`): a chain booked under
    Questrade's internal code takes the listing that stage resolved the
    code to — the one the parser books the code's other rows under
    (GitHub issue #4: the two stages disagreed). The event id keeps the
    code, so a saved election survives the inference.
    """
    # The parser's own description normalizer: the DIS row names the
    # parent only by Questrade's internal SEC# code plus the company
    # name, and the ticker the parent position is BOOKED under lives on
    # the Trade/Transfer rows describing that same company. Imported
    # lazily — this module is broker-agnostic apart from the extractors.
    from taxjson.lib.brokerages.questrade import (_QT_ON_SHS_RE,
                                                  _INTERNAL_CODE_RE,
                                                  QuestradeBrokerage,
                                                  _read_qt_rows,
                                                  qt_ca_leg, qt_chain_groups,
                                                  qt_chain_parent,
                                                  qt_chain_target, qt_cil_row,
                                                  qt_parents,
                                                  qt_traded_listings)
    # The parser's own symbol shape (market suffix; a dotted class share
    # or warrant keeps its dot, a Venture .VN is the canonical .TO line)
    # — the corp rows must land on the pools the trades are booked under
    # (audits R1-141, S074-07).
    _suffix = QuestradeBrokerage().apply_currency_suffix
    from taxjson.lib.symbol_codes import read_state
    _codes = read_state(Path(symbol_codes)) if symbol_codes else {}
    _code_hits = _codes.get("resolved") or {}
    _code_miss = _codes.get("unresolved") or {}

    # Where each row read was, by the row's id (`_qt_union`, TJ-5663).
    where_read: Dict[int, Tuple[str, int]] = {}

    def _read(path: Path) -> List[Dict[str, str]]:
        # The parser's own reader: a padded header, a UTF-16 export, a second
        # download pasted in with its columns in another order (`_read_qt_rows`).
        # Read by one of its own, this stage saw no row of a file the parser
        # took (audit S020-02), or a part's trades through the first header,
        # so a spin-off's child was booked beside them (backlog TJ-6470).
        numbered = _read_qt_rows(Path(path))
        where_read.update({id(r): (str(path), n) for n, r in numbered})
        return [r for _n, r in numbered]
    all_rows = _read(csv_path)
    # The parent is usually bought in an EARLIER export (last year's)
    # than the one holding the DIS row: its ticker is looked up in every
    # export of the account, this one first (2026-09 audit — a per-file
    # lookup sent the s.86.1 ACB reduction to the SEC# code).
    lookup_rows = list(all_rows)
    others: List[List[Dict[str, str]]] = []
    for other in context_files or []:
        if Path(other).resolve() == Path(csv_path).resolve():
            continue
        try:
            rows_o = _read(other)
        except (OSError, csv.Error, UnicodeError):
            continue
        others.append(rows_o)
        lookup_rows.extend(rows_o)

    # ticker -> {listing currencies}, and the tables a chain's parent is
    # looked up in (`qt_parents`, `qt_chain_parent`: the position plan's
    # own lookup, so a parent's listing places the child alike in both),
    # from the Trades/Transfers rows of every export.
    symbol_listing = qt_traded_listings(lookup_rows)
    parents = qt_parents(lookup_rows)

    # The chains' legs of EVERY export of the account: a chain whose
    # placeholder posts in December and its release/repost in January
    # straddles two exports, and each half alone netted to nothing or had
    # no target symbol (audit S073-09). Rows the exports repeat count once
    # (`_qt_union`). A leg is the parser's (`qt_ca_leg`): the rows it
    # leaves to this stage and says so, no others (an Action of ` dis `
    # was one of them, and read here as none: TJ-5901).
    own_ids = {_qt_row_ident(r) for r in all_rows}
    dis_rows, places = _qt_union([all_rows] + others, qt_ca_leg, where_read)
    # The same union of the CIL rows: cash for a fraction (CA-CORP-05).
    cil_rows = [r for r, _i in _qt_union([all_rows] + others, qt_cil_row)[0]]
    cil_used: set = set()

    from taxjson.lib.brokerages.base import parse_strict_number
    legs = []
    for row, ident in dis_rows:
        description = row.get('Description') or ''
        legs.append({
            'date': _parse_qt_date(row.get('Transaction Date', '')),
            'symbol': (row.get('Symbol') or '').strip(),
            'qty': parse_strict_number(
                row.get('Quantity'), field='Quantity',
                where=f"{Path(csv_path).name} DIS row {description[:50]!r}",
                allow_blank=True, blank=0.0),
            'currency': (row.get('Currency') or 'USD').strip(),
            'description': description,
            'account': (row.get('Account #') or '').strip(),
            'own': ident in own_ids,
            # Its places and its cells (`_qt_chain_key`).
            'places': places.get(ident) or [(str(csv_path), 0)],
            'at': (places.get(ident) or [(str(csv_path), 0)])[0], 'cells': row,
        })
    # The rows of one distribution CHAIN (`qt_chain_groups`): its dates,
    # share count and parent code, the symbol only the fallback, as a
    # placeholder leg carries none (TJ-0751).
    by_target = qt_chain_groups(legs)

    events: List[CorporateAction] = []
    chains: List[list] = []
    for rows in by_target.values():
        if any(r['own'] for r in rows):
            chains.extend(_qt_split_chain(rows, cil_rows,
                                          unbooked=_qt_chain_say(rows, csv_path, booked)))
    for rows in chains:
        if not any(r['own'] for r in rows):
            continue                    # another export's chain
        rows.sort(key=lambda r: (r['date'], -r['qty']))
        net_qty = sum(r['qty'] for r in rows)
        if net_qty < -1e-9:
            # A chain that REMOVES units (rights/warrants lapsed or
            # taken back as DIS legs) is not a spinoff acquisition —
            # and nothing else books it: the parser counts these legs
            # as corporate-action rows for this stage. Say so instead of
            # dropping it (audit S062-11): the units stay in inventory
            # and their ACB is never claimed. The facts first, then why
            # (TJ-5663).
            _syms = sorted({r['symbol'] for r in rows if r['symbol']})
            _qt_chain_say(rows, csv_path, booked)(
                f"{min(r['date'] for r in rows)} Questrade DIS chain "
                f"({', '.join(_syms) or 'no symbol'}) nets {net_qty:g} "
                f"units: a removal, not a spinoff — NOT booked. If the "
                f"units lapsed or were taken back, book the disposition (a "
                f"$0 sale) in a .tt file, its line ending with this row= "
                f"key: {rows[0]['description'][:90]}")
            continue
        if net_qty <= 0 and not (
                all(abs(r['qty']) < 1e-12 for r in rows)
                and _qt_spinoff_cil(rows, cil_rows, set(), dry=True)[0]):
            # Net zero: a posting and its reversal — nothing received.
            # (A zero-quantity distribution paid wholly as cash in lieu
            # of a fraction is still the spin-off: under one share.)
            continue
        # The chain's target symbol: the first row that carries one
        # (placeholder rows don't). Suffix it by currency exactly like
        # the Questrade parser does (USD -> .US, CAD -> .TO) — a bare
        # target emitted book rows on 'QZDW' while the trades carry
        # 'QZDW.US', splitting one position across two symbols.
        first_symbol = next((r['symbol'] for r in rows if r['symbol']), '')
        symbol = next((r['symbol'] for r in rows
                       if r['symbol'] and r.get('survivor')), '') or first_symbol
        internal = bool(symbol and _INTERNAL_CODE_RE.match(symbol.upper()))
        if not symbol:
            # Nothing books its units: UNBOOKED, with the chain's row key
            # (`run --strict` stops), as a removal is; a plain warning left
            # them in no holding with nothing on the console (TJ-5901).
            _qt_chain_say(rows, csv_path, booked)(
                f"{min(r['date'] for r in rows)} Questrade DIS chain of "
                f"{net_qty:g} units has NO resolvable target symbol (no leg "
                f"names one) — NOT booked (an empty-symbol share row would corrupt the "
                f"books). Book the position by hand in a .tt file, its line "
                f"ending with this row= key: {rows[0]['description'][:90]}")
            continue

        # Extract parent reference from whichever row carries it: the
        # internal SEC# code (kept as source_isin — part of the hashed
        # event id) and the company name, which resolves to the ticker
        # the parent position is booked under. The s. 86.1 ADJUST must
        # hit THAT pool: pointed at the bare code it lands on an empty
        # pool, the parent keeps its full ACB and the spun-off shares
        # carry the allocated basis a second time.
        # (A name of several listings is narrowed to the one held on the
        # chain's first day, else said and not guessed.)
        parent_code, parent_name, cands = qt_chain_parent(rows, parents)
        parent_symbol = ''
        parent_listing = ''
        event_date = min(r['date'] for r in rows)
        if len(cands) > 1:
            emit_line(f"warning: Questrade spinoff parent "
                      f"{parent_name!r} (SEC# {parent_code}) trades under "
                      f"several listings in this account ("
                      f"{', '.join(_suffix(sy, c) for sy, c in cands)}) "
                      f"and the one held on {event_date} is not clear — "
                      f"not guessed; a tax-deferred spin-off's parent "
                      f"cost reduction would land on the SEC# code. Fold the listings "
                      f"with a ticker.map rule.")
        hit = cands[0] if len(cands) == 1 else None
        if hit:
            parent_listing = hit[1].upper()
            parent_symbol = _suffix(hit[0], parent_listing)
        elif parent_code and not cands and _renamed(parent_code, renames):
            # The project's ticker.map names the parent (the closing-year
            # case: the parent sits in the start .tt, which carries no
            # company name to match).
            from taxjson.lib.ticker_map_rules import map_symbol
            parent_symbol = map_symbol(parent_code.upper(), renames)
        elif parent_code and not cands:
            emit_line(f"warning: Questrade spinoff parent {parent_name or parent_code!r} "
                      f"(SEC# {parent_code}) is not traded or transferred "
                      f"in any export of this account, so its ticker is "
                      f"unknown — a tax-deferred spin-off's parent cost "
                      f"reduction would "
                      f"land on an empty {parent_code!r} pool. Add the "
                      f"export that bought or transferred the parent into "
                      f"this account, or — when the parent is held in a "
                      f"start .tt (a closing-year project) — name it in "
                      f"ticker.map:  GLOBAL {parent_code} <PARENT>.TO (or "
                      f".US).")

        # The target's listing, the way the parser books its later
        # trades: its own trades' listing when it trades anywhere in the
        # account's exports; else, a CAD DIS row under a US-listed
        # parent (bought from the CAD side, EXCHANGE RATE rows) is the
        # US listing too; else the DIS row's currency.
        _as_written = symbol
        _cur = (rows[0]['currency'] or 'USD').upper()
        bare, listing, _by_parent = qt_chain_target(
            symbol, rows[0]['currency'], symbol_listing, parent_listing)
        # The parser's shape: ABC.WS -> ABC.WS.US (the old "no dot yet"
        # test left a dotted target bare), NEWCO.VN -> NEWCO.TO.
        symbol = _suffix(bare, listing)
        code_symbol = symbol
        # The event id's hash stays on the chain's first symbol, so an
        # election saved before a reversed posting named the survivor
        # still finds its event (TJ-1300).
        id_symbol = code_symbol
        if first_symbol != _as_written:
            _first = re.sub(r'\.TO$', '', first_symbol.lstrip('.'),
                            flags=re.IGNORECASE)
            _held = symbol_listing.get(_first.upper()) or set()
            id_symbol = _suffix(_first, (
                next(iter(_held)) if len(_held) == 1
                else 'USD' if _cur == 'CAD' and parent_listing == 'USD'
                else _cur))
        _hit = (_code_hits.get(bare.upper())
                if internal and not _renamed(symbol, renames) else None)
        if _hit:
            # The symbol-code stage's resolution (one source of truth:
            # the parser books the code's other rows there too).
            symbol = str(_hit["symbol"])
        elif internal and not _renamed(symbol, renames):
            # A manual web export writes the distributed warrant/right
            # under Questrade's internal code (D012345) while its later
            # sale carries the real ticker (QZDW): booked as-is the
            # spinoff is a phantom long and the sale an open short, and
            # in a taxable account the sale drops out of the year's
            # gains (audit R1-3). Nothing in the export links the two.
            # Named as the books carry it, and quiet once ticker.map
            # renames it — the RBC twin's S072-03 rule (A2-0966).
            ext = symbol.rsplit('.', 1)[-1]
            _why = (_code_miss.get(bare.upper()) or {}).get('detail')
            emit_line(f"warning: Questrade spinoff chain on "
                      f"{event_date} is booked under Questrade's INTERNAL "
                      f"code {symbol}, not a ticker "
                      f"({rows[0]['description'][:70]})"
                      + (f"; not resolved: {_why}" if _why else "")
                      + f". Its later trades "
                      f"use the real ticker, so map the code with a "
                      f"ticker.map line:  GLOBAL {symbol} <TICKER>.{ext} — "
                      f"otherwise the position splits in two.")

        # Ratio denominator (the parent share count the user held).
        source_qty = 0.0
        for r in rows:
            m = _QT_ON_SHS_RE.search(r['description'])
            if m:
                source_qty = _num_text(m.group(1), where=r['description'])
                break

        currency = rows[0]['currency']
        (cil_cash, cil_frac, cil_cur, cil_date, cil_parts,
         mixed) = _qt_spinoff_cil(rows, cil_rows, cil_used)
        from taxjson.lib.brokerages.base import income_facts_from_description

        events.append(CorporateAction(
            date=event_date, time='09:30:00',
            action_type='spinoff',
            source_symbol=parent_symbol or parent_code or '(unknown parent)',
            source_isin=parent_code,
            target_symbol=code_symbol, target_isin=id_symbol,
            ratio_new=net_qty,
            ratio_old=source_qty or 1.0,
            qty_disposed=0.0,
            qty_received=net_qty,
            # Questrade doesn't report FMV on the DIS row. Users supplying
            # `taxable_deemed_dividend` need to provide FMV via the
            # election prompt's hint.
            fmv=0.0,
            currency=currency,
            target_currency=currency,
            account=account,
            # The parser books the CIL row itself (a same-day $0 pair);
            # the s.86.1 rollover takes it over (drop_broker_cil_pairs).
            cash_in_lieu=cil_cash,
            cash_in_lieu_currency=cil_cur,
            fraction_in_lieu=cil_frac,
            cash_in_lieu_date=cil_date, cash_in_lieu_parts=cil_parts,
            cil_broker_booked=cil_cash > 0, cil_mixed=mixed,
            # Who is entitled: the parent lots held before it (a US
            # §355 allocation, TJ-0951).
            record_date=next((d for d in (
                income_facts_from_description(r['description']).get(
                    'record_date', '') for r in rows) if d), ''),
            parent_qty_all_accounts=_qt_paid_on_all_accounts(rows),
            raw_descriptions=[r['description'] for r in rows],
            broker_account=','.join(sorted({r['account'] for r in rows}
                                           - {''})),
        ))
        # The id was computed from the code (stable whatever the
        # inference says); the rows book under the resolved listing.
        events[-1].target_symbol = symbol

    return events + _qt_exchange_events(Path(csv_path), all_rows, context_files, account,
                                        symbol_codes, (cil_rows, cil_used), booked)


def _qt_exchange_events(csv_path: Path, own_rows: List[Dict[str, str]],
                        context_files: Optional[List[Path]], account: str,
                        symbol_codes: Optional[Path],
                        cil: Tuple[List[Dict[str, str]], set],
                        booked: Optional[Set[Tuple[str, str]]] = None
                        ) -> List[CorporateAction]:
    """The share exchanges of a Questrade export (`MGR` rows, backlog
    TJ-6644), as the parse planned them over the account's exports
    (lib/questrade_exchanges): the merger event RBC's rows give, once, from the
    export that holds the removal. The cash in lieu of its fraction (`cil`: the
    CIL rows and those a spin-off used) joins it when the fraction the row
    states is the one the ratio leaves: the parser books that row as a pair of
    its own, and the election's sale takes its place. An exchange a .tt line
    books by a row key (`booked`) is no event (`booked_by_key`)."""
    if not any((r.get('Action') or '').strip().upper() == 'MGR' for r in own_rows):
        return []
    from taxjson.lib.brokerages.questrade import qt_exchange_plan, qt_row_keys
    from taxjson.lib.questrade_exchanges import booked_by_key
    events = []
    keys = qt_row_keys(context_files or [csv_path])
    for ex in qt_exchange_plan(context_files or [csv_path], symbol_codes).exchanges:
        out, into = ex.out.first, ex.into.first
        if next(iter(out.places)) != str(csv_path.resolve()):
            continue
        rows = tuple((f"{r.day} action 'MGR' moves {r.qty:g} {r.listing}",
                      tuple(keys[at] for at in r.places.items())) for r in ex.rows)
        if booked_by_key(rows, booked):
            continue
        q_out, q_in = ex.out.qty, ex.into.qty
        names = f"the exchange of {out.listing} for {into.listing} on {out.day}"
        lots = max(len(ex.out.rows), len(ex.into.rows))
        chain = [{'symbol': into.symbol, 'account': into.account, 'date': out.day}]
        cash, frac, cur, paid, parts, mixed = _qt_spinoff_cil(chain, *cil, dry=True)
        left = q_out * ex.ratio[0] / ex.ratio[1] - q_in if ex.ratio else frac
        # (each row states its fraction cut to a few places)
        if cash and (mixed or abs(left - frac) > 0.011 * lots or frac >= lots):
            emit_line(f"note: Questrade: {names}: the cash in lieu of {frac:g} {into.listing} "
                      f"is left as the parser books it (a fraction bought at 0 and sold): it "
                      + ("is in two currencies." if mixed else
                         f"is not the {left:.4g} the ratio leaves."))
            cash = 0.0
        if cash:
            _qt_spinoff_cil(chain, *cil)
        if not ex.ratio:
            emit_line(f"note: Questrade: {names}: its rows do not settle the ratio; the shares "
                      f"are read as they moved, {q_in:g} new for {q_out:g} old.")
        if ex.held < q_out - 1e-6:
            emit_line(f"note: Questrade: {names} takes {q_out:g} {out.listing}, and the exports' "
                      f"rows before it hold {ex.held:g}: the rest is in an older export or an "
                      f"opening balance.")
        events.append(CorporateAction(
            date=out.day, time='09:30:00', action_type='merger',
            source_symbol=out.listing, source_isin=out.listing,
            target_symbol=into.listing, target_isin=into.listing,
            ratio_new=ex.ratio[0] if ex.ratio else 1.0,
            ratio_old=ex.ratio[1] if ex.ratio else 1.0, ratio_stated=bool(ex.ratio),
            qty_disposed=q_out, qty_received=q_in, fmv=0.0,
            currency=out.currency, target_currency=into.currency, account=account,
            cash_in_lieu=cash, cash_in_lieu_currency=cur if cash else '',
            fraction_in_lieu=frac if cash else 0.0, cash_in_lieu_date=paid if cash else '',
            cash_in_lieu_parts=parts if cash else [], cil_broker_booked=cash > 0,
            holdings=lots, raw_descriptions=[r.words for r in ex.rows],
            # (units the rows state: a part of a share in them was delivered)
            fractional_delivery=True, broker_account=out.account, exchange_rows=rows))
    return events


def _qt_child_name(description: str) -> str:
    """The distributed security's name, as a DIS row's text gives it
    ("SPNW WT SPINOFF ON ..." -> "SPNW WT")."""
    from taxjson.lib.brokerages.questrade import _QT_CA_LEG_RE
    m = _QT_CA_LEG_RE.search(description or '')
    return ' '.join((description or '')[:m.start()].split()).upper() if m \
        else ''


def _qt_paid_on_all_accounts(rows: List[dict]) -> float:
    """The shares a chain of two or more broker accounts was paid on: each
    account states its own "ON n SHS", once however many legs repeat it (a
    posting, its reversal, the repost), and one whose units were all taken
    back was paid on nothing. 0 with one account (TJ-1290)."""
    from taxjson.lib.brokerages.questrade import _QT_ON_SHS_RE
    by_acct: Dict[str, List[dict]] = {}
    for r in rows:
        by_acct.setdefault(r['account'], []).append(r)
    if len(by_acct) < 2:
        return 0.0
    total = 0.0
    for legs in by_acct.values():
        if (sum(r['qty'] for r in legs) <= 1e-9
                and any(abs(r['qty']) > 1e-12 for r in legs)):
            continue
        m = next(filter(None, (_QT_ON_SHS_RE.search(r['description'])
                               for r in legs)), None)
        if m:
            total += _num_text(m.group(1), where=legs[0]['description'])
    return total


def _qt_row_ident(row) -> tuple:
    """A Questrade export row's cells as one value: the same row in two
    exports (an overlapping re-download) is one row. A column with no name
    (a trailing comma a spreadsheet adds) is no part of it."""
    return tuple(sorted((k, (v or '').strip()) for k, v in row.items()
                        if k and isinstance(v, str)))


def _qt_union(exports: List[List[Dict[str, str]]],
              keep: Callable[[Dict[str, str]], bool],
              where_read: Optional[Dict[int, Tuple[str, int]]] = None
              ) -> Tuple[List[Tuple[Dict[str, str], tuple]],
                         Dict[tuple, List[Tuple[str, int]]]]:
    """The rows `keep` takes from every export of the account, each with
    its `_qt_row_ident`: a row the exports repeat (an overlapping
    re-download) counts once, as often as the export holding the most
    copies holds it. And each row's places in the exports (`where_read`
    by the row's id), least (file, line) first, the same list whichever
    export is read first: a chain two exports hold is said once, at one of
    them (`_qt_chain_key`, backlog TJ-5663)."""
    union: Dict[tuple, Tuple[Dict[str, str], int]] = {}
    places: Dict[tuple, List[Tuple[str, int]]] = defaultdict(list)
    for rows_f in exports:
        counts: Dict[tuple, int] = defaultdict(int)
        firsts: Dict[tuple, Dict[str, str]] = {}
        for r in rows_f:
            if not keep(r):
                continue
            i = _qt_row_ident(r)
            counts[i] += 1
            firsts.setdefault(i, r)
            at = (where_read or {}).get(id(r))
            if at is not None and at not in places[i]:
                places[i].append(at)
        for i, n in counts.items():
            if i not in union or union[i][1] < n:
                union[i] = (firsts[i], n)
    return ([(r, i) for i, (r, n) in union.items() for _ in range(n)],
            {i: sorted(at) for i, at in places.items()})


def _qt_chain_say(rows: List[dict], csv_path: Path,
                  booked: Optional[Set[Tuple[str, str]]] = None
                  ) -> Callable[[str], None]:
    """What says the UNBOOKED line of the distribution chain `rows`, named
    by its first row (`_qt_chain_key`, `booked` the account's .tt keys):
    said by the export of that row's place (`csv_path` the export
    parsed), never by another."""
    key, at = _qt_chain_key(rows, booked)
    if Path(at).resolve() != Path(csv_path).resolve():
        return lambda _msg: None        # said by the first row's export
    from taxjson.lib.brokerages.base import unbooked_text
    return lambda msg: emit_line(unbooked_text(key, msg))


def _qt_chain_key(rows: List[dict],
                  booked: Optional[Set[Tuple[str, str]]] = None
                  ) -> Tuple[str, str]:
    """(key, export) of a Questrade distribution chain's UNBOOKED line
    (`parse_questrade_corporate_actions`'s rows, each with its places
    `places`, the first `at`, and its `cells`): the first row by date (the
    larger posting first, then its place) names it, the hash over every
    row's cells (base `row_key`, `rows_cells`), so a .tt line books it by
    that key (backlog TJ-5663); a chain changed by a row is another key.
    Its place is the first row's first, or the place in another export
    holding the same rows whose key a .tt line of the account carries
    (`booked`: (file as shown, hash)): those rows are a copy of the
    chain, so an overlapping export added later that sorts first leaves
    a booked chain booked (a parse's row in two exports likewise,
    TJ-5652). The key it does not pick is no different chain. No repeat
    number (a parser's, base `row_key`): the hash is over the chain's own
    rows, which no other chain holds, a row repeated in one export among
    them."""
    from taxjson.lib.brokerages.base import row_key, row_key_parts, rows_cells
    order = sorted(rows, key=lambda r: (r['date'], -r['qty'], r['at']))
    cells = rows_cells([r['cells'] for r in order])
    keys = [(row_key(path, max(line, 1), cells), path)
            for path, line in order[0].get('places') or [order[0]['at']]]
    return next((k for k in keys
                 if row_key_parts(k[0])[::2] in (booked or ())), keys[0])


def _qt_split_chain(rows: List[dict], cil_rows=(),
                    unbooked: Optional[Callable[[str], None]] = None
                    ) -> List[List[dict]]:
    """One distribution chain as the events it holds. The chain identity
    (dates, share count, parent) cannot name the child, since a
    placeholder leg carries no symbol, so a parent distributing two
    securities on one day (shares and warrants) was one chain, netted into
    one event under the first symbol (TJ-1107). Two symbols that each end
    with units are two events; a chain with one such symbol stays whole,
    as a posting reversed and reposted under another symbol is one event.

    A symbol that ends with fewer units cancels the one symbol holding
    exactly that many (a posting reversed under another symbol). Any other
    take-back cannot be assigned: a chain with two securities left is
    refused, and one that nets a removal stays whole for the caller's
    warning, so the events' units add up to the chain's net (TJ-1249).

    A blank-symbol placeholder joins the symbol its text names, else
    cancels another placeholder's opposite quantity, else joins the one
    symbol holding the reversal of its quantity. One none of those explains
    cannot be assigned: a chain that still ends with units is refused with
    a warning (no rows returned), as a guess moves one security's units
    onto another (TJ-1250).

    Cash in lieu under a symbol left out of the events (`cil_rows`) is on
    no event, and the warning says so.

    `unbooked`: says a refused chain's UNBOOKED line (the caller's, with
    the chain's row key: `_qt_chain_key`); None, unkeyed."""
    if unbooked is None:
        from taxjson.lib.brokerages.base import UNBOOKED_PREFIX

        def unbooked(msg: str) -> None:
            emit_line(f"{UNBOOKED_PREFIX} {msg}")
    by_sym: Dict[str, List[dict]] = {}
    blanks = []
    for r in rows:
        if r['symbol']:
            by_sym.setdefault(r['symbol'], []).append(r)
        else:
            blanks.append(r)
    if len(by_sym) < 2:
        return [rows]
    groups = {sym: list(rs) for sym, rs in by_sym.items()}
    names: Dict[str, set] = {}
    for sym, rs in by_sym.items():
        for r in rs:
            names.setdefault(_qt_child_name(r['description']), set()).add(sym)
    unknown = []
    for r in blanks:
        hit = names.get(_qt_child_name(r['description'])) or ()
        if len(hit) == 1:
            groups[next(iter(hit))].append(r)
        elif abs(r['qty']) > 1e-12:
            twin = next((u for u in unknown
                         if abs(u['qty'] + r['qty']) < 1e-9), None)
            if twin is None:
                unknown.append(r)
            else:
                unknown.remove(twin)

    def _net(rs) -> float:
        return sum(x['qty'] for x in rs)
    for r in sorted(unknown, key=lambda x: -abs(x['qty'])):
        reversed_in = [s for s, rs in by_sym.items()
                       if any(abs(x['qty'] + r['qty']) < 1e-9 for x in rs)]
        if len(reversed_in) == 1:
            groups[reversed_in[0]].append(r)
            unknown.remove(r)

    def _ends_with_units(rs) -> bool:
        # (A leg of no units at all: wholly cash in lieu of a fraction,
        # which the caller decides.)
        return _net(rs) > 1e-9 or all(abs(x['qty']) < 1e-12 for x in rs)
    live = [rs for rs in groups.values() if _ends_with_units(rs)]
    taken_back = []
    for rs in groups.values():
        if _net(rs) < -1e-9:
            twins = [x for x in live if abs(_net(x) + _net(rs)) < 1e-9]
            if len(twins) == 1:
                live.remove(twins[0])
            else:
                taken_back.append(rs)
    syms = ', '.join(sorted(by_sym))
    chain_net = _net(rows)
    if unknown and (len(live) >= 2 or chain_net > 1e-9):
        total = sum(r['qty'] for r in unknown)
        unbooked(f"{min(r['date'] for r in rows)} Questrade DIS chain "
                 f"({syms}) holds {total:g} unit(s) on rows with no symbol: "
                 f"nothing says which security those units are — NOTHING "
                 f"was booked. Book the distributions by hand in a .tt "
                 f"file, a line ending with this row= key: "
                 f"{unknown[0]['description'][:90]}")
        return []
    if taken_back and len(live) >= 2 and chain_net > 1e-9:
        total = sum(_net(rs) for rs in taken_back)
        unbooked(f"{min(r['date'] for r in rows)} Questrade DIS chain "
                 f"({syms}) takes back {-total:g} unit(s): nothing says "
                 f"which security those units came from — NOTHING was "
                 f"booked. Book the distributions by hand in a .tt file, a "
                 f"line ending with this row= key: "
                 f"{taken_back[0][0]['description'][:90]}")
        return []
    if taken_back or len(live) < 2:
        if not taken_back and live:
            # One security kept units: the whole chain's net (and its cash
            # in lieu) is its event, under ITS symbol, not the larger
            # posting that was reversed (TJ-1300).
            for r in live[0]:
                r['survivor'] = True
        return [rows]
    rest = [r for rs in groups.values() if rs not in live for r in rs]
    if rest:
        cash, _frac, cur, day, _parts, mixed = _qt_spinoff_cil(
            rest, cil_rows, set(), dry=True)
        if cash:
            left = ', '.join(sorted({r['symbol'] for r in rest}))
            emit_line(f"warning: ATTENTION: Questrade cash in lieu of "
                      f"{mixed or f'{M.shown(cash, 2):.2f} {cur}'} on {day} "
                      f"under {left}: the "
                      f"distribution chain on "
                      f"{min(r['date'] for r in rows)} reversed that "
                      f"symbol's units and books the other securities of "
                      f"{syms}, so this cash is on no spin-off event. Check "
                      f"which security paid it and book it in a .tt file.")
    return live


def _say_mixed_qt_cil(symbol: str, day: str, mixed: str) -> None:
    """The line of a Questrade spin-off's cash in lieu paid in two currencies
    (`mixed`: the amounts; '' for one, nothing said)."""
    if mixed:
        emit_line(f"warning: ATTENTION: Questrade cash in lieu of the "
                  f"{symbol} spin-off of {day} is paid in two currencies "
                  f"({mixed}), which one sale cannot hold: the broker's own "
                  f"rows book it, the fraction at $0 cost, and the spin-off's "
                  f"election leaves it out. If one of the payments was taken "
                  f"back, add the export that holds the reversal.")


def _qt_spinoff_cil(chain: List[dict], cil_rows: List[Dict[str, str]],
                    used: set, dry: bool = False
                    ) -> Tuple[float, float, str, str, list, str]:
    """(cash, fraction, currency, date, parts, mixed) of the Questrade CIL rows
    paying a spin-off chain's fraction ("CASH IN LIEU OF .5"): the chain's
    symbol, its broker account, paid from 3 days before to 45 days after
    the distribution (the RBC pairing's window). SIGNED: a reversal
    (negative Net Amount) cancels its posting, as in the parser. (0, 0,
    '', '', [], '') when none. Each row pays one chain (`used`; untouched
    when `dry`). The date is the first day a payment that stands was
    made and `parts` the payments by day when they were made on more
    than one (`cash_in_lieu_parts`; the earliest row's date dated all of
    the cash, TJ-5057); with a reversal that cancels no payment, the
    earliest payment row's date and no parts, as before. A payment made
    again after a reversal keeps the reversed payment's day
    (`cil_paid_days`). The cash is of one currency (`cil_standing`): when
    the rows leave it paid in two, `mixed` gives the amounts, and the
    fraction is 0, so no sale of the event takes the broker's own."""
    from types import SimpleNamespace
    from taxjson.lib.brokerages.base import desc_number, parse_strict_number
    from taxjson.lib.brokerages.questrade import _CIL_RE as _QT_CIL_RE

    def _bare(sym: str) -> str:
        return re.sub(r'\.TO$', '', (sym or '').strip().lstrip('.'),
                      flags=re.I).upper()
    syms = {_bare(r['symbol']) for r in chain if r['symbol']}
    accts = {r['account'] for r in chain if r['account']}
    start = min(r['date'] for r in chain)
    took, posted = [], []
    for row in cil_rows:
        if id(row) in used or _bare(row.get('Symbol')) not in syms:
            continue
        acct = (row.get('Account #') or '').strip()
        if accts and acct and acct not in accts:
            continue
        day = _parse_qt_date(row.get('Transaction Date', ''))
        lag = _rbc_lag(start, day)
        if lag is None or not -3 <= lag <= 45:
            continue
        desc = row.get('Description') or ''
        where = f"Questrade CIL row of {day} {desc[:50]!r}"
        m = _QT_CIL_RE.search(desc)
        f = desc_number(m.group(1), where=where,
                        field='CASH IN LIEU fraction') if m else 0.0
        net = parse_strict_number(row.get('Net Amount'), field='Net Amount',
                                  where=where, allow_blank=True, blank=0.0)
        if f <= 0 or abs(net) < 0.005:
            continue
        posted.append(SimpleNamespace(
            value=net, date=day, frac=f, account=acct,
            currency=(row.get('Currency') or '').strip().upper()))
        took.append(id(row))
    standing, mixed = cil_standing(posted)
    dates = [c.date for c in posted if c.value > 0]
    if mixed:
        first = next((c.currency for c in posted if c.value > 0), '')
        cash = sum(c.value for c in posted
                   if c.currency == first and c.value > 0)
        if not cash:
            return 0.0, 0.0, '', '', [], ''
        if not dry:
            used.update(took)
            _say_mixed_qt_cil(chain[0]['symbol'], start, mixed)
        return cash, 0.0, first, min(dates), [], mixed
    cash = sum(c.value for c in standing)
    frac = sum(c.frac if c.value > 0 else -c.frac for c in standing)
    cur = next((c.currency for c in standing if c.currency), '')
    if cash < 0.005 or frac <= 1e-9:
        return 0.0, 0.0, '', '', [], ''
    if not dry:
        used.update(took)
    paid = cil_paid_days(
        posted, lambda c: c.frac,
        None if dry else lambda text: emit_line(f"note: Questrade: {text}."))
    if not paid:
        return cash, frac, cur, min(dates), [], ''
    return (cash, frac, cur, min(day for day, _c in paid),
            dated_cil_parts((day, c.frac, c.value) for day, c in paid), '')


parse_questrade_corporate_actions.accepts_context = True
parse_questrade_corporate_actions.accepts_renames = True
parse_questrade_corporate_actions.accepts_symbol_codes = True
# A chain's UNBOOKED line names the copy a .tt line books (`_qt_chain_key`).
parse_questrade_corporate_actions.accepts_booked = True
# Questrade's parser upper-cases its rows' symbols as it reads them, so its
# events' spellings are not a spelling the trades were read in: not counted
# for the check of two spellings of one symbol (corp_extract.extract_events,
# backlog TJ-4606).
parse_questrade_corporate_actions.parse_reads_upper_case = True


# --- RBC Direct extractor --------------------------------------------------


# RBC books every reorganization as a removal row (negative Quantity, often
# under a TEMPORARY code like 'X000004') plus a receipt row (positive
# Quantity, the listed ticker), both $0 'Reorganization' rows coded:
#   MGR  merger / exchange     "MGR - OLDCO CORPORATION MERGER TO NEWCO
#                               CORPORATION 0.5 NEW = 1 OLD"
#                              "MGR - NEWCO CORPORATION SHRS RECEIVED THRU
#                               MERGER"
#                              "MGR - SAMPLE INC TO SAMPLE INC COMMON
#                               STOCK 1 FOR 1", "MGR - " (blank: a 4:1 split)
#   NAC  name change           "NAC - ... NAME CHANGE TO ..." / "... RESULT OF
#                               NAME CHANGE"
#   REV  reverse split         "REV - ... REV SPLIT TO ...; 1 FOR 10" / "...
#                               RESULT OF REVERSE SPLIT" (+ "REVERSE ENTRY"
#                               corrections that cancel a leg)
#   MER  reorganization w/ ROC "MER - ABC HOLDINGS CORP COM NEW DEFAULT: ROC
#                               OF C$2.40 + .950000 NEW SHS PER 1 OLD"
#   XCH  option adjustment     "XCH - CALL .ABC 03/19/27 40 ... ADJ FOR
#                               SPECIAL CASH DIV" (old code out, new code in)
# `pair_rbc_reorganizations` pairs each removal with its receipt; only true
# mergers ("MERGER TO") need a tax election and become CorporateActions here.
# The brokerage parser books every other pair itself as ONE SPLIT.
RBC_REORG_CODES = frozenset({'MGR', 'NAC', 'REV', 'MER', 'XCH'})
# A number in RBC's free text: '1,000' groups thousands (a '[\d.]+'
# group stopped at the comma and read '1 NEW = 1,000 OLD' as 1-for-1 —
# then the cash-in-lieu sold almost the whole position; audit S073-14).
#
# Captured WHOLE (no digit, comma or point on either side) and checked
# by `_num_text`: a decimal comma ('0,5', '1,5') is refused. The capture
# used to start after the comma and read '0,5 NEW = 1 OLD' as 5-for-1
# (A2-0972, A2-0976).
_RBC_NUM = r'(?<![\w.,])(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?![\d,])'
_RBC_MERGER_TO_RE = re.compile(
    rf'\bMERGER\s+TO\s+(.+?)(?:\s+{_RBC_NUM}\s+NEW|\s*$)', re.I)
_RBC_RATIO_RE = re.compile(
    rf'({_RBC_NUM})\s+NEW\s*=\s*({_RBC_NUM})\s+OLD', re.I)


def rbc_ratio_parts(desc: str) -> Optional[Tuple[float, float]]:
    """(new, old) of an RBC "<N> NEW = <M> OLD" phrase, thousands
    commas understood; None when absent."""
    m = _RBC_RATIO_RE.search(desc or '')
    if not m:
        return None
    return (_num_text(m.group(1), where=desc[:60]),
            _num_text(m.group(2), where=desc[:60]))
_RBC_OLDCO_RE = re.compile(r'^\s*MGR\s*[-:]?\s*(.+?)\s+MERGER\s+TO\b', re.I)
_RBC_RECVCO_RE = re.compile(
    r'^\s*MGR\s*[-:]?\s*(.+?)\s+(?:SHRS|SHARES)\s+RECEIVED', re.I)
_RBC_CO_SUFFIX_RE = re.compile(
    r'\b(CORPORATION|CORP|INCORPORATED|INC|LTD|LIMITED|COMPANY|CO|PLC|SA|NV|AG|'
    r'HOLDINGS|GROUP)\b', re.I)
# A temporary reorganization placeholder RBC assigns while a security is
# mid-reorganization (e.g. 'X000004' for OLDCO, 'X000005' for another issuer). It is
# NOT the ticker the position is actually held under.
_RBC_TEMP_SYMBOL_RE = re.compile(r'^[A-Z]\d{4,}$')
# RBC's internal 7-character option code ('8XXXXX1', '9XXXXX2').
_RBC_OPTION_CODE_RE = re.compile(r'^[89][A-Z0-9]{6}$')
_RBC_LEG_OPTION_RE = re.compile(
    r'\b(CALL|PUT)\s+\.?([A-Z0-9.]+?)\s+(\d{1,2}/\d{1,2}/\d{2})\s+'
    r'(\d[\d,]*(?:\.\d+)?|\.\d+)(?![\d,])')  # "5,025": S063-15; whole
_RBC_CODE_PREFIX_RE = re.compile(r'^\s*[A-Z]{2,4}\s*-\s*')
_RBC_TO_RE = re.compile(
    r'\b(?:NAME\s+(?:CHANGE|CHG)\s+TO|REV(?:ERSE)?\s+SPLIT\s+TO|MERGER\s+TO|'
    r'XCH\s+TO|TO)\s+(.+?)(?:\s*;|\s+\d+(?:\.\d+)?\s+FOR\s+\d|'
    r'\s+[\d.]+\s+NEW\s*=|$)')
_RBC_RECEIPT_TAIL_RE = re.compile(
    r'\s+(?:AS\s+OF\s+\d|RESULT\s+OF\b|SHRS\s+RECEIVED|SHARES\s+RECEIVED)')
# RBC's own return-of-capital phrase ("DEFAULT: ROC OF C$1.2345"), not a
# bare ROC token: a company named "ROC OIL CORP" turned un-understood
# merger boot into a return of capital (audit S071-24).
# Only the consideration clause with an amount ('ROC OF C$1.2345'): the
# words in an issuer name ('ROC OF CANADA HOLDINGS') or a negation ('NO
# ROC OF C$ PAID', 'RETURN OF CAPITAL NOT APPLICABLE') turned the leg's
# cash into a silent ACB reduction (A2-0559); those keep the loud
# not-understood path.
_RBC_ROC_RE = re.compile(
    r'(?<!\bNO\s)(?<!\bNOT\s)\b(?:ROC|RETURN\s+OF\s+CAPITAL)\s+OF\s+'
    r'(?:[A-Z]{1,3})?\$\s*\.?\d', re.I)
_RBC_NAME_STOP = frozenset((
    'CORPORATION CORP INCORPORATED INC LTD LIMITED COMPANY CO PLC SA NV AG '
    'HOLDINGS HOLDING GROUP THE COM COMMON STOCK SHARES SHARE SHS SH NEW NO '
    'PAR CL CLASS SUB SUBORD SUBORDINATE VTG VOTING EXCHANGEABLE EXCHANGBLE '
    'UNIT UNITS TR TRUST ETF ORD DEFAULT OF AND').split())


def rbc_is_temp_symbol(symbol: str) -> bool:
    """RBC temporary reorganization placeholder ('X000004')."""
    return bool(_RBC_TEMP_SYMBOL_RE.match((symbol or '').strip().upper()))


def rbc_is_option_code(symbol: str) -> bool:
    """RBC's internal 7-character option code ('8XXXXX1')."""
    return bool(_RBC_OPTION_CODE_RE.match((symbol or '').strip().upper()))


def _rbc_is_real_ticker(symbol: str) -> bool:
    """Whether `symbol` is a genuine exchange ticker rather than a
    temporary reorg placeholder (`X000004`) or an empty/cash-row blank."""
    s = (symbol or '').strip().upper()
    if not s or _RBC_TEMP_SYMBOL_RE.match(s):
        return False
    return any(c.isalpha() for c in s)


def _rbc_norm_company(name: str) -> str:
    return re.sub(r'[^A-Z0-9]', '',
                  _RBC_CO_SUFFIX_RE.sub('', (name or '').upper()))


def rbc_norm_company(name: str) -> str:
    """Exact-match key for an RBC security name (legal-form words and
    punctuation removed; '**FORTUNA' and 'FORTUNA' are one key)."""
    return _rbc_norm_company((name or '').lstrip('*'))


def rbc_rights_key(text: str) -> str:
    """Identity of a rights/warrants issue across its rows: RBC books the
    distribution under a real symbol (SAMPMX.RT) and the expiry under a
    temporary code, both described "RTS <ISSUER> EXP mm/dd/yyyy"."""
    m = re.search(r'\b(RTS|WTS)\s+(.+?)\s+EXP\s+(\d\d/\d\d/\d{4})',
                  (text or '').upper())
    if not m:
        return ''
    return f"{m.group(1)}|{_rbc_norm_company(m.group(2))}|{m.group(3)}"


def _rbc_name_tokens(name: str) -> List[str]:
    toks = re.findall(r'[A-Z0-9]+', (name or '').upper())
    out = []
    for t in toks:
        if len(t) > 1 and t not in _RBC_NAME_STOP and t not in out:
            out.append(t)
    return out


def _rbc_tok_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a)):
        return True           # "ETHEREU M" (RBC's own typo) vs ETHEREUM
    if min(len(a), len(b)) >= 6:
        import difflib
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.85
    return False              # INSFRASTRUCTURE vs INFRASTRUCTURE ↑


def rbc_name_similarity(a: str, b: str) -> float:
    """Share of the shorter name's significant tokens found in the other
    (0..1). Legal-form and share-class words don't count."""
    ta, tb = _rbc_name_tokens(a), _rbc_name_tokens(b)
    if not ta or not tb:
        return 0.0
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    hit = sum(1 for x in small if any(_rbc_tok_eq(x, y) for y in big))
    return hit / len(small)


def _rbc_body(desc: str) -> str:
    return _RBC_CODE_PREFIX_RE.sub('', (desc or '').upper()).strip()


def _rbc_removal_names(leg) -> Tuple[str, str]:
    """(old company, new company) of a removal leg."""
    body = _rbc_body(leg.desc)
    m = _RBC_TO_RE.search(body)
    new = m.group(1).strip() if m else ''
    old = leg.symdesc or (body[:m.start()] if m
                          else re.split(r'\s+(?:DEFAULT:|AS\s+OF\s)', body)[0])
    return old.strip().lstrip('*'), new.lstrip('*')


_RBC_TRADE_VERB_RE = re.compile(r'\s*-\s*(?:BUY|SELL)\s*$', re.I)
_RBC_SPIN_TAIL_RE = re.compile(r'\s+SPIN\s?OFF\s+ON\s', re.I)


def rbc_row_company(r) -> str:
    """The company a share row names: its 'Symbol Description', or with
    no such column (an optional one: the RBC demo export has none) a
    trade or transfer's own Description less RBC's ' - Buy' / ' - Sell'
    tail, or a spin-off row's Description up to 'SPINOFF ON'. Every RBC
    lookup by company name goes through here. Reading the column alone
    left an s.86.1 spin-off's parent unfound in the same file (the
    election's cost split became a phantom gain on the bare SEC# code),
    and a name change (NAC) whose removal is under a temporary code
    unresolved (the old pool stranded, the sale under the new ticker
    left out of the totals)."""
    if r.symdesc:
        return r.symdesc
    cls = getattr(r, 'cls', '')
    if cls in ('trade', 'transfer'):
        return _RBC_TRADE_VERB_RE.sub('', r.desc or '').strip()
    if cls == 'spinoff':
        body = _rbc_body(r.desc)
        m = _RBC_SPIN_TAIL_RE.search(body)
        return body[:m.start()].strip() if m else ''
    return ''


def _rbc_receipt_name(leg) -> str:
    if leg.symdesc:
        return leg.symdesc.lstrip('*')
    return _RBC_RECEIPT_TAIL_RE.split(_rbc_body(leg.desc))[0].lstrip('*')


def _rbc_stated_ratio(desc: str) -> Optional[float]:
    """New shares per old share stated in a removal's description:
    "1.03 NEW = 1 OLD", ".950000 NEW SHS PER 1 OLD", "; 1 FOR 10"."""
    d = (desc or '').upper()
    n = _RBC_NUM
    # '\b...(?![\d,])': '1 FOR 1,000' must read 1000, never stop at
    # the comma and read 1-for-1 (audit S073-19).
    # `_RBC_NUM` is anchored on both sides in every pattern (the
    # boundary fix used to reach only the third one: A2-0972).
    for pat in (rf'({n})\s+NEW\s*=\s*({n})\s+OLD',
                rf'({n})\s+NEW\s+SH(?:S|ARES?)?\s+PER\s+({n})\s+OLD',
                rf'({n})\s+FOR\s+({n})'):
        m = re.search(pat, d)
        if m:
            new = _num_text(m.group(1), where=d[:60])
            old = _num_text(m.group(2), where=d[:60])
            if new > 0 and old > 0:
                return new / old
    return None


def _rbc_leg_option(leg):
    for text in (leg.desc, leg.symdesc):
        m = _RBC_LEG_OPTION_RE.search((text or '').upper())
        if m:
            right, base, exp, strike = m.groups()
            # '6,4' is refused, not read as strike 6 (A2-0972).
            _num_text(strike, where=(text or '')[:60])
            return right, base, exp, strike.replace(',', '')
    return None


def _rbc_leg_is_option(leg) -> bool:
    return rbc_is_option_code(leg.symbol) or bool(_rbc_leg_option(leg))


def _rbc_days(d1: str, d2: str) -> int:
    try:
        return abs((datetime.strptime(d1, '%Y-%m-%d')
                    - datetime.strptime(d2, '%Y-%m-%d')).days)
    except ValueError:
        return 9999


@dataclass
class RbcReorgEvent:
    """One paired RBC reorganization.

    kind: 'merger' (needs a tax election — taxjson-corp-actions),
          'reorg' (name change / split / 1-for-1 exchange / MER: the
          parser books ONE SPLIT), 'option_adjust' (XCH on an option:
          the same contract continues), 'reversal' (a leg and its
          REVERSE ENTRY correction: nets to nothing)."""
    kind: str
    removal: Any
    receipt: Any
    cil: List[Any] = field(default_factory=list)
    ratio: Optional[float] = None          # stated new-per-old
    roc_amount: float = 0.0                # MER "ROC OF C$x" cash (Value)

    @property
    def date(self) -> str:
        return self.removal.date


@dataclass
class RbcReorgPairing:
    events: List[RbcReorgEvent]
    unmatched: List[Any]                   # reorg legs with no partner
    unmatched_cil: List[Any]               # CIL rows with no event
    # (spin-off row, [its CIL rows]): cash in lieu of a spin-off's
    # fraction, taxjson-corp-actions' (rbc_spinoff_cil_fraction).
    spinoff_cil: List[Tuple[Any, List[Any]]] = field(default_factory=list)


def _rbc_same_account(a, b) -> bool:
    """Legs of one reorganization sit in ONE broker account: an export
    covering two RBC accounts that both hold the security must not pair
    one account's removal with the other's receipt. Unknown ('' — no
    Account column) matches anything."""
    x, y = _rbc_account(a), _rbc_account(b)
    return not x or not y or x == y


def _rbc_account(row) -> str:
    """The row's RBC account, normalized like rbc_direct._norm_account
    (digits only, so '12345678' and '1234-5678' are one account)."""
    s = (getattr(row, 'account', '') or '').strip()
    return re.sub(r'\D', '', s) or s.upper()


# A share class a security name states: "CLASS A", "CL B", "CL-B". The
# name tokens drop it (CLASS / CL are stop words, a single letter is not
# a token), so it is read on its own.
_RBC_SHARE_CLASS_RE = re.compile(r'\b(?:CLASS|CL)\s*[-.]?\s*([A-Z])\b')


def _rbc_share_class(name: str) -> str:
    """The share class `name` states ('A'), '' when none."""
    m = _RBC_SHARE_CLASS_RE.search((name or '').upper())
    return m.group(1) if m else ''


def _rbc_class_fit(rem, rc) -> int:
    """How a receipt's share class fits the removal's: -2 when the
    removal names the NEW class ("... TO BETA CORP CLASS A") and the
    receipt is another class (never paired), -1 / 1 when only the old
    class is named and the receipt's differs / agrees, 0 when either
    side names none. Equal names, quantities and dates otherwise tie,
    and row order swapped two classes' cost (TJ-0757)."""
    old, new = _rbc_removal_names(rem)
    got = _rbc_share_class(_rbc_receipt_name(rc))
    want = _rbc_share_class(new) if new else ''
    if want and got:
        return 1 if want == got else -2
    want = want or _rbc_share_class(old)
    if not want or not got:
        return 0
    return 1 if want == got else -1


def _rbc_stock_score(rem, rc) -> Tuple[float, float]:
    """(score, name similarity) of pairing removal `rem` with receipt `rc`."""
    old, new = _rbc_removal_names(rem)
    rname = _rbc_receipt_name(rc)
    name = max(rbc_name_similarity(rname, new) if new else 0.0,
               rbc_name_similarity(rname, old))
    ratio = _rbc_stated_ratio(rem.desc)
    qty_ok = ratio is None or abs(abs(rem.qty) * ratio - rc.qty) < 1.0
    score = (2.0 * name + (1.0 if qty_ok else 0.0)
             + (0.5 if rem.date == rc.date else 0.0)
             + (0.25 if rc.code == rem.code else 0.0)
             + (0.25 if rc.currency == rem.currency else 0.0))
    return score, name


def _rbc_option_score(rem, rc) -> float:
    a, b = _rbc_leg_option(rem), _rbc_leg_option(rc)
    if not a or not b:
        return 0.0
    if a[0] != b[0] or a[2] != b[2]:          # right, expiry
        return 0.0
    root = lambda s: re.sub(r'\d+$', '', re.sub(r'[^A-Z0-9]', '', s))
    if root(a[1]) != root(b[1]) and rbc_name_similarity(
            _rbc_body(rem.desc), _rbc_body(rc.desc)) < 0.5:
        return 0.0
    return (1.0 + (1.0 if abs(abs(rem.qty) - rc.qty) < 1e-9 else 0.0)
            + (0.5 if rem.date == rc.date else 0.0))


def _rbc_rank_option_pairs(removals, receipts, used: set
                           ) -> List['RbcReorgEvent']:
    """Option-adjust events for groups of n >= 2 removals and n receipts
    of one series family (account, right, root, expiry, date) where
    every removal/receipt pair is a candidate (`_rbc_option_score` > 0)
    and the rank-matched pairs carry equal quantities: matched in strike
    order. Marks the legs in `used`."""
    def _fam(leg):
        o = _rbc_leg_option(leg)
        if not o:
            return None
        root = re.sub(r'\d+$', '', re.sub(r'[^A-Z0-9]', '', o[1]))
        return (_rbc_account(leg), o[0], root, o[2], leg.date)

    def _strike(leg):
        try:
            return float(_rbc_leg_option(leg)[3])
        except (TypeError, ValueError, IndexError):
            return None
    groups: Dict[tuple, Tuple[list, list]] = {}
    for r in removals:
        if id(r) not in used and _rbc_leg_is_option(r) and _fam(r):
            groups.setdefault(_fam(r), ([], []))[0].append(r)
    for r in receipts:
        if id(r) not in used and _rbc_leg_is_option(r) and _fam(r) in groups:
            groups[_fam(r)][1].append(r)
    out = []
    for rems, rcs in groups.values():
        if len(rems) < 2 or len(rems) != len(rcs):
            continue
        if any(_strike(x) is None for x in rems + rcs):
            continue
        if any(_rbc_option_score(a, b) <= 0 for a in rems for b in rcs):
            continue
        rems = sorted(rems, key=lambda x: (_strike(x), x.symbol))
        rcs = sorted(rcs, key=lambda x: (_strike(x), x.symbol))
        if len({_strike(x) for x in rems}) != len(rems) or len(
                {_strike(x) for x in rcs}) != len(rcs):
            continue
        if any(abs(abs(a.qty) - b.qty) > 1e-9 for a, b in zip(rems, rcs)):
            continue
        for a, b in zip(rems, rcs):
            used.update((id(a), id(b)))
            out.append(RbcReorgEvent('option_adjust', a, b))
    return out


def _rbc_strike_gap(rem, rc) -> float:
    """|strike change| between a removal and a receipt option leg. A
    special-dividend XCH adjusts every strike a little (64 -> 63.50,
    70 -> 69.50): two same-right, same-expiry contracts adjusted the
    same day tie on every other score, and the first receipt in file
    order used to win — swapping ACB between the contracts (audit
    S071-19). The closest strike is the same contract."""
    a, b = _rbc_leg_option(rem), _rbc_leg_option(rc)
    try:
        return abs(float(a[3]) - float(b[3]))
    except (TypeError, ValueError, IndexError):
        return float('inf')


# An RBC merger phrase on a leg whose sign says the account was SHORT:
# the "MERGER TO" (removal) phrase on a positive quantity, or the
# "SHRS RECEIVED THRU MERGER" (receipt) phrase on a negative one.
def _rbc_short_merger_leg(leg) -> bool:
    d = (leg.desc or '').upper()
    if 'REVERSE ENTRY' in d:
        return False
    if leg.qty > 0 and _RBC_MERGER_TO_RE.search(d):
        return True
    return leg.qty < 0 and bool(re.search(r'\b(?:SHRS|SHARES)\s+RECEIVED\b',
                                          d))


def _rbc_cross_issuer(rem, rc) -> bool:
    """An RBC MGR exchange INTO ANOTHER COMPANY worded without "MERGER
    TO" ("MAPLE ENERGY CORP XCH TO OVERSEAS ENERGY INC; 1 FOR 5" + a
    "SHRS RECEIVED THRU MERGER" receipt). Booked as a basis-carrying
    rename it decided a rollover with no election (audit S072-00). Same-
    issuer exchanges (Celestica's share-class collapse, BlackRock's
    holdco, Brookfield's new corp) name the same company on both sides
    and stay parser-booked."""
    if (rem.code or '').upper() != 'MGR':
        return False
    if not re.search(r'\bMERGER\b', ((rem.desc or '') + ' '
                                       + (rc.desc or '')).upper()):
        return False
    old, new = _rbc_removal_names(rem)
    if not new:
        return False
    return max(rbc_name_similarity(old, new),
               rbc_name_similarity(_rbc_receipt_name(rc), old)) < 0.8


def _rbc_cil_tie(c, legs, qty_key, homes) -> Tuple[int, tuple]:
    """How a cash-in-lieu row `c` ranks an event of the same score (`legs`:
    the event's rows) when the account cannot tell them apart: exports
    with no Account column make every event a candidate. The export
    holding both wins: one export per RBC account is the usual layout,
    and a tie that fell to the first event gave each file's own event
    both accounts' cash (TJ-1027, TJ-1064). No export in common: a key
    of the event's quantities, not its place in `rows`, so every file's
    view gives the row to the same event and it counts once."""
    if homes is None:
        return 0, ()
    home = homes.get(id(c)) or ()
    if any(home_of in home for x in legs
           for home_of in homes.get(id(x)) or ()):
        return 1, ()
    return 0, qty_key


def pair_rbc_reorganizations(rows, homes=None) -> RbcReorgPairing:
    """Pair RBC reorganization legs (rows classified 'reorg') into events
    and fold cash-in-lieu rows ('cil') into them. `rows` are
    rbc_direct.RbcRow objects (read_rbc_rows). Nothing is dropped: every
    leg either joins an event or is returned in `unmatched`.

    `homes` ({id(row): the exports holding it}) is given when `rows` span
    several exports; it only breaks a tie (_rbc_cil_tie)."""
    legs = [r for r in rows if getattr(r, 'cls', '') == 'reorg']
    chrono = lambda r: (r.date, getattr(r, 'k', 0), -r.order)
    used: set = set()
    events: List[RbcReorgEvent] = []

    # 1) A booked leg and its "REVERSE ENTRY" correction cancel out. The
    #    original is on or before the reversal: a corrected rebooking
    #    the day after is a new posting, and taking it as the original
    #    kept the cancelled event instead (TJ-0763).
    for leg in sorted(legs, key=chrono):
        if id(leg) in used or 'REVERSE ENTRY' not in leg.desc.upper():
            continue
        cands = [m for m in legs
                 if m is not leg and id(m) not in used
                 and m.symbol == leg.symbol and abs(m.qty + leg.qty) < 1e-9
                 and m.date <= leg.date
                 and _rbc_days(m.date, leg.date) <= 7
                 and _rbc_same_account(m, leg)]
        if not cands:
            continue
        m = min(cands, key=lambda m: _rbc_days(m.date, leg.date))
        used.update((id(m), id(leg)))
        neg, pos = (leg, m) if leg.qty < 0 else (m, leg)
        events.append(RbcReorgEvent('reversal', neg, pos))

    # 2) Each removal with its best receipt within ±7 days.
    # A merger on a SHORT position inverts the legs' signs; paired as if
    # long, the SPLIT renamed the NEW ticker into the temporary code
    # (audit S071-22). Such legs stay unmatched — the loud path.
    short = {id(r) for r in legs if _rbc_short_merger_leg(r)}
    removals = sorted((r for r in legs if id(r) not in used
                       and id(r) not in short and r.qty < 0), key=chrono)
    receipts = [r for r in legs if id(r) not in used
                and id(r) not in short and r.qty > 0]
    # Option series adjusted together (a special-dividend XCH moves
    # every strike of one right and expiry by the same amount): pair
    # removals to receipts by strike RANK. The greedy closest-strike
    # pick below swapped two series' ACB whenever the adjustment exceeded
    # half the strike spacing, depending only on row order (A2-0222).
    for event in _rbc_rank_option_pairs(removals, receipts, used):
        events.append(event)
    for rem in removals:
        if id(rem) in used:
            continue
        is_opt = _rbc_leg_is_option(rem)
        window = [rc for rc in receipts
                  if id(rc) not in used
                  and _rbc_days(rc.date, rem.date) <= 7
                  and _rbc_leg_is_option(rc) == is_opt
                  and _rbc_same_account(rc, rem)]
        pick = None
        if is_opt:
            scored = [(_rbc_option_score(rem, rc), rc) for rc in window]
            scored = [s for s in scored if s[0] > 0]
            if scored:
                pick = max(scored, key=lambda s: (
                    s[0], -_rbc_strike_gap(rem, s[1]),
                    -_rbc_days(s[1].date, rem.date)))[1]
        else:
            scored = [(_rbc_stock_score(rem, rc), rc) for rc in window]
            # More than half the significant name tokens: 'ALPHA
            # RESOURCES' vs 'ALPHA GOLD' (0.5) is two companies, and a
            # 0.5 pair moved one company's pool into the other's.
            # A receipt of another share class than the one the removal
            # names is another security (TJ-0757).
            named = [s for s in scored if s[0][1] > 0.5
                     and _rbc_class_fit(rem, s[1]) > -2]
            if named:
                pick = max(named, key=lambda s: (
                    s[0][0], _rbc_class_fit(rem, s[1]),
                    -_rbc_days(s[1].date, rem.date)))[1]
            elif len(window) == 1 and _rbc_class_fit(rem, window[0]) > -2:
                # A lone candidate with an unrecognisable name: accept only
                # when a STATED ratio explains its quantity. Accepting any
                # lone receipt in the window paired a removal whose own
                # receipt posts in the next export with an unrelated
                # company's reorganization (audit S071-20).
                ratio = _rbc_stated_ratio(rem.desc)
                rc = window[0]
                if ratio is not None \
                        and abs(abs(rem.qty) * ratio - rc.qty) < 1.0:
                    pick = rc
        if pick is None:
            continue
        used.update((id(rem), id(pick)))
        if is_opt:
            events.append(RbcReorgEvent('option_adjust', rem, pick))
            continue
        kind = ('merger' if _RBC_MERGER_TO_RE.search(rem.desc)
                or _rbc_cross_issuer(rem, pick) else 'reorg')
        roc = (rem.value if rem.value > 0.005 and _RBC_ROC_RE.search(rem.desc)
               else 0.0)
        events.append(RbcReorgEvent(kind, rem, pick,
                                    ratio=_rbc_stated_ratio(rem.desc),
                                    roc_amount=roc))
    unmatched = [r for r in legs if id(r) not in used]

    # 3) Cash in lieu of the fractional share, into its event: same
    #    ticker as the receipt or the removal, or the same company by
    #    its FULL name (the old ticker, a temporary code), paid within 45
    #    days. Half the name tokens in common (ALPHA GOLD vs ALPHA
    #    RESOURCES) folded another security's cash into the wrong
    #    disposition and silenced its own "NOT booked" warning (audit
    #    S072-01).
    unmatched_cil = []
    stock_events = [e for e in events if e.kind in ('merger', 'reorg')]
    for c in (r for r in rows if getattr(r, 'cls', '') == 'cil'):
        best = None
        for ev in stock_events:
            if not _rbc_same_account(c, ev.receipt):
                continue
            try:
                lag = (datetime.strptime(c.date, '%Y-%m-%d')
                       - datetime.strptime(ev.date, '%Y-%m-%d')).days
            except ValueError:
                continue
            if not -3 <= lag <= 45:
                continue
            if c.symbol and c.symbol in (ev.receipt.symbol,
                                         ev.removal.symbol):
                s = 2.0
            else:
                cname = c.symdesc or _rbc_body(c.desc)
                old, new = _rbc_removal_names(ev.removal)
                s = max(rbc_name_similarity(cname, _rbc_receipt_name(ev.receipt)),
                        rbc_name_similarity(cname, new) if new else 0.0,
                        rbc_name_similarity(cname, old) if old else 0.0)
                if s < 1.0:
                    continue
            home, qty_key = _rbc_cil_tie(
                c, (ev.removal, ev.receipt),
                (abs(ev.removal.qty), ev.receipt.qty, ev.removal.symbol,
                 ev.receipt.symbol), homes)
            key = (s, home, -abs(lag), qty_key)
            if best is None or key > best[0]:
                best = (key, ev)
        if best is None:
            unmatched_cil.append(c)
        else:
            best[1].cil.append(c)

    # 4) A spin-off's cash in lieu of the fraction (CA-CORP-05): the
    #    same account, the spun-off ticker or its full name, paid within
    #    the same window. Owned by taxjson-corp-actions, which books it
    #    with the spin-off's election; it was a "NOT booked" warning.
    spins = [r for r in rows if getattr(r, 'cls', '') == 'spinoff'
             and r.qty >= 0 and 'REVERSE ENTRY' not in (r.desc or '').upper()]
    by_spin: Dict[int, List[Any]] = {}
    still = []
    for c in unmatched_cil:
        best = None
        for sp in spins:
            if not _rbc_same_account(c, sp):
                continue
            lag = _rbc_lag(sp.date, c.date)
            if lag is None or not -3 <= lag <= 45:
                continue
            if c.symbol and c.symbol == sp.symbol:
                s = 2.0
            else:
                s = rbc_name_similarity(c.symdesc or _rbc_body(c.desc),
                                        rbc_row_company(sp))
                if s < 1.0:
                    continue
            home, qty_key = _rbc_cil_tie(c, (sp,), (sp.qty, sp.symbol), homes)
            key = (s, home, -abs(lag), qty_key)
            if best is None or key > best[0]:
                best = (key, sp)
        if best is None:
            still.append(c)
        else:
            by_spin.setdefault(id(best[1]), []).append(c)
    spinoff_cil = [(sp, by_spin[id(sp)]) for sp in spins if id(sp) in by_spin]
    return RbcReorgPairing(events, unmatched, still, spinoff_cil)


def _rbc_lag(event_date: str, paid: str) -> Optional[int]:
    """Days from an event to its cash in lieu; None when undated."""
    try:
        return (datetime.strptime(paid, '%Y-%m-%d')
                - datetime.strptime(event_date, '%Y-%m-%d')).days
    except ValueError:
        return None


# "CASH IN LIEU OF 0.5 SHS" / "... OF .5 FRAC SHARES": the fraction, when
# the row states it (RBC's usual "OF FRAC SHARES" does not).
_RBC_CIL_QTY_RE = re.compile(
    rf'CASH\s+IN\s+LIEU\s+OF\s+({_RBC_NUM})\s+(?:FRAC\w*\s+)?SH', re.I)


def _rbc_cil_row_fraction(c) -> float:
    """The fraction one RBC cash-in-lieu row states: its own quantity
    (under one share), else the number in its description; 0 when
    neither."""
    q = abs(c.qty or 0.0)
    if not 0 < q < 1:
        m = _RBC_CIL_QTY_RE.search(c.desc or '')
        q = _num_text(m.group(1), where=c.desc[:60]) if m else 0.0
    return q if 0 < q < 1 else 0.0


def _same_currency(a, b) -> bool:
    """Two cash-in-lieu rows in one currency (one that states none may be
    of either)."""
    x, y = getattr(a, 'currency', ''), getattr(b, 'currency', '')
    return not x or not y or x.upper() == y.upper()


def cil_standing(cils: List[Any]) -> Tuple[List[Any], str]:
    """(the rows whose cash an event is paid, the amounts by currency when
    it cannot be one sale) of its cash-in-lieu rows (`.value`,
    `.currency`), a broker's reversal a negative value. Cash of two
    currencies is never added together: a payment in CAD taken back and
    made again in USD is the USD (its currency was the first row's, so
    10 USD was booked as 10 CAD; TJ-6429, TJ-6430). The rows are those of
    the one currency that does not net to nothing; every row where all do.
    Where two do not, no one currency pays the event: all the rows, and
    "15.00 CAD and 10.00 USD"."""
    by: Dict[str, List[Any]] = {}
    for c in cils:
        by.setdefault((getattr(c, 'currency', '') or '').upper(),
                      []).append(c)
    if len([cur for cur in by if cur]) < 2:
        return list(cils), ''
    nets = {cur: sum(c.value for c in rows) for cur, rows in by.items()}
    live = [cur for cur, net in nets.items() if abs(net) >= 0.005]
    if len(live) > 1:
        return list(cils), ' and '.join(
            f"{M.shown(nets[cur], 2):,.2f} {cur or '(no currency)'}"
            for cur in live)
    return (by[live[0]] if live else list(cils)), ''


def _rbc_cil_payments(cils: List[Any]) -> Tuple[List[Any], List[Any]]:
    """(the payments that stand, the reversals that cancel none) of an
    event's RBC cash-in-lieu rows: a reversal (a negative value) cancels
    the payment of the same amount, the latest on or before it, else the
    first."""
    pays = [c for c in cils if c.value > 0]
    loose: List[Any] = []
    for c in sorted((c for c in cils if c.value < 0),
                    key=lambda c: getattr(c, 'date', '')):
        same = [p for p in pays if abs(p.value + c.value) < 0.005]
        day = getattr(c, 'date', '')
        hit = (max((p for p in same if getattr(p, 'date', '') <= day),
                   key=lambda p: getattr(p, 'date', ''), default=None)
               or (same[0] if same else None))
        if hit is not None:
            pays.remove(hit)            # the payment it cancels
        else:
            loose.append(c)
    return pays, loose


def cil_paid_days(cils: List[Any], frac: Optional[Callable[[Any], float]] = None,
                  say: Optional[Callable[[str], None]] = None
                  ) -> Optional[List[Tuple[str, Any]]]:
    """[(the day it counts as paid, the payment)] for the payments of an
    event's cash-in-lieu rows (`.value`, `.date`; `.account` when the
    rows are of more than one broker account; `.currency`) that stand, in
    posting order; None when a reversal cancels no payment of its amount
    and currency (the cash cannot be put on its days).

    A reversal and the payment made again correct the AMOUNT, not the
    day (owner, 2026-11-23): the payment that replaces a reversed one
    keeps the reversed payment's day, whatever day or order the broker
    posts the pair on and whether the amount changed. And no other
    payment is ever re-dated. A reversal (a negative value) of amount x
    dated r reads the standing payments of x in ITS OWN account (a
    payment in another account keeps its own day):
      * one dated r: it is cancelled, whatever the rows' order. When an
        earlier one stands, that is all (the pair was the earlier one's
        correction, or a posting taken back the same day); when none
        does, the next one after r replaces the cancelled one (a
        reversal posted with its payment, made again later);
      * else one before r and one after: the earliest before is
        cancelled and the earliest after is its replacement;
      * else two or more before r: the latest is cancelled, a duplicate,
        and the original keeps its day; nothing replaces it;
      * else one before r: it is cancelled, and the next payment of the
        account after r replaces it only where the books show it does:
        it states the cancelled payment's fraction (`frac`), or one of
        the two states none and no earlier payment stands. Otherwise
        that payment keeps its own day, and `say` is told;
      * else (only after r): the earliest is cancelled; nothing replaces
        it."""
    pays = [[getattr(c, 'date', ''), c] for c in cils if c.value > 0]
    size = frac or (lambda _c: 0.0)

    def first(rows):
        return min(rows, key=lambda e: e[1].date, default=None)
    for c in sorted((c for c in cils if c.value < 0),
                    key=lambda c: getattr(c, 'date', '')):
        day, acct = getattr(c, 'date', ''), getattr(c, 'account', '')
        mine = [e for e in pays if getattr(e[1], 'account', '') == acct]
        same = [e for e in mine if abs(e[1].value + c.value) < 0.005
                and _same_currency(e[1], c)]
        if not same:
            return None
        before = [e for e in same if e[1].date < day]
        today = [e for e in same if e[1].date == day]
        after = [e for e in same if e[1].date > day]
        again = None
        if today:
            hit = today[0]
            again = None if before else first(after)
        elif before and after:
            hit, again = first(before), first(after)
        elif len(before) > 1:
            hit = max(before, key=lambda e: e[1].date)
        elif before:
            hit = before[0]
            nxt = first([e for e in mine
                         if e is not hit and e[1].date >= day])
            if nxt is not None:
                f0, f1 = size(hit[1]), size(nxt[1])
                stated = f0 > 1e-9 and f1 > 1e-9
                alone = not any(e is not hit and e[1].date < day
                                for e in mine)
                if (abs(f0 - f1) < 1e-9) if stated else alone:
                    again = nxt
                elif say is not None:
                    say(f"the cash in lieu of {M.shown(nxt[1].value, 2):.2f} "
                        f"paid on {nxt[1].date} follows the reversal "
                        f"of {day} of the {M.shown(hit[1].value, 2):.2f} paid "
                        f"on {hit[1].date}, and the books do not show it "
                        f"replaces that payment (another fraction, or "
                        f"another payment standing): it keeps its own "
                        f"day")
        else:
            hit = first(after)
        pays.remove(hit)
        if again is not None:
            again[0] = min(again[0], hit[0])
    return [(day, c) for day, c in pays]


def rbc_cil_dated(cils: List[Any], *, sized: bool = True
                  ) -> Tuple[str, List[Tuple[str, float, float]]]:
    """(`cash_in_lieu_date`, `cash_in_lieu_parts`) of an event's RBC
    cash-in-lieu rows: the first day a payment that stands counts as
    paid (`cil_paid_days`: a payment made again after a reversal keeps
    the reversed payment's day), and the payments by day when they are
    of more than one. The earliest row's date used to date all of the
    cash: a payment made in January beside one in December was sold in
    December (backlog TJ-5057). With a reversal that cancels no payment
    the cash cannot be put on its days: the earliest row's date and no
    parts, as before. `sized`: a spin-off's rows state their fractions
    (a merger's sale is sized by the ratio, and split by the cash)."""
    paid = cil_paid_days(
        cils, _rbc_cil_row_fraction if sized else None,
        lambda text: emit_line(f"note: RBC: {text}."))
    if not paid:
        return min((c.date for c in cils), default=''), []
    fracs = [_rbc_cil_row_fraction(c) if sized else 0.0 for _d, c in paid]
    if not all(fracs):
        fracs = [0.0] * len(paid)
    parts = dated_cil_parts(
        (day, f, c.value) for (day, c), f in zip(paid, fracs))
    return min(day for day, _c in paid), parts


def rbc_spinoff_cil_fraction(cils: List[Any]) -> float:
    """The fraction RBC paid cash for, from its CIL rows: the row's own
    quantity (under one share), else the number its description states;
    0 when no row states it (the sale cannot be sized).

    SIGNED, as the cash is: a reversal (a negative value) cancels the
    payment of the same amount, whose fraction no longer counts; a
    reversal of no such payment takes off the fraction it states.
    Summing every positive posting kept a cancelled payment's fraction
    beside its corrected one's (TJ-0759)."""
    pays, loose = _rbc_cil_payments(cils)
    total = 0.0
    for c in loose:
        q = _rbc_cil_row_fraction(c)
        if not q:
            return 0.0
        total -= q
    for c in pays:
        q = _rbc_cil_row_fraction(c)
        if not q:
            return 0.0
        total += q
    return total if total > 1e-9 else 0.0


def _renamed(symbol: str, renames: Optional[Dict[str, str]]) -> bool:
    """Whether the project's ticker.map renames `symbol`, in any letter
    case (the map's symbols are upper case; an export's cell may not be:
    backlog TJ-4605)."""
    if not renames:
        return False
    from taxjson.lib.ticker_map_rules import map_symbol
    up = (symbol or '').upper()
    return map_symbol(up, renames) != up


# --- Election manifest -----------------------------------------------------


@dataclass
class ElectionRecord:
    event_id: str
    summary: str            # human-readable, for audit/sanity at read time
    election: str           # the choice key from the rule's OPTIONS list
    notes: str = ""
    # Option-specific extra inputs. E.g. spinoff `taxable_deemed_dividend`
    # carries `{'fmv_per_share': 0.5}`; `rollover_s_86_1` carries
    # `{'allocated_acb': 1234.5}`. Empty when the election needs no
    # additional input.
    hints: Dict[str, Any] = field(default_factory=dict)
    # The id the export's spelling gave the event it was saved for, when
    # a symbol hashed into the id was spelled with a lower-case letter
    # (`CorporateAction.read_event_id`); '' otherwise. A ticker.map
    # DISTINCT line that later keeps that spelling apart sends the
    # election to the event read in it, never to the upper-case
    # spelling's event (Manifest._respelled, backlog TJ-4616).
    read_event_id: str = ''


def hint_value_problem(key: str, value: Any) -> Optional[str]:
    """Why an election hint value is unusable, or None. Every hint (an
    FMV per share, an allocated ACB, cash boot, a source basis) is a
    non-negative amount: a negative one created cost basis from nothing
    or booked negative dividend income, and nan/inf was saved and only
    failed the next run (S039-00)."""
    import math
    if isinstance(value, bool):
        return f"{key}={value!r} is not a number"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return f"{key}={value!r} is not a number"
    if not math.isfinite(f):
        return f"{key}={value!r} is not a finite number"
    if f < 0:
        return (f"{key}={value!r} is negative — every election hint is "
                f"an amount (enter it as a positive figure)")
    if key == RATIO_HINT and f == 0:
        return f"{key}={value!r} is no ratio (new shares per old share)"
    return None


class ManifestError(ValueError):
    """An elections manifest taxjson cannot read: not UTF-8, not JSON,
    or not the documented shape. Every command that reads one prints it
    as a one-line error (the file is hand-edited and committed, so a
    merge conflict or a typo reaches this — audits S072-05, S072-16)."""


def election_keys(country: str) -> set:
    """Every election key the country's rules know (plus `ignore`)."""
    keys = {IGNORE_ELECTION[0]}
    for rule in RULES_BY_COUNTRY[_canon(country)].values():
        keys.update(k for k, _ in rule.options)
    return keys


_SUMMARY_RE = re.compile(
    r'^(\d{4}-\d{2}-\d{2}) (\w+): (\S+) \u2192 (\S+) '
    r'\(([-\d.e+]+)-for-([-\d.e+]+)')


def _summary_identifies(summary: str, ev: "CorporateAction",
                        roots: bool = True) -> bool:
    """Whether a saved election's `summary` (the event's `summary()` when
    it was elected) describes `ev`: same date, action type and ratio,
    and — with `roots` — the same symbol roots."""
    m = _SUMMARY_RE.match((summary or '').strip())
    if not m:
        return False
    date, kind, src, tgt, rn, ro = m.groups()
    try:
        # (A summary saved before TJ-1323 gives one account's count.)
        same_ratio = (abs(float(rn) - float(ev.ratio_new)) < 1e-9
                      and (abs(float(ro) - float(ev.ratio_old)) < 1e-9
                           or abs(float(ro) - float(ev.old_count)) < 1e-9))
    except ValueError:
        return False
    if (date != ev._normalize_date(ev.date) or kind != ev.action_type
            or not same_ratio):
        return False
    if not roots:
        return True
    root = CorporateAction._sym_root
    return (root(src), root(tgt)) == (root(ev.source_symbol),
                                      root(ev.target_symbol))


def _summary_of_class(summary: str, ev: "CorporateAction") -> bool:
    """Whether a saved election's `summary` describes `ev` with a symbol of
    it spelled as a class (`SAMP.R.US` for SAMPR.US): what a ticker.map
    DISTINCT line made of a spelling ending in lower case
    (lib/symbol_case `class_spelling`)."""
    m = _SUMMARY_RE.match((summary or '').strip())
    if not m or not _summary_identifies(summary, ev):
        return False

    def as_class(said: str, sym: str) -> bool:
        root = sym.partition('.')[0]
        return any(said == f"{sym[:i]}.{sym[i:]}" for i in range(1, len(root)))
    pairs = ((m[3], ev.source_symbol), (m[4], ev.target_symbol))
    return (any(as_class(a, b) for a, b in pairs)
            and all(a == b or as_class(a, b) for a, b in pairs))


def manifest_lock_path(path: Path) -> Path:
    """The lock file a change to the elections manifest `path` holds: a
    hidden file beside it (`.elections.json.lock`), so no inputs scan
    reads or counts it (run's dot-file rule; the project's .gitignore
    leaves out `.*.lock`)."""
    path = Path(path)
    return path.with_name(f".{path.name}.lock")


def manifest_lock(path: Path):
    """`with manifest_lock(path):` — hold the elections manifest's lock
    (lib/safe_write.file_lock, an advisory flock; the second holder
    waits) across a load-change-save of `path` (Manifest.update). The
    folder is made first so the lock can live there (a first election
    of a new account); where it cannot be, the block runs unlocked and
    the save says why. A symlink at the lock's name that cannot be
    replaced raises safe_write.LockLinkError."""
    from taxjson.lib.safe_write import file_lock
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return file_lock(manifest_lock_path(path))


class Manifest:
    """JSON-backed elections store.

    Layout on disk:
        {
          "elections": {
            "<event_id>": {
              "summary": "...",
              "election": "taxable_disposition",
              "notes": "...",
              "hints": {"fmv_per_share": 12.5}   # when the election
            }                                     # needed extra input
          }
        }
    """

    def __init__(self, records: Optional[Dict[str, ElectionRecord]] = None):
        self.records = records or {}
        self.migration_notes: List[str] = []
        # (the message, its detail lines) of each event two saved
        # elections that disagree could apply to (`_spelling_conflicts`):
        # the caller refuses the run on them.
        self.migration_conflicts: List[Tuple[str, List[str]]] = []

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        path = Path(path)
        if not path.exists() and not path.is_symlink():
            return cls({})
        try:
            # utf-8-sig: a BOM from a Windows editor is dropped, as for
            # taxjson.toml and the maps (re-audit A2-1449 / A2-0776).
            raw = path.read_text(encoding='utf-8-sig').strip()
        except UnicodeDecodeError as exc:
            raise ManifestError(
                f"the elections file {path} is not UTF-8 text (byte "
                f"{exc.start}: {exc.reason}) — re-save it as UTF-8"
            ) from None
        except OSError as exc:
            # A directory, no permission, a symlink loop or a dangling
            # link: one line, never a traceback and never 'no elections'
            # (re-audit A2-0160 / A2-0463 / A2-1402).
            raise ManifestError(
                f"the elections file {path} cannot be read "
                f"({exc.strerror or exc}) — it holds this account's "
                f"elections: restore it from git or a backup"
            ) from None
        if not raw:
            # Empty file behaves like a missing one — typical when a
            # previous run created the file before any election was saved.
            return cls({})
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            # Common cause: argparse picked up the wrong file (e.g. CSV
            # passed where the manifest belongs). Surface the actual path
            # so the user can fix the invocation instead of staring at a
            # raw Python traceback.
            raise ManifestError(
                f"the elections file {path} is not valid JSON ({exc.msg} at line "
                f"{exc.lineno} col {exc.colno}). It holds this account's "
                f"elections and their hand-typed values: fix the JSON, or "
                f"restore the file from git or a backup (`tjs "
                f"checklist` tracks it under inputs-committed). Do not "
                f"delete it — that discards the recorded elections."
            ) from None
        if not isinstance(data, dict):
            raise ManifestError(
                f"the elections file {path} must be a JSON object with an "
                f"'elections' key; got top-level {type(data).__name__}"
            )
        elections = data.get('elections') or {}
        if not isinstance(elections, dict):
            raise ManifestError(
                f"the elections file {path}: 'elections' must be a JSON object "
                f"keyed by event id; got {type(elections).__name__}")
        records = {}
        for eid, rec in elections.items():
            # A bare string (or list) record raised AttributeError from
            # deep inside the corp-actions stage (audit S072-16).
            if not isinstance(rec, dict):
                raise ManifestError(
                    f"the elections file {path}: election {eid} must be a JSON "
                    f"object like {{\"election\": \"...\"}}; got "
                    f"{type(rec).__name__} {rec!r:.40}")
            for fld in ('election', 'summary', 'notes', 'read_event_id'):
                # summary=7 was a TypeError in `tjs spinoffs` (A2-0804).
                val = rec.get(fld, '')
                if fld != 'election' and val is None:
                    val = ''
                if not isinstance(val, str):
                    raise ManifestError(
                        f"the elections file {path}: election {eid}: '{fld}' "
                        f"must be a string; got {rec.get(fld)!r:.40}")
            if not isinstance(rec.get('hints') or {}, dict):
                raise ManifestError(
                    f"the elections file {path}: election {eid}: 'hints' must be "
                    f"a JSON object; got {rec.get('hints')!r:.40}")
            for hk, hv in (rec.get('hints') or {}).items():
                prob = hint_value_problem(hk, hv)
                if prob:
                    raise ManifestError(f"the elections file {path}: election "
                                        f"{eid}: hint {prob}")
            records[eid] = ElectionRecord(
                event_id=eid,
                summary=rec.get('summary') or '',
                election=rec.get('election', ''),
                notes=rec.get('notes') or '',
                hints=dict(rec.get('hints') or {}),
                read_event_id=rec.get('read_event_id') or '',
            )
        return cls(records)

    def save(self, path: Path) -> None:
        payload = {
            'elections': {
                eid: {
                    'summary': r.summary,
                    'election': r.election,
                    'notes': r.notes,
                    # Only persist hints when set so the file stays clean
                    # for elections (like `ignore`) that have no extras.
                    **({'hints': r.hints} if r.hints else {}),
                    **({'read_event_id': r.read_event_id}
                       if r.read_event_id else {}),
                }
                for eid, r in sorted(self.records.items())
            }
        }
        # Atomic write: serialize to a sibling tempfile, then rename
        # into place. A previous Ctrl-C mid-`write_text` would leave a
        # truncated JSON file that fails to reload on the next run,
        # losing every prior election. `os.replace` is atomic on POSIX
        # and on Windows (Python 3.3+).
        import os
        import tempfile
        from taxjson.lib.fingerprint_record import note_run_write
        from taxjson.lib.records import sha256_file
        # A write failure (read-only folder, full disk) propagates as an
        # OSError: the commands report it as one 'cannot write' line,
        # exit 2 (re-audit A2-1418), and the old manifest is untouched.
        path.parent.mkdir(parents=True, exist_ok=True)
        before = sha256_file(path)
        fd, tmp_path = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix='.tmp', dir=str(path.parent),
        )
        # The bytes written, as the run's journal notes them (TJ-6035).
        data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            os.replace(tmp_path, path)
        except Exception:
            # Best-effort cleanup of the tempfile if the rename failed.
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        # Saved by a run's corp-action stage, the run's own write (TJ-6035).
        note_run_write(path, before, data)

    @classmethod
    def update(cls, path: Path, change) -> "Tuple[Manifest, Any]":
        """Load the manifest at `path`, apply `change(manifest)` and save
        it when the change returns a true value, as ONE step under
        `manifest_lock`. Returns (the manifest as saved, the change's
        value). Two writers (two `tjs elections --set`s, a run's prompt
        beside a --set) each loaded, changed and saved the whole file:
        the later save dropped the other's election, although both said
        "Election saved" (backlog TJ-0544). The commands save through
        lib/elections_save `update`, which raises requires_taxjson too."""
        path = Path(path)
        with manifest_lock(path):
            man = cls.load(path)
            result = change(man)
            if result:
                man.save(path)
        return man, result

    def migrate_legacy(self, events: List["CorporateAction"]) -> int:
        """Rekey records saved under an older id scheme to the current
        ids. Returns the number migrated (caller saves when > 0).
        Elections are the non-rebuildable user artifact — an id-scheme
        change, or renaming the account, must never orphan them; and a
        migration must never hand one event's election to another.

        A record whose id is the CURRENT id of an event of this run is
        that event's own and is never moved (A2-0064, A2-0557). For an
        event whose current id has no record, the aliases tried, in
        order (`CorporateAction.aliases`): the id as the export spelled
        a symbol an extractor hashed in place of an ISIN (with a note;
        backlog TJ-4616); the pre-2026-07 opaque 12-hex hash; the
        account-salted id of the R1-301 scheme change (`account_salted_event_id`,
        computed with the CURRENT account name); a record that differs
        only in the readable symbol roots; and last, for a manifest
        written under ANOTHER account name, the one record with the
        event's date and symbol roots that no event of this run claims
        and whose saved summary names the same action type and ratio
        (A2-0975, A2-0168). An alias several events of this run share
        (ISIN-less events of one date, type and ratio hash alike) is
        resolved only by the record's saved summary (A2-0217, A2-0978).
        Every adoption, and every record that could belong to more than
        one event, is described in `self.migration_notes` (the caller
        prints them). An event whose own id's record was saved for another
        spelling of its symbol, beside a record saved for the spelling it
        is read in that makes another choice, is in
        `self.migration_conflicts` (`_spelling_conflicts`: the caller
        refuses it)."""
        self.migration_notes: List[str] = []
        self.migration_conflicts = []
        migrated = 0
        current = {ev.event_id for ev in events}
        by_id = {}
        for ev in events:
            by_id.setdefault(ev.event_id, ev)
        uniq = list(by_id.values())
        owners: Dict[str, List["CorporateAction"]] = defaultdict(list)
        for ev in uniq:
            for alias in set(ev.aliases()):
                if alias != ev.event_id:
                    owners[alias].append(ev)
        listed: set = set()

        def _orphan(eid: str, cands: List["CorporateAction"]) -> None:
            if eid in listed:
                return
            listed.add(eid)
            rec = self.records[eid]
            self.migration_notes.append(
                f"election {eid} ({rec.election}"
                f"{'; ' + rec.summary if rec.summary else ''}) was saved "
                f"under an older id that fits more than one event of this "
                f"run ({', '.join(e.event_id for e in cands)}) — not "
                f"guessed. Set it again with `tjs elections <account> "
                f"--set <event id>={rec.election}` (the hints are in the "
                f"elections file), then delete the old entry.")

        def _adopt(eid: str, ev: "CorporateAction", note: str = '') -> None:
            nonlocal migrated
            rec = self.records.pop(eid)
            rec.event_id = ev.event_id
            rec.read_event_id = ev.read_event_id or rec.read_event_id
            self.records[ev.event_id] = rec
            migrated += 1
            if note:
                self.migration_notes.append(
                    f"election {eid} ({rec.election}) {note}; carried "
                    f"over to {ev.event_id}")

        # (Its own count after the call: `_adopt` counts what it moves.)
        set_aside = self._respelled(uniq, _adopt)
        migrated += set_aside
        self._spelling_conflicts(uniq, current)
        unclaimed = []
        for ev in uniq:
            if ev.event_id in self.records:
                continue
            done = False
            for alias in ev.aliases():
                if (alias == ev.event_id or alias in current
                        or alias not in self.records):
                    continue
                cands = owners[alias]
                if len(cands) == 1:
                    _adopt(alias, ev, "was saved under the id the "
                           "export's spelling of a symbol gave it"
                           if alias == ev.read_event_id else '')
                    done = True
                    break
                named = [e for e in cands
                         if _summary_identifies(self.records[alias].summary,
                                                e)]
                if named == [ev]:
                    _adopt(alias, ev, "was saved under an id several "
                           "events share; its summary names this one")
                    done = True
                    break
                if not named:
                    _orphan(alias, cands)
            if done:
                continue
            hit = self._pop_resymbolled(ev, uniq, current)
            if hit is not None:
                eid, note = hit
                _adopt(eid, ev, note)
                continue
            unclaimed.append(ev)
        for ev in unclaimed:
            if ev.event_id in self.records:
                continue
            prefix = ev.event_id.rsplit('-', 1)[0] + '-'
            if sum(1 for e in uniq if e.event_id.startswith(prefix)) != 1:
                continue
            hits = [eid for eid in self.records
                    if eid.startswith(prefix) and eid not in current
                    and eid.count('-') == ev.event_id.count('-')]
            if len(hits) != 1:
                continue
            rec = self.records[hits[0]]
            if not _summary_identifies(rec.summary, ev, roots=False):
                self.migration_notes.append(
                    f"election {hits[0]} ({rec.election}) has this "
                    f"run's {ev.event_id} date and symbols but "
                    + ("no saved summary" if not rec.summary else
                       f"a different action type or ratio ({rec.summary})")
                    + " — not carried over. If it is the same event, set "
                    f"it again with `tjs elections <account> --set "
                    f"{ev.event_id}={rec.election}`.")
                continue
            _adopt(hits[0], ev,
                   "was saved under another id (the account was renamed, "
                   "or an older id scheme); its date, symbols, type and "
                   "ratio match")
        return migrated

    def _respelled(self, uniq: List["CorporateAction"], adopt) -> int:
        """Send each election saved under an event's own id for another
        spelling of its symbol (`ElectionRecord.read_event_id`, the id
        that spelling gave) to the event of this run read in that
        spelling: a ticker.map DISTINCT line keeps the spellings apart
        now, so the upper-case spelling's event (the id both spellings
        once folded to) is another security's and is asked (backlog
        TJ-4616). `adopt` carries it over, with a note; when that event
        has an election of its own, the record goes back under the id it
        was saved for, applied to neither. Returns the records moved."""
        moved = 0
        for ev in uniq:
            rec = self.records.get(ev.event_id)
            if rec is None or rec.read_event_id in ('', ev.read_event_id):
                continue
            match = [e for e in uniq if e.read_event_id == rec.read_event_id]
            note = (f"was saved for the event an export's spelling gave "
                    f"{rec.read_event_id}, which a ticker.map line keeps "
                    f"apart from {ev.event_id}")
            if len(match) == 1 and match[0].event_id not in self.records:
                adopt(ev.event_id, match[0], note)
            elif match and rec.read_event_id not in self.records:
                self.records[rec.read_event_id] = self.records.pop(
                    ev.event_id)
                rec.event_id = rec.read_event_id
                self.migration_notes.append(
                    f"election {ev.event_id} ({rec.election}) {note}; "
                    f"kept under {rec.read_event_id}, applied to neither")
                moved += 1
        return moved

    def _spelling_conflicts(self, uniq: List["CorporateAction"],
                            current: set) -> None:
        """The events of this run (`uniq`, their ids `current`) that two
        saved elections could apply to, making different choices: the
        record under the event's id, saved for another spelling of its
        symbol (its `read_event_id` not the event's: an export once spelled
        it in upper case), and one saved for the spelling the event is read
        in (`read_event_id` the event's; an entry saved before elections kept
        that id, by the class spelling its summary names, TJ-6293) under an
        id no event of this run has. Removing one security's exports and its ticker.map DISTINCT
        lines folds the other's spelling into the first's id: its merger
        was booked under the removed security's election, its own unused,
        with no note (backlog TJ-4622). Each such event is added to
        `migration_conflicts`, never guessed; two that make the same
        choice give the same books and apply."""
        for ev in uniq:
            rec = self.records.get(ev.event_id)
            if (rec is None or not ev.read_event_id
                    or rec.read_event_id == ev.read_event_id):
                continue
            own = [(eid, r) for eid, r in sorted(self.records.items())
                   if eid not in current
                   and (r.read_event_id == ev.read_event_id
                        or (not r.read_event_id and _summary_of_class(r.summary, ev)))]
            other = [(eid, r) for eid, r in own
                     if (r.election, r.hints or {})
                     != (rec.election, rec.hints or {})]
            if not other:
                continue

            def said(eid: str, r: ElectionRecord) -> str:
                hints = ", ".join(f"{k}={v}" for k, v in
                                  sorted((r.hints or {}).items()))
                return f"{eid} ({r.election}{'; ' + hints if hints else ''})"
            self.migration_conflicts.append((
                f"two saved elections could apply to {ev.event_id} "
                f"({ev.summary()}): {said(ev.event_id, rec)}, saved for "
                f"the event an export spelled "
                + (f"another way (read as {rec.read_event_id})"
                   if rec.read_event_id else "in upper case")
                + ", and " + " and ".join(said(e, r) for e, r in other)
                + f", saved for the spelling this export reads "
                f"({ev.read_event_id}) — not guessed",
                [f"A ticker.map line that kept two spellings apart is gone, "
                 f"or the exports of one of them: say which election is "
                 f"this event's with `tjs elections <account> --set "
                 f"{ev.event_id}=<election>` (the hints are in the "
                 f"elections file), then `tjs run`."]))

    def migration_aliases(self, events: List["CorporateAction"]
                          ) -> Dict[str, str]:
        """{saved id: current event id} for each record `migrate_legacy`
        would carry over to an event of `events`, worked out on a copy:
        this manifest is not changed. A run whose manifest is not
        rewritten (shared exports: --decisions-only) applies such a
        record under its old id; `tjs elections --redo/--reset --event`
        takes either id for it (backlog TJ-0848)."""
        recs = {eid: ElectionRecord(event_id=r.event_id, summary=r.summary,
                                    election=r.election, notes=r.notes,
                                    read_event_id=r.read_event_id,
                                    hints=dict(r.hints or {}))
                for eid, r in self.records.items()}
        saved_as = {id(r): eid for eid, r in recs.items()}
        twin = Manifest(recs)
        if not twin.migrate_legacy(events):
            return {}
        return {saved_as[id(r)]: eid for eid, r in twin.records.items()
                if saved_as[id(r)] != eid}

    def _pop_resymbolled(self, ev: "CorporateAction",
                         events: Optional[List["CorporateAction"]] = None,
                         current: Optional[set] = None
                         ) -> Optional[Tuple[str, str]]:
        """(record id, note) of a record whose id differs from `ev`'s only
        in the readable symbol roots, or None. The date prefix and the
        4-hex suffix (hashed from ISINs and ratio — or, in the pre-R1-301
        scheme, also the account name) are the event's identity; the
        roots are display only, and an extractor that learns a better
        ticker (a broker-internal parent code resolved to the traded
        symbol) changes them. Requires exactly one candidate record, no
        candidate that is the current id of an event of this run (that
        record is its own event's — A2-0557), and no other event of this
        run with the same date and suffix: ISIN-less events of one date
        and ratio share the suffix, and the record moved to whichever
        came first (A2-0064). The record is NOT removed here."""
        def _parts(e):
            if e.event_id.count('-') != 3:
                return '', set()
            date, _s, _t, suffix = e.event_id.split('-', 3)
            return date, {suffix,
                          e.account_salted_event_id().rsplit('-', 1)[-1]}
        date, suffixes = _parts(ev)
        if not date:
            return None
        current = current if current is not None else {ev.event_id}
        hits = [eid for eid in self.records
                if eid.count('-') == 3
                and eid.startswith(f"{date}-")
                and eid.rsplit('-', 1)[-1] in suffixes]
        if len(hits) != 1 or hits[0] in current:
            return None
        sfx = hits[0].rsplit('-', 1)[-1]
        rivals = [e for e in (events or [])
                  if e.event_id != ev.event_id
                  and _parts(e)[0] == date and sfx in _parts(e)[1]]
        if rivals:
            rec = self.records[hits[0]]
            named = [e for e in rivals + [ev]
                     if _summary_identifies(rec.summary, e)]
            if named != [ev]:
                return None
        old = '-'.join(hits[0].split('-')[1:3])
        new = '-'.join(ev.event_id.split('-')[1:3])
        return hits[0], (f"was saved when the event's symbols read "
                         f"{old} (now {new})")

    def get(self, event_id: str) -> Optional[ElectionRecord]:
        return self.records.get(event_id)

    def set(self, record: ElectionRecord) -> None:
        self.records[record.event_id] = record


# --- Country rules ---------------------------------------------------------


# Each rule entry: list of `(option_key, human_description)` tuples and an
# `apply(event, option_key, hints) -> List[dict]` function. `hints` is a
# pass-through dict for option-specific inputs (e.g. fractional-cash spot
# price); resolver tools can leave it empty for simple cases.
@dataclass
class RuleSpec:
    options: List[tuple]  # (key, description)
    apply: Callable[[CorporateAction, str, dict], List[dict]]
    # When set, the resolver applies this election WITHOUT prompting —
    # for event types with exactly one sane treatment (name changes).
    # A manifest record is still written (audit trail intact; `tjs
    # elections --redo` can override it like any other election).
    auto_default: Optional[str] = None


def _snap_qty_to_whole_shares(
    qty_received: float, total_fmv: float
) -> Tuple[float, float, float]:
    """Snap a corp-action's `qty_received` DOWN to the whole-share
    count and reduce its total FMV proportionally — mimicking the
    broker's "cash-in-lieu for fractional shares" treatment that real
    statements ship for mergers / spinoffs whose ratio doesn't divide
    cleanly into the user's source holding. (We floor, not round: the
    user keeps N whole shares and gets cash for the leftover fraction.)

    Without this, an ABG.TO 1-for-16 merger applied to a holding that
    isn't a multiple of 16 would leave a phantom 0.00XX ABH.US dust
    position in the inventory forever — the engine has no other path
    to nuke it (the user already DELETEs the broker's cash-in-lieu
    rows via `ticker.map`, but those rows are on the source side; the
    target-side residue persists).

    Per-share basis is preserved: `(whole / qty_abs) * total_fmv /
    whole == total_fmv / qty_abs`. The "missing" value
    (`frac * per_share_fmv`) is the implicit cash-in-lieu, which has
    no incremental gain/loss vs the merger date (cost basis == FMV).

    Returns `(whole_qty, adjusted_total_fmv, frac_qty)`. A caller
    sees `frac_qty == 0` when no snapping was needed. When the entire
    position is fractional (`whole_qty == 0`), the caller should
    typically skip emitting any BUY row — the user received only
    cash, not shares; the source disposition already captures it."""
    qty_abs = abs(qty_received)
    if qty_abs < 1e-9:
        return 0.0, total_fmv, 0.0
    # Treat a quantity within float-noise of a whole number as clean.
    # `qty_received` is computed (qty_disposed * ratio_new / ratio_old)
    # and rarely lands exactly on an integer, so guard BOTH sides of the
    # nearest whole — a bare `int()` floor would snap a 99.99999998 that
    # should be 100 down to 99 and emit a spurious 0.9999 cash-in-lieu.
    nearest = round(qty_abs)
    if abs(qty_abs - nearest) < 1e-6:
        return float(nearest), total_fmv, 0.0
    whole = float(int(qty_abs))
    frac = qty_abs - whole
    if whole == 0.0:
        # Entire position settles as cash-in-lieu.
        return 0.0, 0.0, frac
    return whole, (whole / qty_abs) * total_fmv, frac


# A fraction under this on whole shares, kept as delivered with no
# journal to say otherwise, is said (`_snap_received`): it is the size
# a broker's rounding residue is (IB's 100.0026 that a later journal
# moves as 100; TJ-5537).
_FRACTIONAL_DUST = 0.01
_SMALL_FRACTION_SAID = said_set()


def _snap_received(event: CorporateAction, qty_received: float,
                   total_fmv: float) -> Tuple[float, float, float]:
    """Broker-aware wrapper around _snap_qty_to_whole_shares: on a
    fractional-delivery broker (event.fractional_delivery) the delivered
    quantity is the holding, fraction and value included, whatever the
    fraction's size: a delivery that is all fraction (0.005 shares) was
    dropped with the child's acquisition and the parent's cost reduction
    (TJ-0841), and 100.005 delivered booked 100, the 0.005's cost lost
    and its later sale a short (TJ-5537). Only a cross-listing journal
    that moved fewer shares on from the delivered listing (`journal_qty`)
    tells IB's rounding residue: then the delivery is read as before, a
    fraction under _FRACTIONAL_DUST snapped as the cash in lieu. A
    fraction under it on whole shares with no such journal is kept and
    said once (the filed gain of the whole shares is the same either
    way: a residue the broker never delivered stays in the books, where
    `tjs sanity` shows it)."""
    if not getattr(event, 'fractional_delivery', False):
        return _snap_qty_to_whole_shares(qty_received, total_fmv)
    qty_abs = abs(qty_received)
    landed = float(getattr(event, 'journal_qty', 0.0) or 0.0)
    if 0.0 < landed < qty_abs - 1e-9:
        # A journal moved fewer shares on: as before TJ-5537, a fraction
        # under _FRACTIONAL_DUST on whole shares is the residue (snapped,
        # its value the cash in lieu), any other delivery is kept.
        whole = math.floor(qty_abs + 1e-9)
        if (qty_abs - whole >= _FRACTIONAL_DUST
                or (whole == 0 and qty_abs >= 1e-6)):
            return qty_received, total_fmv, 0.0
        return _snap_qty_to_whole_shares(qty_received, total_fmv)
    nearest = float(math.floor(qty_abs + 0.5))
    if abs(qty_abs - nearest) < 1e-6:
        return nearest, total_fmv, 0.0
    frac = qty_abs - math.floor(qty_abs)
    if qty_abs >= 1.0 and frac < _FRACTIONAL_DUST:
        _say_small_fraction(event, qty_abs, frac)
    return qty_received, total_fmv, 0.0


def _say_small_fraction(event: CorporateAction, qty: float,
                        frac: float) -> None:
    """The note for a fraction under _FRACTIONAL_DUST on whole shares kept
    as delivered, once per event (TJ-5537)."""
    key = (event.event_id, event.target_symbol)
    if key in _SMALL_FRACTION_SAID:
        return
    _SMALL_FRACTION_SAID.add(key)
    emit_line(f"note: corp-action {event.event_id}: {qty:.10g} "
              f"{event.target_symbol} kept as delivered, its fraction "
              f"{frac:.6g} included — the size of a broker's rounding "
              f"residue: if the broker holds {math.floor(qty):g}, `tjs "
              f"sanity` shows the {frac:.6g} more in the books.")


def _corp_cash(*parts) -> str:
    """The cash an event paid, for the row's `corp_cash` evidence
    ("<amount> <CUR>[ @<paid>]; ..."): cash in lieu of a fraction, boot.
    fx-cash reads it (re-audit A2-1014) — the description used to be the
    only sign of it, and only one emitter's wording matched. `@<paid>`:
    cash the broker paid on a later day than the row's own (a part is
    (amount, currency) or (amount, currency, paid)); the spelling is
    model/evidence's (`corp_cash`, `format_corp_cash`). An amount that is
    not finite is left out: its `.tt` token would not read back."""
    return _evidence.format_corp_cash(
        _evidence.corp_cash(a, c, rest[0] if rest else '')
        for a, c, *rest in parts
        if a and abs(float(a)) >= 0.005 and math.isfinite(float(a)) and c)


def dated_cil_parts(parts) -> List[Tuple[str, float, float]]:
    """[(day, fraction, cash)] summed by day, in date order; [] when the
    cash was all paid on one day (the event's `cash_in_lieu_date` says
    which): what `CorporateAction.cash_in_lieu_parts` holds."""
    days: Dict[str, List[float]] = {}
    for day, frac, cash in parts:
        tot = days.setdefault(day or '', [0.0, 0.0])
        tot[0] += frac or 0.0
        tot[1] += cash or 0.0
    if len(days) < 2:
        return []
    return [(day, f, c) for day, (f, c) in sorted(days.items())]


def _cil_sale_parts(event: CorporateAction, frac: float, cash: float
                    ) -> List[Tuple[str, float, float]]:
    """(day paid, fraction, cash) for each sale of the event's fraction
    paid in cash: one per day the cash was paid, never before the event
    (`cash_in_lieu_parts`), or the whole of it on `cash_in_lieu_date`.
    `frac` and `cash` are the totals the emitter sells; the parts add up
    to them exactly (the last takes what is left). A day's share of the
    fraction is its own fraction when every day states one, else its
    share of the cash (cash in lieu is paid at one price per share)."""
    first = max(event.date, getattr(event, 'cash_in_lieu_date', '') or '')
    days: Dict[str, List[float]] = {}
    for day, f, c in getattr(event, 'cash_in_lieu_parts', None) or ():
        tot = days.setdefault(max(event.date, day or ''), [0.0, 0.0])
        tot[0] += f
        tot[1] += c
    tot_f = sum(f for f, _c in days.values())
    tot_c = sum(c for _f, c in days.values())
    if len(days) < 2 or tot_c <= 0 or any(c <= 0 for _f, c in days.values()):
        return [(first, frac, cash)]
    sized = all(f > 1e-9 for f, _c in days.values())
    out: List[Tuple[str, float, float]] = []
    left_f, left_c = frac, cash
    for i, (day, (f, c)) in enumerate(sorted(days.items())):
        if i == len(days) - 1:
            out.append((day, left_f, left_c))
            break
        part_c = c if abs(cash - tot_c) < 1e-9 else cash * c / tot_c
        if sized:
            part_f = f if abs(frac - tot_f) < 1e-9 else frac * f / tot_f
        else:
            part_f = frac * c / tot_c
        out.append((day, part_f, part_c))
        left_f, left_c = left_f - part_f, left_c - part_c
    return out


def _fraction_cash(event: CorporateAction, cil_amt: float, cil_cur: str,
                   frac_qty: float, frac_value: float, frac_cur: str
                   ) -> List[Tuple[float, str, str]]:
    """The (amount, currency, paid) parts of the cash for the fractional
    entitlement: the broker's own cash in lieu when it reported one, with
    the later day it paid it (the rows carrying this cash stay on the
    event's date, and the cash ledger counted it before it came: TJ-1063,
    TJ-1106) — one part per day when it was paid on more than one
    (TJ-5057) — else the snapped fraction's value (the implicit cash in
    lieu, see _snap_qty_to_whole_shares)."""
    if cil_amt and cil_amt > 0:
        return [(c, cil_cur, paid if paid > event.date else '')
                for paid, _f, c in _cil_sale_parts(event, 0.0, cil_amt)]
    if frac_qty > 0 and frac_value > 0:
        return [(frac_value, frac_cur, '')]
    return []


# Reserved key resolve_event puts on the (copied) hints dict: a currency
# converter `fx(amount, from_cur, to_cur, date) -> Optional[float]` built
# from the project's rates file. Never persisted in the manifest.
FX_HINT = '__fx__'
# Reserved key resolve_event sets when the account's .tt files sell a
# spin-off's fraction by hand (_tt_fraction_sale): the taxable booking
# then leaves the fraction to that sale, as before TJ-0948.
HAND_FRACTION_HINT = '__hand_fraction__'


def _convert(hints: dict, amount: float, from_cur: str, to_cur: str,
             date: str) -> Optional[float]:
    """`amount` in `from_cur` expressed in `to_cur` at the `date` rate,
    or None when no converter / rate is available."""
    from_cur, to_cur = (from_cur or '').upper(), (to_cur or '').upper()
    if not amount or not from_cur or not to_cur or from_cur == to_cur:
        return amount
    fx = (hints or {}).get(FX_HINT)
    if fx is None:
        return None
    try:
        return fx(amount, from_cur, to_cur, date)
    except Exception:
        return None


def _consideration(event: CorporateAction, hints: dict
                   ) -> Tuple[float, str, str]:
    """(value, currency, source) of the NEW SHARES received in an
    exchange — the one fair value both legs use (s.69 / the general
    rule: the old shares' proceeds are the FMV of what was received,
    and that same FMV is the new shares' cost). Preference: the broker's
    IN-leg value (what was received), the user's fmv_per_share hint,
    then the broker's OUT-leg value less any cash-in-lieu."""
    hint_ps = float((hints or {}).get('fmv_per_share') or 0.0)
    if event.target_fmv > 0:
        return (event.target_fmv,
                event.target_fmv_currency or event.target_currency
                or event.currency, 'broker in-leg value')
    if hint_ps > 0:
        return (hint_ps * event.qty_received,
                event.target_currency or event.currency,
                'fmv_per_share hint')
    if event.fmv > 0:
        cil = float(getattr(event, 'cash_in_lieu', 0.0) or 0.0)
        if cil:
            cil = _convert(hints, cil, event.cash_in_lieu_currency
                           or event.target_currency or event.currency,
                           event.currency, event.date) or 0.0
        return (max(event.fmv - cil, 0.0), event.currency,
                'broker out-leg value')
    return (0.0, event.target_currency or event.currency, 'none')


def _emit_taxable_exchange(event: CorporateAction, hints: dict,
                           *, description_base: str) -> List[dict]:
    """Country-neutral taxable exchange: sell source at FMV, buy target at
    FMV. Realizes a capital gain/loss against the source's existing pool.
    Canada wraps this as the no-election merger default; the US wraps it
    as the fully-taxable §1001 exchange — only the description differs.

    ONE valuation (see `_consideration`): proceeds of the old shares =
    value of the new shares + cash-in-lieu; cost of the new shares =
    that same value. The broker's OUT-leg and IN-leg values used to feed
    the two legs separately, leaving their difference as a permanent
    phantom gain or loss; and a hint-based figure was booked as SOURCE-
    currency proceeds and TARGET-currency cost at once. Each leg is
    expressed in its own listing's currency, converted at the event-date
    rate (the project's rates file) — so both legs carry the same
    base-currency amount. When no rate is available the leg is booked
    in the consideration's currency instead (the conversion stage values
    it; a native-currency view of that pool is then mixed) with a
    warning.
    """
    value, value_cur, _src = _consideration(event, hints)
    cil_amt = float(event.cash_in_lieu or 0.0)
    cil_cur = (event.cash_in_lieu_currency or event.target_currency
               or event.currency)
    src_cur = event.currency
    target_currency = event.target_currency or event.currency

    def _in(amount, from_cur, to_cur, what):
        """(amount, currency) for a row wanting `to_cur`."""
        conv = _convert(hints, amount, from_cur, to_cur, event.date)
        if conv is None:
            emit_line(f"warning: {what} of the {event.source_symbol}→"
                      f"{event.target_symbol} exchange on {event.date}: no "
                      f"{from_cur}->{to_cur} rate available, so the row is "
                      f"booked in {from_cur} (the conversion stage values "
                      f"it at that date's rate).")
            return amount, from_cur
        return conv, to_cur

    # Keyed on the SHARE consideration: cash-in-lieu of a fraction is
    # not a value for the whole exchange, and gating on it let the
    # documented "0 to defer" book a near-full-ACB fake loss silently
    # whenever RBC paid cash in lieu (audits S020-06, S074-00).
    if value <= 0:
        # Name the real cause: a saved fmv_per_share of 0 is not "no
        # hint given" (A2-0974); the remedy is the run-level line's.
        why = ("the saved election values the new shares at 0 "
               "(fmv_per_share=0)" if 'fmv_per_share' in (hints or {})
               else "the broker booked $0 and no fmv_per_share hint was "
                    "given")
        emit_line(f"warning: taxable merger {event.source_symbol}→"
            f"{event.target_symbol} on {event.date} has NO fair market "
            f"value for the new shares ({why}) — emitting zero-valued "
            f"rows: the SELL realizes a fake loss (proceeds are only the "
            f"cash-in-lieu, if any) and the BUY enters at $0 basis. Set "
            f"its value: tjs elections {event.account} --set "
            f"{event.event_id}=<election> --hint fmv_per_share=<value>")

    # Proceeds in the source listing's currency: shares + cash-in-lieu.
    proceeds, proceeds_cur = _in(value, value_cur, src_cur,
                                 'the proceeds')
    if cil_amt:
        if proceeds_cur == src_cur:
            c, c_cur = _in(cil_amt, cil_cur, src_cur, 'the cash-in-lieu')
        else:
            c, c_cur = _in(cil_amt, cil_cur, proceeds_cur,
                           'the cash-in-lieu')
        if c_cur == proceeds_cur:
            proceeds += c
        else:                     # cannot sum across currencies: keep loud
            emit_line(f"warning: cash-in-lieu {cil_amt:g} {cil_cur} of "
                      f"{event.source_symbol} on {event.date} could not be "
                      f"added to the proceeds (no rate) — add it by hand.")
    cost, cost_cur = _in(value, value_cur, target_currency,
                         'the new shares\' cost')

    price_disposed = proceeds / event.qty_disposed if event.qty_disposed else 0.0

    # Snap fractional residue to broker-style cash-in-lieu (see helper).
    whole_qty, fmv_acquired, frac_qty = _snap_received(event,
        event.qty_received, cost,
    )
    price_acquired = fmv_acquired / whole_qty if whole_qty else 0.0
    # Cash the brokerage parser books itself (Questrade): the fraction is
    # received at the cash and sold for it, that sale in place of the
    # parser's pair (`drop_broker_cil_pairs`), which would take a part of the
    # new shares' cost at a fraction bought for 0 (TJ-6644). Not with no value
    # for the shares: the cash would hide it from `zero_value_merger_rows`.
    sold = event.fraction_in_lieu if event.cil_broker_booked and cil_amt and value > 0 else 0.0
    if sold:
        c, c_cur = _in(cil_amt, cil_cur, cost_cur, "the fraction's cost")
        whole_qty += sold
        fmv_acquired += c if c_cur == cost_cur else 0.0
        price_acquired = fmv_acquired / whole_qty
    description = description_base
    if frac_qty > 0:
        description += f"; cash-in-lieu for {frac_qty:.6g} fractional share(s)"

    rows = [
        {
            'action': 'BUYSELL',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': event.source_symbol,
            'quantity': -abs(event.qty_disposed),
            'currency': proceeds_cur,
            'price': price_disposed,
            'net_amount': proceeds,
            'fee': 0.0,
            'account': event.account,
            'description': description,
        },
    ]
    # The cash the holder received (fx-cash, A2-1014): the broker's
    # cash in lieu (folded into the proceeds above), else the snapped
    # fraction's value.
    _cash = _corp_cash(*_fraction_cash(event, cil_amt, cil_cur, frac_qty,
                                       cost - fmv_acquired, cost_cur))
    if _cash and not sold:
        rows[0]['corp_cash'] = _cash
    # Emit the target BUY only when at least one whole share was
    # received. A 100%-fractional merger (rare: tiny source holding
    # below the ratio's reciprocal) settles entirely as cash; the
    # source SELL already captures the disposition.
    if whole_qty > 0:
        rows.append({
            'action': 'BUYSELL',
            'date': event.date,
            # Offset by one second so the buy sorts after the sell (the
            # sort stage tie-breaks on time; if they collide the gain
            # engine could match the new lot against itself).
            'time': _bump_time(event.time, 1),
            'date_settle': event.date,
            'symbol': event.target_symbol,
            'quantity': whole_qty,
            'currency': cost_cur,
            'price': price_acquired,
            'net_amount': fmv_acquired,
            'fee': 0.0,
            'account': event.account,
            'description': description,
        })
    if sold:
        rows += _fraction_sales(event, sold, cil_amt, cil_cur, same_day_bump=2,
                                description=lambda part: (
                                    f"{description_base}: cash in lieu of {part:.6g} "
                                    f"fractional share(s)"))
    return rows


def _canada_merger_taxable(event: CorporateAction, option: str, hints: dict) -> List[dict]:
    """Canada wrapper: no-election merger default (sell at FMV, buy at FMV)."""
    return _emit_taxable_exchange(
        event, hints,
        description_base=(
            f"Merger {event.source_symbol}→{event.target_symbol} "
            f"(taxable disposition; gain reported — no s. 85.1 rollover)"
        ),
    )


# The hint of a merger's ratio, asked where the export's cannot size the
# fraction paid in cash (`merger_ratio_needed`; TJ-6483).
RATIO_HINT = 'new_per_old'


def _merger_fraction(event: CorporateAction, hints: Optional[dict] = None
                     ) -> float:
    """The fraction of a new share a merger's cash in lieu paid for: what
    the ratio gives over the shares delivered (the election's
    `new_per_old`, else the export's), or the one the cash-in-lieu rows
    state where the export states no ratio."""
    ratio = float((hints or {}).get(RATIO_HINT) or 0.0)
    if event.cil_broker_booked or not ratio and not event.ratio_stated:
        # (the sale of cash the parser books too takes that booking's place,
        # so it is of the same fraction: `drop_broker_cil_pairs`, TJ-6644)
        return event.fraction_in_lieu or 0.0
    return event.qty_disposed * (ratio or event.ratio) - event.qty_received


def merger_ratio_needed(event: CorporateAction) -> bool:
    """Whether a merger that carries the cost needs its ratio from the
    person (`new_per_old`): cash was paid for a fraction the export does
    not size, or its ratio leaves one share or more undelivered to a
    holding, which is no fraction. A missing ratio read as 1 for 1 sold 60
    of 100 new shares for the cash of half a one (TJ-6483)."""
    if event.action_type != 'merger' or (event.cash_in_lieu or 0) < 0.005:
        return False
    frac = _merger_fraction(event)
    if not event.ratio_stated and frac <= 1e-6:
        return True
    return frac >= event.holdings - 1e-9


def _refuse_merger_ratio(event: CorporateAction, hints: Optional[dict],
                         election: str) -> None:
    """ValueError, naming the line to write, where the election's or the
    export's ratio does not size the fraction paid in cash."""
    given = float((hints or {}).get(RATIO_HINT) or 0.0)
    frac = _merger_fraction(event, hints)
    if (event.action_type != 'merger' or (event.cash_in_lieu or 0) < 0.005
            or (1e-6 < frac < event.holdings - 1e-9 if given
                else not merger_ratio_needed(event))):
        return
    got = (f"{event.qty_disposed:g} {event.source_symbol} became "
           f"{event.qty_received:g} {event.target_symbol} and "
           f"{M.shown(event.cash_in_lieu, 2):,.2f} "
           f"{event.cash_in_lieu_currency or ''} in cash for a fraction")
    if given or event.ratio_stated:
        ratio = given or event.ratio
        why = (f"{'its new_per_old of' if given else 'the stated ratio of'} "
               f"{ratio:.10g} gives {event.qty_disposed * ratio:.10g} new "
               f"shares, {frac:.6g} more than delivered: not a fraction")
    else:
        why = "the export states neither the ratio nor the fraction's size"
    raise ValueError(
        f"merger {event.event_id} on {event.date}: {got}, but {why}. Save "
        f"the ratio of the merger's terms (new shares per old share): tjs "
        f"elections {event.account} --set {event.event_id}={election} "
        f"--hint {RATIO_HINT}=<ratio>")


def _emit_basis_carryover_rename(event: CorporateAction, hints: dict,
                                 *, statute_note: str,
                                 cil_note: str) -> List[dict]:
    """Country-neutral basis-carryover rename: target inherits source's
    cost basis, modeled as a SPLIT — the engine renames the pool and
    preserves total cost while scaling the share count (which also
    preserves lot acquisition dates, so US holding-period tacking falls
    out for free). Canada wraps this as the s. 85.1(5) rollover; the US
    as the §368(a) tax-free reorganization.

    Share count: we scale by the EMPIRICAL `qty_received / qty_disposed`
    rather than the nominal `ratio_new/ratio_old`. When a broker snaps a
    fractional entitlement to whole shares plus cash-in-lieu (a broker delivers
    12 whole ABD for a 1.05-for-1 merger on 12 ABC, not 12.6), the
    nominal ratio would leave a phantom 0.6-share dust position the
    engine can never clear. The empirical factor lands the pool on exactly
    the shares the broker delivered.

    Cash-in-lieu: when the broker DID report cash for the fractional
    (`event.cash_in_lieu`), we instead scale by the nominal ratio so the
    fractional share exists transiently, then dispose it at the cash-in-
    lieu proceeds — a small boot gain, with the remaining whole-share
    basis apportioned by the ACB engine. Both legs share the merger date
    so the position nets to the broker's whole-share count.

    The fraction is `_merger_fraction`'s, never the gap a missing or a
    wrong ratio leaves (`_refuse_merger_ratio`, TJ-6483).
    """
    disposed = event.qty_disposed
    given = float((hints or {}).get(RATIO_HINT) or 0.0)
    frac = _merger_fraction(event, hints)
    cash_in_lieu = event.cash_in_lieu
    settle_frac = cash_in_lieu > 0 and frac > 1e-6

    if settle_frac:
        # Keep the fractional so the cash-in-lieu SELL can retire it.
        split_qty = (given or event.ratio
                     if (given or event.ratio_stated) and not event.cil_broker_booked
                     else (event.qty_received + frac) / disposed)
        if not given and not event.ratio_stated:
            emit_line(f"note: merger {event.source_symbol}→"
                      f"{event.target_symbol} on {event.date}: the export "
                      f"states no ratio; the {frac:.6g} share(s) its "
                      f"cash-in-lieu row states are the fraction "
                      f"({disposed:g} old for {event.qty_received + frac:g} "
                      f"new).")
    elif disposed:
        # Land on the broker's actual delivered share count (kills dust).
        split_qty = event.qty_received / disposed
    else:
        split_qty = event.ratio

    rows = [
        {
            'action': 'SPLIT',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': event.source_symbol,
            'symbol_new': event.target_symbol,
            'quantity': split_qty,
            'currency': event.currency,
            'account': event.account,
            'description': (
                f"Merger {event.source_symbol}→{event.target_symbol} "
                f"({statute_note}; {event.qty_received:.6g} shares "
                f"received per {disposed:.6g} disposed)"
            ),
        }
    ]
    if settle_frac:
        cil_currency = (event.cash_in_lieu_currency
                        or event.target_currency or event.currency)
        # Sold for the cash on the day the broker paid it (an RBC CIL
        # row dated after the exchange): dated on the exchange, the
        # cash ledger counted cash not yet received (TJ-0866). One sale
        # per day it was paid on (TJ-5057).
        for paid, part, cash in _cil_sale_parts(event, frac, cash_in_lieu):
            rows.append({
                'action': 'BUYSELL',
                'date': paid,
                # After the SPLIT so the fractional lot exists to sell
                # against.
                'time': (_bump_time(event.time, 1) if paid == event.date
                         else event.time),
                'date_settle': paid,
                'symbol': event.target_symbol,
                'quantity': -part,
                'currency': cil_currency,
                'price': cash / part,
                'net_amount': cash,
                'fee': 0.0,
                'corp_cash': _corp_cash((cash, cil_currency)),
                **({'type': CIL_TAKEOVER_TYPE} if event.cil_broker_booked else {}),
                'account': event.account,
                'description': (
                    f"Merger {event.source_symbol}→{event.target_symbol}: "
                    f"cash-in-lieu for {part:.6g} fractional share(s) "
                    f"({cil_note})"
                ),
            })
    return rows


def _canada_merger_rollover(event: CorporateAction, option: str, hints: dict) -> List[dict]:
    """Canada wrapper: the s. 85.1 share-for-share rollover (s. 85.1(1)
    Canadian purchaser, s. 85.1(5) foreign-for-foreign). Automatic when
    it applies — no election is filed; the vendor opts out by reporting
    the gain. The key keeps its historical name for saved manifests."""
    return _emit_basis_carryover_rename(
        event, hints,
        statute_note="s. 85.1 rollover (automatic; no gain reported)",
        cil_note="s. 85.1 rollover",
    )


# The latest clock time an event may carry: its emitters add one second
# to it (a merger's spin-off leg is itself one second after the merger,
# so a merger source time is held to one second earlier still).
_LATEST_EVENT_TIME = '23:59:58'


def _clamp_time(t: str, latest: str) -> str:
    """`t` as HH:MM:SS, no later than `latest`; a blank time is the
    start of the day. An unparseable time is returned unchanged."""
    if not (t or '').strip():
        return '00:00:00'
    try:
        h, m, sec = (int(x) for x in t.split(':'))
    except (ValueError, AttributeError):
        return t
    norm = f"{h:02d}:{m:02d}:{sec:02d}"
    return min(norm, latest)


def _bump_time(t: str, secs: int) -> str:
    """Add `secs` seconds to an HH:MM:SS string with wraparound clamping
    at 23:59:59. We only need 1-second bumps for sort tie-breaking, so
    over-engineering minute/hour overflow isn't worth it here."""
    try:
        h, m, s = (int(x) for x in t.split(':'))
    except (ValueError, AttributeError):
        return t
    total = h * 3600 + m * 60 + s + secs
    if total >= 86400:
        return "23:59:59"
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


CANADA_MERGER = RuleSpec(
    options=[
        (
            'taxable_disposition',
            "Report the merger as a sale: realizes your capital gain/loss "
            "on the old shares THIS year; the new shares start at FMV "
            "cost. Required when s. 85.1 does not apply — e.g. a Canadian "
            "company acquired by a FOREIGN purchaser for its shares, or "
            "consideration other than the purchaser's shares beyond a "
            "fractional-share payout. Where s. 85.1 does apply, reporting "
            "the gain (or loss) in your return is how you opt out of the "
            "rollover.",
        ),
        (
            'rollover_s_85_1_5',
            "Defer the gain (s. 85.1 share-for-share exchange): the new "
            "shares inherit your old cost basis, so no gain this year — "
            "you pay when you sell them. The rollover is AUTOMATIC when "
            "it applies — there is no election form; you simply do not "
            "report a gain for the exchange. It applies to a Canadian "
            "purchaser issuing its own shares (s. 85.1(1)) or to one "
            "foreign corporation's shares exchanged for another foreign "
            "corporation's shares (s. 85.1(5)); NOT to a Canadian target "
            "acquired by a foreign purchaser, and not when you received "
            "other consideration beyond a fractional-share payout.",
        ),
    ],
    apply=lambda ev, opt, hints: (
        _canada_merger_rollover(ev, opt, hints)
        if opt == 'rollover_s_85_1_5'
        else _canada_merger_taxable(ev, opt, hints)
    ),
)


def _emit_boot_exchange(event: CorporateAction, hints: dict) -> List[dict]:
    """§368(a) reorganization with cash boot (§356(a)(1)), computed PER
    BLOCK by the US engine (Reg. §1.356-1(b), Rev. Rul. 68-23): each lot
    of old shares realizes its share of (new shares' value + boot) less
    its basis and recognizes min(realized, its share of the boot), never
    a loss (§356(c)); its new shares' basis is basis − boot share +
    recognized (§358(a)) and their holding period tacks (§1223(1)).

    Two typed rows (`reorg_356`, joined by corp_event_id) carry what the
    engine needs, each leg in its own listing's currency:
        SELL source: net_amount = amount realized (new shares' value +
                     boot), gross_amount = the boot
        BUY  target: net_amount = the value of the whole new shares
    The engine computes each block from ITS OWN lots, so no pre-merger
    basis hint is needed (`source_basis_total` from older manifests is
    accepted and ignored). Fractional shares snap to whole like the
    taxable path: the dropped fraction's share of the new basis is not
    carried (cash in lieu is entered as its own sale)."""
    boot = float((hints or {}).get('cash_boot') or 0.0)
    tgt_cur = (event.target_currency or event.currency or 'USD').upper()
    src_cur = (event.currency or 'USD').upper()
    tgt_fmv = event.target_fmv
    fmv_cur = (event.target_fmv_currency or tgt_cur).upper()
    hint_ps = float((hints or {}).get('fmv_per_share') or 0.0)
    if tgt_fmv <= 0 and hint_ps > 0:
        tgt_fmv = hint_ps * event.qty_received
        fmv_cur = tgt_cur
    # The cash as paid, before the USD arithmetic (fx-cash, A2-1014).
    _boot_paid, _fmv_paid, _fmv_paid_cur = boot, tgt_fmv, fmv_cur
    # One currency for the §356 arithmetic: US dollars. The boot and the
    # new shares' value are in the target listing's currency, the basis
    # in USD (what a US project's `tjs list` shows); each leg is
    # then booked in its own listing's currency at the event-date rate.
    # The hints used to be added unconverted across currencies (A2-0216).
    usd_boot = _convert(hints, boot, tgt_cur, 'USD', event.date)
    usd_fmv = _convert(hints, tgt_fmv, fmv_cur, 'USD', event.date)
    in_usd = usd_boot is not None and usd_fmv is not None
    if in_usd:
        boot, tgt_fmv = usd_boot, usd_fmv
    elif 'USD' not in {tgt_cur, src_cur} or len({tgt_cur, src_cur,
                                                    fmv_cur}) > 1:
        emit_line(f"warning: boot merger {event.source_symbol}→"
                  f"{event.target_symbol} on {event.date}: no exchange rate "
                  f"for its currencies ({src_cur}/{tgt_cur}) — the cash and "
                  f"the new shares' value are combined as entered; check the "
                  f"recognized gain.")

    if boot <= 0:
        emit_line(f"warning: boot merger {event.source_symbol}→"
            f"{event.target_symbol} on {event.date} has cash_boot=0 — "
            f"elect reorg_368 for an all-stock reorganization (`tjs "
            f"elections --redo`).")
    if tgt_fmv <= 0 and event.qty_received > 0:
        # Without the new shares' value the realized gain is understated
        # (boot - basis), so the §356 gain is capped too low and the
        # §358 basis understated by the same amount (audit S073-22).
        emit_line(f"warning: boot merger {event.source_symbol}→"
            f"{event.target_symbol} on {event.date} has no value for the "
            f"new shares (fmv_per_share=0 and none reported) — the "
            f"realized gain counts only the cash, so the recognized gain "
            f"and the new basis are understated. Re-run `tjs elections "
            f"--redo` with the FMV per new share.")

    tgt_fmv = max(tgt_fmv, 0.0)
    realized_amount = tgt_fmv + boot
    whole_qty, whole_fmv, frac_qty = _snap_received(
        event, event.qty_received, tgt_fmv)
    description = (
        f"Merger {event.source_symbol}→{event.target_symbol} "
        f"(§368(a) reorg with §356 cash boot {M.units(boot, 2):.2f}; gain recognized "
        f"per lot, never a loss; §358 basis and holding period carried)"
    )
    if frac_qty > 0:
        description += f"; cash-in-lieu for {frac_qty:.6g} fractional share(s)"

    sell_cur, buy_cur = src_cur, tgt_cur
    s_amount, s_boot, b_value = realized_amount, boot, whole_fmv
    if in_usd:
        p = _convert(hints, realized_amount, 'USD', src_cur, event.date)
        pb = _convert(hints, boot, 'USD', src_cur, event.date)
        b = _convert(hints, whole_fmv, 'USD', tgt_cur, event.date)
        if p is not None and pb is not None and b is not None:
            s_amount, s_boot, b_value = p, pb, b
        else:                     # keep both legs in USD, said loudly
            sell_cur = buy_cur = 'USD'
            emit_line(f"warning: boot merger {event.source_symbol}→"
                      f"{event.target_symbol} on {event.date}: no USD rate "
                      f"for its listings — both legs are booked in USD.")
    rows = [{
        'action': 'BUYSELL',
        'date': event.date, 'time': event.time, 'date_settle': event.date,
        'symbol': event.source_symbol,
        'quantity': -abs(event.qty_disposed),
        'currency': sell_cur,
        'price': (s_amount / event.qty_disposed) if event.qty_disposed
        else 0.0,
        'net_amount': s_amount,
        'gross_amount': s_boot,
        'fee': 0.0,
        'account': event.account,
        'type': 'reorg_356',
        'description': description + ' (amount realized: new shares\' '
                                     'value + boot; gross_amount = boot)',
    }]
    _frac_cash = _fraction_cash(
        event, float(getattr(event, 'cash_in_lieu', 0.0) or 0.0),
        event.cash_in_lieu_currency or tgt_cur, frac_qty,
        (frac_qty * _fmv_paid / event.qty_received
         if event.qty_received and _fmv_paid > 0 else 0.0), _fmv_paid_cur)
    _cash = _corp_cash((_boot_paid, tgt_cur), *_frac_cash)
    if _cash:
        rows[0]['corp_cash'] = _cash
    if whole_qty > 0:
        rows.append({
            'action': 'BUYSELL',
            'date': event.date,
            'time': _bump_time(event.time, 1),
            'date_settle': event.date,
            'symbol': event.target_symbol,
            'quantity': whole_qty,
            'currency': buy_cur,
            'price': b_value / whole_qty,
            'net_amount': b_value,
            'fee': 0.0,
            'account': event.account,
            'type': 'reorg_356',
            'description': description + ' (value of the new shares; '
                                         'their basis is carried per lot)',
        })
    return rows


USA_MERGER = RuleSpec(
    options=[
        (
            'taxable_exchange',
            "Fully taxable exchange (§1001): old shares sold at FMV, new "
            "shares acquired at FMV. Only when the merger does NOT qualify "
            "as a §368(a) reorganization (the company's Form 8937 says "
            "which). A qualifying reorganization is tax-free by law "
            "(§354), not by choice: picking this for one books a gain or "
            "loss the Code does not recognize.",
        ),
        (
            'reorg_368',
            "§368(a) tax-free reorganization (all-stock): no gain "
            "recognized; basis carries to the new shares (§358) and the "
            "holding period tacks (§1223(1)). "
            + _US_SIGNIFICANT_HOLDER.format(reg="1.368-3"),
        ),
        (
            'reorg_368_boot',
            "§368(a) reorganization with CASH BOOT (§356): per lot of old "
            "shares, gain recognized to the lesser of its realized gain or "
            "its share of the cash; losses are NOT recognized. New basis "
            "= old basis − boot + gain recognized (§358(a)), and the "
            "holding period carries over (§1223(1)). You supply the boot "
            "and the new shares' value. "
            + _US_SIGNIFICANT_HOLDER.format(reg="1.368-3"),
        ),
    ],
    apply=lambda ev, opt, hints: (
        _emit_basis_carryover_rename(
            ev, hints,
            statute_note="§368(a) reorg; §358 basis carryover, "
                         "§1223(1) holding period tacks",
            cil_note="§368(a) reorg")
        if opt == 'reorg_368'
        else _emit_boot_exchange(ev, hints)
        if opt == 'reorg_368_boot'
        else _emit_taxable_exchange(
            ev, hints,
            description_base=(
                f"Merger {ev.source_symbol}→{ev.target_symbol} "
                f"(taxable §1001 exchange; election={opt})"
            ))
    ),
)


USA_SPINOFF = RuleSpec(
    options=[
        (
            'taxable_distribution_301',
            "§301 distribution: the spun-off shares are taxable income at "
            "FMV on receipt (a dividend to the extent of earnings & "
            "profits — see your 1099-DIV); cost basis of the new position "
            "= FMV. You supply the per-share FMV. Only when the spin-off "
            "does NOT qualify under §355 (the company's Form 8937 says "
            "which).",
        ),
        (
            'tax_free_355',
            "§355 tax-free spinoff (applies by law when the spin-off "
            "qualifies): no current income; basis is allocated between "
            "parent and spin-co in proportion to relative FMV "
            "(§358(b)-(c)) — the company's Form 8937 publishes the "
            "allocation. You supply the dollar basis moved to the "
            "spin-co. "
            + _US_SIGNIFICANT_HOLDER.format(reg="1.355-5"),
        ),
    ],
    apply=lambda ev, opt, hints: (
        _us_spinoff_tax_free_355(ev, hints)
        if opt == 'tax_free_355'
        else _emit_distribution(
            ev, hints,
            description_base=(
                f"Spinoff {ev.source_symbol}→{ev.target_symbol} "
                f"(§301 taxable distribution at FMV; election={opt})"
            ))
    ),
)


def spinoff_broker_value(event: CorporateAction) -> Tuple[float, str]:
    """(total value, currency) the broker reported for the spun-off
    shares (IB's Value), or (0, '') when it reported none (RBC and
    Questrade book spin-offs at $0)."""
    if (event.target_fmv or 0) > 0:
        return (event.target_fmv, event.target_fmv_currency
                or event.target_currency or event.currency)
    if (event.fmv or 0) > 0:
        return event.fmv, event.currency
    return 0.0, ''


def _parent_is_broker_code(event: CorporateAction) -> bool:
    """The event's parent is named only by a broker-internal code: the
    extractor could not resolve a ticker (source_symbol=parent code, and
    the code is also its source_isin), so the name says neither a listing
    nor a country. A real ISIN does say the country; a mapped or traded
    parent differs from the code."""
    code = event.source_symbol or ''
    return (bool(code) and code == (event.source_isin or '')
            and '.' not in code
            and not re.fullmatch(r'[A-Z]{2}[A-Z0-9]{9}[0-9]', code))


def _emit_distribution(event: CorporateAction, hints: dict,
                       *, description_base: str) -> List[dict]:
    """Country-neutral taxable distribution: the received shares are
    income at FMV on the receipt date, and the new position's cost basis
    is that FMV. Canada wraps this as the deemed-dividend spinoff
    default; the US as a §301 distribution.

    The value: the user's `fmv_per_share` hint when it is positive,
    else the broker's own value for the new shares (IB reports one —
    it used to be ignored), else 0. A zero-valued taxable spin-off is
    booked so the pipeline runs, and `tjs run` warns about it on
    every run until a value is supplied."""
    fmv_per_share = float(hints.get('fmv_per_share') or 0.0)
    currency = event.currency
    if fmv_per_share > 0:
        total_fmv = fmv_per_share * event.qty_received
    else:
        total_fmv, bcur = spinoff_broker_value(event)
        if total_fmv > 0 and bcur and bcur != currency:
            conv = _convert(hints, total_fmv, bcur, currency, event.date)
            if conv is None:
                currency = bcur           # book in the value's currency
            else:
                total_fmv = conv
        fmv_per_share = (total_fmv / event.qty_received
                         if event.qty_received else 0.0)
    # Snap fractional residue to broker-style cash-in-lieu. The
    # DIVIDEND row keeps the full pre-snap income (the user owes tax
    # on what was actually distributed, including the fractional);
    # only the BUY's qty and cost basis snap to whole shares.
    whole_qty, adjusted_fmv, frac_qty = _snap_received(event,
        event.qty_received, total_fmv,
    )
    # A fraction the broker paid in cash on a row of its own (Questrade,
    # RBC: `fraction_in_lieu`, `cash_in_lieu`) is part of the
    # distribution: it is income at the same value as the whole shares,
    # received with them at that cost, and sold for the cash (TJ-0948;
    # the delivered quantity left it out: the income missed it and the
    # broker's $0 fraction diluted the new shares' cost).
    frac_paid = float(getattr(event, 'fraction_in_lieu', 0.0) or 0.0)
    frac_cash = float(getattr(event, 'cash_in_lieu', 0.0) or 0.0)
    sell_frac = (frac_paid > 1e-9 and frac_cash >= 0.005
                 and frac_qty <= 0 and fmv_per_share > 0
                 and not hints.get(HAND_FRACTION_HINT))
    frac_fmv = fmv_per_share * frac_paid if sell_frac else 0.0
    total_fmv += frac_fmv
    description = description_base
    if frac_qty > 0:
        description += f"; cash-in-lieu for {frac_qty:.6g} fractional share(s)"
    if sell_frac:
        description += (f"; {frac_paid:.6g} fractional share(s) paid in "
                        f"cash, sold below")
    if total_fmv <= 0:
        description += "; ZERO VALUE — no FMV given"
    # The fraction is paid in cash (fx-cash, A2-1014).
    _cash = '' if sell_frac else _corp_cash(*_fraction_cash(
        event, _cil_evidence(event),
        event.cash_in_lieu_currency or currency, frac_qty,
        total_fmv - adjusted_fmv, currency))
    # The dividend is paid by the distributing parent: its income is the
    # parent's (a foreign parent's dividend is foreign income however the
    # received shares are listed). Booked on the received shares, a
    # foreign parent's spin-off into a Canadian company read as a
    # Canadian eligible dividend and left the T1135 (TJ-0658). With no
    # parent named, the received shares are all there is to name; so too
    # when the parent is only a broker's internal code (a Questrade or
    # RBC SEC# code: no listing and no ISIN to read a country from, so
    # booked on it a Canadian dividend read as foreign, TJ-1025).
    payer = (event.source_symbol
             if event.source_symbol
             and event.source_symbol != '(unknown parent)'
             and not _parent_is_broker_code(event)
             else event.target_symbol)
    rows = [
        {
            'action': 'DIVIDEND',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': payer,
            'quantity': 0.0, 'currency': currency,
            'net_amount': total_fmv, 'gross_amount': total_fmv,
            'type': 'dividend', 'account': event.account,
            'description': description,
        },
    ]
    if payer == event.source_symbol and re.fullmatch(
            r'[A-Z]{2}[A-Z0-9]{9}[0-9]', event.source_isin or ''):
        # The payer's country from its ISIN, as an IB dividend row
        # carries it (income_dating.is_canadian_issuer).
        rows[0]['issuer_country'] = event.source_isin[:2]
    if _cash:
        rows[0]['corp_cash'] = _cash
    if whole_qty > 0 or sell_frac:
        rows.append({
            'action': 'BUYSELL',
            'date': event.date,
            # Offset by one second so the buy sorts after the dividend
            # and the FMV cost basis is in place before any later sale.
            'time': _bump_time(event.time, 1),
            'date_settle': event.date,
            'symbol': event.target_symbol,
            'quantity': whole_qty + frac_paid if sell_frac else whole_qty,
            'currency': currency,
            'price': fmv_per_share, 'net_amount': adjusted_fmv + frac_fmv,
            'fee': 0.0,
            'account': event.account, 'description': description,
        })
    if sell_frac:
        rows.extend(_fraction_sales(
            event, frac_paid, frac_cash,
            event.cash_in_lieu_currency or event.target_currency
            or currency, same_day_bump=2,
            description=lambda part: (
                f"{description_base}: cash in lieu of {part:.6g} "
                f"fractional share(s), sold for the cash at its value as "
                f"income")))
    return rows


def _fraction_sales(event: CorporateAction, frac: float, cash: float,
                    cash_cur: str, *, same_day_bump: int,
                    description) -> List[dict]:
    """The sale(s) of a spin-off's fraction paid in cash: one per day the
    cash was paid, never before the spin-off (`_cil_sale_parts`; two
    broker accounts paid on two days are two sales, each in its own
    year: backlog TJ-5057). `same_day_bump`: the seconds after the event
    a sale of its own day is timed, after the buy. When the brokerage
    parser books that cash itself (Questrade), each sale is marked to
    replace its pair (CIL_TAKEOVER_TYPE, drop_broker_cil_pairs)."""
    rows: List[dict] = []
    for paid, part, part_cash in _cil_sale_parts(event, frac, cash):
        sale = {
            'action': 'BUYSELL',
            'date': paid,
            'time': _bump_time(event.time,
                               same_day_bump if paid == event.date else 0),
            'date_settle': paid,
            'symbol': event.target_symbol,
            'quantity': -part, 'currency': cash_cur,
            'price': part_cash / part, 'net_amount': part_cash,
            'fee': 0.0,
            'corp_cash': _corp_cash((part_cash, cash_cur)),
            'account': event.account,
            'description': description(part),
        }
        if getattr(event, 'cil_broker_booked', False):
            sale['type'] = CIL_TAKEOVER_TYPE
        rows.append(sale)
    return rows


def zero_value_merger_rows(rows: List[dict]) -> List[dict]:
    """New-share BUY rows of taxable merger elections booked at $0 —
    the deferred-FMV state (with or without cash-in-lieu) `tjs run`
    keeps loud on every run, like a $0 spin-off."""
    return [r for r in rows
            if r.get('action') == 'BUYSELL'
            and float(r.get('quantity') or 0.0) > 0
            and r.get('corp_election') in ('taxable_disposition',
                                           'taxable_exchange')
            and abs(float(r.get('net_amount') or 0.0)) < 0.005]


# The basis-allocating spin-off elections and the hint each one takes.
ALLOCATED_BASIS_HINT = {'rollover_s_86_1': 'allocated_acb_cad',
                        'tax_free_355': 'allocated_acb'}


def zero_basis_rollover_rows(rows: List[dict]) -> List[dict]:
    """Spun-off share BUY rows of an s.86.1 / §355 election booked with
    $0 allocated basis: the parent keeps its whole cost and the gain
    moves to the spin-off's sale (audits S073-21, S074-04). `tjs
    run` keeps it loud on every run, like a $0 spin-off."""
    return [r for r in rows
            if r.get('action') == 'BUYSELL'
            and float(r.get('quantity') or 0.0) > 0
            and r.get('corp_election') in ALLOCATED_BASIS_HINT
            and abs(float(r.get('net_amount') or 0.0)) < 0.005]


def zero_value_spinoff_rows(rows: List[dict]) -> List[dict]:
    """DIVIDEND rows of taxable spin-off elections booked at $0 — the
    deferred-FMV state `tjs run` keeps loud on every run (a $0 the
    user declared is an Info instead: declares_zero_value)."""
    return [r for r in rows
            if r.get('action') == 'DIVIDEND'
            and r.get('corp_election') in FMV_SPINOFF_ELECTIONS
            and abs(float(r.get('net_amount') or 0.0)) < 0.005]


# The spin-off elections that book the new shares at their fair value
# (Canada's deemed dividend, the US §301 distribution).
FMV_SPINOFF_ELECTIONS = ('taxable_deemed_dividend',
                         'taxable_distribution_301')


def declares_zero_value(election: str, hints: Optional[dict]) -> bool:
    """Whether a saved election DECLARES the spun-off shares worth $0:
    an FMV spin-off election whose hints carry `fmv_per_share` written
    as 0 (`tjs elections --set ID=ELECTION --hint fmv_per_share=0`, or a
    0 confirmed at the prompt) — a warrant distributed at no value. That
    is the user's answer: the $0 cost is listed as an Info, never as a
    Warning, ATTENTION or pending. A $0 the broker booked with no value
    saved for it stays a Warning."""
    hints = hints or {}
    if election not in FMV_SPINOFF_ELECTIONS or 'fmv_per_share' not in hints:
        return False
    try:
        return abs(float(hints['fmv_per_share'])) < 1e-12
    except (TypeError, ValueError):
        return False


def declared_zero_value_ids(manifest_path: Path) -> set:
    """The event ids whose saved election in `manifest_path` declares a
    $0 value (declares_zero_value). An unreadable manifest declares
    nothing (the commands that read it name the problem)."""
    try:
        man = Manifest.load(Path(manifest_path))
    except (ManifestError, OSError, ValueError):
        return set()
    return {eid for eid, r in man.records.items()
            if declares_zero_value(r.election, r.hints)}


def declared_zero_value_events(root: Path) -> set:
    """{(account, event id)} of the project's elections that declare a
    $0 value: each account's elections file as `tjs elections` reads it
    (inputs/<account>/elections.json — a filed year's frozen
    manifest.json: project_layout.elections_file)."""
    from taxjson.lib import project_layout as _PL
    root = Path(root)
    found: Dict[str, Path] = {}
    try:
        for d in sorted(root.glob('inputs/*/')):
            p = _PL.elections_file(d, root)
            if p.is_file():
                found[d.name] = p
    except OSError:
        pass
    return {(acct, eid) for acct, p in found.items()
            for eid in declared_zero_value_ids(p)}


def declared_zero_value_text(account: str, symbol: str, date: str,
                             event_id: str) -> str:
    """The run's one Info line for a spin-off booked at the $0 value its
    election declares (declares_zero_value)."""
    return (f"{account}: spin-off {symbol} on {date} (event {event_id}) "
            f"is booked at the $0 value you declared (fmv_per_share=0): "
            f"no dividend income and a $0 cost for the new shares. To "
            f"change it: tjs elections {account} --redo --event "
            f"{event_id}")


def _canada_spinoff_deemed_dividend(event: CorporateAction, option: str, hints: dict) -> List[dict]:
    """Canada wrapper: default CRA treatment — foreign dividend at FMV."""
    return _emit_distribution(
        event, hints,
        description_base=(
            f"Spinoff {event.source_symbol}→{event.target_symbol} "
            f"(deemed dividend at FMV; election={option})"
        ),
    )


def _spinoff_cil_row(event: CorporateAction) -> bool:
    """Whether the event's cash in lieu is a spin-off's Questrade / RBC
    cash-in-lieu row (the extractors date it: `cash_in_lieu_date`)."""
    return (event.action_type == 'spinoff'
            and bool(getattr(event, 'cash_in_lieu_date', '')))


def _cil_evidence(event: CorporateAction) -> float:
    """The event's cash in lieu for a row's `corp_cash` evidence. A
    spin-off's cash-in-lieu row is read only by the s.86.1 sale of the
    fraction (CA-CORP-05): every other booking of the spin-off stays as
    it was, and resolve_event says the cash is not booked
    (warn_unsold_spinoff_cil)."""
    if _spinoff_cil_row(event):
        return 0.0
    return float(getattr(event, 'cash_in_lieu', 0.0) or 0.0)


def read_tt_sales(paths) -> List[dict]:
    """The BUYSELL sales (negative quantity) of the account's .tt files
    ({date, symbol, quantity, source}, and `row`, the row key the line
    books, when it names one), and every other line that carries a row
    key (a BUYSELL purchase with its date, symbol and quantity too; any
    other line its source and key alone): what warn_unsold_spinoff_cil
    looks for a by-hand sale of a spin-off's fraction in, or the line
    that books its cash in lieu by its key. `source`: the line as the
    run names it (`_tt_source`). A line this reader cannot read is
    skipped: the run's .tt conversion stage reports it. `BUYSELL DATE
    TIME SYMBOL QTY ...`; `#` starts a comment (lib/tt_format)."""
    out: List[dict] = []
    for p in paths or ():
        p = Path(p)
        try:
            text = p.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeDecodeError):
            continue
        from taxjson.lib.tt_format import take_row_key, tt_lines
        for n, line in enumerate(tt_lines(text), 1):
            i = line.find('#')
            parts = (line if i < 0 else line[:i]).split()
            if parts[:1] == ['CASHMOVE']:
                continue                # its row= names a cash move
            try:
                key = take_row_key(line)[1]
            except ValueError:
                key = None
            entry: Dict[str, Any] = {'source': _tt_source(p, n)}
            if key:
                entry['row'] = key      # the row it books (TJ-5663)
            if len(parts) >= 5 and parts[0] == 'BUYSELL':
                try:
                    qty = float(parts[4].replace(',', ''))
                    # As the .tt reader spells it (a future's `/` or `\`
                    # `F:`: lib/futures_prefixes, backlog TJ-5150).
                    from taxjson.lib.futures_prefixes import \
                        canonical_futures_symbol
                    sym = canonical_futures_symbol(parts[3].upper())
                except ValueError:
                    sym = None
                if sym is not None and (qty < 0 or key):
                    out.append({'date': parts[1], 'symbol': sym,
                                'quantity': qty, **entry})
                    continue
            if key:
                out.append(entry)
    return out


def _tt_source(path: Path, n: int) -> str:
    """Line `n` of the .tt file `path` as the run's notes name it:
    inputs/<account>/<file>.tt:N (lib/booked_rows `read_bookings`), the
    file's name alone outside a project's inputs/."""
    from taxjson.lib.brokerages.base import shown_name
    if path.parent.parent.name == 'inputs':
        return f"inputs/{path.parent.name}/{shown_name(path)}:{n}"
    return f"{shown_name(path)}:{n}"


def tt_row_keys(paths) -> Set[Tuple[str, str]]:
    """The (file as shown, hash) of every row key the account's .tt files
    carry (`read_tt_sales`): the rows a line books by hand."""
    from taxjson.lib.brokerages.base import row_key_parts
    out: Set[Tuple[str, str]] = set()
    for r in read_tt_sales(paths):
        parts = row_key_parts(r.get('row') or '')
        if parts is not None:
            out.add((parts[0], parts[2]))
    return out


# A by-hand sale of a spin-off's fraction is read within this many days
# after the cash in lieu was paid (drop_broker_cil_pairs' reach).
_TT_FRACTION_DAYS = 50


def _tt_fraction_last_day(event: CorporateAction) -> str:
    """The last day a .tt sale of the spin-off's fraction is read as its
    cash in lieu ('' when the event's dates are unreadable)."""
    from datetime import date, timedelta
    paid = max(day for day, _f, _c in _cil_sale_parts(event, 0.0, 1.0))
    try:
        return (date.fromisoformat(paid[:10])
                + timedelta(days=_TT_FRACTION_DAYS)).isoformat()
    except ValueError:
        return ''


def _tt_fraction_sale(event: CorporateAction,
                      tt_sales: List[dict]) -> Optional[dict]:
    """The account's .tt sale of the spin-off's fraction: the target
    symbol, less than one share, dated from the spin-off to
    _TT_FRACTION_DAYS after the cash in lieu was paid (None when the
    .tt files hold none)."""
    tgt = str(event.target_symbol or '').upper()
    last = _tt_fraction_last_day(event)
    if not last:
        return None
    for r in tt_sales or ():
        if (r.get('symbol') == tgt and 0 < -float(r['quantity']) < 1
                and event.date <= str(r.get('date') or '') <= last):
            return r
    return None


def _cil_keys(event: CorporateAction) -> List[str]:
    """The keys of the spin-off's cash-in-lieu rows: the one its line
    names, and the same rows' key in each other export holding them
    (`cil_row_copies`), any of which a .tt line may carry."""
    key = str(getattr(event, 'cil_row_key', '') or '')
    return [k for k in (key, *getattr(event, 'cil_row_copies', ())) if k]


def tt_sales_for(event: CorporateAction, events: List[CorporateAction],
                 tt_sales: Optional[List[dict]]) -> List[dict]:
    """`tt_sales` without the lines that name the cash-in-lieu row of
    another copy of `event` among `events` (two broker accounts' copies kept
    apart): they book that holding's fraction, not this one's. Read for both,
    the other's stated fraction was no longer sold (TJ-6430)."""
    own = _cil_keys(event)
    others = [k for o in events
              if o is not event and o.event_id == event.event_id
              for k in _cil_keys(o)]
    return [r for r in tt_sales or ()
            if any(_same_row(r.get('row'), k) for k in own)
            or not any(_same_row(r.get('row'), k) for k in others)]


def _tt_key_line(event: CorporateAction,
                 tt_sales: List[dict]) -> Optional[dict]:
    """The .tt line of the account that carries a key of the spin-off's
    cash-in-lieu rows (`_cil_keys`, matched on the file and hash), any
    line and any date: it books the cash by hand (backlog TJ-5663)."""
    keys = _cil_keys(event)
    return next((r for r in tt_sales or ()
                 if any(_same_row(r.get('row'), k) for k in keys)), None)


def _tt_fraction_booking(event: CorporateAction,
                         tt_sales: List[dict]) -> Optional[dict]:
    """The .tt line that books the spin-off's fraction by hand: the line
    carrying its cash-in-lieu row's key, else a sale of the fraction in
    the window (`_tt_fraction_sale`)."""
    return (_tt_key_line(event, tt_sales)
            or _tt_fraction_sale(event, tt_sales))


def warn_unsold_spinoff_cil(event: CorporateAction, election_key: str,
                            rows: List[dict],
                            tt_sales: Optional[List[dict]] = None) -> None:
    """A spin-off's cash in lieu that the election's rows do not sell:
    the RBC parser's old "NOT booked" warning, now here (the parser
    leaves the row to this stage). Silent when the brokerage parser
    books the cash itself (Questrade). A sale of the fraction in the
    account's .tt files (`tt_sales`, read_tt_sales) is the fix the
    warning names: then a note, never the UNBOOKED line that `run
    --strict` refuses (workflow audit 2026-10-22 #14)."""
    cash = float(getattr(event, 'cash_in_lieu', 0.0) or 0.0)
    if (not _spinoff_cil_row(event) or cash < 0.005
            or getattr(event, 'cil_broker_booked', False)
            or any(r.get('action') == 'BUYSELL'
                   and float(r.get('quantity') or 0.0) < 0 for r in rows)):
        return
    key = str(getattr(event, 'cil_row_key', '') or '')
    sold = _tt_fraction_sale(event, tt_sales or [])
    holder = _tt_key_line(event, tt_sales or [])
    paid = event.cil_mixed or (f"{M.shown(cash, 2):,.2f} "
                               f"{event.cash_in_lieu_currency or ''}")
    head = (f"spin-off {event.source_symbol}→{event.target_symbol} on "
            f"{event.date}: the {paid} cash in lieu is booked by "
            f"hand")
    if holder is not None:
        _say_cil_by_hand(event, holder, sold, head)
        return
    facts = (f"{event.cash_in_lieu_date or event.date} spin-off "
             f"{event.source_symbol}→{event.target_symbol} (on {event.date}) "
             f"cash in lieu {paid} of a fractional share")
    stale = (_tt_stale_key(event, tt_sales or []) if key else None)
    if stale is not None:
        # The line that books it names another key: the row changed (or
        # the key was copied wrong). The run refuses that key; this line
        # gives the one to put on it (TJ-5663).
        from taxjson.lib.brokerages.base import row_token, unbooked_text
        emit_line(unbooked_text(key, (
            f"{facts}: {stale['source']} names {row_token(stale['row'])}, "
            f"not this row's key — the export's cash-in-lieu row changed? "
            f"Put this row= key on that line instead.")))
        return
    if sold is not None:
        emit_line(f"note: {head} ({sold['source']}: a sale of "
                  f"{-float(sold['quantity']):g} {event.target_symbol} on "
                  f"{sold['date']}).")
        return
    last = _tt_fraction_last_day(event)
    when = (f"dated from the spin-off to {last}" if last
            else "dated on or after the spin-off")
    if election_key in ('rollover_s_86_1', SHELTERED_DEFAULT):
        why = (_MIXED_WHY if event.cil_mixed else
               "the export does not state the fraction's size, so its "
               "cost stays on the whole shares")
        fix = (f"book it in a .tt file {when}: a BUY of the fraction at "
               f"0 and its SELL for the cash")
    else:
        why = (_MIXED_WHY if event.cil_mixed else
               f"the {election_key} election books no sale of it")
        fix = (f"book it in a .tt file {when}: a BUY of the fraction at "
               f"its value and its SELL for the cash")
    if election_key == SHELTERED_DEFAULT:
        emit_line(f"note: {facts}: not booked ({why}). {_SHELTERED_CIL} {fix}.")
        return
    # The facts first (the day the cash was paid, the spin-off, the
    # cash), then why and what to do; named by its cash-in-lieu row's key
    # when the extractor gives one (TJ-5663).
    msg = (f"{facts}: NOT booked ({why}) — {fix}"
           + (", the SELL line ending with this row= key." if key else "."))
    from taxjson.lib.brokerages.base import UNBOOKED_PREFIX, unbooked_text
    emit_line(unbooked_text(key, msg) if key else f"{UNBOOKED_PREFIX} {msg}")


# Why a cash in lieu paid in two currencies is not booked (`cil_mixed`).
_MIXED_WHY = ("paid in two currencies, which one sale cannot hold: its cost "
              "stays on the whole shares, unless an export not here holds "
              "the reversal of one")


# A registered account's cash in lieu that no sale holds changes no figure
# but this one, so it is a note there and the books stay complete.
_SHELTERED_CIL = ("Nothing in a registered account is taxed: it counts only "
                  "beside a loss on the same shares in a taxable account "
                  "within 30 days. For one,")


def _say_cil_by_hand(event: CorporateAction, holder: dict,
                     sold: Optional[dict], head: str) -> None:
    """The note of a cash in lieu a .tt line (`holder`) books by its row's
    key: booked by hand as a parse's row is, whichever line it is and
    whatever its date, so the run finds the key (lib/booked_rows
    `matched_in`, TJ-5663). `sold`: the line that sells the fraction."""
    from taxjson.lib.booked_rows import BOOKED_PREFIX
    from taxjson.lib.brokerages.base import row_token
    sale = holder if float(holder.get('quantity') or 0) < 0 else sold
    what = ("" if sale is None else
            f": a sale of {-float(sale['quantity']):g} "
            f"{event.target_symbol} on {sale['date']}"
            + ("" if sale is holder else f" ({sale['source']})"))
    emit_line(f"{BOOKED_PREFIX} ({row_token(holder['row'])} at "
              f"{holder['source']}): {head}{what}.")


def warn_mixed_merger_cil(event: CorporateAction,
                          tt_sales: Optional[List[dict]] = None, *,
                          sheltered: bool = False) -> None:
    """A merger's cash in lieu paid in two currencies (`cil_mixed`): no row
    of the election holds it, so it is UNBOOKED, named by its row's key
    like a spin-off's (`warn_unsold_spinoff_cil`; TJ-6430); a note where a
    registered account's event was booked without asking (`sheltered`)."""
    if event.action_type != 'merger' or not event.cil_mixed:
        return
    names = f"merger {event.source_symbol}→{event.target_symbol}"
    holder = _tt_key_line(event, tt_sales or [])
    if holder is not None:
        _say_cil_by_hand(event, holder, None, (
            f"{names} on {event.date}: the {event.cil_mixed} cash in lieu "
            f"is booked by hand"))
        return
    from taxjson.lib.brokerages.base import UNBOOKED_PREFIX, unbooked_text
    key = event.cil_row_key
    facts = (f"{event.cash_in_lieu_date or event.date} {names} (on "
             f"{event.date}) cash in lieu {event.cil_mixed} of a fractional "
             f"share")
    fix = ("book it in a .tt file: a BUY of the fraction at 0 and its SELL "
           "for the cash")
    if sheltered:
        emit_line(f"note: {facts}: not booked ({_MIXED_WHY}). "
                  f"{_SHELTERED_CIL} {fix}.")
        return
    msg = (f"{facts}: NOT booked ({_MIXED_WHY}) — {fix}"
           + (", the SELL line ending with this row= key." if key else "."))
    emit_line(unbooked_text(key, msg) if key else f"{UNBOOKED_PREFIX} {msg}")


def _say_taken_back(event: CorporateAction, election_key: str, hints: dict,
                    rows: List[dict]) -> None:
    """The line of a merger that two broker accounts hold, where one's cash in
    lieu was taken back and the other's stands: the ratio's fraction is both
    accounts', sold for the cash of one. It may have been paid again in the
    other account or in an export not here, so the sale is kept and said.
    With the two cashes in two currencies an older release said it as
    conflicting splits (TJ-6430)."""
    sold = sum(-float(r.get('quantity') or 0.0) for r in rows
               if r.get('action') == 'BUYSELL'
               and r.get('symbol') == event.target_symbol
               and float(r.get('quantity') or 0.0) < 0)
    if (not event.cil_taken_back or election_key not in RATIO_ELECTIONS
            or not (event.ratio_stated or hints.get(RATIO_HINT))
            or sold <= 1e-6):
        return
    emit_line(f"warning: ATTENTION: merger {event.source_symbol}→"
              f"{event.target_symbol} on {event.date}: the cash in lieu of "
              f"broker account {event.cil_taken_back} was taken back, and its "
              f"fraction is sold for another account's: {sold:.6g} for "
              f"{M.shown(event.cash_in_lieu, 2):,.2f} "
              f"{event.cash_in_lieu_currency}. Add the export that pays it "
              f"again: without one, the sale's cost holds that fraction's "
              f"too, which belongs to the shares still held.")


def _tt_stale_key(event: CorporateAction,
                  tt_sales: List[dict]) -> Optional[dict]:
    """A BUYSELL line of the spin-off's target in the window (`_tt_fraction
    _sale`'s) that carries a row key that is none of the cash-in-lieu
    rows' (`_cil_keys`): the line meant to book it, with an old key."""
    tgt = str(event.target_symbol or '').upper()
    last = _tt_fraction_last_day(event)
    keys = _cil_keys(event)
    for r in tt_sales or ():
        if (last and r.get('row') and r.get('symbol') == tgt
                and event.date <= str(r.get('date') or '') <= last
                and not any(_same_row(r['row'], k) for k in keys)):
            return r
    return None


def _same_row(a: Optional[str], b: str) -> bool:
    """Whether the row keys `a` and `b` name one row: its file and hash
    (lib/booked_rows matches a booking so, never on the line)."""
    from taxjson.lib.brokerages.base import row_key_parts, shown_name
    pa, pb = row_key_parts(a or ''), row_key_parts(b)
    return (pa is not None and pb is not None
            and (shown_name(pa[0]), pa[2]) == (shown_name(pb[0]), pb[2]))


# The `type` of an s.86.1 spin-off's fraction sale that replaces the
# brokerage parser's own pair for that cash in lieu (Questrade's $0 buy
# and its sale): taxjson-merge2 drops the pair and clears the mark
# (drop_broker_cil_pairs). Never reaches the engines.
CIL_TAKEOVER_TYPE = 'cil_takeover'


def drop_broker_cil_pairs(txs: List[Any]) -> List[Any]:
    """Drop the brokerage parser's own booking of a cash in lieu that an
    s.86.1 spin-off's fraction sale (`type` CIL_TAKEOVER_TYPE) books:
    Questrade's pair for "CASH IN LIEU OF .5" — the fraction bought at $0
    and sold for the cash — on the same account and symbol, the nearest
    pairs (within 50 days) whose fractions and cash add up to the sale's.
    The sale's mark is cleared. Kept, with a warning, when no such pairs
    are found. Rows are dicts or TaxTransaction objects (merge2); the
    rest keep their order."""
    def g(t, k, d=None):
        return t.get(k, d) if isinstance(t, dict) else getattr(t, k, d)

    def num(t, k):
        return float(g(t, k) or 0.0)

    def days(a, b):
        lag = _rbc_lag(a, b)
        return abs(lag) if lag is not None else 9999

    from taxjson.lib.brokerages.questrade import _CIL_RE as _QT_CIL_RE
    marks = [t for t in txs if g(t, 'type') == CIL_TAKEOVER_TYPE]
    if not marks:
        return txs
    dropped: set = set()
    for m in marks:
        frac, cash = -num(m, 'quantity'), num(m, 'net_amount')
        legs: Dict[tuple, List[int]] = {}
        for i, t in enumerate(txs):
            if (i in dropped or g(t, 'action') != 'BUYSELL'
                    or g(t, 'corp_event_id')
                    or g(t, 'symbol') != g(m, 'symbol')
                    or (g(t, 'account') or '') != (g(m, 'account') or '')
                    or not _QT_CIL_RE.search(g(t, 'description') or '')
                    or days(g(m, 'date'), g(t, 'date')) > 50):
                continue
            legs.setdefault((g(t, 'date'), g(t, 'description')),
                            []).append(i)
        pairs = []
        for (day, _d), idx in legs.items():
            buys = [i for i in idx if num(txs[i], 'quantity') > 0
                    and abs(num(txs[i], 'net_amount')) < 0.005]
            for i in idx:
                q = num(txs[i], 'quantity')
                if q >= 0:
                    continue
                b = next((j for j in buys if abs(num(txs[j], 'quantity')
                                                  + q) < 1e-9), None)
                if b is not None:
                    buys.remove(b)
                    pairs.append((days(g(m, 'date'), day), b, i, -q,
                                  num(txs[i], 'net_amount')))
        # The pairs in the sale's currency; every pair where those do not
        # make it (the parser takes a reversal off the posting of its
        # number, whatever its currency; TJ-6429).
        own = [p for p in pairs if (g(txs[p[2]], 'currency') or '').upper()
               == (g(m, 'currency') or '').upper()]
        for pool in (own, pairs):
            took, f, c = [], 0.0, 0.0
            for _lag, b, i, q, amt in sorted(pool):
                if f + q <= frac + 1e-9 and c + amt <= cash + 0.005:
                    took.append((b, i))
                    f, c = f + q, c + amt
            if took and abs(f - frac) < 1e-6 and abs(c - cash) < 0.01:
                break
        what = (f"{g(m, 'symbol')}: the sale of the "
                f"{frac:g} fractional share paid {M.shown(cash, 2):,.2f} "
                f"{g(m, 'currency') or ''} in cash on {g(m, 'date')}")
        if took and abs(f - frac) < 1e-6 and abs(c - cash) < 0.01:
            for b, i in took:
                dropped.update((b, i))
            emit_line(f"note: {what} replaces the broker's own booking of "
                      f"that cash (the fraction bought at $0 and sold), "
                      f"dropped (CA-CORP-05).")
        else:
            emit_line(f"warning: {what}: the broker's own cash-in-lieu rows "
                      f"for it are not among this account's inputs. If "
                      f"they are booked under another symbol, the fraction "
                      f"is sold twice: map the symbols to one with ticker.map.")
        if isinstance(m, dict):
            m.pop('type', None)
        else:
            m.type = ''
    return [t for i, t in enumerate(txs) if i not in dropped]


def _emit_allocated_basis_spinoff(event: CorporateAction, hints: dict,
                                  *, description_base: str,
                                  allocated_acb: Optional[float] = None,
                                  alloc_cur: Optional[str] = None,
                                  zero_is_intended: bool = False,
                                  sell_fraction: bool = False
                                  ) -> List[dict]:
    """Country-neutral basis-allocated spinoff: part of the parent's cost
    basis moves to the spun-off position; no current-year tax. Canada
    wraps this as the s. 86.1 rollover; the US as the §355 tax-free
    spinoff (basis allocation per §358(b)).

    The amount is the `allocated_acb` hint, in the event's currency,
    unless the country's wrapper passes `allocated_acb` / `alloc_cur`
    itself: Canada's s.86.1(3) `allocated_acb_cad` (booked in CAD) is
    read ONLY by the Canada wrapper — the shared emitter never sees a
    Canadian hint, so the US §355 rule cannot book one (partition
    ENGINE-08). `zero_is_intended`: the $0 allocation is the booking
    itself (a sheltered account's default, sheltered_default_rows), not
    a missing amount — no warning.

    `sell_fraction` (the Canada s.86.1 wrapper only, CA-CORP-05): a
    fraction the broker paid in cash (`fraction_in_lieu`, `cash_in_lieu`)
    is received with the whole shares — the full quantity takes the full
    allocated cost and the parent gives up all of it — and then sold for
    the cash, on its share of that cost."""
    if allocated_acb is None:
        allocated_acb = float((hints or {}).get('allocated_acb') or 0.0)
    alloc_cur = alloc_cur or event.currency
    frac_cash = float(getattr(event, 'cash_in_lieu', 0.0) or 0.0)
    frac_paid = float(getattr(event, 'fraction_in_lieu', 0.0) or 0.0)
    sell = sell_fraction and frac_cash >= 0.005 and frac_paid > 1e-9
    # Snap fractional residue to broker-style cash-in-lieu. Unlike the
    # taxable / deemed-dividend paths — where the target is acquired at
    # FRESH FMV, so the dropped fraction is genuine zero-gain cash — a
    # rollover CARRIES basis from the parent. Basis must be conserved:
    # the parent's ACB reduction (below) is the basis that actually
    # transferred to the whole-share position (`adjusted_acb`), NOT the
    # full allocated_acb. Reducing by the full amount while the new
    # position only receives `adjusted_acb` would silently vaporize the
    # fractional basis (frac/qty * allocated_acb). Keeping it in the
    # parent defers it rather than losing it.
    if (abs(allocated_acb) < 0.005
            and (event.qty_received > 0 or sell)
            and not zero_is_intended):
        # A spin-off with value is never allocated $0 (s.86.1(2) /
        # §358(b) apportion by relative FMV): the parent kept its whole
        # cost and the spun-off shares booked at $0, with no word
        # (audits S073-21, S074-04). Loud; `tjs run` repeats it.
        emit_line(f"warning: spin-off {event.source_symbol}→"
                  f"{event.target_symbol} on {event.date}: the basis-allocating "
                  f"election carries an allocated cost of 0 — the spun-off "
                  f"shares get $0 cost and the parent keeps all of it, which "
                  f"moves gain from the parent's sale to the spin-off's. "
                  f"Enter the allocated amount (parent cost x the spin-off's "
                  f"share of the combined FMV).")
    whole_qty, adjusted_acb, frac_qty = _snap_received(event,
        event.qty_received, allocated_acb,
    )
    if sell and frac_qty <= 0:
        return _allocated_spinoff_selling_fraction(
            event, description_base=description_base,
            allocated_acb=allocated_acb, alloc_cur=alloc_cur,
            whole_qty=whole_qty, frac=frac_paid, cash=frac_cash)
    price = adjusted_acb / whole_qty if whole_qty else 0.0
    description = description_base
    if frac_qty > 0:
        description += f"; cash-in-lieu for {frac_qty:.6g} fractional share(s)"
    # The fraction is paid in cash (fx-cash, A2-1014), at the value the
    # election or the broker gives the new shares.
    _ps = float((hints or {}).get('fmv_per_share') or 0.0)
    _ps_cur = event.target_currency or event.currency
    if _ps <= 0 and event.qty_received:
        _bv, _bcur = spinoff_broker_value(event)
        _ps, _ps_cur = _bv / event.qty_received, _bcur or _ps_cur
    _cash = _corp_cash(*_fraction_cash(
        event, _cil_evidence(event),
        event.cash_in_lieu_currency or _ps_cur, frac_qty,
        frac_qty * _ps, _ps_cur))
    rows = []
    if whole_qty > 0:
        rows.append({
            'action': 'BUYSELL',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': event.target_symbol,
            'quantity': whole_qty, 'currency': alloc_cur,
            'price': price, 'net_amount': adjusted_acb, 'fee': 0.0,
            'account': event.account, 'description': description,
        })
    if adjusted_acb > 0 and event.source_symbol and event.source_symbol != '(unknown parent)':
        # Mirror the allocation by reducing the parent ACB. ADJUST rows
        # are how the engine handles non-cash cost-basis tweaks. We
        # reduce by `adjusted_acb` (what moved to the whole-share lot),
        # so total basis is conserved across the parent + spinoff pools.
        rows.append({
            'action': 'ADJUST',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': event.source_symbol, 'currency': alloc_cur,
            'net_amount': -adjusted_acb,
            'account': event.account,
            # Shared by both countries' wrappers: neutral words, never
            # Canada's "ACB" in a US §355 row (A2-1278).
            'description': description + ' (parent cost reduction)',
        })
    if _cash and rows:
        rows[0]['corp_cash'] = _cash
    return rows


def _allocated_spinoff_selling_fraction(event: CorporateAction, *,
                                        description_base: str,
                                        allocated_acb: float, alloc_cur: str,
                                        whole_qty: float, frac: float,
                                        cash: float) -> List[dict]:
    """The rows of a basis-allocated spin-off whose fraction was paid in
    cash (`sell_fraction`): the whole shares and the fraction bought at
    the full allocated cost, the parent's cost reduced by all of it, then
    the fraction sold for the cash — its gain is the cash less its share
    of the allocated cost (CA-CORP-05). The sale is dated the day the
    cash was paid (never before the spin-off), one sale per day when it
    was paid on more than one (`_fraction_sales`)."""
    qty = whole_qty + frac
    cash_cur = (event.cash_in_lieu_currency or event.target_currency
                or event.currency)
    description = (f"{description_base}; {frac:.6g} fractional share(s) "
                   f"paid in cash, sold below")
    rows = [{
        'action': 'BUYSELL',
        'date': event.date, 'time': event.time, 'date_settle': event.date,
        'symbol': event.target_symbol,
        'quantity': qty, 'currency': alloc_cur,
        'price': allocated_acb / qty, 'net_amount': allocated_acb,
        'fee': 0.0, 'account': event.account, 'description': description,
    }]
    if allocated_acb > 0 and event.source_symbol and event.source_symbol != '(unknown parent)':
        rows.append({
            'action': 'ADJUST',
            'date': event.date, 'time': event.time, 'date_settle': event.date,
            'symbol': event.source_symbol, 'currency': alloc_cur,
            'net_amount': -allocated_acb,
            'account': event.account,
            'description': description + ' (parent cost reduction)',
        })
    rows.extend(_fraction_sales(
        event, frac, cash, cash_cur, same_day_bump=1,
        description=lambda part: (
            f"{description_base}: cash in lieu of {part:.6g} fractional "
            f"share(s), sold for the cash on its share of the allocated "
            f"cost")))
    return rows


def _us_spinoff_tax_free_355(event: CorporateAction, hints: dict
                             ) -> List[dict]:
    """US wrapper: §355 tax-free spin-off. The `allocated_acb` basis is
    the US dollar amount (the parent's USD basis x the Form 8937
    allocation); on a non-USD listing it is converted at the spin-off
    date's rate, never read as that listing's currency (A2-0973)."""
    rows = _emit_allocated_basis_spinoff(
        event, hints,
        description_base=(
            f"Spinoff {event.source_symbol}→{event.target_symbol} "
            f"(§355 tax-free; §358(b) basis allocated from parent)"
        ),
        allocated_acb=float((hints or {}).get('allocated_acb') or 0.0),
        alloc_cur='USD')
    rows = _allocation_in_listing_currency(event, hints, rows, 'USD',
                                           '§355')
    if getattr(event, 'record_date', ''):
        # Only the parent lots held before the record date share their
        # basis and dates (TJ-0951; US-CORP-07).
        for r in rows:
            if (r.get('action') == 'BUYSELL'
                    and float(r.get('quantity') or 0.0) > 0):
                r.setdefault('record_date', event.record_date)
    # A $0 allocation (the parent's basis is zero: a return of capital
    # took it all) still names the parent: the engine pairs the spun-off
    # shares with the parent's lots by the ADJUST, and their holding
    # period tacks whether or not any basis moves (§1223(1); TJ-0723:
    # with no ADJUST the shares were a new lot on the spin date).
    if (not any(r.get('action') == 'ADJUST' for r in rows)
            and any(r.get('action') == 'BUYSELL'
                    and r.get('symbol') == event.target_symbol
                    for r in rows)
            and event.source_symbol
            and event.source_symbol != '(unknown parent)'):
        buy = next(r for r in rows if r.get('action') == 'BUYSELL'
                   and r.get('symbol') == event.target_symbol)
        rows.append({
            'action': 'ADJUST',
            'date': event.date, 'time': event.time,
            'date_settle': event.date,
            'symbol': event.source_symbol,
            'currency': event.currency or buy.get('currency') or 'USD',
            'net_amount': 0.0,
            'account': event.account,
            'description': (buy.get('description', '')
                            + ' (parent: no basis moves)'),
        })
    # The shares the broker paid on: the engine checks the record date
    # against them (a due bill, engine/us/terms.spin_entitlement; TJ-1161).
    parent_qty = ((event.parent_qty_all_accounts or _spinoff_parent_qty(event))
                  if getattr(event, 'record_date', '') else 0.0)
    # The US engine books the pair per parent lot (Reg. §1.358-2: each
    # lot gives up the same fraction of its basis; one spun-off block per
    # parent block, its holding period tacked, §1223(1)) — US-CORP-07.
    for r in rows:
        r['type'] = 'spinoff_355'
        if parent_qty > 0 and r.get('action') == 'ADJUST':
            r['corp_parent_qty'] = parent_qty
    return rows


def _spinoff_parent_qty(event: CorporateAction) -> float:
    """How many parent shares a spin-off was paid on, from its ratio; 0
    when the export did not say: the parsers read a missing parent count
    as `ratio_old` 1 with `ratio_new` the delivered shares. A ratio that
    is the event's own counts (Questrade, RBC: `40` on `400 SHS`) already
    is the number, even with a fraction paid in cash on top of the 40."""
    new = float(event.ratio_new or 0.0)
    old = float(event.ratio_old or 0.0)
    got = float(event.qty_received or 0.0)
    if new <= 0 or old <= 0 or got <= 0:
        return 0.0
    if abs(new - got) <= 1e-9:
        return 0.0 if old == 1.0 and got != 1.0 else old
    return ((got + float(getattr(event, 'fraction_in_lieu', 0.0) or 0.0))
            * old / new)


def share_allocated_basis(events: List[CorporateAction], election_key: str,
                          hints: dict) -> List[dict]:
    """The hints of each of `events`, one spin-off held in two listings
    (`combine_broker_copies` keeps a CAD and a USD holding apart, under one
    id and so one election). The election's amount is the cost moved for the
    whole spin-off: each listing moves its part by the parent shares held
    there, the last one the rest, so it is moved once in all, not once per
    listing (TJ-6478). The parts are said.

    An amount that no part can be taken of is refused: the legacy s.86.1
    `allocated_acb`, in the currency of an event that has two."""
    key = ALLOCATED_BASIS_HINT.get(election_key)
    given = dict(hints or {})
    if key is None or len(events) < 2:
        return [given for _ in events]
    if key not in given and 'allocated_acb' in given:
        key = 'allocated_acb'
        if len({(ev.currency or '').upper() for ev in events}) > 1:
            ev = events[0]
            raise ValueError(
                f"election {election_key!r} for event {ev.event_id} moves "
                f"{M.shown(float(given[key] or 0), 2):,.2f} without saying "
                f"in which currency, and the shares are held in two: give "
                f"the CAD cost moved for all of them: tjs elections "
                f"{ev.account} --set {ev.event_id}={election_key} --hint "
                f"{ALLOCATED_BASIS_HINT[election_key]}=<amount>")
    total = float(given.get(key) or 0.0)
    if total <= 0:
        return [given for _ in events]
    held = [ev.parent_qty_all_accounts or _spinoff_parent_qty(ev)
            for ev in events]
    unit = events[0].source_symbol
    if min(held) <= 0:
        held = [ev.qty_received + (ev.fraction_in_lieu or 0.0)
                for ev in events]
        unit = events[0].target_symbol
    left, out, parts = total, [], []
    for i, ev in enumerate(events):
        part = M.units(left if i == len(events) - 1
                       else total * held[i] / sum(held), 2)
        left -= part
        out.append({**given, key: part})
        parts.append(f"{M.shown(part, 2):,.2f} for {held[i]:g} held in "
                     f"{ev.currency or '?'}")
    cur = 'USD' if election_key == 'tax_free_355' else (
        'CAD' if key == 'allocated_acb_cad' else events[0].currency)
    emit_line(f"note: spin-off {events[0].source_symbol}→"
              f"{events[0].target_symbol} on {events[0].date}: the one "
              f"election's {M.shown(total, 2):,.2f} {cur} is moved once, "
              f"shared by the {unit} each listing holds: "
              f"{', '.join(parts)}.")
    return out


def _canada_spinoff_rollover_s_86_1(event: CorporateAction, option: str, hints: dict) -> List[dict]:
    """Canada wrapper: s. 86.1 foreign-spinoff rollover. Only valid for
    an "eligible distribution" under ITA s. 86.1(2) — among other
    conditions the distributing corporation must provide the required
    information to the Minister; CRA publishes the foreign spin-offs it
    has accepted on canada.ca — AND when the user elects in writing with
    their return."""
    if 'allocated_acb_cad' not in hints and (event.currency or 'CAD'
                                             ).upper() != 'CAD':
        emit_line(f"warning: s.86.1 spin-off {event.source_symbol}→"
                  f"{event.target_symbol} on {event.date}: the election "
                  f"carries the legacy `allocated_acb` in {event.currency}, "
                  f"converted at the spin-off date's rate. s.86.1(3) splits "
                  f"the parent's CAD cost amount: re-elect with "
                  f"`--hint allocated_acb_cad=<CAD amount>` (parent ACB in "
                  f"CAD x the spin-off's share of the combined FMV).")
    # s.86.1(3): the parent's CAD cost amount x the spin-off's share of
    # the combined FMV, booked in CAD so the pools get exactly that
    # figure. The legacy `allocated_acb` is in the event's currency and
    # converts at the spin-off date's rate — which moves the FX drift
    # since purchase between the pools (audits S019-09, S072-15).
    cad = 'allocated_acb_cad' in (hints or {})
    rows = _emit_allocated_basis_spinoff(
        event, hints,
        description_base=(
            f"Spinoff {event.source_symbol}→{event.target_symbol} "
            f"(s. 86.1 rollover elected; ACB allocated from parent)"
        ),
        allocated_acb=(float(hints.get('allocated_acb_cad') or 0.0)
                       if cad else None),
        alloc_cur='CAD' if cad else None,
        # A fraction paid in cash is sold at the cash, on its share of
        # the allocated cost (CA-CORP-05). Canada only: the US §355 path
        # keeps the fraction's cost in the parent (docs/limits.md).
        sell_fraction=True,
    )
    if cad:
        rows = _allocation_in_listing_currency(event, hints, rows, 'CAD',
                                               's.86.1')
    # Every broker account's count: the walk back over sold shares covers
    # all those the distribution was paid on (TJ-1321).
    parent_qty = event.parent_qty_all_accounts or _spinoff_parent_qty(event)
    if parent_qty > 0:
        for r in rows:
            if r['action'] == 'ADJUST':
                r['corp_parent_qty'] = parent_qty
    return rows


def _allocation_in_listing_currency(event: CorporateAction, hints: dict,
                                    rows: List[dict], amount_cur: str,
                                    what: str) -> List[dict]:
    """Express basis-allocation rows entered in the project's own
    currency (`amount_cur`: Canada's s.86.1(3) CAD cost, the US §358(b)
    USD basis) in each leg's listing currency at the spin-off date's
    rate (the parent ADJUST in the event's currency, the spun-off
    BUYSELL in the target's). The conversion stage values a row at that
    same date's rate from the same rates file, so the converted books
    get back exactly the figure the user entered, while the native-
    currency (raw) view of the pool stays in one currency. Booking the
    rows in CAD on a USD listing made the raw holdings pass abort
    `tjs run` (A2-0002, a regression of S072-15) or skip the
    holdings refresh with a false 'rollover rename' message (A2-0215,
    A2-0967); a US USD basis was read as CAD on a TSX listing (A2-0973).
    With no rate the rows stay in `amount_cur` and the run skips only
    the native view, loudly."""
    amount_cur = amount_cur.upper()
    out = []
    for r in rows:
        if r['action'] == 'BUYSELL' and float(r.get('quantity') or 0) < 0:
            out.append(r)               # the fraction's sale: its cash
            continue
        cur = ((event.target_currency or event.currency)
               if r['action'] == 'BUYSELL' else event.currency)
        cur = (cur or amount_cur).upper()
        if cur == amount_cur or (r.get('currency') or '').upper() \
                != amount_cur:
            out.append(r)
            continue
        amt = float(r.get('net_amount') or 0.0)
        conv = _convert(hints, amt, amount_cur, cur, event.date)
        if conv is None:
            emit_line(f"warning: {what} spin-off {event.source_symbol}→"
                      f"{event.target_symbol} on {event.date}: no "
                      f"{amount_cur}->{cur} rate available, so the "
                      f"{r['symbol']} row is booked in {amount_cur} (the tax "
                      f"books are right; the native-currency holdings view "
                      f"of that {cur} pool is skipped).")
            return rows
        r = dict(r, currency=cur, net_amount=conv)
        qty = float(r.get('quantity') or 0.0)
        if r['action'] == 'BUYSELL' and qty:
            r['price'] = conv / qty
        r['description'] = (f"{r.get('description', '')} "
                            f"[{M.units(abs(amt), 2):.2f} {amount_cur} allocated, "
                            f"booked in {cur} at the {event.date} rate]")
        out.append(r)
    return out


CANADA_SPINOFF = RuleSpec(
    options=[
        (
            'taxable_deemed_dividend',
            "Report the received shares as a dividend at FMV — the "
            "treatment that applies if you file nothing with CRA. "
            "Taxable income THIS year; the new shares start at FMV "
            "cost. The broker's own value is used when it reported one "
            "(IB); otherwise you supply the per-share FMV (broker "
            "statement or the closing price on the distribution date).",
        ),
        (
            'rollover_s_86_1',
            "Defer the income (s. 86.1 foreign-spinoff rollover): part "
            "of the parent's cost basis moves to the spun-off shares, "
            "no tax this year. For a foreign parent, only valid if the "
            "spinoff is on CRA's s. 86.1 eligibility list AND you file "
            "the election with your return. You supply the CAD cost to allocate: the "
            "parent's ACB in CAD immediately before the distribution "
            "(`tjs list` shows it) times the spin-off's share of the "
            "combined fair market value right after it (s. 86.1(3)). A "
            "company's Form 8937 percentage is a US figure and can "
            "differ. A Canadian parent's tax-deferred "
            "spin-off (a butterfly reorganization) is booked the same "
            "way: pick this and enter the allocated ACB (it has no "
            "election of yours to file).",
        ),
    ],
    apply=lambda ev, opt, hints: (
        _canada_spinoff_rollover_s_86_1(ev, opt, hints)
        if opt == 'rollover_s_86_1'
        else _canada_spinoff_deemed_dividend(ev, opt, hints)
    ),
)


def _emit_rename(event: CorporateAction, hints: dict) -> List[dict]:
    """Pure ticker/name change: SPLIT with ratio 1.0 and symbol_new — the
    engines' alias machinery renames the pool, carrying cost basis, lot
    acquisition dates, and wash-sale identity for free. No tax event in
    either jurisdiction."""
    return [{
        'action': 'SPLIT',
        'date': event.date, 'time': event.time, 'date_settle': event.date,
        'symbol': event.source_symbol,
        'symbol_new': event.target_symbol,
        'quantity': 1.0,
        'currency': event.currency,
        'account': event.account,
        'description': (
            f"Name/ticker change {event.source_symbol}→"
            f"{event.target_symbol} (no disposition; cost, acquisition "
            f"dates and identity for loss-denial rules carried)"
        ),
    }]


NAME_CHANGE = RuleSpec(
    options=[
        (
            'rename',
            "Pure ticker/name change — no disposition, no tax event. The "
            "pool is renamed; cost basis, acquisition dates, and wash-sale "
            "identity carry over unchanged.",
        ),
    ],
    apply=lambda ev, opt, hints: _emit_rename(ev, hints),
    auto_default='rename',
)


# Hints prompts surface in the interactive resolver when an option needs
# extra input (FMV, allocated ACB, etc). Keys are (election_key,) and
# values are list of (hint_key, prompt_text). The resolver formats the
# numeric input and stores it on the manifest record's `hints` dict.
_RATIO_HINT_SPEC = (
    RATIO_HINT,
    "New shares received per old share, from the merger's terms (0.405, "
    "never the delivered shares divided by the old): the export pays cash "
    "for a fraction of a new share without the ratio that sizes it, or "
    "states a ratio that leaves a whole share or more undelivered.",
    merger_ratio_needed)
# The elections that carry a merger's cost and sell its fraction: Canada's,
# the US's.
RATIO_ELECTIONS = ('rollover_s_85_1_5', 'reorg_368')

HINTS_BY_ELECTION: Dict[str, List[tuple]] = {
    # Each hint is (key, prompt) or (key, prompt, needed(event) -> bool).
    # The optional predicate suppresses the prompt when the event already
    # carries the number (e.g. IB reports merger FMVs; RBC books $0 rows).
    'taxable_disposition': [
        ('fmv_per_share',
         "FMV per NEW share on the merger effective date (values the share "
         "consideration: the old shares' proceeds and the new shares' cost "
         "basis). The broker booked this event at $0, so without it the SELL "
         "realizes a fake full-ACB loss and the BUY enters at $0 basis. "
         "Enter 0 to defer — rows will be zero-valued.",
         lambda ev: (getattr(ev, 'fmv', 0.0) or 0.0) <= 0
         and (getattr(ev, 'target_fmv', 0.0) or 0.0) <= 0),
    ],
    'taxable_deemed_dividend': [
        ('fmv_per_share',
         "FMV per share of the spunoff position on the receipt date "
         "(used to compute the deemed-dividend amount and cost basis). "
         "The broker reported no value for this spin-off. Enter 0 only "
         "when the shares came at no value (a warrant distributed for "
         "nothing): a declared $0 cost, which every `tjs run` lists "
         "as an Info.",
         lambda ev: spinoff_broker_value(ev)[0] <= 0),
    ],
    'rollover_s_85_1_5': [_RATIO_HINT_SPEC],
    'rollover_s_86_1': [
        ('allocated_acb_cad',
         "Cost (in CAD) moved from the parent to the spun-off shares, per "
         "s. 86.1(3): the parent's ACB in CAD immediately before the "
         "distribution (`tjs list`) x FMV of the spun-off shares / "
         "(FMV of the parent + FMV of the spun-off shares) right after "
         "it. Booked in CAD — never converted at the spin-off date."),
    ],
    # --- US elections -----------------------------------------------------
    'taxable_exchange': [
        ('fmv_per_share',
         "FMV per NEW share on the merger effective date (values the share "
         "consideration: the old shares' proceeds and the new shares' cost "
         "basis). The broker booked this event at $0, so without it the SELL "
         "realizes a fake full-basis loss and the BUY enters at $0 basis. "
         "Enter 0 to defer — rows will be zero-valued.",
         lambda ev: (getattr(ev, 'fmv', 0.0) or 0.0) <= 0
         and (getattr(ev, 'target_fmv', 0.0) or 0.0) <= 0),
    ],
    'reorg_368': [_RATIO_HINT_SPEC],
    'reorg_368_boot': [
        ('cash_boot',
         "Total CASH (boot) you received in the exchange, in the NEW "
         "shares' listing currency (converted to USD at the effective "
         "date's rate)."),
        ('source_basis_total',
         "Not used any more: the engine computes the §356 gain per lot "
         "from your own lots. Accepted from older elections files and ignored.",
         lambda ev: False),
        ('fmv_per_share',
         "FMV per NEW share on the effective date, in the NEW shares' "
         "listing currency — used only to compute your realized gain for "
         "the min(gain, boot) cap.",
         lambda ev: (getattr(ev, 'target_fmv', 0.0) or 0.0) <= 0),
    ],
    'taxable_distribution_301': [
        ('fmv_per_share',
         "FMV per share of the spun-off position on the receipt date "
         "(sets the taxable amount and the new cost basis). The broker "
         "reported no value for this spin-off. Enter 0 only when the "
         "shares came at no value (a warrant distributed for nothing): a "
         "declared $0 cost, which every `tjs run` lists as an Info.",
         lambda ev: spinoff_broker_value(ev)[0] <= 0),
    ],
    'tax_free_355': [
        ('allocated_acb',
         "Basis in US DOLLARS allocated from the parent to the spun-off "
         "position per §358(b) — the company's Form 8937 publishes the "
         "allocation percentage; multiply by your parent's USD basis "
         "(`tjs list`). A non-US listing's rows are converted at the "
         "spin-off date's rate."),
    ],
}


RULES_BY_COUNTRY: Dict[str, Dict[str, RuleSpec]] = {
    'canada': {
        'merger': CANADA_MERGER,
        'spinoff': CANADA_SPINOFF,
        'name_change': NAME_CHANGE,
    },
    'usa': {
        'merger': USA_MERGER,
        'spinoff': USA_SPINOFF,
        'name_change': NAME_CHANGE,
    },
}


def _canon(country: str) -> str:
    """lib/country.canonical_country: 'us' -> 'usa'; unknown raises."""
    from taxjson.lib.country import canonical_country
    return canonical_country(country)


def apply_auto_defaults(events: List[CorporateAction], manifest: "Manifest",
                        country: str) -> List[CorporateAction]:
    """Write auto-default elections (RuleSpec.auto_default) for any
    unresolved event whose rule declares one. Returns the events that
    were auto-elected. The manifest record is a full audit-trail entry —
    `tjs elections --redo` overrides it like any hand-made election."""
    applied: List[CorporateAction] = []
    for ev in events:
        if manifest.get(ev.event_id) is not None:
            continue
        rule = RULES_BY_COUNTRY[_canon(country)].get(ev.action_type)
        if rule is None or not rule.auto_default:
            continue
        manifest.set(ElectionRecord(
            event_id=ev.event_id,
            summary=ev.summary(),
            election=rule.auto_default,
            notes='auto-elected (single sane treatment; no decision required)',
            read_event_id=ev.read_event_id,
        ))
        applied.append(ev)
    return applied


# --- Sheltered accounts: the election booked without asking -------------
#
# Inside a sheltered (registered) account no gain is taxed and no income
# is reported, and nothing taxable reads the account's cost: an in-kind
# move in or out is valued at fair market value on its date (lib/
# in_kind), and the superficial-loss / wash-sale rules count the
# account's units, never its cost. A spin-off's or merger's election
# there only sets the cost its holdings view shows, so by default it is
# booked without asking ([settings] sheltered_elections = "zero";
# tax-logic CA-CORP-11 / US-CORP-12): a spin-off's new shares at $0
# cost with the parent keeping its whole cost, a merger's new shares
# taking the old shares' cost. Nothing is written to the manifest: an
# election saved there (`tjs elections`) wins, and "ask" brings the
# question back.
SHELTERED_DEFAULT = 'sheltered_default'      # the rows' corp_election
SHELTERED_ELECTION_MODES = ('zero', 'ask')
SHELTERED_ELECTIONS_DEFAULT = 'zero'


def sheltered_elections_mode(settings: Optional[Mapping[str, Any]]) -> str:
    """[settings] sheltered_elections: "zero" (the default) or "ask".
    Anything else raises ValueError with the message to show."""
    raw = as_settings(settings).sheltered_elections
    if raw is None:
        return SHELTERED_ELECTIONS_DEFAULT
    mode = str(raw).strip().lower() if isinstance(raw, str) else raw
    if mode not in SHELTERED_ELECTION_MODES:
        raise ValueError(
            f'[settings] sheltered_elections must be "zero" or "ask" '
            f'(got {raw!r})')
    return mode


def sheltered_default_applies(event: CorporateAction) -> bool:
    """Whether a sheltered account's event is booked without asking: a
    spin-off or merger that delivered shares. Any other event (one the
    rules cannot book, a merger paid only in cash) is asked as before."""
    if event.action_type == 'spinoff':
        return (event.qty_received or 0) > 0
    if event.action_type == 'merger':
        return (event.qty_received or 0) > 0 and (event.qty_disposed or 0) > 0
    return False


def sheltered_default_rows(event: CorporateAction, country: str,
                           tt_sales: Optional[List[dict]] = None
                           ) -> List[dict]:
    """The rows of a sheltered account's event booked without asking
    (see SHELTERED_DEFAULT): a spin-off books the new shares at $0 cost
    and leaves the parent's cost alone; a merger carries the old shares'
    cost to the new ones (the share-for-share booking). The same share
    quantities and dates as any election: in Canada the stated fraction of
    a spin-off paid in cash is received with the whole shares and sold when
    the cash is paid, so the units held at day 30 count it (TJ-6482), but
    where the account's .tt files book it (`tt_sales`), and one the export
    does not size is said. Whether the spun-off shares
    are a purchase for the loss rules is each country's own: Canada —
    acquired on the distribution date, as under every spin-off election
    (CA-CORP-11); USA — not a purchase for the wash-sale rule, as under
    tax_free_355 (most spin-offs are §355; the user never chose a
    taxable treatment), the BUY typed like a §355 spin-off's (US-CORP-12)."""
    from taxjson.lib.country import is_usa
    from taxjson.lib.row_types import SPINOFF_355_TYPE
    usa = is_usa(country)
    if event.action_type == 'spinoff':
        by_hand = (not event.cil_broker_booked and _tt_fraction_booking(
            event, tt_sales or []) is not None)
        rows = _emit_allocated_basis_spinoff(
            event, {},
            description_base=(
                f"Spinoff {event.source_symbol}→{event.target_symbol} "
                f"(sheltered account: new shares at $0 cost, the parent "
                f"keeps its cost; no tax in the account)"),
            allocated_acb=0.0, zero_is_intended=True,
            sell_fraction=not usa and not by_hand)
        if not usa:
            warn_unsold_spinoff_cil(event, SHELTERED_DEFAULT, rows, tt_sales)
        if usa:
            for r in rows:
                if r.get('action') == 'BUYSELL':
                    r['type'] = SPINOFF_355_TYPE
    else:
        if merger_ratio_needed(event):
            # Nothing here is taxed, so the ratio is not asked for: the old
            # shares become the ones delivered, and the cash is said (TJ-6483).
            import dataclasses
            emit_line(f"note: {event.cash_in_lieu_date or event.date} merger "
                      f"{event.source_symbol}→{event.target_symbol} (on "
                      f"{event.date}) cash in lieu "
                      f"{M.shown(event.cash_in_lieu, 2):,.2f} "
                      f"{event.cash_in_lieu_currency or ''} of a fractional "
                      f"share: not booked (the export does not size the "
                      f"fraction); {event.qty_disposed:g} became the "
                      f"{event.qty_received:g} delivered. {_SHELTERED_CIL} "
                      f"save the ratio: tjs elections {event.account} --set "
                      f"{event.event_id}={RATIO_ELECTIONS[usa]} --hint "
                      f"{RATIO_HINT}=<new shares per old share>.")
            event = dataclasses.replace(event, cash_in_lieu=0.0)
        rows = _emit_basis_carryover_rename(
            event, {},
            statute_note=("sheltered account: the old shares' cost "
                          "carried to the new shares; no tax in the "
                          "account"),
            cil_note="sheltered account")
        warn_mixed_merger_cil(event, tt_sales, sheltered=True)
    for r in rows:
        r.setdefault('corp_event_id', event.event_id)
        r.setdefault('corp_election', SHELTERED_DEFAULT)
    return rows


def sheltered_default_text(account: str, action_type: str, symbol: str,
                           date: str, event_id: str) -> str:
    """The run's one Info line for a sheltered account's event booked
    without asking (`symbol`: the shares received)."""
    if action_type == 'merger':
        what = f"merger into {symbol}"
        booked = ("booked with the old shares' cost carried to the new "
                  "shares")
        change = "records another treatment if you want one"
    else:
        what = f"spin-off {symbol}"
        booked = "booked at $0 cost for the distributed shares"
        change = "sets a fair value if you want it there"
    return (f"sheltered account {account}: {what} on {date} (event "
            f"{event_id}) {booked}; cost only affects the holdings view "
            f"— `tjs elections` {change}")


# Hint keys older manifests carry that the emitters still honour.
LEGACY_HINT_KEYS: Dict[str, Dict[str, str]] = {
    # key -> the current key it stands in for
    'rollover_s_86_1': {'allocated_acb': 'allocated_acb_cad'},
}


def check_hints(event: CorporateAction, election_key: str,
                hints: Optional[dict]) -> None:
    """Refuse a saved election whose hints the emitters would not read —
    an unknown key (`fmv` for `fmv_per_share`, `allocated_ACB`) — and
    warn about a missing needed one. Every consumer reads `hints.get(key) or 0`, so a
    misspelled key in a hand-edited manifest silently booked a $0
    dividend, a $0-cost lot or a rollover moving no cost — while `tjs
    elections --hint` refuses the same key (audit S072-07)."""
    import difflib
    specs = HINTS_BY_ELECTION.get(election_key, [])
    legacy = LEGACY_HINT_KEYS.get(election_key, {})
    allowed = {h[0] for h in specs} | set(legacy)
    given = {k for k in (hints or {}) if k != FX_HINT}
    unknown = sorted(given - allowed)
    if unknown:
        tips = []
        for k in unknown:
            near = difflib.get_close_matches(k, sorted(allowed), n=1,
                                             cutoff=0.5) \
                or difflib.get_close_matches(k.lower(), sorted(allowed),
                                             n=1, cutoff=0.5)
            tips.append(f"{k!r}" + (f" (did you mean {near[0]!r}?)"
                                    if near else ""))
        raise ValueError(
            f"election {election_key!r} for event {event.event_id} has "
            f"unknown hint(s) {', '.join(tips)} — it takes: "
            f"{', '.join(sorted(h[0] for h in specs)) or 'none'}. Fix the "
            f"elections file or re-elect with `tjs elections --set`.")
    have = given | {legacy[k] for k in given if k in legacy}
    missing = [h[0] for h in specs
               if h[0] not in have and (len(h) < 3 or h[2](event))
               and h[0] != RATIO_HINT]      # (`_refuse_merger_ratio`)
    if missing:
        # Loud, not fatal: a missing value books the documented $0
        # "deferred" rows, which `tjs run` keeps warning about.
        emit_line(f"warning: election {election_key!r} for event "
                  f"{event.event_id} has no {', '.join(missing)} — the rows "
                  f"are booked at $0 until you set it: `tjs elections --set "
                  f"{event.event_id}={election_key} "
                  + ' '.join(f'--hint {k}=<value>' for k in missing) + "`.")


def resolve_event(
    event: CorporateAction,
    election_key: str,
    country: str = 'canada',
    hints: Optional[dict] = None,
    fx: Optional[Callable[[float, str, str, str], Optional[float]]] = None,
    tt_sales: Optional[List[dict]] = None,
) -> List[dict]:
    """Apply a country's rule to a single event with a given election choice.

    `tt_sales`: the account's .tt sales (read_tt_sales), where a
    spin-off's fraction sold by hand is found (warn_unsold_spinoff_cil).

    `fx(amount, from_cur, to_cur, date)` converts between currencies at
    the event date (see `rates_converter`); needed only for exchanges
    whose legs are listed in different currencies.

    `election_key='ignore'` is universal — returns an empty row list,
    skipping the country/event-type rule entirely. Otherwise raises
    KeyError on unknown keys so callers can't silently emit wrong rows.
    """
    if election_key == IGNORE_ELECTION[0]:
        return []
    country = _canon(country)
    rule = RULES_BY_COUNTRY[country][event.action_type]
    valid = {key for key, _ in rule.options}
    if election_key not in valid:
        raise KeyError(
            f"unknown election '{election_key}' for {country}/{event.action_type}; "
            f"valid: {sorted(valid | {IGNORE_ELECTION[0]})}"
        )
    check_hints(event, election_key, hints)
    if election_key in RATIO_ELECTIONS:
        _refuse_merger_ratio(event, hints, election_key)
    hints = dict(hints or {})
    if fx is not None:
        hints[FX_HINT] = fx
    if (_spinoff_cil_row(event)
            and not getattr(event, 'cil_broker_booked', False)
            and _tt_fraction_booking(event, tt_sales or []) is not None):
        hints[HAND_FRACTION_HINT] = True
    rows = rule.apply(event, election_key, hints)
    warn_unsold_spinoff_cil(event, election_key, rows, tt_sales)
    warn_mixed_merger_cil(event, tt_sales)
    _say_taken_back(event, election_key, hints, rows)
    # Traceability: every emitted row names the event (and choice) it
    # came from, so reports can join a gains row back to the manifest
    # record instead of grepping prose descriptions.
    for r in rows:
        r.setdefault('corp_event_id', event.event_id)
        r.setdefault('corp_election', election_key)
    return rows


def options_for(country: str, action_type: str) -> List[tuple]:
    """Return the full list of (key, description) tuples available for a
    given country/event-type, with the universal `ignore` appended. The
    interactive prompter uses this so each event always offers ignore
    alongside the country-specific tax treatments."""
    rule = RULES_BY_COUNTRY[_canon(country)].get(action_type)
    base = list(rule.options) if rule else []
    return base + [IGNORE_ELECTION]


# --- Currency conversion for cross-currency exchanges -----------------------


def rates_converter(rates_path: Optional[Path], base_currency: str
                    ) -> Optional[Callable[[float, str, str, str],
                                           Optional[float]]]:
    """A converter `fx(amount, from_cur, to_cur, date)` over the
    project's rates file (the one the conversion stage uses: one
    `<src> -> base` series per source currency). Cross rates go through
    the base currency; a date with no row takes the latest row of the 5
    days before it — the conversion stage's own lookback over the same
    7-day forward-filled file, so the same rate as convert-currency and
    up to 12 days old (CA-FX-02 / US-FX-02 state it). Returns None when
    no rates file is given."""
    if not rates_path:
        return None
    from datetime import datetime as _dt, timedelta as _td
    from taxjson.lib.exchange_rates import load_exchange_rates
    base = (base_currency or '').upper()
    history = load_exchange_rates(Path(rates_path), base or None)

    def _to_base(cur: str, date: str) -> Optional[float]:
        if cur == base:
            return 1.0
        series = history.get(cur) or {}
        try:
            d = _dt.strptime(date[:10], '%Y-%m-%d')
        except ValueError:
            return None
        for i in range(6):
            r = series.get((d - _td(days=i)).strftime('%Y-%m-%d'))
            if r is not None:
                return float(r)
        return None

    def fx(amount: float, from_cur: str, to_cur: str,
           date: str) -> Optional[float]:
        a, b = _to_base(from_cur.upper(), date), _to_base(to_cur.upper(),
                                                           date)
        if a is None or b is None or not b:
            return None
        return amount * a / b
    return fx


# --- One event held in several broker accounts ------------------------------


def _same_quantities(a: CorporateAction, b: CorporateAction) -> bool:
    return (abs(a.qty_disposed - b.qty_disposed) < 1e-9
            and abs(a.qty_received - b.qty_received) < 1e-9)


def _same_listing(a: CorporateAction, b: CorporateAction) -> bool:
    """Two copies of one event on the same listings: an overlapping
    statement can only repeat a holding of the same securities in the
    same currencies. A CAD and a USD listing of one security held in
    one broker account are two holdings (they stay separate events,
    one election), even with equal quantities (2026-10 audit #105)."""
    return (a.currency == b.currency
            and a.target_currency == b.target_currency
            and a.source_symbol == b.source_symbol
            and a.target_symbol == b.target_symbol)


def _value_differences(a: CorporateAction, b: CorporateAction) -> List[str]:
    """What two copies of one holding disagree on besides quantities:
    the values the emitted rows are booked at (the disposition's FMV,
    the target's FMV, the cash in lieu and their currencies). [] when
    they agree to the cent."""
    out: List[str] = []
    for label, x, y in (("FMV", a.fmv, b.fmv),
                        ("target FMV", a.target_fmv, b.target_fmv),
                        ("cash in lieu", a.cash_in_lieu, b.cash_in_lieu)):
        if abs((x or 0.0) - (y or 0.0)) >= 0.005:
            out.append(f"{label} {M.shown(x, 2):.2f} vs {M.shown(y, 2):.2f}")
    for label, x, y in (("cash-in-lieu currency", a.cash_in_lieu_currency,
                         b.cash_in_lieu_currency),
                        ("target FMV currency", a.target_fmv_currency,
                         b.target_fmv_currency)):
        if (x or "") != (y or ""):
            out.append(f"{label} {x or '-'} vs {y or '-'}")
    return out


def _larger_copy(a: CorporateAction, b: CorporateAction) -> CorporateAction:
    """The copy kept when two statements of one holding disagree:
    the larger, whatever the input order."""
    return max((a, b), key=lambda e: (e.qty_disposed, e.qty_received,
                                      e.fmv, e.target_fmv, e.cash_in_lieu))


def _own_cil_parts(e: CorporateAction) -> List[Tuple[str, float, float]]:
    """One event copy's cash in lieu as dated parts: its own parts, else
    all of it on the day it was paid (never before the event; an undated
    payment is the event's day's)."""
    if e.cash_in_lieu_parts:
        return [(max(e.date, d or ''), f, c)
                for d, f, c in e.cash_in_lieu_parts]
    cash = e.cash_in_lieu or 0.0
    if cash < 0.005:
        return []
    return [(max(e.date, e.cash_in_lieu_date or ''),
             e.fraction_in_lieu or 0.0, cash)]


def _carry_read_id(copies: List[CorporateAction]) -> None:
    """Each copy of one event without the id an export's spelling gave
    it (`read_event_id`: a copy read upper case) takes another copy's,
    so the copy `combine_broker_copies` keeps, whichever came first,
    finds an election saved under that id (backlog TJ-4617)."""
    read = next((c.read_event_id for c in copies if c.read_event_id), '')
    for c in copies:
        c.read_event_id = c.read_event_id or read


def _cil_currency(e: CorporateAction) -> str:
    """The currency a copy's cash in lieu is to be sold in; '' with no cash
    that stands (none paid, all of it taken back) or cash no one sale holds
    (`cil_mixed`): such a copy joins another whatever that one was paid in.
    Kept apart, each copy of a merger wrote a SPLIT of its own ratio, and both
    were applied."""
    if (e.cash_in_lieu or 0.0) < 0.005 or e.cil_mixed:
        return ''
    return e.cash_in_lieu_currency or ''


def _sizes_differ(a: CorporateAction, b: CorporateAction) -> bool:
    """Whether one of two copies of a spin-off states the fraction its cash
    in lieu paid for and the other's cash has none: added, the stated
    fraction was sold for the cash of both, and nothing said."""
    return (a.action_type == 'spinoff'
            and min(a.cash_in_lieu or 0.0, b.cash_in_lieu or 0.0) >= 0.005
            and ((a.fraction_in_lieu or 0.0) > 1e-9)
            != ((b.fraction_in_lieu or 0.0) > 1e-9))


def combine_broker_copies(events: List[CorporateAction], *,
                          stream=None) -> List[CorporateAction]:
    """One corporate event per event id, covering every broker account.

    The event id is the corporate event (date, type, securities, ratio,
    taxjson account) — deliberately not the broker account, so ONE
    election covers it everywhere. But its quantities are per broker
    account: copies of an id are therefore
      * an OVERLAPPING statement of one broker account (the same broker
        account, or no account known and identical quantities) — the
        same holding reported twice: kept once;
      * a SECOND broker account holding the security (a different
        broker account, or no account known and different quantities) —
        its shares, values and cash-in-lieu are ADDED, so the emitted
        rows cover the whole taxjson account.
    Emitting each id once used to drop the second broker account's
    disposition (or deemed dividend) silently and leave its old shares
    in inventory (2026-09 audit). Copies in different currencies cannot
    be summed and stay separate events (same id, same election)."""
    order: List[str] = []
    groups: Dict[str, List[CorporateAction]] = {}
    for ev in events:
        if ev.event_id not in groups:
            order.append(ev.event_id)
        groups.setdefault(ev.event_id, []).append(ev)
    for copies_of in groups.values():
        _carry_read_id(copies_of)
    out: List[CorporateAction] = []
    for eid in order:
        holdings: List[CorporateAction] = []     # one per broker account
        seen: List[CorporateAction] = []         # every copy placed
        # Copies that name their broker account first, then the ones
        # that do not: matching an unnamed copy against whichever copy
        # happened to come first made the result depend on input order
        # (A2-0977).
        copies = ([ev for ev in groups[eid] if ev.broker_account]
                  + [ev for ev in groups[eid] if not ev.broker_account])
        for ev in copies:
            if ev.broker_account:
                dup = next((h for h in holdings
                            if h.broker_account == ev.broker_account
                            and _same_listing(h, ev)), None)
                if dup is not None and not _same_quantities(ev, dup):
                    # One broker account's statements disagree on the
                    # event (a correction one of them lacks): keep the
                    # larger copy, whatever the order, and say so.
                    keep = _larger_copy(dup, ev)
                    emit_line(f"warning: ATTENTION: corp-action {eid}: two statements "
                              f"of broker account "
                              f"{_mask_account(ev.broker_account)} disagree "
                              f"on its quantities ({dup.qty_disposed:g}->"
                              f"{dup.qty_received:g} vs {ev.qty_disposed:g}->"
                              f"{ev.qty_received:g}); kept "
                              f"{keep.qty_disposed:g}->{keep.qty_received:g}. "
                              f"Check which statement is current.",
                              file=stream or sys.stderr)
                    holdings[holdings.index(dup)] = keep
            else:
                dup = next((h for h in holdings
                            if _same_quantities(ev, h)
                            and _same_listing(ev, h)), None) or next(
                    (h for h in seen if _same_quantities(ev, h)
                     and _same_listing(ev, h)), None)
            if (dup is not None and dup in holdings
                    and _same_quantities(ev, dup)):
                # Equal quantities but different values: the copies
                # booked whichever came first, silently (2026-10 audit
                # #104). Keep the larger, whatever the order, and say
                # what differs.
                keep = _larger_copy(dup, ev)
                other = ev if keep is dup else dup
                # Said as "the dropped copy vs the kept one", whatever
                # the input order.
                diffs = _value_differences(other, keep)
                if diffs:
                    who = (f"broker account "
                           f"{_mask_account(ev.broker_account)}"
                           if ev.broker_account
                           else "an unnamed broker account")
                    emit_line(f"warning: ATTENTION: corp-action {eid}: two statements "
                              f"of {who} agree on its quantities but "
                              f"disagree on its values ({'; '.join(diffs)}); "
                              f"kept the copy with FMV {M.shown(keep.fmv, 2):.2f}. "
                              f"Check which statement is current.",
                              file=stream or sys.stderr)
                    holdings[holdings.index(dup)] = keep
            seen.append(ev)
            if dup is None:
                holdings.append(ev)
        if len(holdings) == 1:
            out.append(holdings[0])
            continue
        merged: List[CorporateAction] = []
        for h in holdings:
            tgt = next((m for m in merged
                        if m.currency == h.currency
                        and m.target_currency == h.target_currency
                        and (m.target_fmv_currency or m.target_currency)
                        == (h.target_fmv_currency or h.target_currency)
                        and not (h.action_type == 'spinoff'
                                 and (m.cil_mixed or h.cil_mixed))
                        and not _sizes_differ(m, h)
                        # (A copy with no cash in lieu has no currency:
                        # it joins either way round, TJ-1136.)
                        and (not _cil_currency(m) or not _cil_currency(h)
                             or _cil_currency(m) == _cil_currency(h))), None)
            if tgt is None:
                merged.append(h)
                continue
            merged[merged.index(tgt)] = _copies_added(tgt, h)
        accts = ', '.join(_mask_account(h.broker_account) or '(unnamed)'
                          for h in holdings)
        emit_line(f"note: corp-action {eid} is held in {len(holdings)} broker "
                  f"accounts ({accts}) of taxjson account "
                  f"{holdings[0].account!r}; their quantities are combined "
                  f"(one election covers all of them).",
                  file=stream or sys.stderr)
        out.extend(merged)
    return out


def _copies_added(tgt: CorporateAction, h: CorporateAction) -> CorporateAction:
    """The event of two broker accounts' copies `tgt` and `h` of one
    event id: their shares, values and cash in lieu added
    (combine_broker_copies)."""
    import dataclasses
    # Each account's cash on the day it was paid: the first day
    # alone sold a January fraction in December (TJ-5057).
    parts = dated_cil_parts(_own_cil_parts(tgt) + _own_cil_parts(h))
    # (A merger's copy whose export states no fraction for its cash leaves
    # the sum unsized; cash in two currencies, one copy's or the two copies',
    # leaves the cash of both unsold.)
    merger = tgt.action_type == 'merger'
    unsized = (merger and not (tgt.ratio_stated and h.ratio_stated)
               and any(c.cash_in_lieu >= 0.005 and c.fraction_in_lieu <= 1e-9
                       for c in (tgt, h)))
    mixed = ' and '.join(filter(None, (c.cil_mixed or (
        f"{M.shown(c.cash_in_lieu, 2):,.2f} {c.cash_in_lieu_currency}"
        if c.cash_in_lieu >= 0.005 else '') for c in (tgt, h)))
        ) if (tgt.cil_mixed or h.cil_mixed
              or len({_cil_currency(c) for c in (tgt, h)} - {''}) > 1) else ''
    if mixed:
        parts = []
    back = ', '.join(filter(None, (c.cil_taken_back or (
        _mask_account(c.broker_account) or '(unnamed)'
        if merger and c.cil_row_key and (c.cash_in_lieu or 0.0) < 0.005
        and not c.cil_mixed else '') for c in (tgt, h))))
    # Named by the rows of the copy whose cash it is (one in two currencies
    # first); the other's keys stay good on a .tt line.
    keyed = max((tgt, h), key=lambda c: (bool(c.cil_mixed),
                                         (c.cash_in_lieu or 0.0) >= 0.005))
    return dataclasses.replace(
        tgt,
        qty_disposed=tgt.qty_disposed + h.qty_disposed,
        qty_received=tgt.qty_received + h.qty_received,
        fmv=tgt.fmv + h.fmv,
        target_fmv=tgt.target_fmv + h.target_fmv,
        cash_in_lieu=(0.0 if mixed
                      else tgt.cash_in_lieu + h.cash_in_lieu),
        cil_mixed=mixed,
        cil_taken_back=back,
        cil_row_key=keyed.cil_row_key,
        cil_row_copies=(tgt.cil_row_copies if keyed is tgt else
                        h.cil_row_copies + tgt.cil_row_copies),
        cash_in_lieu_currency=(_cil_currency(tgt) or _cil_currency(h)
                               or tgt.cash_in_lieu_currency
                               or h.cash_in_lieu_currency),
        fraction_in_lieu=0.0 if unsized else (
            tgt.fraction_in_lieu + h.fraction_in_lieu),
        holdings=tgt.holdings + h.holdings,
        exchange_rows=tgt.exchange_rows + h.exchange_rows,
        ratio_stated=tgt.ratio_stated and h.ratio_stated,
        # (With parts, the first part's day, always.)
        cash_in_lieu_date=parts[0][0] if parts else min(
            (d for d in (tgt.cash_in_lieu_date, h.cash_in_lieu_date)
             if d), default=''),
        cash_in_lieu_parts=parts,
        cil_broker_booked=(tgt.cil_broker_booked
                           or h.cil_broker_booked),
        # A broker that delivers real fractions (IB) makes the
        # combined quantity exact: inheriting the first copy's
        # flag snapped 4.5 delivered shares to 4 when a
        # whole-share broker's copy came first (2026-10 audit
        # #106; the journal collapse ORs it the same way).
        fractional_delivery=(tgt.fractional_delivery
                             or h.fractional_delivery),
        # What each copy's journal landed, its delivery where it
        # had none (TJ-5537).
        journal_qty=(((tgt.journal_qty or tgt.qty_received)
                      + (h.journal_qty or h.qty_received))
                     if tgt.journal_qty or h.journal_qty else 0.0),
        raw_descriptions=(list(tgt.raw_descriptions)
                          + list(h.raw_descriptions)),
        broker_account='+'.join(
            x for x in (tgt.broker_account, h.broker_account) if x),
        event_id=tgt.event_id)


def join_unasked_mergers(events: List[CorporateAction],
                         unasked: Iterable[str]) -> List[CorporateAction]:
    """`events` with the copies of a merger that `combine_broker_copies` keeps
    apart by their cash's currency added into one, where the event is booked
    without asking (`unasked`, a registered account's) and a copy does not
    size its fraction: no row sells that cash (`sheltered_default_rows`), so
    each copy's SPLIT was of the shares it was delivered, two ratios for one
    merger, and both were applied."""
    out = list(events)
    for eid in {ev.event_id for ev in events if ev.event_id in unasked
                and merger_ratio_needed(ev)}:
        for ev in [e for e in out if e.event_id == eid]:
            tgt = next(e for e in out if e.event_id == eid
                       and (e.currency, e.target_currency)
                       == (ev.currency, ev.target_currency))
            if tgt is not ev:
                out[out.index(tgt)] = _copies_added(tgt, ev)
                out = [e for e in out if e is not ev]
    return out


def _mask_account(acct: str) -> str:
    """Broker account ids are private: first 2 characters + ***."""
    return '+'.join(mask_id(a) for a in acct.split('+')) if acct else ''
