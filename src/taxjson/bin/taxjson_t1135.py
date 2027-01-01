#!/usr/bin/env python3
"""
taxjson_t1135.py

CRA Form T1135 (Foreign Income Verification Statement) helper.

Answers the two questions every Canadian filer with foreign securities has:

  1. Do I need to file T1135 this year?  The test is COST-based: total cost
     amount of all specified foreign property (SFP) exceeding CAD $100,000
     at ANY time in the year (ITA 233.3). This tool runs the gains engine
     over the full transaction history of the taxable accounts in base
     currency, reads each property's cost through the year from the
     engine's pools, and reports the maximum total.

  2. If yes, what goes on the form?  Per foreign property: maximum cost
     amount during the year, cost amount at year end, income (dividends /
     payments in lieu, and the interest an INTEREST row naming the
     property pays), and gain (loss) on disposition — plus per-country
     aggregates for the "held with a Canadian registered securities dealer"
     category-7 style of reporting.

Inputs are the pipeline's TAXABLE `<account>_base.json` files (full history,
already converted to base currency) and, for the income / gain columns, the
year-scoped `<account>_gains.json` (or `_gains_wash.json`) files. Registered
accounts (RRSP/TFSA/...) are excluded from SFP by law — do not pass them as
FILEs; `--sheltered` gives them as superficial-loss context only.

Cost amount is the ACB the gains engine computes: one full-history engine
pass, and its cost timeline (each pool's quantity and cost after every
row that changed it, lib/cost_timeline; backlog TJ-0417) is read day by
day — every superficial loss denied in any year, every option premium and
warrant cost, where the engine applied it.

A security's country is decided in order, and each row says by which
(lib/t1135_issuer): a `T1135 SYMBOL COUNTRY [CATEGORY]` line in the
project's ticker.map; the ISIN an export gives it (its first two
letters: where the issuer is registered) and tobase.map's issuer
country; the same security's ISIN in another account; else, assumed,
its market suffix (.US → USA, .L → GBR, .AX → AUS; .TO/.V/.CN/.NE →
Canadian, i.e. not SFP). Each property's form category (1-6) is 6 for an
option, a futures contract or crypto and 2 for any other listed security
unless a line gives it:

    #     symbol  country  (ISO-3 code, or CA/CAN/CANADA/EXCLUDE to exclude)
    T1135 SAMPLW.US  CA       # interlisted Canadian corp held on NYSE — not SFP
    T1135 GLXY.TO USA      # foreign corp listed on TSX — still SFP
    T1135 SAMPLT.US USA 4  # a US trust's units: category 4

Caveats printed with every report (also see --help):
  - Amounts are COST (ACB-style). That is the correct basis for the filing
    threshold and for the "maximum cost amount" columns; the category-7
    detailed method wants month-end FAIR MARKET VALUE, which needs price
    data this tool does not fetch.
  - Symbols with no market suffix (typically exchange-held crypto) are
    bucketed as country `CRYPTO` and counted toward the threshold —
    crypto held on a foreign exchange is generally SFP; check where it
    is held and map it (`T1135 SYMBOL <ISO3>` or `T1135 SYMBOL CA`)
    in ticker.map.

  - The verdict is on these books alone: specified foreign property
    held outside them (a foreign bank account or cash, shares held in
    certificate form, a foreign rental property, ...) counts toward the
    same $100,000 and is not seen — add its cost by hand.
  - Before Dec 31 the figures run only to the last date in the books:
    a "below the threshold" verdict is provisional until the year ends.

Usage:
    taxjson-t1135 --year 2025 margin_base.json crypto_base.json \\
        --gains margin_gains.json --gains crypto_gains.json \\
        [--sheltered sheltered_base.json] [--option-premium-timing grant] \\
        [--map ticker.map] [--threshold 100000] [--json]

Or through the project wrapper (recommended):  `tjs t1135`
"""

from taxjson.lib.out import unwrapped as _unwrapped
from taxjson.lib.stage_msg import emit_line
from taxjson.lib.markets_data import known_suffixes as _known_sfx
import argparse
import contextlib
import io
import math
import re
import sys
from decimal import Decimal
from pathlib import Path
from taxjson.lib.cli_diag import guard_main, tax_year
from taxjson.lib.corporate_timeline import SPLIT_DATES, at_split_dates, split_copies
from taxjson.lib.futures import is_plain_future
from taxjson.lib.numeric import positive_float_arg, round_half_up
from taxjson.lib.report_fmt import fmt_money
from taxjson.model import money as M
from taxjson.model.result import GainRow
from taxjson.lib.exchange_rates import norm_currency
from taxjson.lib import cost_timeline as _CT
from taxjson.lib import out as _out
from taxjson.lib import t1135_issuer as _TI
from taxjson.lib.t1135_closes import Closes, unmarked
from taxjson.lib.t1135_rows import Rows
from taxjson.lib.unbacked_close import OPENINGS_KEY
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from taxjson.lib.exit_codes import EXIT_INPUT, EXIT_OK
from taxjson.lib.json_contract import Said, with_said

# Filing threshold: ITA 233.3(1) "reporting entity" — SFP total cost more
# than $100,000 CAD at any time in the year requires the form. The
# simplified (Part A) vs detailed (Part B) split at $250,000 (reached at
# any time in the year -> Part B) comes from the CRA Form T1135
# instructions, not the Act (S052-16).
FILING_THRESHOLD = 100_000.0
DETAILED_THRESHOLD = 250_000.0

# Market suffix → ISO-3166 alpha-3 country of the exchange: the country
# a security is ASSUMED to be of when no T1135 line and no ISIN says
# (lib/t1135_issuer's last step).
# The market data's one venue table (lib/markets); a Canadian exchange
# is None — not specified foreign property (.VN was a '??' REVIEW here,
# audit A2-1077).
from taxjson.lib.markets import suffix_country as _sfx_country  # noqa: E402
_SUFFIX_COUNTRY: Dict[str, Optional[str]] = {
    _s: (None if _sfx_country(_s) == "CAN" else _sfx_country(_s))
    for _s in _known_sfx()}

# Actions that never move a position or its cost. Mirrors the engines'
# non-capital skip list (engine/ca/walk.py, engine/us/wash.py) minus
# ADJUST/SPLIT/OPENING_BALANCE which we do consume.
_NON_CAPITAL = ("DIVIDEND", "DIVIDEND_IN_LIEU", "TAX", "INTEREST", "FEE",
                "TRANSFER")


# Sentinel country code for symbols we cannot classify (an unknown market
# suffix, or sources that disagree on the issuer's country:
# lib/t1135_issuer). Deliberately ugly so it reads as "review me".
REVIEW = "??"
# The sources that read a country from an ISIN (lib/t1135_issuer): the
# security's own export, or another account's of the same security.
_ISIN_SOURCES = (_TI.ISIN, _TI.LEARNED)

# The override COUNTRY vocabulary (S051-16) is lib/t1135_country's.
# Bucket for suffix-less symbols — equity parsers always stamp a market
# suffix, so these are crypto. Crypto held on a foreign exchange is
# generally specified foreign property (funds/intangibles held outside
# Canada); where it is held decides the country, which the books don't
# carry — so it is counted toward the threshold and flagged for review.
CRYPTO = "CRYPTO"

# The form's six categories of specified foreign property (its Part B):
# each property row carries one (tax-logic CA-RPT-18).
CATEGORY_NAMES = {
    1: "funds held outside Canada",
    2: "shares of non-resident corporations",
    3: "indebtedness owed by non-residents",
    4: "interests in non-resident trusts",
    5: "real property outside Canada",
    6: "other property outside Canada",
}


# ---------------------------------------------------------------- loading

# Thin alias so existing importers (tests, taxjson_reconcile_slips)
# keep working; the implementation is the shared report-layer loader.
def load_json(path: Path) -> Any:
    # The shared work/ contract (lib/json_input): a wrong-shape book or
    # gains file is a ValueError naming it, not a traceback (S042-18).
    from taxjson.lib.json_input import read_work_doc
    return read_work_doc(path)


def _pool_cut_ids(path: Path, rows: List[Dict[str, Any]]) -> set:
    """The ids of the rows of a work/<account>_base.json that the pass
    across accounts cut at the account's snapshot: walked through another
    account's rename they sat beside the snapshot's shares and raised the
    year's maximum cost (backlog TJ-1168). Empty for any other file."""
    from taxjson.lib.positions_check import blended_pool_rows, without_pool_cut
    name = Path(path).name
    if not name.endswith("_base.json"):
        return set()
    acct = name[:-len("_base.json")]
    kept = without_pool_cut(rows, blended_pool_rows(Path(path).parent, acct),
                            acct)
    if len(kept) == len(rows):
        return set()
    return {r.get("id") for r in rows} - {r.get("id") for r in kept}


def load_transactions(paths: List[Path],
                      phantoms: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Every row of the base files. With `phantoms` (the project's
    the project folder of the .tt OPENING cost=unknown lines; the parameter keeps its pre-rename name) each
    file first gets the missing-history OPENING_BALANCE rows the gains
    stage synthesizes for it (missing_history.
    synthesize_openings, per book like pipeline.prepare_books) — without
    them a sale with cut-off history opened a fake short that the next
    real purchases covered at zero cost, so their cost never reached the
    max-cost or Dec-31 columns (R1-321)."""
    txs: List[Dict[str, Any]] = []
    ph = None
    if phantoms is not None:
        from taxjson.lib.missing_history import load_missing_history
        ph = load_missing_history(phantoms)
    for p in paths:
        try:
            raw = load_json(p)
            if isinstance(raw, dict) and "transactions" not in raw:
                # Read as an empty book: 'no T1135 required' (S033-01).
                raise ValueError(f"{p}: no 'transactions' list — not a "
                                 f"taxjson base book")
        except ValueError as e:
            # A truncated / wrong-shape base book: one line, not a
            # traceback (S042-18). OSError keeps guard_main's message.
            from taxjson.lib.cli_diag import error as _error
            _error("taxjson-t1135", str(e))
            raise SystemExit(EXIT_INPUT)
        rows = raw.get("transactions", []) if isinstance(raw, dict) else raw
        rows = [t for t in rows if isinstance(t, dict)]
        cut = _pool_cut_ids(p, rows)
        rows = [t for t in rows if not cut or t.get("id") not in cut]
        if ph:
            from taxjson.lib.tx_load import coerce_transaction_row
            from taxjson.lib.missing_history import synthesize_openings
            objs = [coerce_transaction_row(t, i, str(p))
                    for i, t in enumerate(rows)]
            objs, _log = synthesize_openings(objs, ph)
            rows = [o.to_dict() for o in objs]
        txs.extend(rows)
    return txs


def load_overrides(path: Optional[Path]) -> Dict[str, Optional[str]]:
    """The T1135 domicile overrides of a ticker.map: its `T1135 SYMBOL
    COUNTRY` lines as {SYMBOL: ISO3 code, or None for "not foreign
    property" (CA/CAN/CANADA/EXCLUDE)} — the vocabulary of the old
    t1135.map (lib/t1135_country). A BOM is fine; symbols are
    upper-cased (R1-212).

    A T1135 line that cannot be read (a COUNTRY outside the vocabulary
    — S051-16 —, a wrong shape, one symbol given two countries) or a
    line with no keyword (an old t1135.map line pasted in as is) stops
    the tool naming it: the old file skipped such a line with a warning
    and the symbol silently kept its listing-suffix country, which can
    flip the filing verdict. Other lookup lines' problems are `tjs
    run`'s to refuse; they do not stop T1135."""
    if path is None:
        return {}
    from taxjson.lib.cli_diag import InputContentError
    from taxjson.lib.t1135_country import override_value
    from taxjson.lib.ticker_map import read_side_rules
    rules = read_side_rules(path)
    if rules.t1135_problems:
        raise InputContentError(_overrides_problem(Path(path),
                                                   rules.t1135_problems))
    return {sym: override_value(code) for sym, code in rules.t1135.items()}


def load_categories(path: Optional[Path]) -> Dict[str, int]:
    """The T1135 categories of a ticker.map's `T1135 SYMBOL COUNTRY
    CATEGORY` lines, {SYMBOL: 1-6}. load_overrides has refused a map
    whose T1135 lines cannot be read."""
    if path is None:
        return {}
    from taxjson.lib.ticker_map import read_side_rules
    return dict(read_side_rules(path).t1135_category)


# side_rules_from_text's no-keyword problem: its place, the line.
_NO_KEYWORD_RE = re.compile(r"^(?P<where>\S+:\d+): line has no ticker\.map "
                            r"keyword \([^)]*\): (?P<line>.*)$")


def _overrides_problem(path: Path, problems: List[str]) -> str:
    """The one-line refusal of a ticker.map whose T1135 lines cannot be
    read: the first problem by its line (`ticker.map:54`, not the
    absolute path), what to write, `tjs migrate` only when an old
    t1135.map is there to convert — it was named for every problem, and
    then said "nothing to migrate" (backlog TJ-0083)."""
    first = problems[0]
    more = len(problems) - 1
    m = _NO_KEYWORD_RE.match(first)
    if m:
        words = m["line"].strip("'\"").split()
        head = f"{m['where']}: {m['line']} has no ticker.map keyword"
        fix = ("a T1135 override is a `T1135 SYMBOL COUNTRY` line"
               + (f" (`T1135 {' '.join(words)}`)" if len(words) == 2
                  else "")
               + "; another line: fix it or delete it")
    else:
        head = first
        fix = "T1135 overrides are `T1135 SYMBOL COUNTRY` lines"
    if (path.parent / "t1135.map").exists():
        fix += " (`tjs migrate` converts the old t1135.map)"
    return (head + (f" (and {more} more)" if more else "") + " — " + fix)


# ---------------------------------------------------------------- classify

def classify_country(symbol: str,
                     overrides: Dict[str, Optional[str]]) -> Optional[str]:
    """Country code for a symbol, or None when it is not specified foreign
    property (Canadian, or user-excluded). Options classify by their own
    market suffix — the OCC symbol carries it (SAMPLG250117C00150000.US)."""
    if symbol in overrides:
        return overrides[symbol]
    if "." in symbol:
        suffix = symbol.rsplit(".", 1)[1].upper()
        if suffix in _SUFFIX_COUNTRY:
            return _SUFFIX_COUNTRY[suffix]
        return REVIEW
    # No suffix: equities parsers always stamp one, so this is almost
    # certainly crypto (exchange-held crypto is generally SFP per CRA).
    return CRYPTO


def _by_listing(symbol: str) -> Optional[str]:
    """What a symbol's listing alone says (classify_country with no
    line): the last step of a country's order, `assumed`
    (lib/t1135_issuer; tax-logic CA-RPT-02)."""
    return classify_country(symbol, {})


def foreign_isin_symbols(decisions: List[Any]) -> Dict[str, str]:
    """{symbol: country} of the shares on a Canadian listing that an
    ISIN puts on the form (`decisions`: lib/t1135_issuer.Decision, the
    year's): a non-resident corporation's shares are specified foreign
    property wherever they are listed (tax-logic CA-RPT-02; backlog
    TJ-0455, TJ-4957). The ISIN decides; the report names them, with
    the line to add by someone who knows otherwise."""
    return {d.symbol: d.country for d in decisions
            if d.source in _ISIN_SOURCES and d.listing is None
            and d.country not in (None, REVIEW)}


def issuer_mismatch_symbols(decisions: List[Any]
                            ) -> Dict[str, Tuple[str, Optional[str]]]:
    """{symbol: (its listing's country, the country its ISIN decides:
    ISO alpha-3, None for Canada, not foreign property)} of the shares
    on a foreign listing whose ISIN names another country (an Irish
    issuer on a US exchange, a Canadian one listed only in New York;
    backlog TJ-4958, TJ-4957). Named like foreign_isin_symbols'."""
    return {d.symbol: (str(d.listing), d.country) for d in decisions
            if d.source in _ISIN_SOURCES
            and d.listing not in (None, REVIEW, CRYPTO)
            and d.country != REVIEW and d.country != d.listing}


def property_category(symbol: str, categories: Dict[str, int],
                      kinds: Dict[str, str]) -> Tuple[Optional[int], str]:
    """A property's T1135 category and where it comes from (tax-logic
    CA-RPT-18): the ticker.map line's (`T1135 SYMBOL COUNTRY CATEGORY`);
    6 for crypto (no market suffix, as classify_country reads it), an
    option or a futures contract; none for a security the interlisted
    master records as units or a fund (`kinds`, lib/tobase_map.
    t1135_kinds), named for the user to set; else 2, a listed security
    taken as a corporation's shares."""
    from taxjson.lib.option_symbols import is_option_symbol
    if symbol in categories:
        return categories[symbol], "ticker.map"
    if "." not in symbol:
        return 6, "crypto"
    if is_option_symbol(symbol) or is_plain_future(symbol):
        return 6, "derivative"
    if symbol in kinds:
        return None, kinds[symbol]
    return 2, "listing"


# ---------------------------------------------------------------- custody

# The pool key of an account's cash in one currency (lib/t1135_cash;
# tax-logic CA-RPT-20): no listing suffix, no symbol of the books.
CASH_PREFIX = "CASH:"


def cash_key(currency: str, account: str) -> str:
    return f"{CASH_PREFIX}{str(currency).upper()}:{account}"


def load_cash(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    """The `--cash FILE` document (lib/t1135_cash.cash_doc), None
    without one; one that cannot be read stops the tool naming it."""
    if path is None:
        return None
    import json as _json
    from taxjson.lib import t1135_cash as _TC
    from taxjson.lib.cli_diag import InputContentError
    try:
        doc = _json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise InputContentError(f"{path}: the T1135 cash document cannot "
                                f"be read ({e})")
    bad = _TC.check(doc)
    if bad:
        raise InputContentError(f"{path}: {bad}")
    return doc


def cash_mismatch(cash: Optional[Dict[str, Any]], year: int,
                  base_currency: str, tax_date: str) -> Optional[str]:
    """What makes the `--cash` document `cash` another report's (None
    when it is this one's, or there is none): its year, its base
    currency (its costs are in it) or the date basis its days are on
    (backlog TJ-0627, TJ-0772). A document of another year carried its
    points through this one, and one in US dollars was read as
    Canadian dollars."""
    if cash is None:
        return None
    basis = str(cash.get("basis") or "settle")
    if basis != tax_date:
        return f"is dated on the {basis} basis, --tax-date is {tax_date}"
    try:
        cyear = int(cash.get("year"))
    except (TypeError, ValueError):
        cyear = None
    if cyear != int(year):
        return (f"is for the year {cash.get('year')!r}, the report for "
                f"{year}")
    cur = str(cash.get("currency") or "").strip().upper()
    if cur != str(base_currency).strip().upper():
        return (f"has its costs in {cur or 'no currency'}, the report in "
                f"{str(base_currency).upper()}")
    return None


class Custody:
    """A Canadian issuer's shares, and the options listed in Canada or
    booked under a Canadian listing (backlog TJ-6509), held with a
    custodian outside Canada (an account's `custodian_country` in
    taxjson.toml, --custodian): specified foreign property, category 6,
    under the custodian's country (tax-logic CA-RPT-02, CA-RPT-18;
    backlog TJ-0369). The same symbol held in Canada is not.

    The engine pools identical shares over every taxable account (s.47),
    so such an account's part of a pool of a symbol that is not foreign
    property (a Canadian listing, or a `T1135 SYMBOL CA` line) is its
    share of the pooled ACB: its own units held long that day
    (`long_at`, from its books as `tjs list --date` apportions a pool)
    times the pool's cost per unit, under a key of its own,
    SYMBOL@ACCOUNT (`keys`: {key: (symbol, account, country)};
    walk_costs). A futures contract keeps its symbol.

    An account's own short is a pool of its own in the engine (a share
    short the broker marks, a written option: CA-DISP-04, CA-OPT-12) and
    takes nothing off its long: `shorts`, the cost timeline's part of
    that name, gives it back (backlog TJ-6507). The units of a trade
    marked CLOSE that closed a position opened before the files moved
    nothing of the account's: `openings`, the engine's record of them
    (lib/unbacked_close OPENINGS_KEY), takes them out of the row (backlog
    TJ-6520).

    A split the engine applied on another copy's earlier date (another
    account's, a registered account's: CA-CORP-12) is walked on that date
    (`split_dates`: the engine's {row id: moment applied}, `at_split_dates`),
    as `tjs list --date` walks it (backlog TJ-6029)."""

    SEP = "@"

    def __init__(self, custody: Optional[Dict[str, Optional[str]]],
                 overrides: Dict[str, Optional[str]],
                 rows: List[Dict[str, Any]] = (),
                 split_dates: Optional[Dict[str, Any]] = None,
                 openings: Iterable[Dict[str, Any]] = (),
                 shorts: Optional[Dict[str, Any]] = None) -> None:
        self.custody = {str(a): c for a, c in (custody or {}).items() if c}
        self.overrides = overrides
        self.keys: Dict[str, Tuple[str, str, str]] = {}
        # The cash rows (tax-logic CA-RPT-20, lib/t1135_cash): {key:
        # (currency, account, country)}, and the coins whose rows are
        # an account's US-dollar cash ({(account, COIN): key}: a USD
        # stablecoin's reward is that cash's income, CA-CRYPTO-02).
        self.cash_rows: Dict[str, Tuple[str, str, str]] = {}
        self.cash_coins: Dict[Tuple[str, str], str] = {}
        # (`rows`: less the stock dividend rows the gains run booked as no
        # shares, build_report's `booked_rows`: CA-STKDIV-02, TJ-5282)
        self.given = at_split_dates(list(rows), dict(split_dates or {})) or []
        self.openings = list(openings or ())
        self._rows = _less_unbacked(self.given, self.openings)
        # {(account, symbol): [(date, seq, its units short)]}
        self._shorts: Dict[Tuple[str, str], List[Tuple[str, int, float]]] = {}
        for r in _CT.rows(shorts or {}):
            self._shorts.setdefault(
                (str(r.get("account") or ""), str(r.get("symbol") or "")), []).append(
                (str(r.get("date") or ""), int(r.get("seq") or 0),
                 max(-float(r.get("qty") or 0.0), 0.0)))
        self._books: Dict[str, List[Dict[str, Any]]] = {}
        # (account, symbol, basis) -> (the rows that move those units,
        # their days); (account, symbol, day, basis) -> units.
        self._held: Dict[Tuple[str, str, str],
                         Tuple[List[Dict[str, Any]], List[str]]] = {}
        self._units: Dict[Tuple[str, str, str, str], float] = {}

    def canadian(self, symbol: str) -> bool:
        """A share or an option whose holding in Canada is not foreign
        property."""
        return (bool(symbol) and "." in symbol
                and classify_country(symbol, self.overrides) is None
                and not is_plain_future(symbol))

    def key(self, symbol: str, account: str) -> str:
        k = f"{symbol}{self.SEP}{account}"
        self.keys[k] = (symbol, account, self.custody[account])
        self.overrides[k] = self.custody[account]
        return k

    def key_of(self, symbol: str, account: str) -> str:
        """The pool key of `symbol` held in `account` (a USD stablecoin
        whose account's cash is a row: that row's)."""
        ck = self.cash_coins.get((account, str(symbol).upper()))
        if ck:
            return ck
        if account in self.custody and self.canadian(symbol):
            return self.key(symbol, account)
        return symbol

    def cash(self, currency: str, account: str, country: str) -> str:
        """The key of `account`'s cash in `currency`, a row under
        `country` (CRYPTO or ISO alpha-3)."""
        k = cash_key(currency, account)
        self.cash_rows[k] = (currency, account, country)
        self.overrides[k] = country
        return k

    def base(self, key: str) -> str:
        """The books' symbol a pool key is of (a cash key: itself)."""
        return self.keys[key][0] if key in self.keys else key

    def symbol(self, key: str) -> str:
        if key in self.cash_rows:
            return f"{self.cash_rows[key][0]} cash"
        return self.base(key)

    # The rows that move an account's units (as balance_on reads them).
    MOVES = ("BUYSELL", "ASSIGN", "OPENING_BALANCE", "TRANSFER", "SPLIT")

    def book(self, account: str) -> List[Dict[str, Any]]:
        """The rows that move `account`'s units: its own, and another
        account's split or rename of a Canadian issuer its own books do
        not carry (a .tt RENAME is recorded once; a merger's
        per-account ratio is the account's own row)."""
        if account in self._books:
            return self._books[account]
        from datetime import date as _d
        from taxjson.lib.corporate_timeline import (SPLIT_DATE_WINDOW_DAYS,
                                                    normalize_symbol_new)

        def _event(t: Dict[str, Any]) -> Tuple[str, str]:
            sym = str(t.get("symbol") or "")
            return sym, normalize_symbol_new(sym, t.get("symbol_new"))

        def _day(t: Dict[str, Any]) -> Optional[Any]:
            try:
                return _d.fromisoformat(str(t.get("date") or "")[:10])
            except ValueError:
                return None
        moves = [t for t in self._rows
                 if (t.get("action") or "").upper() in self.MOVES]
        own = [t for t in moves if str(t.get("account") or "") == account]
        own_splits: Dict[Tuple[str, str], List[Any]] = {}
        for t in own:
            if (t.get("action") or "").upper() == "SPLIT":
                own_splits.setdefault(_event(t), []).append(_day(t))
        book = list(own)
        for t in moves:
            if (str(t.get("account") or "") == account
                    or (t.get("action") or "").upper() != "SPLIT"
                    or not self.canadian(str(t.get("symbol") or ""))):
                continue
            d = _day(t)
            if any(o is None or d is None
                   or abs((o - d).days) <= SPLIT_DATE_WINDOW_DAYS
                   for o in own_splits.get(_event(t), ())):
                continue                # the account's own copy
            book.append(dict(t, account=account))
        self._books[account] = book
        return book

    def _held_rows(self, account: str, symbol: str, basis: str
                   ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """The rows of `account`'s book that can move its units of
        `symbol` (those of the symbol and of every symbol a rename led
        to it from), and their days on `basis`."""
        hk = (account, symbol, basis)
        if hk not in self._held:
            book = self.book(account)
            names = {symbol}
            grew = True
            while grew:
                grew = False
                for t in book:
                    if ((t.get("action") or "").upper() == "SPLIT"
                            and str(t.get("symbol_new") or "") in names
                            and str(t.get("symbol") or "") not in names):
                        names.add(str(t.get("symbol") or ""))
                        grew = True
            rows = [t for t in book if str(t.get("symbol") or "") in names]
            self._held[hk] = (rows, sorted({_tx_date(t, basis)
                                            for t in rows
                                            if _tx_date(t, basis)}))
        return self._held[hk]

    def units(self, account: str, symbol: str, date: str,
              basis: str = "settle") -> float:
        """`account`'s units of `symbol` at the end of `date` (on
        `basis`), from its books (unit_balance.
        balance_on, as taxjson-split-gains apportions a pooled
        inventory)."""
        from bisect import bisect_right
        from taxjson.lib.unit_balance import balance_on
        rows, days = self._held_rows(account, symbol, basis)
        i = bisect_right(days, date) - 1
        if i < 0:
            return 0.0
        # The units change only on a row's date: the last one on or
        # before `date` stands for it.
        uk = (account, symbol, days[i], basis)
        if uk not in self._units:
            self._units[uk] = balance_on(rows, symbol, days[i],
                                         date_basis=basis)
        return self._units[uk]

    # The rows whose units a day's step can be placed between: a trade
    # or a move of the symbol itself (an opening, a rename's earlier
    # symbol on the day: the day's end is used; the symbol's own split:
    # `units_at`).
    _PLACEABLE = ("BUYSELL", "ASSIGN", "TRANSFER")

    def units_at(self, account: str, symbol: str, date: str,
                 basis: str, seq: Optional[int],
                 seq_of: Dict[str, int]) -> float:
        """`account`'s units of `symbol` just after the engine's step
        `seq` on `date`: its units at the end of the day less its rows
        of that day the engine walks after the step (`seq_of`: {row
        id: seq}, the timeline's row_seqs). A purchase and its sale in
        one day are held between them: the day's end (none) applied to
        the step that holds them put their cost in the excluded
        remainder, and the at-any-time threshold test missed it
        (backlog TJ-0646). On a day the symbol splits (no rename), a step
        before the split's (`_split_step`: the copy the engine walked,
        whichever account's) is the units of the day before and the day's
        rows walked up to it (one settling that day, traded earlier:
        CA-DATE-14); the day's end stood for the split's step too. An
        account's later copy of a split (`split_copies` per account, as
        its walk takes it) is none of the day's. The day's end where the
        step, the split or one of the day's rows cannot be placed."""
        return self._units_at(account, symbol, date, basis, seq, seq_of)[0]

    def _units_at(self, account: str, symbol: str, date: str,
                  basis: str, seq: Optional[int],
                  seq_of: Dict[str, int]) -> Tuple[float, bool]:
        """(units_at's units, whether they are the step's: False where the
        day's end stands for it)."""
        u = self.units(account, symbol, date, basis)
        if seq is None or not seq_of:
            return u, False
        rows, days = self._held_rows(account, symbol, basis)
        day = [t for t in rows if _tx_date(t, basis) == date]
        if not day:
            return u, False
        first = min(str(t.get("date") or date) for t in day)
        splits = [t for t in rows if (t.get("action") or "").upper() == "SPLIT"
                  and first <= _tx_date(t, basis) <= date]
        if splits:
            # A later copy of an event the account's walk applies once, on
            # its earliest copy, is no split of its day (TJ-6059).
            dup = split_copies(rows, per_account=True)
            splits = [t for t in splits if id(t) not in dup]
        if any(not (_tx_date(t, basis) == date == str(t.get("date") or "")
                    and self._plain_split(t, symbol)) for t in splits):
            return u, False         # a settle-lagged row's split, a rename's
        split = self._split_step(symbol, date, basis, seq_of) if splits else None
        if splits and split is None:
            return u, False         # no copy of the day placed
        before = split is not None and seq < split
        moved = 0.0
        for t in day:
            if (t.get("action") or "").upper() == "SPLIT":
                continue            # (the day's split: `split`)
            s = seq_of.get(str(t.get("id") or ""))
            if (s is None or str(t.get("symbol") or "") != symbol
                    or (t.get("action") or "").upper()
                    not in self._PLACEABLE):
                return u, False
            if split is not None and (s < split) != (str(t.get("date") or "") < date):
                return u, False     # walked on the other side of the split
            try:
                q = float(t.get("quantity") or 0.0)
            except (TypeError, ValueError):
                return u, False
            if before and s <= seq:
                moved += q
            elif not before and s > seq:
                moved -= q
        if before:
            from bisect import bisect_left
            i = bisect_left(days, date) - 1
            return (self.units(account, symbol, days[i], basis) if i >= 0 else 0.0) + moved, True
        return u + moved, True

    def long_at(self, account: str, symbol: str, date: str, basis: str,
                seq: Optional[int], seq_of: Dict[str, int]) -> float:
        """The units of `symbol` `account` holds long at `units_at`'s moment,
        beside a pool that is long: its books' balance nets its own short
        there (a share short the broker marks, contracts it wrote), which the
        engine keeps in a pool of its own and never takes off the long
        (backlog TJ-6507)."""
        u, placed = self._units_at(account, symbol, date, basis, seq, seq_of)
        short = 0.0
        for d, n, q in self._shorts.get((account, symbol), ()):
            if d > date or (d == date and placed and seq is not None and n > seq):
                break
            short = q
        return u + short

    @staticmethod
    def _plain_split(t: Dict[str, Any], symbol: str) -> bool:
        """`t` is a SPLIT of `symbol` that keeps its symbol (no rename)."""
        return ((t.get("action") or "").upper() == "SPLIT"
                and str(t.get("symbol") or "") == symbol
                and str(t.get("symbol_new") or "").strip() in ("", symbol))

    def _split_step(self, symbol: str, date: str, basis: str,
                    seq_of: Dict[str, int]) -> Optional[int]:
        """The engine's step of `symbol`'s split on `date`: that of the
        copy it walked, any taxable account's (the first account's by
        name among copies of one date, CA-CORP-12; each placed on the
        date the engine applied it, `at_split_dates`). None where no copy
        of the day is one of its steps."""
        return min((seq_of[str(c.get("id"))] for c in self._rows
                    if self._plain_split(c, symbol) and _tx_date(c, basis) == date
                    and str(c.get("id") or "") in seq_of), default=None)

    def change_dates(self, basis: str = "settle") -> Dict[str, set]:
        """{date: the Canadian symbols a custody account's rows move
        that day} — a move between your own accounts leaves the pool as
        it was, yet changes the account's share of it."""
        out: Dict[str, set] = {}
        for acct in self.custody:
            for t in self.book(acct):
                d = _tx_date(t, basis)
                for s in (t.get("symbol"), t.get("symbol_new")):
                    if d and s and self.canadian(str(s)):
                        out.setdefault(d, set()).add(str(s))
        return out


def _less_unbacked(rows: List[Dict[str, Any]],
                   openings: Iterable[Dict[str, Any]]
                   ) -> List[Dict[str, Any]]:
    """`rows`, each trade marked CLOSE less the units that closed a position
    opened before the files (`openings`, the engine's record: {"close": the
    id of the row, or of the part of it the account did not back, its own
    and "#2" (engine/ca/router `_unbacked_parts`); "quantity": the opening's
    signed units, the trade's the other way}). The engine books neither them
    nor their opening into the account's position; the row alone took them
    off its next purchase (backlog TJ-6520). A row that settles after a split
    it was traded before states its units of before it, the engine those of
    after, whatever the date basis (`_settle_lag_factors`)."""
    from taxjson.lib.unit_balance import _settle_lag_factors
    openings = list(openings or ())
    if not openings:
        return rows
    ids = {str(t.get("id") or "") for t in rows}
    back: Dict[str, float] = {}
    for e in openings:
        k = str(e.get("close") or "")
        k = k if k in ids else k.removesuffix("#2")
        back[k] = back.get(k, 0.0) + float(e.get("quantity") or 0.0)
    factor = _settle_lag_factors(rows)
    return [dict(t, quantity=float(t.get("quantity") or 0.0)
                 + back[str(t["id"])] / factor.get(id(t), 1.0))
            if str(t.get("id") or "") in back else t for t in rows]


# ---------------------------------------------------------------- cost walk

class _Pool:
    __slots__ = ("symbol", "qty", "cost", "tainted", "max_cost_in_year")

    def __init__(self, symbol: str = "") -> None:
        self.symbol = symbol
        self.qty = 0.0
        self.cost = Decimal(0)
        self.tainted = False           # missing-history OPENING_BALANCE — unknown ACB
        self.max_cost_in_year = 0.0

    def eps(self, *scales: float) -> float:
        """The quantity under which this pool is flat: the engine's own
        tolerance (pool_eps.pool_qty_eps) — 1e-6 for shares and options;
        for a coin only float noise, since a holding of a millionth of
        a coin is property with a cost amount (2026-10 filing audit F5:
        the share epsilon dropped it from the T1135)."""
        from taxjson.lib.pool_eps import pool_qty_eps
        return pool_qty_eps(self.symbol, self.qty, *scales)

    def held_long(self) -> bool:
        """A long holding: more than the flat tolerance, or a sub-micro
        position that carries a real cost (engine/ca/pools.pool_is_flat,
        CA-ACB-01; backlog TJ-0649: bought or consolidated into a
        fraction of a share, its cost amount was left out)."""
        from taxjson.engine.ca.pools import pool_is_flat
        return self.qty > 0 and not pool_is_flat(self.symbol, self.qty,
                                                 self.cost)

    def cost_amount(self) -> float:
        """Cost amount of PROPERTY HELD: a short position is a liability,
        not property, so only long cost counts."""
        return float(self.cost_exact())

    def cost_exact(self) -> Decimal:
        """cost_amount, in Decimal: what the year's total adds, exactly,
        the maximum rounded half up to the cent at the end. A float sum()
        is compensated from Python 3.12 on, so a total of the floats, and
        the cent the maximum rounded to, differed by Python version; and
        round() of the float decided an exact half cent by its binary
        value (TJ-2791, TJ-2795)."""
        if not self.held_long():
            return Decimal(0)
        return max(self.cost, Decimal(0))


class _Ev:
    """Attribute view of a base-book row for corporate_timeline's
    event_sort_key."""
    __slots__ = ("action", "date", "date_settle", "time", "quantity",
                 "symbol")

    def __init__(self, tx: Dict[str, Any]) -> None:
        self.action = (tx.get("action") or "").upper()
        self.date = tx.get("date") or ""
        self.date_settle = tx.get("date_settle") or ""
        self.time = tx.get("time") or "00:00:00"
        try:
            self.quantity = float(tx.get("quantity") or 0.0)
        except (TypeError, ValueError):
            self.quantity = 0.0
        self.symbol = tx.get("symbol") or ""


def _tx_date(tx: Dict[str, Any], tax_date: str = "settle") -> str:
    if tax_date == "trade":
        return tx.get("date") or tx.get("date_settle") or ""
    return tx.get("date_settle") or tx.get("date") or ""


def _sort_key(tx: Dict[str, Any], tax_date: str = "settle") -> Tuple:
    """The Canada engine's own ladder (ca_main): at one stamp an
    assignment's option leg precedes its stock leg, trades keep the
    book's row order (the export's, CA-DATE-14), and a settle-lagged
    execution precedes a SPLIT on its settle date — the same order the
    engine walked (S008-05)."""
    from taxjson.lib.corporate_timeline import event_sort_key
    if tax_date == "trade":
        return event_sort_key(_Ev(tx), profile="ca_main",
                              date_of=lambda t: t.date or t.date_settle)
    return event_sort_key(_Ev(tx), profile="ca_main")


def _engine_timeline(transactions: List[Dict[str, Any]],
                     tax_date: str = "settle") -> Dict[str, Any]:
    """The Canada engine's cost timeline of `transactions` (base-book
    rows, one book of the taxable accounts): one full-history run, no
    registered context. build_report passes the project pass's own
    timeline instead (full_history_pass)."""
    from taxjson.lib.tx_load import coerce_transaction_row
    # A row with no symbol moves no pool (and the engine refuses it).
    txs = [coerce_transaction_row(r, i, "taxjson-t1135")
           for i, r in enumerate(transactions) if r.get("symbol")]
    return _walk(txs, [], _walk_request(tax_date=tax_date)).get("cost_timeline") or {}


def _walk_request(**given: Any) -> Any:
    """The form's engine request (lib/pipeline `engine_request`, the one
    builder): the Canadian engine over the taxable books' whole history
    (`year=None`, `taxable=True`), no missing-history hint, and its cost
    timeline, which is what the form reads; `given`: the project's
    options, as main read them from its flags."""
    from taxjson.lib.country import CANADA
    from taxjson.lib.pipeline import engine_request
    return engine_request(None, country=CANADA, year=None, taxable=True,
                          phantom_hint=False, cost_timeline=True, **given)


def _walk(txs: List[Any], sheltered: List[Any], req: Any) -> Dict[str, Any]:
    """One engine walk for the form. The engine's diagnostics belong to
    `tjs run` (they would repeat here); a result the superficial-loss
    solver did not converge on is refused, as `tjs t1135`'s entry in
    cli/books_state says (exit 1; lib/pipeline `check_solver`, TJ-5656).
    The walk's stderr is held here, so the result is handed back and the
    refusal said after it, to the real stderr."""
    from taxjson.lib.pipeline import UNCONVERGED_CALLER, check_solver, run_gains
    with contextlib.redirect_stderr(io.StringIO()), _unwrapped():
        res = run_gains(txs, sheltered, (), req, unconverged=UNCONVERGED_CALLER)
    check_solver(res, "taxjson-t1135", refuse=True)
    return res


def _shorts_held_in_year(timeline: Dict[str, Any], year: int,
                         overrides: Dict[str, Optional[str]],
                         custody: Optional["Custody"] = None) -> set:
    """The foreign pool keys the timeline's `shorts` part holds short at
    some point of `year`: its state at the prior Dec 31 and every row of
    the year. A short beside a long, or beside a flat pool holding a
    denied loss's waiting addition, has no row among the pools' (it is in
    that part: lib/cost_timeline; backlog TJ-2712), and is an obligation
    too (CA-RPT-19): walk_costs starts its rows' `short` from it, before
    the walk, so a rename carries the symbol as it carries the pools'
    (backlog TJ-3284). A futures contract's is one as well (backlog
    TJ-6515), and a short of a Canadian issuer in an account held abroad is
    that account's (`custody`; backlog TJ-6514)."""
    from taxjson.lib.pool_eps import pool_qty_eps
    shorts = timeline.get("shorts")
    if not isinstance(shorts, dict):
        return set()
    year_rows = [r for r in _CT.rows(shorts)
                 if f"{year}-01-01" <= str(r.get("date") or "") <= f"{year}-12-31"]
    out: set = set()
    for r in list(_CT.pools_on(shorts, f"{year - 1}-12-31").values()) + year_rows:
        s = str(r.get("symbol") or "")
        q = float(r.get("qty") or 0.0)
        if not s or q >= -pool_qty_eps(s, q):
            continue
        if custody is not None:
            s = custody.key_of(s, str(r.get("account") or ""))
        if classify_country(s, overrides) is not None:
            out.add(s)
    return out


def walk_costs(transactions: List[Dict[str, Any]], year: int,
               overrides: Dict[str, Optional[str]],
               tax_date: str = "settle",
               today: Optional[str] = None,
               timeline: Optional[Dict[str, Any]] = None,
               custody: Optional["Custody"] = None,
               cash: Optional[Dict[str, Dict[str, Any]]] = None,
               same_security: Iterable[Tuple[str, str]] = ()
               ) -> Dict[str, Any]:
    """Per-symbol cost stats for `year` plus the maximum TOTAL foreign
    cost observed in the year (the ITA 233.3 filing-threshold test),
    from the gains engine's own pools: its cost timeline (lib/
    cost_timeline; backlog TJ-0417) — `timeline`, the project pass's
    (build_report), or one engine run over `transactions`. A cost
    amount is the ACB the engine holds (CA-RPT-12): a warrant's or an
    exercised call's cost in the shares it delivered, a premium in the
    stock leg it belongs to, every superficial-loss addition where the
    engine applied it (the replay this walk once was lost the first and
    applied the second early: backlog TJ-0365, TJ-0366).

    `transactions` give the books' last date (`last_date`). `overrides`
    is updated with rename targets of overridden symbols (a ticker change
    keeps its T1135 override, S051-17). Which row a holding is through its
    ticker changes and mergers is lib/t1135_rows' (`rows`, a Rows;
    `same_security`: its).

    With `custody` (Custody), a custody account's part of a pool of a
    Canadian issuer is a pool of its own, SYMBOL@ACCOUNT: its units at
    the end of the day times the pool's cost per unit (s.47: identical
    shares are one pool, their cost amount its ACB), the rest of the
    pool staying under the symbol (tax-logic CA-RPT-02).

    `cash` ({key: {"points": [[date, units, cost]], "unknown"}}, the
    cash rows build_report keys from lib/t1135_cash): an account's cash
    held outside Canada, a pool of its own at the cost of each day's
    end (tax-logic CA-RPT-20), its days on `tax_date`'s basis as the
    engine's (the cash document's `basis`: on trade dates a purchase's
    cash leaves on its trade date, backlog TJ-0627). A day's fall in it
    is taken before that day's engine steps and a rise after them, so
    money that bought a property (or that a sale brought in) is never
    counted twice inside the day. A row of unknown cost is a row even
    with no units."""
    from taxjson.lib.option_symbols import is_option_symbol
    year_start = f"{year}-01-01"
    year_end = f"{year}-12-31"
    if timeline is None:
        timeline = _engine_timeline(transactions, tax_date)
    last_date = max((d for d in (_tx_date(t, tax_date)
                                 for t in transactions)
                     if d and d <= year_end), default="")

    pools: Dict[str, _Pool] = {}
    # Each pool's state per account (Canada's are pooled: account "");
    # a symbol's pool is their sum.
    states: Dict[str, Dict[str, Tuple[float, float, bool]]] = {}
    max_total = Decimal(0)
    max_total_date = ""
    baseline_taken = False
    # Plain futures contracts seen (S008-04): a futures position has no
    # cost amount of its own — nothing is paid to open it (initial
    # margin is a deposit, variation margin settles daily) — so its
    # notional never enters the pools or the threshold test; a
    # superficial loss denied on it and added to the replacement
    # (s.53(1)(f)) is its cost amount (backlog TJ-0505). Options on
    # futures stay at their premium cost.
    futures_seen: set = set()
    # Which row each pool is, and what the year saw of it.
    seen = Rows(same_security)
    seen.short |= _shorts_held_in_year(timeline, year, overrides, custody)

    def total_foreign_cost() -> Decimal:
        return sum((p.cost_exact() for s, p in pools.items()
                    if classify_country(s, overrides) is not None), Decimal(0))

    def snapshot(date: str) -> None:
        nonlocal max_total, max_total_date
        for s, p in pools.items():
            if classify_country(s, overrides) is None:
                continue
            c = p.cost_amount()
            seen.saw(s, long=p.held_long(), short=p.qty < -p.eps(),
                     unknown=p.tainted, future=is_plain_future(s))
            if c > p.max_cost_in_year:
                p.max_cost_in_year = c
        tot = total_foreign_cost()
        if tot > max_total:
            max_total, max_total_date = tot, date

    # The date basis the timeline's rows are dated on: a custody
    # account's units are read on it too.
    basis = str(timeline.get("basis") or tax_date)

    # Which book row each engine step is: a custody account's units at
    # a step inside a day (Custody.units_at; backlog TJ-0646).
    seq_of = _CT.row_seqs(timeline)

    def derive(symbol: str, date: str, seq: Optional[int] = None) -> None:
        """The pools of `symbol` from the engine's state: a custody
        account's share of it (its units held long just after the engine's
        step `seq` on `date`, else at the end of `date`, at most the pool's,
        times the pool's cost per unit; none while the pool is flat or
        on the other side), the rest under the symbol."""
        per = states.get(symbol, {})
        q = sum(v[0] for v in per.values())
        cost = sum(v[1] for v in per.values())
        tainted = any(v[2] for v in per.values())
        shares: Dict[str, float] = {}
        if custody is not None and custody.custody \
                and custody.canadian(symbol):
            from taxjson.lib.pool_eps import pool_qty_eps
            if abs(q) > pool_qty_eps(symbol, q):
                for acct in custody.custody:
                    u = (custody.long_at if q > 0 else custody.units_at)(
                        acct, symbol, date, basis, seq, seq_of)
                    if u * q > 0:
                        shares[acct] = min(abs(u) / abs(q), 1.0)
                tot = sum(shares.values())
                if tot > 1.0:
                    # Two custody accounts' day-end units above an
                    # intra-day pool: their shares of all of it.
                    shares = {a: v / tot for a, v in shares.items()}
            for acct in custody.custody:
                k = f"{symbol}{Custody.SEP}{acct}"
                if acct not in shares and k not in pools:
                    continue
                sh = shares.get(acct, 0.0)
                cp = pools.setdefault(custody.key(symbol, acct), _Pool(k))
                cp.qty = q * sh
                cp.cost = Decimal(str(cost * sh))
                cp.tainted = tainted and sh > 0
                seen.key(k, date, cp.held_long())
        rest = 1.0 - sum(shares.values())
        pool = pools.setdefault(symbol, _Pool(symbol))
        pool.qty = q * rest
        # The timeline's cost is the inventory's (a short's negative):
        # cost_amount() counts a long's only.
        pool.cost = Decimal(str(cost * rest))
        pool.tainted = tainted
        seen.key(symbol, date, pool.held_long())

    def carry(symbol: str, new_symbol: str, date: str, stays: bool) -> None:
        """A rename moves the pool (the target's row follows in the same
        step): the override, the year's maximum and what the year saw
        of it go with it (S051-17). In a merger (`stays`), or a change of
        foreign property into shares that are none, the old row keeps them
        and ends at nil: carried, they raised the partner's, or left the form
        with a maximum over the threshold and no row (backlog TJ-6512)."""
        if symbol in overrides and new_symbol not in overrides:
            overrides[new_symbol] = overrides[symbol]
        pool = pools.pop(symbol, None) or _Pool(symbol)
        old = pools[symbol] = _Pool(symbol)
        foreign = classify_country(symbol, overrides) is not None
        if stays or (foreign and classify_country(new_symbol, overrides) is None):
            old.max_cost_in_year = pool.max_cost_in_year
            return
        dest = pools.setdefault(new_symbol, _Pool(new_symbol))
        dest.max_cost_in_year = max(dest.max_cost_in_year,
                                    pool.max_cost_in_year)
        seen.changed(symbol, new_symbol, date, foreign)

    def apply(r: Dict[str, Any], date: str,
              stays: Callable[[str, str, str], bool]) -> None:
        symbol = str(r.get("symbol") or "")
        if not symbol:
            return
        cost = float(r.get("total_cost") or 0.0)
        if is_plain_future(symbol):
            if date >= year_start \
                    and classify_country(symbol, overrides) is not None:
                futures_seen.add(symbol)
            # Its cost amount is only what the engine added to its ACB:
            # the superficial losses its deferred_wash tallies, never
            # the notional a book off the settlement basis still
            # carries (lib/futures; backlog TJ-0505).
            cost = min(cost, float(r.get("deferred_wash") or 0.0))
        per = states.setdefault(symbol, {})
        per[str(r.get("account") or "")] = (
            float(r.get("qty") or 0.0), cost, bool(r.get("unknown_cost")))
        try:
            seq = int(r.get("seq"))
        except (TypeError, ValueError):
            seq = None
        seen.pool(symbol, date, sum(v[0] for v in per.values()) > 1e-6)
        derive(symbol, date, seq)
        new_symbol = str(r.get("renamed_to") or "")
        if new_symbol and new_symbol != symbol:
            carry(symbol, new_symbol, date, stays(symbol, new_symbol, symbol))
            states[symbol] = {}
            # A custody account's pool goes with it: to its key of the
            # new symbol, or into the symbol when it is foreign itself.
            for acct in (custody.custody if custody is not None else ()):
                k = f"{symbol}{Custody.SEP}{acct}"
                if k in pools or custody.key_of(symbol, acct) == k:
                    carry(k, custody.key_of(new_symbol, acct), date,
                          stays(symbol, new_symbol, k))

    # The engine's steps, by date, and after a day's steps the symbols a
    # custody account's rows moved that day (an own move leaves the pool
    # as it was but moves the account's share of it).
    events: List[Tuple[str, int, Any]] = []
    rows = _CT.rows(timeline)
    i = 0
    while i < len(rows):
        date = str(rows[i].get("date") or "")
        seq = rows[i].get("seq")
        j = i
        while (j < len(rows) and rows[j].get("seq") == seq
               and str(rows[j].get("date") or "") == date):
            j += 1
        events.append((date, 0, rows[i:j]))
        i = j
    n_steps = len(events)
    for key in cash or {}:
        pools.setdefault(key, _Pool(key))
    if custody is not None and custody.custody:
        events += [(d, 1, sorted(syms)) for d, syms
                   in custody.change_dates(basis).items()]
    for key, s in sorted((cash or {}).items()):
        prev = (0.0, 0.0)
        for d, u, c in s.get("points") or []:
            new = (float(u), float(c))
            low = new if new[1] <= prev[1] else prev
            events.append((str(d), -1, [(key, low, bool(s.get("unknown")))]))
            events.append((str(d), 2, [(key, new, bool(s.get("unknown")))]))
            prev = new
    if len(events) > n_steps:
        events.sort(key=lambda e: (e[0], e[1]))     # stable: steps in order
    for date, kind, step in events:
        if date > year_end:
            break
        # First change inside the year: the Jan-1 state (built from all
        # prior rows) itself counts toward the in-year maximum.
        if date >= year_start and not baseline_taken:
            snapshot(year_start)
            baseline_taken = True
        if kind == 0:
            # Rows of one step (a rename empties one pool and fills
            # another) land together before the total is taken; what each
            # one is, is read before them.
            stays = seen.step([(str(r.get("symbol") or ""),
                                str(r.get("renamed_to") or "")) for r in step],
                              date, lambda k: k in pools and (
                                  pools[k].held_long() or pools[k].qty < -pools[k].eps()))
            for r in step:
                apply(r, date, stays)
        elif kind in (-1, 2):
            # An account's cash (CA-RPT-20): its state that day.
            for key, (u, c), unknown in step:
                p = pools.setdefault(key, _Pool(key))
                p.qty, p.cost, p.tainted = u, Decimal(str(c)), unknown
        else:
            for sym in step:
                if sym in states:
                    derive(sym, date)
        if date >= year_start:
            snapshot(date)

    if not baseline_taken:
        # No change fell inside the year — the standing Jan-1 position
        # is still the year's maximum.
        snapshot(year_start)

    # A long option still held after its expiry date (S052-22): the
    # books lack its expiry / exercise row, so its cost stays in the
    # pools — counted (the conservative side) but named, since the
    # contract stopped being property at expiry.
    from taxjson.lib.option_symbols import parse_option_expiry
    # Expired by the year end when it expires ON Dec 31 too (re-audit
    # A2-1121, the R1-37 twin); in an unfinished year, only once its
    # expiry day has passed (it still trades that day).

    def _expired(sym: str) -> bool:
        exp = parse_option_expiry(sym) or "9999"
        return exp <= year_end and (not today or exp < today)
    base = custody.base if custody is not None else str
    expired_held = sorted({
        base(s) for s, p in pools.items()
        if p.qty > p.eps() and is_option_symbol(base(s))
        and classify_country(s, overrides) is not None
        and _expired(base(s))})

    per_symbol = {}
    for s, p in pools.items():
        country = classify_country(s, overrides)
        if country is None:
            continue
        year_end_cost = p.cost_amount()
        # A tainted pool still holding shares is foreign property with an
        # UNKNOWN cost — it must appear (flagged), not silently vanish,
        # even though its tracked cost is 0.
        fut = is_plain_future(s)
        still_held_unknown = p.tainted and p.qty > p.eps() and not fut
        cash_unknown = s in (cash or {}) and bool(cash[s].get("unknown"))
        if p.max_cost_in_year <= 0 and year_end_cost <= 0 \
                and not still_held_unknown and s not in seen.held \
                and not cash_unknown:
            continue
        per_symbol[s] = {
            "country": country,
            "max_cost": round_half_up(p.max_cost_in_year, 2),
            "year_end_cost": round_half_up(year_end_cost, 2),
            "unknown_acb": ((p.tainted or s in seen.unknown) and not fut)
                           or cash_unknown,
            "futures": fut,
        }
    return {
        "per_symbol": per_symbol,
        "max_total_cost": round_half_up(max_total, 2),
        "max_total_date": max_total_date,
        "futures_symbols": sorted(futures_seen),
        "expired_options_held": expired_held,
        "short_only_symbols": seen.short_only(),
        "rows": seen,
        "last_date": last_date,
    }


# ---------------------------------------------------------------- income/gains

class UnreadableGains(SystemExit):
    pass


class CurrencyMismatch(SystemExit):
    pass


class WrongCountryGains(SystemExit):
    pass


# The terms only the US engine writes on a disposition (form-export
# refuses them on Schedule 3 the same way).
_US_TERMS = ("SHORT_TERM", "LONG_TERM")


def check_gains_country(paths: List[Path]) -> None:
    """Refuse a gains file the US engine wrote (backlog TJ-0503): its
    sales carry a short/long-term term, its gains are FIFO lots' and
    its wash sales §1091's, so its GAIN(LOSS) column beside the
    Canadian average-cost pools mixed the two countries' law. An
    unreadable file is join_income_gains' to refuse."""
    for p in paths:
        try:
            data = load_json(p)
        except (OSError, ValueError):
            continue
        rows = data.get("transactions") if isinstance(data, dict) else None
        if any(isinstance(e, dict) and e.get("term") in _US_TERMS
               for e in rows or ()):
            raise WrongCountryGains(
                f"taxjson-t1135: {p}: its sales carry short/long-term "
                f"terms — gains the US engine computed (FIFO lots, wash "
                f"sales). T1135 is a Canadian form: pass the gains file "
                f"of a country=canada run (re-run `tjs run` in the "
                f"Canadian project).")


def check_currency(paths: List[Path], base_currency: str) -> None:
    """Refuse books whose rows (or metadata.target_currency) are in
    another currency than `base_currency` (S051-15, S052-17): the walk
    sums net_amount as base currency, so a native work/<acct>_raw.json
    or a USD-base book was tested against 100,000 as if it were CAD —
    80,000 USD of US stock read 'no T1135 required'."""
    base = (base_currency or "").upper()
    for p in paths:
        try:
            doc = load_json(p)
        except (OSError, ValueError):
            continue                    # the readers report it
        meta = doc.get("metadata") if isinstance(doc, dict) else None
        tgt = str((meta or {}).get("target_currency") or "").upper()
        rows = (doc.get("transactions") or []) if isinstance(doc, dict) \
            else (doc if isinstance(doc, list) else [])
        other: Dict[str, int] = {}
        for t in rows:
            c = str((t or {}).get("currency") or "").upper() \
                if isinstance(t, dict) else ""
            if c and c != base:
                other[c] = other.get(c, 0) + 1
        if tgt and tgt != base:
            other.setdefault(tgt, 0)
        if other:
            got = ", ".join(f"{c} ({n} row(s))" if n else
                            f"{c} (metadata.target_currency)"
                            for c, n in sorted(other.items()))
            raise CurrencyMismatch(
                f"taxjson-t1135: {p}: amounts in {got}, not "
                f"{base} — the cost walk sums them as {base}. Pass the "
                f"converted books (work/<account>_base.json and the "
                f"<account>_gains*.json beside them; `tjs t1135` "
                f"does).")


def _file_account(path: Path, data: Any) -> str:
    """The account a gains file is for: its metadata's, else the
    `<account>_gains*.json` name's ("" when neither says)."""
    meta = data.get("metadata") if isinstance(data, dict) else None
    if isinstance(meta, dict) and meta.get("account"):
        return str(meta["account"])
    name = Path(path).name
    return name.rsplit("_gains", 1)[0] if "_gains" in name else ""


def _gains_accounts(path: Path, data: Any) -> set:
    """Every account a gains file names: the file's own
    (_file_account) and its rows'."""
    out = {_file_account(path, data)} - {""}
    if isinstance(data, dict):
        for k in ("transactions", "manual_reporting_required", "inventory"):
            out |= {str(e["account"]) for e in data.get(k) or []
                    if isinstance(e, dict) and e.get("account")}
    return out


def gains_not_given(base_paths: List[Path], rows: List[Dict[str, Any]],
                    gains_paths: List[Path]) -> List[str]:
    """What the books hold that no gains file covers, so its income and
    gain columns are unknown, not 0 (backlog TJ-0355): with no gains
    file, every account the base rows name (else the base files);
    otherwise the accounts the rows name that no gains file names. []
    when a gains file names no account (the coverage cannot be told)."""
    accts = sorted({str(t["account"]) for t in rows if t.get("account")})
    if not gains_paths:
        return accts or [Path(p).name for p in base_paths]
    covered: set = set()
    for p in gains_paths:
        try:
            names = _gains_accounts(p, load_json(p))
        except (OSError, ValueError):
            continue                    # join_income_gains refuses it
        if not names:
            return []
        covered |= names
    return [a for a in accts if a not in covered]


_INCOME_ACTIONS = ("DIVIDEND", "DIVIDEND_IN_LIEU")


def _gains_row_date(e: Dict[str, Any], tax_date: str = "settle") -> str:
    """The date whose year a gains-file row belongs to: an income row's
    the pipeline's (its `income_date` — a Canadian trust's distribution
    on its record date —, else the day it was paid: CA-INC-DATE-DIV,
    never its settlement date: backlog TJ-0488), a disposition's on the
    project's tax_date basis."""
    if (e.get("action") or "") in _INCOME_ACTIONS:
        return str(e.get("income_date") or e.get("date")
                   or e.get("date_settle") or "")
    return _tx_date(e, tax_date)


def _gains_key(e: Dict[str, Any], custody: Optional[Custody],
               file_acct: str) -> str:
    """A gains row's symbol, as its pool is keyed (Custody.key_of; a
    row with no account is its file's)."""
    sym = e.get("symbol") or ""
    if custody is None or not sym:
        return sym
    return custody.key_of(sym, str(e.get("account") or file_acct))


# How far back from a negative payment in lieu a short position of its
# security makes it the compensation the short seller PAID (paid_on_short):
# the short is held over the record date, and the charge posts on the
# pay date, a month later at most.
PIL_SHORT_WINDOW_DAYS = 31


def paid_on_short(timeline: Optional[Dict[str, Any]]
                  ) -> "Any":
    """f(symbol, date, account=None) -> True when the engine's pool of
    `symbol` (its cost timeline) was short at some time in the
    PIL_SHORT_WINDOW_DAYS days up to the end of `date`, or `account` was
    (the timeline's `shorts`: a short beside another account's long is
    no pool of its own there, and that long's reversal is not its
    compensation; backlog TJ-1053): a negative payment in lieu then is
    the dividend compensation the short seller paid, an expense, not a
    reduction of the gross income the property earned (tax-logic
    CA-RPT-14; backlog TJ-0837)."""
    from datetime import date as _d, timedelta as _td
    from taxjson.lib import cost_timeline as _CT
    from taxjson.lib.pool_eps import pool_qty_eps

    def points(doc, keep_account):
        out: Dict[Any, List[Tuple[str, float]]] = {}
        for r in _CT.rows(doc or {}):
            acct = str(r.get("account") or "")
            if keep_account != bool(acct):
                continue                # Canada's pools are pooled ("")
            try:
                q = float(r.get("qty") or 0.0)
            except (TypeError, ValueError):
                continue
            sym = str(r.get("symbol") or "")
            out.setdefault((sym, acct) if keep_account else sym, []).append(
                (str(r.get("date") or ""), q))
        return out

    by_sym = points(timeline, False)
    by_acct = points((timeline or {}).get("shorts"), True)

    def short_in_window(pts, symbol: str, start: str, end: str) -> bool:
        before = None
        for d, q in pts or ():
            if d < start:
                before = q
                continue
            if d > end:
                break
            if q < -pool_qty_eps(symbol, q):
                return True
        return before is not None and before < -pool_qty_eps(symbol, before)

    def f(symbol: str, date: str, account: Optional[str] = None) -> bool:
        symbol = str(symbol or "")
        end = str(date)[:10]
        try:
            start = (_d.fromisoformat(end)
                     - _td(days=PIL_SHORT_WINDOW_DAYS)).isoformat()
        except ValueError:
            return False
        if short_in_window(by_sym.get(symbol), symbol, start, end):
            return True
        return short_in_window(by_acct.get((symbol, str(account or ""))),
                               symbol, start, end)
    return f


def join_income_gains(gains_paths: List[Path], year: int,
                      overrides: Optional[Dict[str, Optional[str]]] = None,
                      tax_date: str = "settle",
                      custody: Optional[Custody] = None,
                      short_paid: Optional[Any] = None,
                      row_of: Optional[Callable[[str, str], str]] = None
                      ) -> Dict[str, Dict[str, float]]:
    """Per-symbol dividend+PIL income and realized gain(loss) for `year`,
    from the pipeline's (already year-scoped) gains files. Defensively
    re-filters by year so a hand-run full-history gains file also works:
    a disposition on the `tax_date` basis, income on the date the
    pipeline gives it (_gains_row_date: a dividend paid Dec 31 that
    settles in January is the year's, backlog TJ-0488).

    Unknown-cost dispositions (the pipeline's manual_reporting_required
    rows — their 'tainted' key is popped there, so a 'tainted' test alone
    never saw them: audit R1-199) are excluded from the gain column with
    a warning naming them. With `overrides`, only T1135-scope (foreign)
    symbols are named. With `custody`, a custody account's Canadian
    shares are keyed as its pool (Custody.key_of). With `short_paid`
    (paid_on_short), a negative payment in lieu made while the security
    was held short is the compensation the short seller paid, left out
    of the gross income (backlog TJ-0837). A property whose income holds a
    dividend whose gross was inferred at an assumed withholding rate
    (lib/assumed_withholding) has `assumed_withholding` 1.0 (backlog
    TJ-5548), read through the one matcher of every list of them
    (`marked_income`: a reversal and its payment both of the year are no
    such income, TJ-6228). `row_of` (lib/t1135_rows.Rows): the row a key's
    amount of a date belongs to, a ticker change's being its new symbol's
    (backlog TJ-6511)."""
    from taxjson.lib.assumed_withholding import marked_income
    out: Dict[str, Dict[str, float]] = {}
    ystr = str(year)
    tainted_skipped = 0
    manual_syms: List[str] = []
    for p in gains_paths:
        try:
            data = load_json(p)
            from taxjson.lib.json_input import require_gains_doc
            require_gains_doc(data, p)
        except (OSError, ValueError) as e:
            # A skipped taxable gains file zeroed that account's income
            # and gain columns with rc 0 (R1-277); so did a stage file
            # or a JSON without 'transactions' (S033-01).
            raise UnreadableGains(
                f"taxjson-t1135: could not read {p}: {e} — re-run "
                f"`tjs run` to rebuild it.")
        file_acct = _file_account(p, data)
        year_rows = [e for e in data.get("transactions", [])
                     if _gains_row_date(e, tax_date).startswith(ystr)]
        inferred = {id(e) for e in marked_income(year_rows, str(p))}
        for e in year_rows:
            date = _gains_row_date(e, tax_date)
            symbol = _gains_key(e, custody, file_acct)
            if not symbol:
                continue
            action = e.get("action") or ""
            v = GainRow(e)
            # A payment in lieu's income, read once (TJ-2946).
            paid = (float(v.pil or 0.0) + float(v.dividend or 0.0)
                    if action == "DIVIDEND_IN_LIEU" else 0.0)
            if (action == "DIVIDEND_IN_LIEU" and short_paid is not None
                    and paid < 0
                    and short_paid(e.get("symbol") or "", date,
                                   e.get("account") or file_acct)):
                # Dividend compensation paid on a short: an expense of
                # the short sale, not a reduction of the gross income
                # the property earned (CA-RPT-14; backlog TJ-0837).
                continue
            if row_of is not None:
                symbol = row_of(symbol, date)
            rec = out.setdefault(symbol, {"income": 0.0, "gain": 0.0})
            if id(e) in inferred:
                rec["assumed_withholding"] = 1.0
            if action == "DIVIDEND":
                rec["income"] += float(v.dividend or 0.0)
            elif action == "DIVIDEND_IN_LIEU":
                # A Canadian dealer's payment in lieu on a Canadian
                # issuer is a s.260 deemed dividend: the run carries it
                # as 'dividend' with pil 0 (re-audit A2-0661; as
                # sum-gains and filed read it).
                rec["income"] += paid
            elif "gain" in e:
                # Tainted dispositions (unknown cost, booked at zero) carry a
                # fabricated gain — form-export and carryover exclude
                # them with a warning; the T1135 GAIN(LOSS) column must
                # not silently include what its sibling tools refuse.
                if e.get("tainted"):
                    tainted_skipped += 1
                    continue
                rec["gain"] += float(v.gain or 0.0)
        for e in data.get("manual_reporting_required") or []:
            date = _tx_date(e, tax_date)
            symbol = _gains_key(e, custody, file_acct)
            if not str(date).startswith(ystr) or not symbol:
                continue
            if (overrides is not None
                    and classify_country(symbol, overrides) is None):
                continue            # domestic: not a T1135 property
            tainted_skipped += 1
            manual_syms.append(custody.symbol(symbol) if custody
                               else symbol)
    if tainted_skipped:
        _named = (f" ({', '.join(sorted(set(manual_syms)))})"
                  if manual_syms else "")
        from taxjson.lib.out import warn as _warn
        _warn(f"{tainted_skipped} disposition(s) with an unknown cost (no "
              f"purchase in your files){_named} EXCLUDED from the T1135 "
              f"gain(loss) column",
              details=_dl(["Resolve the missing history and re-run "
                           "(matches form-export and carryover)."]))
    return out


_INCOME_ONLY = ("DIVIDEND", "DIVIDEND_IN_LIEU", "TAX", "INTEREST", "FEE")


def property_interest(rows: List[Dict[str, Any]], year: int,
                      custody: Optional[Custody] = None,
                      row_of: Optional[Callable[[str, str], str]] = None
                      ) -> Dict[str, float]:
    """{pool key: the year's interest} the books tie to a property: an
    INTEREST row naming a symbol the books trade, open or move (a
    bond's coupon), dated the day it was paid (CA-DATE-11) and signed
    as booked, in the base currency (tax-logic CA-RPT-14; backlog
    TJ-0504). The gains files carry no interest, so the T1135 INCOME
    column of a foreign debt read 0. Interest on an account's cash
    (`CASH`, no symbol) names no property (its cash row's income where
    the account's cash is a row: cash_interest); `custody` keys a
    custody account's Canadian issuer as its pool, and `row_of` follows a
    ticker change (join_income_gains)."""
    held = set()
    for t in rows:
        if (t.get("action") or "").upper() in _INCOME_ONLY:
            continue
        for s in (t.get("symbol"), t.get("symbol_new")):
            if s:
                held.add(str(s))
    held.discard("CASH")
    out: Dict[str, float] = {}
    ystr = str(year)
    for t in rows:
        sym = str(t.get("symbol") or "")
        if ((t.get("action") or "").upper() != "INTEREST"
                or sym not in held
                or not str(t.get("date") or "").startswith(ystr)):
            continue
        try:
            amt = float(t.get("net_amount") or 0.0)
        except (TypeError, ValueError):
            continue
        key = custody.key_of(sym, str(t.get("account") or "")) \
            if custody is not None else sym
        if row_of is not None:
            key = row_of(key, str(t.get("date") or ""))
        out[key] = out.get(key, 0.0) + amt
    return out


def cash_interest(rows: List[Dict[str, Any]], year: int, custody: Custody,
                  currencies: Dict[str, str]) -> Dict[str, float]:
    """{cash row key: the year's interest its cash earned} (tax-logic
    CA-RPT-14, CA-RPT-20; backlog TJ-0628): an INTEREST row naming no
    symbol (`CASH`) of an account whose cash in the currency it was
    paid in is a row (`currencies`: {row id: currency}, the cash
    document's `interest`; the base books keep only its base amount),
    dated the day it was paid (CA-DATE-11), in the base currency.
    Interest credited only: a negative row is interest charged on a
    debit balance, a debt's cost and no property's income."""
    out: Dict[str, float] = {}
    ystr = str(year)
    for t in rows:
        if ((t.get("action") or "").upper() != "INTEREST"
                or str(t.get("symbol") or "").upper() not in ("", "CASH")
                or not str(t.get("date") or "").startswith(ystr)):
            continue
        cur = currencies.get(str(t.get("id") or ""))
        if not cur:
            continue
        key = cash_key(cur, str(t.get("account") or ""))
        if key not in custody.cash_rows:
            continue
        try:
            amt = float(t.get("net_amount") or 0.0)
        except (TypeError, ValueError):
            continue
        if amt > 0:
            out[key] = out.get(key, 0.0) + amt
    return out


def full_history_pass(base_paths: List[Path],
                      sheltered_paths: List[Path] = (),
                      phantoms: Optional[Path] = None,
                      tax_date: str = "settle",
                      option_timing: Optional[Dict[str, Any]] = None,
                      income_rules: Optional[Dict[str, Any]] = None,
                      unmark: Iterable[Tuple[str, str]] = ()
                      ) -> Dict[str, Any]:
    """The Canada engine once over the books' FULL history, with its
    cost timeline (lib/cost_timeline; backlog TJ-0417): one `run_gains`
    pass (year=None) over the taxable books together — ITA s.47 pools are
    symbol-global, as in the pipeline's blended pass — with the
    registered accounts as wash context and the project's missing-history
    file and option timing, the way `tjs carryover` runs it. A loss
    denied in an earlier year whose replacement is still held is in the
    year's ACB (s.53(1)(f)), but not in the year-scoped gains files
    (S008-07, S009-01, S051-21): the timeline's pools carry it.
    `unmark`: the rows, (account, id), read with no CLOSE mark, for what the
    form would cost with them held (lib/t1135_closes; backlog TJ-6520)."""
    from taxjson.lib.json_input import load_transactions_or_exit
    txs: List[Any] = []
    for p in base_paths:
        rows = load_transactions_or_exit("taxjson-t1135", p)
        cut = _pool_cut_ids(p, [{"id": t.id, "account": t.account}
                                for t in rows])
        txs.extend(t for t in rows if not cut or t.id not in cut)
    sheltered: List[Any] = []
    for p in sheltered_paths or ():
        sheltered.extend(load_transactions_or_exit("taxjson-t1135", p))
    # (`income_rules`: the project's income dating, a listed corporation's
    # ROC on its pay date, as in the filing run: audit A2-0339)
    return _walk(unmarked(txs, unmark) if unmark else txs, sheltered, _walk_request(
        tax_date=tax_date, incomplete_history=phantoms,
        **(option_timing or {}), **(income_rules or {})))


def full_history_wash_sales(base_paths: List[Path],
                            sheltered_paths: List[Path] = (),
                            phantoms: Optional[Path] = None,
                            tax_date: str = "settle",
                            option_timing: Optional[Dict[str, Any]] = None,
                            income_rules: Optional[Dict[str, Any]] = None
                            ) -> List[Dict[str, Any]]:
    """Every superficial loss the Canada engine denies over the books'
    full history (full_history_pass)."""
    return list(full_history_pass(base_paths, sheltered_paths, phantoms,
                                  tax_date, option_timing,
                                  income_rules).get("wash_sales") or [])


# ---------------------------------------------------------------- report

def _custody_and_cash(custody: Optional[Dict[str, Optional[str]]],
                      overrides: Dict[str, Optional[str]],
                      txs: List[Dict[str, Any]],
                      cash: Optional[Dict[str, Any]],
                      gains_paths: Sequence[Path] = (),
                      full: Optional[Dict[str, Any]] = None
                      ) -> Tuple["Custody", Dict[str, Dict[str, Any]]]:
    """build_report's Custody over `overrides` (it adds its keys to
    them) and the cash pools walk_costs reads: one of each per
    classification walked (classification_check walks another).
    `full`: the full-history pass, its split dates, its openings of marked
    closes and its shorts (Custody)."""
    # A custody account's part of a Canadian issuer's pool is a pool of
    # its own: its units times the pool's cost per unit (Custody).
    # (a stock dividend row the gains run booked as no shares, a covered
    # short's obligation, moves no units of a custody account either: the
    # engine's own record in the gains files `gains_paths`, never decided
    # again here; CA-STKDIV-02, TJ-5282)
    from taxjson.lib.stock_dividend_cover import booked_rows
    full = full or {}
    cust = Custody(custody, overrides, booked_rows(txs, gains_paths),
                   full.get(SPLIT_DATES), full.get(OPENINGS_KEY) or (),
                   (full.get("cost_timeline") or {}).get("shorts"))
    # The cash held outside Canada (CA-RPT-20): a pool per account and
    # currency, at the cost lib/t1135_cash gives each day.
    cash_pools: Dict[str, Dict[str, Any]] = {}
    for s in (cash or {}).get("series") or []:
        k = cust.cash(str(s["currency"]).upper(), str(s["account"]),
                      str(s["country"]))
        cash_pools[k] = {"points": s.get("points") or [],
                         "stated": s.get("stated") or [],
                         "unknown": bool(s.get("unknown")),
                         "why": str(s.get("why") or "")}
    if cash and cash.get("stablecoins"):
        for acct, country in sorted((cash.get("accounts") or {}).items()):
            k = cash_key("USD", acct)
            if k not in cust.cash_rows:
                cust.cash("USD", acct, str(country))
            for coin in cash["stablecoins"]:
                cust.cash_coins[(str(acct), str(coin).upper())] = k
    return cust, cash_pools


def _one_walk(given: Dict[str, Any], ov: Dict[str, Optional[str]],
              stated: bool = False, full: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The cost walk of the books under the countries `ov` (it adds its keys
    to them), with what it was read from: walk_costs' result, "custody",
    "cash_pools" (_custody_and_cash) and "sold", the sales marked CLOSE whose
    units the files give no cost of ({row key: them}, Closes.held; backlog
    TJ-6520). `given`: build_report's inputs. `stated`: cash of unknown cost
    at what the books state of it (_stated_total). `full`: another engine
    pass than the form's (_with_closes)."""
    full = full or given["full"]
    cust, pools = _custody_and_cash(given["custody"], ov, given["txs"], given["cash"],
                                    given["gains_paths"], full)
    timeline = full.get("cost_timeline") or {}
    read = {k: dict(p, points=p["stated"]) if stated and p["unknown"] else p
            for k, p in pools.items()}
    sold = Closes(cust.given, cust.openings, given["year"], given["tax_date"]).held(
        cust.key_of, lambda k: classify_country(k, ov) is not None)
    read.update({k: {"points": [], "unknown": True} for k in sold})
    walk = walk_costs(given["txs"], given["year"], ov, given["tax_date"], today=given["today"],
                      timeline=timeline, custody=cust, cash=read,
                      same_security=given["same"])
    return {**walk, "custody": cust, "cash_pools": pools, "sold": sold}


def _held_pass(left: Closes, given: Dict[str, Any], run: Any
               ) -> Tuple[Optional[Dict[str, Any]], List[Any]]:
    """(the engine pass with the purchases of `left` held long, every purchase
    it holds so). With one held, the sale after it is of units held, no short
    that backs the next purchase marked CLOSE, so until none is left. None
    where the books cannot be read so: the engine refuses them (a merger into
    a security held short) or its superficial losses do not converge."""
    held: List[Any] = []
    more, full = left.buys, None
    while more:
        held += more
        ids = {(t.account, t.id) for t in held}
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                full = run(ids)
        except (ValueError, ArithmeticError, SystemExit):
            return None, held
        more = [t for t in Closes(left.rows, full.get(OPENINGS_KEY) or (), given["year"],
                                  given["tax_date"]).buys if (t.account, t.id) not in ids]
    return full, held


def _unknown(walk: Dict[str, Any]) -> Set[str]:
    """The rows of a walk whose cost is unknown."""
    return {k for k, v in walk["per_symbol"].items() if v.get("unknown_acb")}


def _with_closes(given: Dict[str, Any], walk: Dict[str, Any], conflicts: List[Dict[str, Any]],
                 walk_as: Any, run: Any) -> Tuple[Optional[float], List[Dict[str, Any]]]:
    """(the year's maximum with the purchases the books take as covers of a
    short from before the files held long instead, at the highest the open
    classifications allow, never below the form's, None where it cannot be
    worked out (_held_pass), where a row of it is of unknown cost, or where
    all held is not the most it can be (Closes.averaged); every trade marked
    CLOSE that bears on the form, `closes_not_counted`): a firm "no
    T1135 required" must stand with them too (CA-RPT-19; backlog TJ-6520).
    `run`: the engine pass with rows unmarked (full_history_pass `unmark`)."""
    most, cust = walk["max_total_cost"], walk["custody"]
    left = Closes(cust.given, cust.openings, given["year"], given["tax_date"])
    named = [t for ts in walk["sold"].values() for t in ts]
    if left.buys:
        full, held = _held_pass(left, given, run)
        before = given["full"].get("cost_timeline") or {}
        after = None if full is None else full.get("cost_timeline") or {}
        mine = left.bearing(held, before, after)
        lines = {k: v for c in conflicts if c["affects"] == "total"
                 for k, v in c["_foreign"].items()}
        bought: Dict[int, Any] = {}
        for ls in [{}, lines] if lines else [{}]:
            ov = walk_as(ls)
            longer = _one_walk(given, ov, full=full)

            def foreign(k: str, ov: Dict[str, Optional[str]] = ov) -> bool:
                return classify_country(k, ov) is not None
            these = left.not_counted(mine, before, after, longer["custody"], foreign)
            mixed = left.averaged(these, longer["custody"], foreign)
            bought.update((id(t), t) for t in these if t in left.buys)
            if these and most is not None:
                most = max(most, longer["max_total_cost"]) if full and not mixed \
                    and _unknown(longer) <= _unknown(walk) else None
        named += bought.values()
    return most, [t.entry() for t in sorted(
        named, key=lambda t: (t.day, t.symbol, t.account, t.id))]


def _row_symbols(rows: List[Dict[str, Any]]) -> Set[str]:
    """Every symbol the rows name, a ticker change's new one too."""
    out: Set[str] = set()
    for t in rows:
        for k in ("symbol", "symbol_new"):
            if t.get(k):
                out.add(str(t[k]))
    return out


def _line_symbol(d: Any, holdings: Any) -> str:
    """The symbol a security's T1135 lines are named on: its latest
    one that no other security of the books ever had, else its latest.
    A line decides the whole security through its ticker changes,
    before and after, so one line covers the year; it also decides
    every holding of its own symbol, which is why a ticker another
    security had (bought again after the change, a merger partner) is
    passed over (backlog TJ-4964 (b): the lines were once named on the
    security's first symbol, `_first_symbols`, and a line carried
    forward only, `_decided`)."""
    def _last(sym: str) -> Tuple[str, str]:
        legs = holdings.by_symbol.get(sym) or []
        return (legs[-1].start if legs else "", sym)
    names = sorted(d.symbols, key=_last)
    return ([x for x in names if not holdings.shared(x)] or names)[-1]


def _isin_conflict(d: Any, holdings: Any) -> Dict[str, Any]:
    """One `classification_conflicts` entry: a share whose country
    nothing may be picked for (`d`, its lib/t1135_issuer.Decision;
    `kind` its `review`: two ISINs or an ISIN and tobase.map that
    disagree, an ISIN prefix no country has, two T1135 lines of one
    security, one ticker two securities had in the year). Counted as
    foreign property under `??` until a line decides it.

    `countries`: what the sources each say (CAN, ISO alpha-3; none for
    a prefix that is no country's). `affects` "total" when one of them
    is Canada (for a prefix of no country: when the listing is
    Canadian), so the other reading takes it off the form: `lines`
    `foreign` (None with no one country to write) and `not_foreign`,
    each a line the ticker.map parser accepts, on `symbol`
    (_line_symbol); `_foreign` / `_canadian` the same as overrides,
    what walk_as walks; `_chain` every symbol of the security.
    "country" when it is foreign property under each: `lines`
    `choices`, any one of which settles it."""
    sym = _line_symbol(d, holdings)
    abroad = [g for g in d.given if g != _TI.CAN]
    total = (_TI.CAN in d.given) if d.given else d.listing is None
    out: Dict[str, Any] = {
        "symbol": sym, "kind": d.review, "counted_as": REVIEW,
        "issuer_country": None, "isin_country_code": d.prefix or None,
        "countries": list(d.given),
        "affects": "total" if total else "country",
        "held_in_year": not total, "_chain": set(d.symbols) | {sym}}
    if not total:
        out["lines"] = {"choices": [f"T1135 {sym} {g}" for g in abroad]}
        return out
    country = abroad[0] if len(abroad) == 1 else None
    out["symbols"] = {x: REVIEW for x in sorted(out["_chain"])}
    out["lines"] = {
        "foreign": [f"T1135 {sym} {country}"] if country else None,
        "not_foreign": [f"T1135 {sym} CA"]}
    out["_foreign"] = {sym: country or REVIEW}
    out["_canadian"] = {sym: None}
    return out


def _line(c: Dict[str, Any], which: str) -> str:
    """A conflict's ticker.map line(s) `which` (a key of its `lines`) as
    the text prints them; with no line to give, the line's shape
    (`T1135 SYMBOL COUNTRY` is no line the parser takes, and is not
    meant to be)."""
    lines = (c.get("lines") or {}).get(which)
    if lines:
        return " or ".join(f"`{x}`" for x in lines)
    return f"`T1135 {c['symbol']} COUNTRY`"


def _line_note(c: Dict[str, Any], which: str) -> str:
    """What a reader needs to use _line's text: what COUNTRY stands
    for."""
    if (c.get("lines") or {}).get(which):
        return ""
    if c.get("kind") == _TI.RECEIPT:
        return ("COUNTRY: the country of the company behind the receipt, "
                "its three-letter code")
    return ("COUNTRY: the issuer's country, its three-letter code"
            + (f"; the ISIN's prefix {c['isin_country_code']} names no "
               f"country" if c.get("kind") == _TI.NO_COUNTRY
               and c.get("isin_country_code") else ""))


def _noted(text: str, *notes: str) -> str:
    kept = [n for n in notes if n]
    return f"{text} ({'; '.join(kept)})" if kept else text


# The reviews that leave a share's country open (a conflict); a
# depositary receipt is named and keeps its ISIN's country.
_OPEN_REVIEWS = (_TI.NO_COUNTRY, _TI.DISAGREE, _TI.LINES_DISAGREE,
                 _TI.REUSED)


def _years(first: str, last: str) -> str:
    return first[:4] if first[:4] == last[:4] else f"{first[:4]} to {last[:4]}"


def _earlier_conflict(d: Any, holdings: Any) -> Dict[str, Any]:
    """The `classification_conflicts` entry of a share whose ticker had
    another holding (any account, any year) with an ISIN that says
    otherwise on being foreign property (`kind` `earlier_holding`;
    backlog TJ-5106): a ticker bought again after it was sold is not
    taken for the same security, and its earlier ISIN is not thrown
    away either. Counted as decided; the threshold test is walked the
    other way too. `earlier`: those holdings ({account, country,
    isin_country_code, first, last}: the days of their rows)."""
    sym = d.symbol
    here = _TI.CAN if d.country is None else d.country
    abroad = (d.country if d.country is not None
              else d.given[0] if len(d.given) == 1 else None)
    return {
        "symbol": sym, "kind": _TI.EARLIER, "counted_as": here,
        "issuer_country": None, "isin_country_code": None,
        "countries": list(d.given), "earlier": list(d.other),
        "affects": "total", "held_in_year": False, "symbols": {sym: here},
        "lines": {"foreign": [f"T1135 {sym} {abroad}"] if abroad else None,
                  "not_foreign": [f"T1135 {sym} CA"]},
        "_foreign": {sym: abroad or REVIEW}, "_canadian": {sym: None},
        "_chain": {sym}}


def _receipt_conflict(d: Any, holdings: Any) -> Dict[str, Any]:
    """The `classification_conflicts` entry of a depositary receipt
    that is not foreign property by its own ISIN (a Canadian issuer's
    receipt for a foreign company's shares; one with no ISIN on a
    Canadian listing too): its country stays the receipt's, off the
    form as counted, and the threshold test is walked with it counted
    as well, as an option against its share is (backlog TJ-5105). A
    receipt whose ISIN is foreign is foreign property either way: named
    for review, no entry."""
    sym = _line_symbol(d, holdings)
    return {
        "symbol": sym, "kind": _TI.RECEIPT, "counted_as": _TI.CAN,
        "issuer_country": None, "isin_country_code": d.prefix or None,
        "countries": [_TI.CAN], "affects": "total", "held_in_year": False,
        "symbols": {x: _TI.CAN for x in sorted(set(d.symbols) | {sym})},
        "lines": {"foreign": None, "not_foreign": [f"T1135 {sym} CA"]},
        "_foreign": {sym: REVIEW}, "_canadian": {sym: None},
        "_chain": set(d.symbols) | {sym}}


def _issuer_conflicts(countries: Any, symbols: Set[str], year: int
                      ) -> List[Dict[str, Any]]:
    """The year's shares whose country nothing may be picked for
    (lib/t1135_issuer: sources of one rank disagree, or the ISIN's
    prefix is no country's), one `classification_conflicts` entry a
    security (_isin_conflict). An ISIN that disagrees with the listing
    is no conflict: the ISIN decides (tax-logic CA-RPT-02; the interim
    walk of TJ-4956 is these entries' now)."""
    out: List[Dict[str, Any]] = []
    seen: Set[Any] = set()
    for s in sorted(symbols):
        if not _TI.is_share(s) or not countries.h.in_year(s, year):
            continue
        d = countries.decide(s)
        key = frozenset(d.symbols)
        if key in seen:
            continue
        if d.review in _OPEN_REVIEWS:
            seen.add(key)
            out.append(_isin_conflict(d, countries.h))
        elif d.review == _TI.RECEIPT and d.country is None:
            seen.add(key)
            out.append(_receipt_conflict(d, countries.h))
        elif d.review == _TI.EARLIER:
            out.append(_earlier_conflict(d, countries.h))
    return out


def _isin_words(c: Dict[str, Any]) -> str:
    """What is open in a conflict, in a few words."""
    kind = c.get("kind")
    if kind == "option":
        return (f"its share {c.get('underlying')} is "
                + ("not resolved" if c.get("issuer_country") is None
                   else "not foreign property"
                   if c.get("issuer_country") == _TI.CAN
                   else "foreign property"))
    if kind == _TI.NO_COUNTRY:
        return f"ISIN prefix {c.get('isin_country_code') or '?'}: no country"
    if kind == _TI.RECEIPT:
        return ("a depositary receipt that is Canadian by its own ISIN: the "
                "company behind it may be foreign")
    if kind == _TI.EARLIER:
        return ("another holding of the ticker carried an ISIN that says "
                "otherwise: " + ", ".join(
                    f"{e['country']} ({e['account']}, "
                    f"{_years(e['first'], e['last'])})"
                    for e in c.get("earlier") or []))
    said = ", ".join(c.get("countries") or [])
    if kind == _TI.LINES_DISAGREE:
        return f"two T1135 lines of one security: {said}"
    if kind == _TI.REUSED:
        return f"one ticker, two securities in the year: {said}"
    return f"its sources disagree: {said}"


def _mismatch_conflicts(countries: Any, symbols: Set[str], decided: Any,
                        shares: List[Dict[str, Any]], year: int
                        ) -> List[Dict[str, Any]]:
    """The listed options whose own listing and whose share disagree on
    being foreign property, each a `classification_conflicts` entry of
    its own (`kind` "option"; tax-logic CA-RPT-22; backlog TJ-4963). An
    option keeps its listing's country; the threshold test is worked
    out with it counted as its share is, too, and stands only when both
    readings agree. An option of a share that is itself open (`shares`,
    _issuer_conflicts' entries) is one as well: both are walked each
    way. `decided`: the symbols a T1135 line decides (the line's own,
    and what the walk carried it to), never named. An option that
    expired before the year, an option on a future, and one whose
    listing has no country are not."""
    from taxjson.lib.option_symbols import (is_option_symbol,
                                            parse_option_expiry,
                                            parse_option_underlying)
    open_ = {x: c for c in shares if c["affects"] == "total"
             for x in c["_chain"]}
    out: List[Dict[str, Any]] = []
    for s in sorted(symbols):
        if s in decided or "." not in s or not is_option_symbol(s) \
                or (parse_option_expiry(s) or "9999") < f"{year}-01-01":
            continue
        und = parse_option_underlying(s) or ""
        own = _by_listing(s)
        if not _TI.is_share(und) or ":" in und or own in (REVIEW, CRYPTO):
            continue
        d = countries.decide(und)
        if und not in open_ and (own is None) == (d.country is None):
            continue
        abroad = own or (d.country if d.country != REVIEW else None)
        if abroad is None and und in open_:
            ln = open_[und]["lines"].get("foreign")
            abroad = ln[0].split()[2] if ln else None
        here = _TI.CAN if own is None else own
        out.append({
            "symbol": s, "kind": "option", "underlying": und,
            "counted_as": here,
            "issuer_country": (None if d.country == REVIEW
                               else _TI.CAN if d.country is None
                               else d.country),
            "isin_country_code": d.prefix or None, "affects": "total",
            "held_in_year": False, "symbols": {s: here},
            "lines": {"foreign": [f"T1135 {s} {abroad}"] if abroad else None,
                      "not_foreign": [f"T1135 {s} CA"]},
            "_foreign": {s: abroad or REVIEW}, "_canadian": {s: None},
            "_chain": {s}})
    return out


# `classification_status` (--json; backlog TJ-4956): whether the holdings
# whose ISIN and listing disagree on being foreign property leave the
# threshold test open.
RESOLVED = "resolved"               # no such holding in the year
VERDICT_HOLDS = "verdict_holds"     # some, and the test reads the same
UNRESOLVED = "unresolved"           # some, and the test depends on them


def classification_check(walk: Dict[str, Any], threshold: float,
                         conflicts: List[Dict[str, Any]],
                         walk_as: Any) -> Dict[str, Any]:
    """Whether the threshold test stands while a holding's being
    foreign property is open (backlog TJ-4956, TJ-4957, TJ-4963): the
    report's `classification_*` and `max_total_cost_low` / `_high`
    keys. Open: a share whose sources of one rank disagree
    (_issuer_conflicts), counted as foreign under `??`, and an option
    whose listing and whose share disagree (_mismatch_conflicts),
    counted by its listing.

    `walk_as({symbol: country})` is the cost walk with ticker.map
    lines of `conflicts` added, exactly those: every conflict's
    `foreign` line gives the highest maximum the conflicts allow, every
    `not_foreign` line the lowest. Both are exact, and as counted lies
    between them: a security's pools are its own, a cost amount is
    never negative, and a line counts its security one way through the
    whole year and its ticker changes, so day by day the total with
    every one foreign is at least, and with every one Canadian at
    most, the total under any other answer, as counted included. (A
    custodian abroad counts its part either way, Custody: both walks
    do.) An option conflict with no row in the year under either
    reading is dropped from `conflicts`: a trader's expired contracts
    are not a list to read.

    The test is open (UNRESOLVED) when it reads "not over" as counted
    and the highest is over the threshold or has a holding of a cost
    the books do not give (`max_total_cost_high` None, `_at_least` what
    is known of it), or reads "over" and the lowest is not. Nothing is
    reclassified: the figures of the report stay as counted. A conflict
    over a security with no row in the year under the foreign reading
    is listed (`held_in_year` false) and decides nothing; so is one
    that is foreign either way (`affects` "country")."""
    counted = walk["max_total_cost"]
    low: float = counted
    at_least: float = counted
    unknown: List[str] = []
    total = [c for c in conflicts if c["affects"] == "total"]
    if total:
        hi = walk_as({k: v for c in total for k, v in c["_foreign"].items()})
        for c in total:
            c["held_in_year"] = bool(c["_chain"] & set(hi["per_symbol"]))
        gone = {id(c) for c in total if c.get("kind") == "option"
                and not c["held_in_year"]}
        conflicts[:] = [c for c in conflicts if id(c) not in gone]
        total = [c for c in total if id(c) not in gone]
        at_least = max(hi["max_total_cost"], counted)
        # A row the foreign reading adds, of unknown cost: no figure.
        unknown = sorted(k for k, v in hi["per_symbol"].items()
                         if v["unknown_acb"] and k not in walk["per_symbol"])
        low = min(counted, walk_as(
            {k: v for c in total
             for k, v in c["_canadian"].items()})["max_total_cost"])
    held = [c["symbol"] for c in total if c["held_in_year"]]
    # The ones a reading moves: counted as foreign somewhere (the
    # Canadian reading lowers it), as Canadian somewhere (the foreign
    # one raises it).
    lowers = [c["symbol"] for c in total if c["held_in_year"]
              and set(c["symbols"].values()) != {"CAN"}]
    raises = [c["symbol"] for c in total if c["held_in_year"]
              and "CAN" in c["symbols"].values()]
    status, open_syms = RESOLVED, []
    if counted > threshold:
        if not low > threshold:
            status, open_syms = UNRESOLVED, lowers or held
    elif unknown or at_least > threshold:
        status, open_syms = UNRESOLVED, raises or held
    if status == RESOLVED and held:
        status = VERDICT_HOLDS
    return {"classification_status": status,
            "classification_unresolved_symbols": open_syms,
            "classification_unknown_cost_symbols": unknown,
            "classification_conflicts": [
                {k: v for k, v in c.items() if not k.startswith("_")}
                for c in conflicts],
            "max_total_cost_low": low,
            "max_total_cost_high": None if unknown else at_least,
            "max_total_cost_high_at_least": at_least}


def _stated_total(walk: Dict[str, Any], conflicts: List[Dict[str, Any]],
                  cash_pools: Dict[str, Dict[str, Any]], walk_as: Any
                  ) -> float:
    """The most the threshold test may rest on (backlog TJ-6521): the year's
    maximum with each cash row of unknown cost at what the books state of it
    (lib/t1135_cash `stated`: a deposit whose cost nothing gives at no cost,
    never at the day's rate the ledger walked on with). The lowest the open
    classifications allow too (`conflicts`, each not foreign property), so
    over a threshold here is over it whatever the open answers are. With
    every cash cost known, and no conflict, it is the maximum."""
    if not any(p["unknown"] for p in cash_pools.values()):
        return walk["max_total_cost"]
    lines = {k: v for c in conflicts if c["affects"] == "total"
             for k, v in c["_canadian"].items()}
    return min([walk["max_total_cost"]] + [
        walk_as(x, stated=True)["max_total_cost"]
        for x in ([{}, lines] if lines else [{}])])


def verdict_keys(max_total: float, threshold: float, detailed: float,
                 settled: bool, complete: bool, cls: Dict[str, Any],
                 acb_known: bool = True, stated: Optional[float] = None,
                 covered: Optional[float] = 0.0) -> Dict[str, Any]:
    """The report's verdict keys, each saying what the verdict line of
    the text says (backlog TJ-4956):

    `over_threshold_as_counted`: the plain comparison, always a
    boolean. `filing_required`: True where "FILING REQUIRED" is
    printed (over, and neither a conflict nor a cash cost the books do
    not state could take it back under: `stated`, _stated_total), False
    where "no T1135 required" is (below, the year complete, the cash
    costed, every property's ACB known — `acb_known` —, no conflict
    could take it over, nor the purchases left out as covers: `covered`,
    _with_closes, None when that is not known), None where the text gives no
    verdict: NOT RESOLVED, NOT SETTLED, "so far". `simplified_method_available`:
    None unless a filing is required; then True or False only when the
    part is decided — not while the year is open or a cost is unknown
    under the detailed threshold, nor while the conflicts' range
    straddles it."""
    over = max_total > threshold
    low, high = cls["max_total_cost_low"], cls["max_total_cost_high"]
    low = low if stated is None else min(low, stated)
    high = high if high is None else math.inf if covered is None else max(high, covered)
    required: Optional[bool]
    simplified: Optional[bool] = None
    if cls["classification_status"] == UNRESOLVED:
        required = None
    elif over:
        required = True if stated is None or stated > threshold else None
    else:
        under = covered is not None and covered <= threshold
        required = False if settled and complete and acb_known and under else None
    if required and max_total >= detailed:
        simplified = False if low >= detailed else None
    elif required:
        simplified = (True if settled and complete and acb_known
                      and high is not None and high < detailed else None)
    return {"over_threshold_as_counted": over,
            "filing_required": required,
            "simplified_method_available": simplified}


def _unused_overrides(user_keys: Set[str], written: Dict[str, str],
                      txs: List[Dict[str, Any]]) -> List[str]:
    """The T1135 lines that match no symbol of the books, each named in
    a warning: an override that matches nothing (a ticker change, a
    ticker.map consolidation, a typo) silently reversed the filing
    verdict (S051-17). `written`: {booked symbol: as written}."""
    from taxjson.lib.out import warn as _warn
    # A ticker change's new symbol too: a line the report names for a
    # renamed holding nothing traded since is not "unused" (TJ-5048).
    seen = _row_symbols(txs)
    unused = sorted(k for k in user_keys if k not in seen)
    for k in unused:
        shown = (f"`T1135 {written[k]}` (booked as {k})" if k in written
                 else f"`T1135 {k}`")
        _warn(f"ticker.map: {shown} matches no symbol in the books — "
              f"the override is not applied",
              details=_dl(["Renamed, consolidated by ticker.map, or a "
                           "typo?"]))
    return unused


def _expired_held(walk: Dict[str, Any]) -> List[str]:
    """The long options the walk still holds after their expiry date,
    named in a warning (S052-22)."""
    expired = list(walk.get("expired_options_held") or [])
    if expired:
        from taxjson.lib.out import warn as _warn
        _warn(f"{len(expired)} long option(s) still held in the books "
              f"after their expiry date: {', '.join(expired[:6])}"
              f"{' ...' if len(expired) > 6 else ''}",
              details=_dl(["Their cost is still counted in the T1135 "
                           "figures — add the missing expiry or exercise "
                           "row and re-run."]))
    return expired


def _row_source(countries: Any, symbol: str,
                overrides: Dict[str, Optional[str]]) -> Dict[str, Any]:
    """A property row's `country_source` keys (lib/t1135_issuer.
    Decision.facts): what decided the country it is under."""
    d = countries.decide(symbol)
    if d.source != _TI.OVERRIDE and symbol in overrides \
            and not _TI.is_share(symbol):
        # A T1135 line the walk carried over an option's ticker change.
        return {"country_source": _TI.OVERRIDE}
    return d.facts()


def _cost_sum(entries: List[Dict[str, Any]]) -> float:
    return round_half_up(sum((Decimal(str(e["max_cost"])) for e in entries),
                             Decimal(0)), 2)


def _country_review(decisions: List[Dict[str, Any]],
                    rows: List[Dict[str, Any]],
                    conflicts: List[Dict[str, Any]]
                    ) -> List[Dict[str, Any]]:
    """The securities named for review (`country_review`): {symbol,
    reason, lines: the ticker.map lines any one of which settles it}.
    A share nothing may be picked for (a conflict of the year's rows),
    a depositary receipt (its ISIN is the receipt's and is used: the
    company behind it may be of another country; one that is Canadian
    by that ISIN is a conflict too, _receipt_conflict), a suffix no
    market has. An option conflict is not one: it is open only while the test
    depends on it."""
    named = {r["symbol"] for r in rows if not r.get("cash")}
    out: List[Dict[str, Any]] = []
    for c in conflicts:
        if c.get("kind") == "option" \
                or not (c["held_in_year"] or c["_chain"] & named):
            continue
        ln = c["lines"]
        out.append({"symbol": c["symbol"], "reason": c["kind"],
                    "lines": list(ln.get("choices") or [])
                    + list(ln.get("foreign") or [])
                    + list(ln.get("not_foreign") or [])})
    for e in decisions:
        if e.get("country_review") == _TI.EARLIER_COUNTRY:
            # Foreign under each, another country before: named with
            # both lines, never walked (the total cannot move).
            out.append({"symbol": e["symbol"],
                        "reason": _TI.EARLIER_COUNTRY,
                        "earlier": e["country_earlier"],
                        "lines": [f"T1135 {e['symbol']} {c}" for c in sorted(
                            {x["country"] for x in e["country_earlier"]}
                            | {e["country"]})]})
        if e.get("country_review") == _TI.RECEIPT \
                and e["symbol"] not in {x["symbol"] for x in out}:
            word = "CA" if e["country"] == _TI.CAN else e["country"]
            out.append({"symbol": e["symbol"], "reason": _TI.RECEIPT,
                        "lines": ([] if word == REVIEW
                                  else [f"T1135 {e['symbol']} {word}"])})
    seen = {e["symbol"] for e in out}
    for r in rows:
        if r["country"] == REVIEW and r["symbol"] not in seen \
                and r.get("country_source") == _TI.UNCLASSIFIED:
            out.append({"symbol": r["symbol"], "reason": _TI.UNCLASSIFIED,
                        "lines": []})
    return out


def _country_report(countries: Any, symbols: Set[str],
                    rows: List[Dict[str, Any]],
                    conflicts: List[Dict[str, Any]], walk_with: Any,
                    year: int) -> Dict[str, Any]:
    """The report's keys on what decided each share's country
    (tax-logic CA-RPT-02; backlog TJ-4957):

    `country_decisions`: every share of the year, on the form or off
    it: {symbol, country (CAN: not foreign property), foreign_property,
    country_source and its keys, listing_country (what the listing
    alone says), max_cost, year_end_cost}. A share that is not foreign
    property has no row, so its costs are read from one more cost walk
    with those shares counted (`walk_with`).
    `assumed_symbols`, `assumed_foreign_cost`,
    `assumed_not_foreign_cost`: the shares whose country is the
    listing's alone, and their maximum costs summed.
    `listing_overruled_symbols`: the shares an ISIN counts otherwise
    than their listing would (foreign_isin_symbols,
    issuer_mismatch_symbols).
    `country_review`, `country_review_symbols`: _country_review."""
    held = {r["symbol"]: r for r in rows
            if _TI.is_share(r["symbol"]) and not r.get("cash")
            and not r.get("custody_account")}
    off = sorted(s for s in symbols if _TI.is_share(s) and s not in held
                 and countries.decide(s).country is None
                 and countries.h.in_year(s, year))
    if off:
        per = walk_with({**countries.overrides(symbols),
                         **{s: REVIEW for s in off}})["per_symbol"]
        held.update({s: per[s] for s in off if s in per})
    picked = {s: countries.decide(s) for s in sorted(held)}
    decisions = [{
        "symbol": s, "country": _TI.CAN if d.country is None else d.country,
        "foreign_property": d.country is not None, **d.facts(),
        "listing_country": _TI.CAN if d.listing is None else d.listing,
        "max_cost": held[s]["max_cost"],
        "year_end_cost": held[s]["year_end_cost"]}
        for s, d in picked.items()]
    assumed = [e for e in decisions if e["country_source"] == _TI.ASSUMED]
    overruled = {**foreign_isin_symbols(list(picked.values())),
                 **issuer_mismatch_symbols(list(picked.values()))}
    review = _country_review(decisions, rows, conflicts)
    said = _said_review({"country_review": review})
    if said:
        from taxjson.lib.out import warn as _warn
        _warn(f"{len(said)} securit{'y' if len(said) == 1 else 'ies'} "
              f"to review for the T1135's country: "
              + ", ".join(f"{e['symbol']} ({_review_words(e, conflicts)})"
                          for e in said[:6])
              + f"{' ...' if len(said) > 6 else ''}",
              details=_dl(["Add its `T1135 SYMBOL COUNTRY` line to "
                           "ticker.map once you know the country (CA: not "
                           "foreign property)"
                           + (": " + " or ".join(
                               f"`{x}`" for x in said[0]["lines"])
                              if said[0]["lines"] else "")
                           + f"{' (a line for each)' if len(said) > 1 else ''}"
                           + "; then `tjs run` and `tjs t1135`."]))
    return {
        "country_decisions": decisions,
        "assumed_symbols": [e["symbol"] for e in assumed],
        "assumed_foreign_cost": _cost_sum(
            [e for e in assumed if e["foreign_property"]]),
        "assumed_not_foreign_cost": _cost_sum(
            [e for e in assumed if not e["foreign_property"]]),
        "listing_overruled_symbols": sorted(overruled),
        "country_review": review,
        "country_review_symbols": [e["symbol"] for e in review]}


def _said_review(rep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The `country_review` entries the country's own lines name: a
    suffix no market has keeps the line it always had (its row's
    "unclassified" note)."""
    return [e for e in rep.get("country_review") or []
            if e["reason"] != _TI.UNCLASSIFIED]


def _review_words(e: Dict[str, Any],
                  conflicts: List[Dict[str, Any]]) -> str:
    """Why a `country_review` entry is named, in a few words."""
    if e["reason"] == _TI.RECEIPT:
        return ("depositary receipt: the company behind it may be of "
                "another country")
    if e["reason"] == _TI.EARLIER_COUNTRY:
        return ("another holding of the ticker carried an ISIN of "
                + ", ".join(f"{x['country']} ({x['account']}, "
                            f"{_years(x['first'], x['last'])})"
                            for x in e.get("earlier") or []))
    c = next((c for c in conflicts if c["symbol"] == e["symbol"]
              and c.get("kind") != "option"), None)
    return _isin_words(c) if c else e["reason"]


def _year_amounts(gains_paths: List[Path], txs: List[Dict[str, Any]],
                  year: int, overrides: Dict[str, Optional[str]],
                  tax_date: str, cust: Custody, timeline: Dict[str, Any],
                  cash: Optional[Dict[str, Any]], seen: Rows
                  ) -> Dict[str, Dict[str, float]]:
    """{row key: the year's income and gain} of build_report, each amount on
    the row its key had on its date (`seen.row_of`)."""
    # Dividend compensation paid on a short is not the property's gross
    # income (CA-RPT-14; backlog TJ-0837): the timeline says when a
    # security was held short.
    inc = join_income_gains(gains_paths, year, overrides, tax_date, cust,
                            short_paid=paid_on_short(timeline),
                            row_of=seen.row_of)
    # The interest a property pays (a foreign bond's coupon) is its
    # income too; the gains files carry none (CA-RPT-14; backlog
    # TJ-0504). So is the interest an account's cash earns, that cash
    # row's (backlog TJ-0628).
    paid = [property_interest(txs, year, cust, seen.row_of),
            cash_interest(txs, year, cust, dict(
                (cash or {}).get("interest") or {}))]
    for key, amt in (e for d in paid for e in d.items()):
        rec = inc.setdefault(key, {"income": 0.0, "gain": 0.0})
        rec["income"] += amt
    return inc


def _no_rows(inc: Dict[str, Dict[str, float]], per_symbol: Dict[str, Any],
             overrides: Dict[str, Optional[str]], cust: Custody, seen: Rows
             ) -> Tuple[List[str], Dict[str, List[str]]]:
    """The year's income and gains (`inc`) on a foreign key the walk gave no
    row: (the keys that are a row all the same, at no cost: it still belongs
    on the form, or the books lack what it was earned on; {why: the ones
    that are none, by name}: held only short in the year, or held at no time
    of it: Rows.no_row, CA-RPT-19). Never dropped unsaid."""
    keep: List[str] = []
    out: Dict[str, List[str]] = {"short": [], "not_held": []}
    for key, ig in sorted(inc.items()):
        if key in per_symbol or classify_country(key, overrides) is None:
            continue
        gain = ig.get("gain", 0.0)
        if abs(ig.get("income", 0.0)) < 0.005 and abs(gain) < 0.005:
            continue
        why = seen.no_row(key, cust.base(key), gain)
        if why is None:
            keep.append(key)
        else:
            out[why].append(cust.symbol(key))
    return keep, out


def build_report(base_paths: List[Path], gains_paths: List[Path], year: int,
                 overrides: Dict[str, Optional[str]],
                 base_currency: str,
                 threshold: float = FILING_THRESHOLD,
                 detailed_threshold: float = DETAILED_THRESHOLD,
                 phantoms: Optional[Path] = None,
                 tax_date: str = "settle",
                 today: Optional[str] = None,
                 sheltered_paths: List[Path] = (),
                 option_timing: Optional[Dict[str, Any]] = None,
                 full_history: bool = True,
                 income_rules: Optional[Dict[str, Any]] = None,
                 issuer_countries: Optional[Dict[str, str]] = None,
                 key_renames: Optional[Dict[str, str]] = None,
                 categories: Optional[Dict[str, int]] = None,
                 kinds: Optional[Dict[str, str]] = None,
                 custody: Optional[Dict[str, Optional[str]]] = None,
                 cash: Optional[Dict[str, Any]] = None
                 ) -> Dict[str, Any]:
    """The T1135 report model. `today` (ISO date, default the real
    date) decides whether the year is complete: before Dec 31 the
    figures run to the last date in the books and a negative verdict is
    provisional (S051-22, S052-15).

    The cost amounts are the engine's own pools: one run over the whole
    history (`full_history_pass`, with `sheltered_paths` as wash context
    and the project's `option_timing`) and its cost timeline (backlog
    TJ-0417), so a superficial loss denied in ANY year is in the
    replacement's cost. `full_history` is kept for older callers: the
    pools are the engine's either way (the year-only replay it chose is
    gone).

    A security's country is decided in order (lib/t1135_issuer;
    tax-logic CA-RPT-02): `overrides`, the ticker.map T1135 lines; the
    ISIN the books' rows carry and `issuer_countries` ({symbol: ISO
    alpha-3}, lib/tobase_map.t1135_countries: the issuer of a pair
    booked under its US listing, BMU for a Bermuda one); the same
    security's ISIN in another account (the registered accounts',
    `sheltered_paths`, too); else the listing, `assumed`. Each row
    says which (`country_source`). `key_renames` (the map's renames to
    the base symbol): a user `T1135 SYMBOL` line naming a listing a
    TOBASE line books under another symbol follows it.

    `categories` ({SYMBOL: 1-6}, load_categories) and `kinds` (the
    master's units and funds, lib/tobase_map.t1135_kinds) give each
    property row its T1135 category (property_category).

    `custody` ({account: ISO alpha-3, None for Canada}, the accounts'
    `custodian_country`): a Canadian issuer's shares, and the options on
    them, held in such an account are a row of their own, category 6, under that country
    (Custody; tax-logic CA-RPT-02, CA-RPT-18).

    `cash` (lib/t1135_cash.cash_doc, `--cash FILE`): the cash an
    account holds outside Canada, a row per account and currency,
    category 1, counted toward the test at its cost day by day; a USD
    stablecoin's income is its account's US-dollar cash's. A row of
    unknown cost (the FX-on-cash ledger v2 refuses), or an account
    whose cash could not be costed at all, leaves the total not settled
    (`total_settled`); an account whose Canadian dollars the books give
    no balance of is named (`cash_not_counted`). Tax-logic CA-RPT-20.

    The income and gain columns of what no gains file covers
    (gains_not_given) are None, not 0, with a warning (backlog
    TJ-0355)."""
    from datetime import date as _date
    today = today or _date.today().isoformat()
    check_currency(list(base_paths) + list(gains_paths), base_currency)
    # A US-engine gains file beside the Canadian pools (backlog TJ-0503).
    check_gains_country(list(gains_paths))
    txs = load_transactions(base_paths, phantoms)
    key_renames = key_renames or {}
    written: Dict[str, str] = {}        # booked symbol -> as written
    mapped: Dict[str, Optional[str]] = {}
    for k, v in overrides.items():
        nk = key_renames.get(k, k)
        if nk != k and nk in overrides:
            continue        # the user's line for the booked symbol wins
        mapped[nk] = v
        if nk != k:
            written[nk] = k
    user_keys = set(mapped)
    cats: Dict[str, int] = {}
    for k, v in (categories or {}).items():
        nk = key_renames.get(k, k)
        if nk != k and nk in (categories or {}):
            continue        # the user's line for the booked symbol wins
        cats[nk] = v
    # The cost amounts are the engine's pools, read from its cost
    # timeline (backlog TJ-0417): every superficial loss denied in any
    # year is in them where the engine put it (G7-0, S008-07). Custody
    # walks each split copy on the date the pass applied it (TJ-6029).
    full = full_history_pass(base_paths, sheltered_paths, phantoms, tax_date, option_timing, income_rules)
    timeline = full.get("cost_timeline") or {}
    # The country of each security and what decided it (CA-RPT-02): the
    # registered accounts' rows too; a holding ends with the engine's pool.
    symbols = _row_symbols(txs)
    countries = _TI.Countries(
        _TI.Holdings(txs, lambda t: _tx_date(t, tax_date),
                     load_transactions(list(sheltered_paths)), timeline),
        year, mapped, dict(issuer_countries or {}), _by_listing)
    overrides = countries.overrides(symbols)  # the walk adds custody keys
    given = {"custody": custody, "txs": txs, "cash": cash, "gains_paths": gains_paths, "full": full,
             "year": year, "tax_date": tax_date, "today": today,
             "same": {(a.symbol, b.symbol) for a, b in countries.h.kept}}
    walk = _one_walk(given, overrides)
    cust, cash_pools, seen = walk["custody"], walk["cash_pools"], walk["rows"]

    def _as(lines: Dict[str, Optional[str]]) -> Dict[str, Optional[str]]:
        # The countries as ticker.map would give them with `lines` added.
        return countries.with_lines(lines).overrides(symbols)

    def _walk_as(lines: Dict[str, Optional[str]], stated: bool = False) -> Dict[str, Any]:
        return _one_walk(given, _as(lines), stated)
    # A category follows its symbol through a rename, as the walk has
    # carried its country; never to a merger partner.
    for t in sorted((t for t in txs
                     if (t.get("action") or "").upper() == "SPLIT"
                     and t.get("symbol_new")),
                    key=lambda t: _sort_key(t, tax_date)):
        if t.get("symbol") in cats and t["symbol_new"] not in cats \
                and not seen.merged(str(t["symbol"]), str(t["symbol_new"])):
            cats[t["symbol_new"]] = cats[t["symbol"]]
    inc = _year_amounts(gains_paths, txs, year, overrides, tax_date, cust,
                        timeline, cash, seen)
    # What no gains file covers: its income and gain are unknown, not
    # 0 (backlog TJ-0355) — every row with no gains file, else each
    # symbol the year's rows of an account without one name.
    not_given = gains_not_given(base_paths, txs, gains_paths)
    unknown_inc: set = set()
    if not_given:
        miss = set(not_given)
        for t in txs:
            if str(t.get("account") or "") in miss \
                    and _gains_row_date(t, tax_date).startswith(str(year)):
                for s in (t.get("symbol"), t.get("symbol_new")):
                    if s:
                        unknown_inc.add(seen.row_of(cust.key_of(
                            str(s), str(t.get("account") or "")),
                            _gains_row_date(t, tax_date)))
        from taxjson.lib.out import warn as _warn
        _warn(f"no gains file (--gains) for {', '.join(not_given)}: the "
              f"INCOME and GAIN(LOSS) columns of "
              f"{'every property' if not gains_paths else 'its properties'}"
              f" read n/a, not 0",
              details=_dl(["Pass each account's <account>_gains.json (or "
                           "_gains_wash.json) with --gains; `tjs "
                           "t1135` does."]))
    unused_overrides = _unused_overrides(user_keys, written, txs)
    # What nothing may be picked for: a share whose sources disagree,
    # an option whose listing and share do (`overrides` holds what a
    # line decides, the walk's carry over an option's change included).
    conflicts = _issuer_conflicts(countries, symbols, year)
    conflicts += _mismatch_conflicts(countries, symbols, set(overrides),
                                     conflicts, year)
    futures = set(walk.get("futures_symbols") or ())

    def _category(key: str) -> Tuple[Optional[int], str]:
        # A custody pool: category 6, other property (CA-RPT-18); an
        # account's cash: 1, funds held outside Canada (CA-RPT-20).
        if key in cust.cash_rows:
            return 1, "cash"
        if key in cust.keys:
            return 6, "custody"
        return property_category(key, cats, kinds or {})

    def _money_cols(key: str, ig: Dict[str, float]) -> Dict[str, Any]:
        if not_given and (not gains_paths or key in unknown_inc):
            return {"income": None, "gain": None}
        return {"income": M.shown(ig.get("income", 0.0), 2), "gain": M.shown(ig.get("gain", 0.0), 2),
                "assumed_withholding": bool(ig.get("assumed_withholding"))}

    def _custody_field(key: str) -> Dict[str, Any]:
        if key in cust.cash_rows:
            cur, acct, _c = cust.cash_rows[key]
            pool = cash_pools.get(key) or {}
            return {"cash": True, "cash_account": acct, "currency": cur,
                    "cash_why": pool.get("why", "")
                    if pool.get("unknown") else ""}
        return ({"custody_account": cust.keys[key][1]}
                if key in cust.keys else {})

    def _source(key: str) -> Dict[str, Any]:
        if key in cust.cash_rows or key in cust.keys:
            return {"country_source": "cash" if key in cust.cash_rows
                    else "custodian"}
        return _row_source(countries, key, overrides)

    rows = []
    # The cash rows after the properties (CA-RPT-20).
    for symbol in sorted(walk["per_symbol"],
                         key=lambda k: (k in cust.cash_rows, k)):
        s = walk["per_symbol"][symbol]
        ig = inc.get(symbol, {})
        cat, cat_from = _category(symbol)
        rows.append({
            "symbol": cust.symbol(symbol),
            "country": s["country"],
            "category": cat,
            "category_from": cat_from,
            "max_cost": s["max_cost"],
            "year_end_cost": s["year_end_cost"],
            **_money_cols(symbol, ig),
            "unknown_acb": s["unknown_acb"],
            # A futures contract with a superficial loss added to its
            # cost (walk_costs; backlog TJ-0505).
            "futures": bool(s.get("futures")),
            **_custody_field(symbol), **_source(symbol),
        })
    keep, left_out = _no_rows(inc, walk["per_symbol"], overrides, cust, seen)
    for symbol in keep:
        cat, cat_from = _category(symbol)
        rows.append({
            "symbol": cust.symbol(symbol),
            "country": classify_country(symbol, overrides),
            "category": cat, "category_from": cat_from,
            "max_cost": 0.0, "year_end_cost": 0.0,
            **_money_cols(symbol, inc[symbol]),
            "unknown_acb": False,
            **_custody_field(symbol), **_source(symbol),
            "futures": is_plain_future(symbol),
        })

    by_country: Dict[str, Dict[str, Optional[float]]] = {}
    for r in rows:
        c = by_country.setdefault(r["country"], {
            "max_cost": 0.0, "year_end_cost": 0.0, "income": 0.0, "gain": 0.0})
        # NOTE: summing per-symbol maxima overstates a true simultaneous
        # per-country maximum (the symbols may not have peaked together) —
        # a conservative upper bound, which is the safe direction for a
        # disclosure form. The filing-threshold test below does NOT use
        # this: it uses the event-wise simultaneous total. An unknown
        # income or gain (None: no gains file) leaves the total unknown.
        for k in c:
            c[k] = (None if c[k] is None or r[k] is None
                    else c[k] + r[k])
    for c in by_country.values():
        for k in c:
            if c[k] is not None:
                c[k] = M.shown(c[k], 2)

    max_total = walk["max_total_cost"]
    cls = classification_check(walk, threshold, conflicts, _walk_as)
    stated = _stated_total(walk, conflicts, cash_pools, _walk_as)
    covered, closes = _with_closes(given, walk, conflicts, _as, lambda ids: full_history_pass(
        base_paths, sheltered_paths, phantoms, tax_date, option_timing, income_rules, ids))
    by_issuer = _country_report(countries, symbols, rows, conflicts,
                                lambda ov: _one_walk(given, ov), year)
    year_end = f"{year}-12-31"
    year_complete = today > year_end
    # The cash a ledger could not cost (CA-RPT-20): its rows, and the
    # accounts it could not read at all; either leaves the total open.
    cash_unknown = [r for r in rows if r.get("cash") and r["unknown_acb"]]
    not_counted = list((cash or {}).get("not_counted") or [])
    total_settled = not cash_unknown and not any(
        n.get("unknown") for n in not_counted)
    as_of = year_end if year_complete else (
        walk.get("last_date") or min(today, year_end))
    expired = _expired_held(walk)
    return {
        "year": year,
        "base_currency": base_currency,
        "max_total_cost": max_total,
        "max_total_date": walk["max_total_date"],
        "filing_threshold": threshold,
        # What the verdict line says (verdict_keys), and whether the
        # classification leaves it open (TJ-4956).
        **verdict_keys(max_total, threshold, detailed_threshold,
                       total_settled, year_complete, cls,
                       not any(r["unknown_acb"] and not r.get("cash")
                               for r in rows), stated, covered),
        # Of the maximum, what rests on costs the books state (TJ-6521).
        "max_total_cost_stated": stated,
        # The trades marked CLOSE it leaves out, and the maximum with the
        # purchases among them held long (_with_closes; TJ-6520).
        "closes_not_counted": closes, "max_total_cost_with_closes": covered,
        **cls,
        # The verdict covers these brokerage books only (S052-13): the
        # JSON carries the text report's qualification (A2-0682).
        "scope": "books_only",
        "scope_note": ("on these books only: specified foreign property "
                       "held outside them (a foreign bank account or "
                       "cash held elsewhere, certificate shares, a "
                       "foreign rental) is not counted and adds to the "
                       "same threshold"),
        # The cash held outside Canada in the books (CA-RPT-20): the
        # accounts read for it ({account: country}), whether the
        # ledger that costs it computed, the accounts whose cash is not
        # counted (and why), and whether the total is settled: a cash
        # row of unknown cost leaves it open.
        "cash_accounts": dict((cash or {}).get("accounts") or {}),
        "cash_ledger_status": (cash or {}).get("ledger_status"),
        "cash_not_counted": not_counted,
        "cash_unknown_cost": [_cash_cell(r) for r in cash_unknown],
        "total_settled": total_settled,
        "detailed_threshold": detailed_threshold,
        "properties": rows,
        "by_country": by_country,
        "review_symbols": [r["symbol"] for r in rows
                           if r["country"] in (REVIEW, CRYPTO)
                           or (r["symbol"] in by_issuer[
                               "country_review_symbols"]
                               and not r.get("cash"))],
        "crypto_symbols": [r["symbol"] for r in rows
                           if r["country"] == CRYPTO],
        "unknown_acb_symbols": [r["symbol"] for r in rows if r["unknown_acb"]],
        # The rows whose category is the user's to set (units or a fund
        # in the interlisted master): property_category.
        "category_review_symbols": [r["symbol"] for r in rows
                                    if r["category"] is None],
        "futures_symbols": sorted(futures),
        "missing_history_applied": phantoms is not None,
        "unused_overrides": unused_overrides,
        # (Schema 2: `deferred_wash_not_in_cost`, always {}, and
        # `full_history_wash`, always true, are gone: the pools are the
        # engine's, every superficial-loss addition where it applied
        # it.)
        "tax_date_basis": tax_date,
        "year_complete": year_complete,
        "as_of": as_of,
        "expired_options_held": expired,
        # What decided each share's country, the ones assumed from
        # their listing, the ones an ISIN counts against it and the
        # ones to review (_country_report; CA-RPT-02).
        # (Schema 2: `canadian_issuer_symbols`, `foreign_issuer_symbols`
        # and `foreign_issuer_countries`, the symbols counted against
        # their ISIN, are gone: the ISIN decides, TJ-4957.)
        **by_issuer,
        # The accounts read as held with a custodian outside Canada
        # ({account: ISO alpha-3}): their Canadian issuers' shares and
        # options are rows (`custody_account`), category 6, at their share of the
        # pooled ACB (CA-RPT-02, CA-RPT-18).
        "custodians": dict(sorted(cust.custody.items())),
        # What was read without its gains file: the income and gain of
        # its properties are null, not 0 (backlog TJ-0355).
        "gains_not_given": not_given,
        # Held only short in the year, with a gain or income: not rows
        # (CA-RPT-19); their gains are in the capital gains report. Held
        # at no time in the year, with an income or a gain that trails a
        # sale or a merger of an earlier one: not rows either (TJ-6516).
        "short_only_symbols": left_out["short"],
        "not_held_symbols": left_out["not_held"],
    }


_money = fmt_money                  # shared report-layer formatter


# Essentials first (docs/output-style.md): with --brief (what `tjs
# t1135` passes unless --details) a message is its headline and the
# report is render_brief; the standalone tool prints everything.
_DETAILS = True


def _cat(row: Dict[str, Any]) -> str:
    """A property row's CAT cell: its T1135 category, `?` for the user
    to set."""
    return "?" if row.get("category") is None else str(row["category"])


def _dl(lines: List[str]) -> List[str]:
    """A message's detail lines: with --details only."""
    return list(lines) if _DETAILS else []


def _amt(v: Optional[float]) -> str:
    """An income or gain cell: n/a when unknown (no gains file read for
    it, backlog TJ-0355)."""
    return "n/a" if v is None else _money(v)


def _custody_note(rep: Dict[str, Any]) -> Optional[str]:
    """The legend line of the custody rows (CA-RPT-02, CA-RPT-18), or
    None."""
    held = [f"{r['symbol']} ({r['custody_account']})"
            for r in rep["properties"] if r.get("custody_account")]
    if not held:
        return None
    return (f"{', '.join(held[:2])}"
            f"{' +' + str(len(held) - 2) + ' more' if len(held) > 2 else ''}"
            f": a Canadian issuer held with a custodian outside Canada, "
            f"CAT 6 under its country")


def _cash_cell(row: Dict[str, Any]) -> str:
    """A row's SYMBOL cell: a cash row's names its account (`USD cash
    (crypto)`, CA-RPT-20)."""
    if row.get("cash"):
        return f"{row['symbol']} ({row['cash_account']})"
    return str(row["symbol"])


def _few(names: List[str], n: int = 2) -> str:
    return (", ".join(names[:n])
            + (f" +{len(names) - n} more" if len(names) > n else ""))


def _only_transit_open(rep: Dict[str, Any]) -> bool:
    """All that leaves the total open is cash in transit at the year end:
    the ledger computed, no cost is missing (backlog TJ-1271)."""
    open_ = [n for n in rep.get("cash_not_counted") or [] if n.get("unknown")]
    return (bool(open_) and rep.get("cash_ledger_status") == "computed"
            and not rep.get("cash_unknown_cost")
            and all(n.get("year_end_transit") for n in open_))


def _cash_acts(rep: Dict[str, Any]) -> List[Tuple[str, str]]:
    """The `! ` lines of the cash in the books (CA-RPT-20), each with
    the command that says more: the rows of unknown cost (below the
    threshold the NOT SETTLED verdict names them), the accounts whose
    cash is not counted."""
    out: List[Tuple[str, str]] = []
    unk = rep.get("cash_unknown_cost") or []
    if unk and _over(rep):
        out.append((f"{_few(unk, 1)}: cost unknown (fx-cash v2 refuses)",
                    "tjs fx-cash --ledger v2"))
    for n in rep.get("cash_not_counted") or []:
        if n.get("year_end_transit"):
            # The ledger computed: the cost is known, where the cash was
            # is not (backlog TJ-1271).
            out.append((f"{n['account']}: {n.get('currency') or ''} cash in "
                        f"transit at the year end, where it was held is open",
                        "tjs t1135 --details"))
        elif n.get("unknown"):
            # The ledger could not run, or refused before it reached the
            # account's cash (backlog TJ-0657).
            out.append((f"{n['account']}: cash not counted (fx-cash v2 "
                        + ("refuses)"
                           if rep.get("cash_ledger_status")
                           == "not_computed" else "could not run)"),
                        "tjs fx-cash --ledger v2"))
        elif n.get("transit"):
            # In transit inside the year: its cost is known, where it
            # was held is not (backlog TJ-1228).
            out.append((f"{n['account']}: {n.get('currency') or ''} cash in "
                        f"transit during the year, not in the maximum",
                        "tjs t1135 --details"))
        else:
            out.append((f"{n['account']}: {n.get('currency') or ''} cash "
                        f"not counted: add it by hand",
                        "tjs t1135 --details"))
    return out


def _no_gains_note(rep: Dict[str, Any]) -> Optional[str]:
    """What the INCOME and GAIN(LOSS) n/a cells mean, or None."""
    ng = rep.get("gains_not_given") or []
    if not ng:
        return None
    return (f"INCOME and GAIN(LOSS) n/a: no gains file (--gains) for "
            f"{', '.join(ng[:2])}"
            f"{' +' + str(len(ng) - 2) + ' more' if len(ng) > 2 else ''}")


def _over(rep: Dict[str, Any]) -> bool:
    """Over the threshold as counted (a report from before the key:
    its `filing_required`)."""
    v = rep.get("over_threshold_as_counted")
    return bool(rep.get("filing_required")) if v is None else bool(v)


def _over_unproved(rep: Dict[str, Any]) -> bool:
    """Over the threshold only as counted: on the costs the books state it
    is not, so cash of unknown cost decides (NOT SETTLED, not FILING
    REQUIRED; backlog TJ-6521)."""
    v = rep.get("max_total_cost_stated")
    return (_over(rep) and v is not None
            and not v > rep["filing_threshold"])


def _not_settled_over(rep: Dict[str, Any]) -> str:
    """The verdict of _over_unproved."""
    cur = rep["base_currency"]
    return (f"=> NOT SETTLED: over {_money(rep['filing_threshold'])} {cur} "
            f"only with a cost the books do not give "
            f"({_money(rep['max_total_cost_stated'])} {cur} without it): "
            f"{_cash_open(rep)}")


def _over_with_closes(rep: Dict[str, Any]) -> bool:
    """Below the threshold as counted, but over it, or not known to be under
    it, with the purchases left out as covers of a short from before the
    files (NOT SETTLED; TJ-6520)."""
    v = rep.get("max_total_cost_with_closes", 0.0)
    return not _over(rep) and (v is None or v > rep["filing_threshold"])


def _closes_open(rep: Dict[str, Any]) -> str:
    """Why those purchases leave the total open."""
    v = rep["max_total_cost_with_closes"]
    return ("the purchases marked CLOSE (below) could take it over"
            if v is None else f"{_money(v)} {rep['base_currency']} with the "
            f"purchases marked CLOSE (below)")


def _close_acts(rep: Dict[str, Any], said: Iterable[str]) -> List[str]:
    """The `! ` line of each trade marked CLOSE that closed a position the
    files do not hold: three, then how many more (--details names all). Not a
    sale of a security in `said`, those the view's unknown-ACB line names."""
    out = []
    es = [e for e in rep.get("closes_not_counted") or []
          if e["action"] == "buy" or e["symbol"] not in said]
    for e in es[:3]:
        buy = e["action"] == "buy"
        out.append(f"{e['symbol']} ({e['account']}) {e['date']}: {e['units']:,.10g} "
                   f"{'bought' if buy else 'sold'}, coded {e['open_close']}"
                   f"{' (opened too)' if e['also_opens'] else ''}: "
                   f"{'not counted' if buy else 'cost unknown'}")
    if len(es) > 3:
        out.append(f"{len(es) - 3} more marked CLOSE with no opening in the files")
    return out


def _open_conflicts(rep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The conflicts an UNRESOLVED test waits on, in the order named."""
    by = {c["symbol"]: c for c in rep.get("classification_conflicts") or []}
    return [by[s] for s in rep.get("classification_unresolved_symbols") or []
            if s in by]


def _acb_unknown(rep: Dict[str, Any]) -> List[str]:
    """The properties (not cash) counted at an unknown ACB: their cost,
    and so the total, is understated."""
    return [r["symbol"] for r in rep.get("properties") or []
            if r.get("unknown_acb") and not r.get("cash")]


# What gives an unknown ACB its cost (docs/commands.md, find-missing-
# history).
_ACB_FIX = ("add its purchase (an older export, or an OPENING line with "
            "its cost: tjs find-missing-history), then `tjs run`")


def _cash_open(rep: Dict[str, Any]) -> str:
    """Why the cash leaves the total open, with the command that says
    more: its cost is unknown, or only where cash in transit at the
    year end was held is (backlog TJ-1271)."""
    if _only_transit_open(rep):
        return ("where cash in transit at the year end was held is open "
                "— tjs t1135 --details")
    return "some cash's cost is unknown — tjs fx-cash --ledger v2"


def _conflict_words(c: Dict[str, Any]) -> str:
    """What is open in a conflict, in the verdict's parenthesis."""
    if c.get("kind") == "option":
        return ("an option on a "
                + ("Canadian" if c.get("counted_as") == _TI.CAN
                   else "foreign") + f" listing; {_isin_words(c)}")
    return _isin_words(c)


def _verdict_open(rep: Dict[str, Any], limit: int = 2
                  ) -> Optional[Tuple[str, str]]:
    """While the classification leaves the test open (UNRESOLVED;
    backlog TJ-4956): (what could reverse it, the ticker.map lines that
    settle it: those of `limit` symbols, the rest counted), else None.
    A figure is "at least" where a cost behind it is not known."""
    if rep.get("classification_status") != UNRESOLVED:
        return None
    cur = rep["base_currency"]
    cs = _open_conflicts(rep)
    syms = [c["symbol"] for c in cs]
    it = "it" if len(syms) == 1 else "them"
    what = _conflict_words(cs[0]) if cs else "its sources disagree"
    complete = rep.get("year_complete", True)
    so_far = "" if complete else " so far"
    floor = (" at least" if _acb_unknown(rep)
             or not rep.get("total_settled", True) else "")
    if _over(rep):
        why = (f"{_few(syms)} may not be foreign property ({what}): "
               f"without {it} the maximum{so_far} is{floor} "
               f"{_money(rep['max_total_cost_low'])} {cur}")
        order = (("not_foreign", "not foreign property"),
                 ("foreign", "foreign property"))
    else:
        unk = list(rep.get("classification_unknown_cost_symbols") or [])
        why = (f"{_few(syms)} may be foreign property ({what}): with "
               f"{it} the maximum{so_far} is"
               f"{' at least' if unk else floor} "
               f"{_money(rep['max_total_cost_high_at_least'])} {cur}"
               + (f", plus {_few(unk)} at a cost the books do not give"
                  if unk else ""))
        order = (("foreign", "foreign property"),
                 ("not_foreign", "not foreign property"))
    parts = []
    for c in cs[:limit]:
        notes = [_line_note(c, k) for k, _ in order]
        if notes[0] == notes[1]:        # the earlier symbol: said once
            notes[1] = ""
        parts.append(" or ".join(
            _noted(_line(c, k), label, note)
            for (k, label), note in zip(order, notes)))
    more = len(cs) - limit
    fix = ("Add " + "; ".join(parts)
           + (f"; and the lines of {more} more (tjs t1135 --details)"
              if more > 0 else "")
           + " to ticker.map, then `tjs run` and `tjs t1135`"
           + ("." if complete or _over(rep) else
              "; the test runs to Dec 31, re-run after it."))
    return why, fix


def _verdict_head(rep: Dict[str, Any]) -> Optional[str]:
    """The verdict line while the classification leaves the test open:
    it replaces "FILING REQUIRED" and "no T1135 required" (below the
    threshold with a cost unknown, NOT SETTLED keeps the line and
    _verdict_tail says the rest; over it, this line says both)."""
    open_ = _verdict_open(rep)
    settled = rep.get("total_settled", True)
    if not open_ or not (_over(rep) or (settled and not _acb_unknown(rep))):
        return None
    where = "over" if _over(rep) else "below"
    as_of = rep.get("as_of") or f"{rep['year']}-12-31"
    so_far = ("" if _over(rep) or rep.get("year_complete", True)
              else f" so far (books through {as_of})")
    return (f"=> NOT RESOLVED: {where} the "
            f"{_money(rep['filing_threshold'])} {rep['base_currency']} "
            f"threshold as counted{so_far}, but {open_[0]}"
            + ("" if settled else f"; NOT SETTLED either: {_cash_open(rep)}"))


def _verdict_tail(rep: Dict[str, Any], limit: int = 2) -> List[str]:
    """The lines under the verdict about the holdings whose being
    foreign property is open (backlog TJ-4956, TJ-4963): the lines to
    add while the test is open; that the test reads the same either way
    when it does (the holdings of the year only, their options
    included)."""
    open_ = _verdict_open(rep, limit)
    if open_:
        return ([] if _verdict_head(rep)
                else [f"Also not resolved: {open_[0]}."]) + [open_[1]]
    if rep.get("classification_status") != VERDICT_HOLDS:
        return []
    cur = rep["base_currency"]
    syms = [c["symbol"] for c in rep.get("classification_conflicts") or []
            if c.get("affects") == "total" and c.get("held_in_year")]
    low, high = rep.get("max_total_cost_low"), rep.get("max_total_cost_high")
    if high is None:
        span = ""
    elif low == high:
        span = f" (the maximum stays {_money(low)} {cur})"
    else:
        span = f" (the maximum is {_money(low)} to {_money(high)} {cur})"
    kinds = {c.get("kind") for c in rep.get("classification_conflicts")
             or [] if c.get("affects") == "total" and c.get("held_in_year")}
    why = ("an option and its share disagree" if kinds == {"option"}
           else "a depositary receipt and the company behind it"
           if kinds == {_TI.RECEIPT}
           else "another holding's ISIN says otherwise"
           if kinds == {_TI.EARLIER}
           else "its sources disagree" if kinds <= set(_OPEN_REVIEWS)
           else "sources disagree, options with their shares"
           if kinds <= set(_OPEN_REVIEWS) | {"option"}
           else "each is open")
    return [f"Counting {_few(syms)} the other way ({why}) does not "
            f"change this{span}."]


def _part(rep: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """Where a filing is required: (`simplified_method_available`, why
    the part is open when it is None)."""
    simplified = rep.get("simplified_method_available")
    if simplified is not None:
        return bool(simplified), ""
    cur = rep["base_currency"]
    det = rep.get("detailed_threshold", DETAILED_THRESHOLD)
    low = rep.get("max_total_cost_low", rep["max_total_cost"])
    high = rep.get("max_total_cost_high", rep["max_total_cost"])
    under = rep["max_total_cost"] < det
    why = []
    if under and not rep.get("year_complete", True):
        why.append(f"under {_money(det)} {cur} so far")
    if under and not rep.get("total_settled", True):
        why.append(_cash_open(rep).split(" — ")[0])
    if not under and rep.get("max_total_cost_stated", det) < det:
        why.append(_cash_open(rep).split(" — ")[0])
    if under and _acb_unknown(rep):
        why.append(f"the cost of {_few(_acb_unknown(rep))} is unknown")
    if low < det and (high is None or high >= det):
        syms = [c["symbol"] for c in rep.get("classification_conflicts")
                or [] if c.get("affects") == "total"
                and c.get("held_in_year")]
        why.append(f"it depends on how {_few(syms)} "
                   f"{'is' if len(syms) == 1 else 'are'} counted")
    most = rep.get("max_total_cost_with_closes", 0.0)
    if under and (most is None or most >= det):
        why.append(_closes_open(rep))
    return None, "; ".join(why) or "not decided"


def _brief_verdict(rep: Dict[str, Any], thr: str, complete: bool,
                   as_of: str) -> List[str]:
    """render_brief's verdict line, and what follows it about the
    classification (_verdict_tail)."""
    lines: List[str] = []
    settled = rep.get("total_settled", True)
    head = _verdict_head(rep)
    if head:
        lines.append(head)
    elif _over_unproved(rep):
        lines.append(_not_settled_over(rep))
    elif _over(rep):
        simplified, why = _part(rep)
        part = (f"Part A or Part B open ({why})" if simplified is None
                else "simplified method (Part A)" if simplified
                else "detailed method (Part B)")
        lines.append(f"=> T1135 FILING REQUIRED (over {thr}): {part}")
    elif not settled:
        # Cash of unknown cost (CA-RPT-20): no verdict below the line.
        lines.append(f"=> NOT SETTLED: below {thr}"
                     f"{'' if complete else ' so far'}, but "
                     + _cash_open(rep))
    elif _acb_unknown(rep):
        # A property at an unknown ACB: the total is understated
        # (--details: _ACB_FIX).
        lines.append(f"=> NOT SETTLED: below {thr}"
                     f"{'' if complete else ' so far'}, but the cost of "
                     f"{_few(_acb_unknown(rep))} is unknown — "
                     f"tjs find-missing-history")
    elif _over_with_closes(rep):
        lines.append(f"=> NOT SETTLED: below {thr}"
                     f"{'' if complete else ' so far'}, but {_closes_open(rep)}")
    elif complete:
        lines.append(f"=> below the {thr} threshold on these books: "
                     f"no T1135 required")
    else:
        lines.append(f"=> below the {thr} threshold so far (books "
                     f"through {as_of}): re-run after Dec 31")
    return lines + _verdict_tail(rep)


# A row's FROM cell: what decided its country (`country_source`).
_FROM = {_TI.OVERRIDE: "line", _TI.ISIN: "ISIN", _TI.TOBASE: "tobase.map",
         _TI.LEARNED: "learned", _TI.ASSUMED: "assumed",
         _TI.LISTING: "listing", "custodian": "custodian",
         "cash": "account"}


def _from(row: Dict[str, Any]) -> str:
    if row.get("country_review") in _OPEN_REVIEWS:
        return "review"
    return _FROM.get(str(row.get("country_source") or ""), "-")


def _from_notes(r: Dict[str, Any]) -> List[str]:
    """A row's note on what decided its country (--details)."""
    if r.get("country_review") in _OPEN_REVIEWS:
        return []               # the warning above the table says why
    src = r.get("country_source")
    acct = r.get("country_source_account") or "?"
    if src == _TI.ISIN:
        also = r.get("country_learned_accounts") or []
        return [f"country from the ISIN in {acct}'s export"
                + (f", for {', '.join(also)} too" if also else "")]
    if src == _TI.LEARNED:
        return [f"country learned from the ISIN in {acct}'s export of the "
                f"same security"]
    if src == _TI.OVERRIDE:
        return ["country from a ticker.map T1135 line"
                + (f" (`{r['country_line']}`)"
                   if r.get("country_line") else "")]
    if src == _TI.TOBASE:
        return ["country from tobase.map's issuer country"]
    if src == _TI.ASSUMED:
        return ["country assumed from the listing: no ISIN in the exports"]
    return []


def _listing_words(code: str) -> str:
    return "Canadian" if code == _TI.CAN else code


def _overruled(rep: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The `country_decisions` entries an ISIN counts otherwise than
    their listing would: the ones that move on or off the form first."""
    named = set(rep.get("listing_overruled_symbols") or ())
    es = [e for e in rep.get("country_decisions") or []
          if e["symbol"] in named]
    return sorted(es, key=lambda e: (
        e["foreign_property"] == (e["listing_country"] != _TI.CAN),
        e["symbol"]))


def _country_acts(rep: Dict[str, Any]) -> List[str]:
    """The default view's `! ` lines on the countries (CA-RPT-02): the
    securities to review and the ones an ISIN counts against their
    listing."""
    out: List[str] = []
    rev = _said_review(rep)
    if rev:
        cs = rep.get("classification_conflicts") or []
        short = {_TI.RECEIPT: "depositary receipt",
                 _TI.EARLIER_COUNTRY: "another ISIN before"}
        out.append(f"{len(rev)} to review for the country: " + _few(
            [f"{e['symbol']} ({short.get(e['reason']) or _review_words(e, cs)})"
             for e in rev], 1))
    over = _overruled(rep)
    if over:
        names = [f"{e['symbol']} ({_listing_words(e['country'])})"
                 for e in over]
        head = f"{len(over)} counted by ISIN, not listing: "
        # An act line is never wrapped: one name where two run long.
        out.append(head + (_few(names) if len(head + _few(names)) <= 76
                           else _few(names, 1)))
    return out


def _inferred_income(rep: Dict[str, Any], every: bool = False) -> List[str]:
    """The one line on the properties whose INCOME holds a dividend
    whose gross was inferred at an assumed withholding rate (a property's
    `assumed_withholding`; both views; TJ-5548): the default view's names
    the first two, `every` (the details') each one (TJ-6181)."""
    from taxjson.lib.assumed_withholding import RATE_TEXT
    syms = [r["symbol"] for r in rep.get("properties") or [] if r.get("assumed_withholding")]
    if not syms:
        return []
    return [f"INCOME of {', '.join(syms) if every else _few(syms)}: a dividend's gross "
            f"inferred at an assumed {RATE_TEXT} withholding"]


def _assumed_act(rep: Dict[str, Any]) -> List[str]:
    """The default view's `! ` line on the countries assumed from the
    listing: how many, and their cost. The last of the lines: it asks
    for a look, not for a fix."""
    n = len(rep.get("assumed_symbols") or [])
    if not n:
        return []
    cost = _cost_sum([e for e in rep.get("country_decisions") or []
                      if e["country_source"] == _TI.ASSUMED])
    return [f"{n} countr{'y' if n == 1 else 'ies'} assumed from the "
            f"listing (no ISIN): cost {_money(cost)} "
            f"{rep['base_currency']}"]


def _country_warns(rep: Dict[str, Any]) -> List[str]:
    """render_report's warnings on the countries: each security to
    review, with the ticker.map line that settles it."""
    cs = rep.get("classification_conflicts") or []
    out = []
    for e in _said_review(rep):
        lines = " or ".join(f"`{x}`" for x in e.get("lines") or [])
        out.append(
            f"{e['symbol']}: {_review_words(e, cs)} — add "
            + (lines if lines else f"`T1135 {e['symbol']} COUNTRY`")
            + (" (to keep it), or its line with the company's country"
               if e["reason"] == _TI.RECEIPT and lines else "")
            + " to ticker.map once you know (COUNTRY: a three-letter "
              "code; CA: not foreign property).")
    return out


def _render_country_lists(lines: List[str], rep: Dict[str, Any], item: Any,
                          end_col: str) -> None:
    """t1135 --details: the securities an ISIN counts otherwise than
    their listing would, each with the line for someone who knows
    otherwise; and the ones whose country is assumed from the listing,
    with their cost (CA-RPT-02)."""
    from taxjson.lib import out as _out
    cur = rep["base_currency"]
    over = _overruled(rep)
    if over:
        lines.append("COUNTED BY THE ISIN, NOT THE LISTING")
        for e in over:
            acct = e.get("country_source_account") or "?"
            how = ("learned from " if e["country_source"] == _TI.LEARNED
                   else "")
            was = e["listing_country"]
            item(f"{e['symbol']}: "
                 + ("not foreign property" if not e["foreign_property"]
                    else e["country"])
                 + f" by its ISIN ({e.get('isin_country_code') or '?'}, "
                   f"{how}{acct}); its listing says "
                   f"{_listing_words(was)}. Cost: "
                   f"{_money(e['max_cost'])} {cur} at most in the year. If "
                   f"you know otherwise: `T1135 {e['symbol']} "
                   f"{'CA' if was == _TI.CAN else was}` (or its country of "
                   f"residence) in ticker.map.")
        lines.append("")
    assumed = [e for e in rep.get("country_decisions") or []
               if e["country_source"] == _TI.ASSUMED]
    if assumed:
        lines.append("COUNTRY ASSUMED FROM THE LISTING (no ISIN in the "
                     "exports)")
        table = [(e["symbol"], _listing_words(e["country"]),
                  "yes" if e["foreign_property"] else "no",
                  _money(e["max_cost"]), _money(e["year_end_cost"]))
                 for e in assumed]
        lines.extend(_out.fit_table(
            ("SYMBOL", "ASSUMED", "ON THE FORM", "MAX COST IN YR", end_col),
            table, aligns=["<", "<", "<", ">", ">"]))
        item(f"{len(assumed)} in all: "
             f"{_money(rep.get('assumed_foreign_cost') or 0.0)} {cur} "
             f"counted as foreign property, "
             f"{_money(rep.get('assumed_not_foreign_cost') or 0.0)} {cur} "
             f"as Canadian (maximum costs summed). A foreign company "
             f"listed in Canada, or a Canadian one listed abroad, is "
             f"assumed wrongly: `T1135 SYMBOL COUNTRY` in ticker.map "
             f"decides it.")
        lines.append("")


def render_brief(rep: Dict[str, Any]) -> str:
    """The default view: the filing verdict and its figure, the two
    tables under a legend, then one `! ` line per thing to act on and
    what the test leaves out — the notes and every caveat with
    --details (render_report)."""
    from taxjson.lib import out as _out
    cur = rep["base_currency"]
    complete = rep.get("year_complete", True)
    as_of = rep.get("as_of") or f"{rep['year']}-12-31"
    cmd = "tjs t1135 --details"
    lines: List[str] = [
        f"T1135 — Foreign Income Verification Statement helper, tax year "
        f"{rep['year']}, {cur}", "",
        "FILING REQUIREMENT — total-cost test, ITA 233.3"]
    when = f" on {rep['max_total_date']}" if rep["max_total_date"] else ""
    lines.append(f"Maximum total cost in {rep['year']}"
                 f"{'' if complete else ' so far'}: "
                 f"{_money(rep['max_total_cost'])} {cur}{when}")
    thr = f"{_money(rep['filing_threshold'])} {cur}"
    for v in _brief_verdict(rep, thr, complete, as_of):
        lines.extend(_out.wrap(v))
    acts: List[str] = []
    cash_acts = _cash_acts(rep)
    if rep.get("expired_options_held"):
        _ex = rep["expired_options_held"]
        acts.append(f"{len(_ex)} expired long option(s) still counted at "
                    f"cost: {', '.join(_ex[:2])}"
                    f"{' +' + str(len(_ex) - 2) + ' more' if len(_ex) > 2 else ''}")
    acts.extend(_country_acts(rep))
    _ng = _no_gains_note(rep)
    if _ng:
        acts.append(_ng)
    rows = rep["properties"]
    end_col = "COST AT DEC 31" if complete else f"COST AT {as_of}"
    no_cost = "unknown ACB, cost understated"
    _so = rep.get("short_only_symbols") or []
    if _so:
        acts.append(f"{_so[0]}"
                    f"{' +' + str(len(_so) - 1) + ' more' if len(_so) > 1 else ''}"
                    f": held only short: an obligation, not a row")
    _nh = rep.get("not_held_symbols") or []
    if _nh:
        acts.append(f"{_few(_nh, 1)}: income or gain, but not held in "
                    f"{rep['year']}: not a row")
    if rows:
        by_note: Dict[str, List[str]] = {}
        for r in rows:
            if r["unknown_acb"] and not r.get("cash"):
                by_note.setdefault(no_cost, []).append(r["symbol"])
            if r["country"] == REVIEW \
                    and r.get("country_review") not in _OPEN_REVIEWS:
                by_note.setdefault("unclassified: add a ticker.map T1135 "
                                   "line", []).append(r["symbol"])
            elif r["country"] == CRYPTO:
                # A crypto platform's cash too: its country is its
                # account's custodian_country (CA-RPT-20; --details).
                by_note.setdefault("crypto, check where held",
                                   []).append(_cash_cell(r))
            if r["category"] is None:
                by_note.setdefault(f"{r['category_from']}s, not shares: "
                                   f"set the T1135 category",
                                   []).append(r["symbol"])
        for n, syms in by_note.items():
            acts.append(f"{', '.join(syms[:3])}"
                        f"{' +' + str(len(syms) - 3) + ' more' if len(syms) > 3 else ''}"
                        f": {n}")
        lines.append("")
        lines.append("PER PROPERTY — taxable accounts only")
        lines.append("Amounts are cost (ACB), not market value; MAX COST "
                     "IN YR: the most held at once; FROM: what decided the "
                     "country.")
        if any(r.get("cash") for r in rows):
            lines.append("CAT: the form's category (1 cash; 2 shares; 6 "
                         "options, futures, crypto); a ticker.map T1135 "
                         "line sets another.")
        else:
            lines.append("CAT: the form's category (2 shares; 6 options, "
                         "futures, crypto); ticker.map `T1135 SYMBOL "
                         "COUNTRY CAT` sets another.")
        _cn = _custody_note(rep)
        if _cn:
            lines.append(_cn + ".")
        table = [(_cash_cell(r), r["country"], _from(r), _cat(r),
                  _money(r["max_cost"]), _money(r["year_end_cost"]),
                  _amt(r["income"]), _amt(r["gain"])) for r in rows]
        lines.extend(_out.fit_table(
            ("SYMBOL", "COUNTRY", "FROM", "CAT", "MAX COST IN YR", end_col,
             "INCOME", "GAIN(LOSS)"), table,
            aligns=["<", "<", "<", "<", ">", ">", ">", ">"], drop=(6,)))
        lines.append("")
        lines.append("PER COUNTRY — upper-bound aggregates")
        ctable = [(c, _money(v["max_cost"]), _money(v["year_end_cost"]),
                   _amt(v["income"]), _amt(v["gain"]))
                  for c, v in sorted(rep["by_country"].items())]
        lines.extend(_out.fit_table(
            ("COUNTRY", "MAX COST IN YR", end_col, "INCOME", "GAIN(LOSS)"),
            ctable, aligns=["<", ">", ">", ">", ">"]))
    else:
        lines.append("")
        lines.append("No specified foreign property found in the inputs.")
    acts.extend(_inferred_income(rep))
    acts.extend(_assumed_act(rep))
    lines.append("")
    # The cash the test could not count comes first: it decides
    # whether the verdict stands (CA-RPT-20).
    for a, c in cash_acts:
        lines.append(_out.act(a, c))
    said = {s for a in acts[:4] if a.endswith(f": {no_cost}")
            for s in _acb_unknown(rep)[:3]}
    for a in _close_acts(rep, said):
        lines.append(_out.act(a))
    for a in acts[:4]:
        lines.append(_out.act(a, cmd))
    if len(acts) > 4:
        lines.append(_out.act(f"{len(acts) - 4} more", cmd))
    lines.append("Not counted: foreign property outside these books (a "
                 f"foreign bank account, cash held elsewhere) — {cmd}")
    return "\n".join(lines)


def _close_warns(rep: Dict[str, Any]) -> List[str]:
    """render_report's warning on each trade of _close_acts."""
    out = []
    for e in rep.get("closes_not_counted") or []:
        what = f"{e['symbol']} ({e['account']}) {e['date']}: {e['units']:,.10g}"
        buy = e["action"] == "buy"
        opened = (" The code says the fill also opened a position: the files "
                  "do not say how much of it." if e["also_opens"] else "")
        out.append(
            (f"{what} bought for {_money(e['cost'])} {rep['base_currency']} "
             f"are coded {e['open_close']}, and the files hold no short they "
             f"close: read as the cover of one from before the files, so they "
             f"are not counted.{opened} If you held them, " if buy else
             f"{what} sold are coded {e['open_close']}, and the files hold no "
             f"purchase of them: held until then, at a cost the files do not "
             f"give.{opened} ")
            + ("their cost adds to the test: correct the code. If not, add the "
               "short sale they close, or an OPENING line with their units "
               "negative and cost=unknown" if buy else
               "Add their purchase (`tjs find-missing-history`)")
            + ", then `tjs run`.")
    return out


def _report_verdict(rep: Dict[str, Any], para: Any, complete: bool,
                    as_of: str) -> None:
    """render_report's verdict lines, and what follows them about the
    classification (_verdict_tail)."""
    cur = rep["base_currency"]
    _head = _verdict_head(rep)
    if _head:
        para(_head, "  ", "     ")
    elif _over_unproved(rep):
        para(_not_settled_over(rep), "  ", "     ")
    elif _over(rep):
        para(f"=> T1135 FILING REQUIRED "
             f"(exceeds {_money(rep['filing_threshold'])} {cur})",
             "  ", "     ")
        _simplified, _why = _part(rep)
        if _simplified is None:
            para(f"=> Part A or Part B open ({_why}; the detailed method "
                 f"from {_money(rep['detailed_threshold'])} {cur}; T1135 "
                 f"instructions)", "  ", "     ")
        elif _simplified:
            para(f"=> Simplified method (Part A) available "
                 f"(stayed under {_money(rep['detailed_threshold'])} "
                 f"{cur}; T1135 instructions)", "  ", "     ")
        else:
            para(f"=> Detailed method (Part B) required "
                 f"(reached {_money(rep['detailed_threshold'])} "
                 f"{cur}; T1135 instructions)", "  ", "     ")
    elif not rep.get("total_settled", True):
        # Cash of unknown cost (CA-RPT-20): no verdict below the line.
        para(f"=> NOT SETTLED: below "
             f"{_money(rep['filing_threshold'])} {cur} "
             f"{'on these books' if complete else f'so far (books through {as_of})'}"
             + (", but where cash in transit at the year end was held is "
                "open (see the notes) — the total may be higher"
                if _only_transit_open(rep) else
                ", but the cost of some cash in them is unknown (see the "
                "notes) — the total may be higher"), "  ", "     ")
    elif _acb_unknown(rep):
        # A property at an unknown ACB: the total is understated.
        para(f"=> NOT SETTLED: below "
             f"{_money(rep['filing_threshold'])} {cur} "
             f"{'on these books' if complete else f'so far (books through {as_of})'}"
             f", but the cost of {', '.join(_acb_unknown(rep))} is "
             f"unknown (bought before the data: the total is "
             f"understated) — {_ACB_FIX}", "  ", "     ")
    elif _over_with_closes(rep):
        para(f"=> NOT SETTLED: below "
             f"{_money(rep['filing_threshold'])} {cur} "
             f"{'on these books' if complete else f'so far (books through {as_of})'}"
             f", but {_closes_open(rep)}", "  ", "     ")
    elif complete:
        para(f"=> below the {_money(rep['filing_threshold'])} {cur} "
             f"threshold on these books — no T1135 required this "
             f"year unless foreign property outside them (see "
             f"notes) takes the total over", "  ", "     ")
    else:
        # In-year (S051-22, S052-15): ITA 233.3 counts cost at ANY time
        # up to Dec 31 — a mid-year 'not required' is not a verdict.
        para(f"=> below the {_money(rep['filing_threshold'])} {cur} "
             f"threshold so far (books through {as_of}) — the test "
             f"runs to Dec 31; re-run after the year ends", "  ", "     ")
    for _t in _verdict_tail(rep, limit=99):
        para(_t, "  ", "    ")


def render_report(rep: Dict[str, Any]) -> str:
    """The console report, in the house style (docs/output-style.md):
    the filing verdict, the per-property and per-country tables (fitted
    to the width) with each property's notes listed under them, then
    the notes. `--json` is the machine form."""
    from taxjson.lib import out as _out
    cur = rep["base_currency"]
    complete = rep.get("year_complete", True)
    as_of = rep.get("as_of") or f"{rep['year']}-12-31"
    so_far = "" if complete else f" (books through {as_of})"
    lines: List[str] = []

    def para(text: str, indent: str = "", hang: Optional[str] = None):
        lines.extend(_out.wrap(text, None, indent,
                               indent if hang is None else hang))

    def item(text: str):
        para(text, "- ", "  ")

    lines.append(f"T1135 — Foreign Income Verification Statement helper, "
                 f"tax year {rep['year']}, {cur}")
    lines.append("")
    lines.append("FILING REQUIREMENT (total-cost test, ITA 233.3)")
    when = f" on {rep['max_total_date']}" if rep["max_total_date"] else ""
    para(f"Maximum total cost of specified foreign property during "
         f"{rep['year']}{so_far}: {_money(rep['max_total_cost'])} "
         f"{cur}{when}", "  ", "    ")
    _report_verdict(rep, para, complete, as_of)
    warns: List[str] = []
    warns.extend(_country_warns(rep))
    warns.extend(_inferred_income(rep, every=True))
    if rep.get("expired_options_held"):
        _ex = rep["expired_options_held"]
        warns.append(f"{len(_ex)} long option(s) still held after their "
                     f"expiry date ({', '.join(_ex[:6])}"
                     f"{' ...' if len(_ex) > 6 else ''}) are counted at "
                     f"cost — the books lack their expiry/exercise row.")
    _ng = _no_gains_note(rep)
    if _ng:
        warns.append(_ng + " — pass each account's gains file; `tjs "
                           "t1135` does.")
    warns.extend(_close_warns(rep))
    # The cash in the books the test could not count (CA-RPT-20).
    for r in rep["properties"]:
        if r.get("cash") and r["unknown_acb"]:
            warns.append(f"{_cash_cell(r)}: its cost is unknown — the "
                         f"FX-on-cash ledger v2 refuses"
                         + (f" ({r['cash_why']})" if r.get("cash_why")
                            else "")
                         + "; `tjs fx-cash --ledger v2` lists what it "
                           "needs. Its figures are the ledger's partial "
                           "reading, so the total is not settled.")
    for n in rep.get("cash_not_counted") or []:
        cur_ = f"{n['currency']} " if n.get("currency") else ""
        if n.get("transit"):
            warns.append(f"{n['account']}: {n.get('why') or '?'}. Add its "
                         f"cost by hand only if it was held outside Canada "
                         f"and it would matter.")
            continue
        warns.append(f"{n['account']}: its {cur_}cash is not counted — "
                     f"{n.get('why') or '?'}. Add its cost by hand"
                     + (" (the total is not settled)." if n.get("unknown")
                        else "."))
    for w in warns:
        para(_out.label("warning", stream=sys.stdout) + w, "  ", "    ")
    lines.append("")

    rows = rep["properties"]
    # The column is the cost at the last date of the books while the year
    # is open — 'COST AT DEC 31' labelled a September figure (S051-22).
    end_col = "COST AT DEC 31" if complete else f"COST AT {as_of}"
    _render_property_tables(rows, end_col, lines, item, rep)
    _render_country_lists(lines, rep, item, end_col)

    _render_notes(lines, rep, item)
    return "\n".join(lines)


def _render_property_tables(rows: List[Dict[str, Any]], end_col: str, lines: List[str], item: Any,
                            rep: Dict[str, Any]) -> None:
    """t1135: the PER PROPERTY table with each property's notes under it,
    and the PER COUNTRY table (or the line that no property was
    found)."""
    from taxjson.lib import out as _out
    if rows:
        header = ("SYMBOL", "COUNTRY", "FROM", "CAT", "MAX COST IN YR",
                  end_col, "INCOME", "GAIN(LOSS)")
        table = []
        # A property's notes are listed under the table, one line per
        # note with the symbols it applies to (a prose column made the
        # rows run off the width).
        by_note: Dict[str, List[str]] = {}
        for r in rows:
            notes = []
            if r.get("cash"):
                notes.append(
                    f"cash held outside Canada ([accounts."
                    f"{r['cash_account']}]): funds, CAT 1, at their cost — "
                    f"Canadian dollars at their amount, another currency "
                    f"at the FX-on-cash ledger v2's pooled average cost"
                    + (" (US dollars and USD stablecoins together)"
                       if r.get("currency") == "USD" else ""))
                if r["unknown_acb"]:
                    notes.append("cash of unknown cost (the ledger "
                                 "refuses): the total is not settled")
            elif r["unknown_acb"]:
                notes.append("unknown ACB (bought before the data) — cost "
                             "understated")
            if r.get("futures") and (r["max_cost"] > 0
                                     or r["year_end_cost"] > 0):
                notes.append("futures — no cost of its own; its cost "
                             "amount is a superficial loss added to it "
                             "(s.53(1)(f))")
            elif r.get("futures"):
                notes.append("futures — cost amount nil")
            if r["country"] == REVIEW \
                    and r.get("country_review") not in _OPEN_REVIEWS:
                notes.append("unclassified — review / add a ticker.map T1135 line")
            elif r["country"] == CRYPTO and r.get("cash"):
                notes.append("a crypto platform's cash — check where held; "
                             "its account's custodian_country in "
                             "taxjson.toml sets the country")
            elif r["country"] == CRYPTO:
                notes.append("crypto — check where held (see the notes)")
            if r["category"] is None:
                notes.append(f"{r['category_from']}s in the interlisted "
                             f"master, not a corporation's shares — set "
                             f"the category: `T1135 SYMBOL COUNTRY CAT` "
                             f"in ticker.map")
            if r.get("custody_account"):
                notes.append(f"a Canadian issuer held with a custodian "
                             f"outside Canada ([accounts."
                             f"{r['custody_account']}] custodian_country): "
                             f"other property (CAT 6) under the "
                             f"custodian's country")
            notes.extend(_from_notes(r))
            for n in notes:
                by_note.setdefault(n, []).append(_cash_cell(r))
            table.append((_cash_cell(r), r["country"], _from(r), _cat(r),
                          _money(r["max_cost"]), _money(r["year_end_cost"]),
                          _amt(r["income"]), _amt(r["gain"])))
        lines.append("PER PROPERTY (taxable accounts only)")
        lines.extend(_out.fit_table(header, table,
                                    aligns=["<", "<", "<", "<", ">", ">",
                                            ">", ">"],
                                    drop=(6,)))
        for n, syms in by_note.items():
            item(f"{', '.join(syms)}: {n}")
        lines.append("")

        lines.append("PER COUNTRY (upper-bound aggregates)")
        cheader = ("COUNTRY", "MAX COST IN YR", end_col,
                   "INCOME", "GAIN(LOSS)")
        ctable = [(c, _money(v["max_cost"]), _money(v["year_end_cost"]),
                   _amt(v["income"]), _amt(v["gain"]))
                  for c, v in sorted(rep["by_country"].items())]
        lines.extend(_out.fit_table(cheader, ctable,
                                    aligns=["<", ">", ">", ">", ">"]))
        lines.append("")
    else:
        lines.append("No specified foreign property found in the inputs.")
        lines.append("")


def _render_notes(lines: List[str], rep: Dict[str, Any], item: Any) -> None:
    """t1135: the NOTES section."""
    lines.append("NOTES")
    _dated = ("trade-dated: tax_date = \"trade\""
              if rep.get("tax_date_basis") == "trade"
              else "settlement-dated")
    item(f"Amounts are COST (ACB-style, {_dated}): the filing "
         "threshold and the 'maximum cost amount' columns. The "
         "category-7 method's month-end FAIR MARKET VALUE is not "
         "fetched: take it from the broker's month-end statements.")
    item("Per-country MAX COST sums per-symbol maxima (an upper "
         "bound); the threshold test uses the true simultaneous total.")
    item("INCOME: the year's dividends and payments in lieu, and the "
         "interest the books tie to a property (an INTEREST row naming "
         "its symbol: a bond's coupon), each dated when paid. Interest "
         "credited on an account's cash is the income of its cash row "
         "where the cash is one (in the currency it was paid in), else "
         "no property's; interest charged is no row's. A USD "
         "stablecoin's reward is the income of its account's USD cash "
         "row.")
    item("CAT is the form's category: "
         + ", ".join(f"{n} {name}" for n, name in CATEGORY_NAMES.items())
         + ". taxjson takes 6 for an option, a futures contract or "
           "crypto and 2 for any other listed security; units of a fund, "
           "trust or partnership may be another category: check them and "
           "set it with `T1135 SYMBOL COUNTRY CAT` in ticker.map.")
    item("COUNTRY is decided in order, FROM saying by which: a "
         "ticker.map `T1135 SYMBOL COUNTRY` line (`CA`: not foreign "
         "property; it covers the security before and after a ticker "
         "change); the ISIN an export gives the security, or tobase.map's "
         "issuer country; the same security's ISIN in another account "
         "(learned); else assumed from the listing (.TO/.V/.CN/.NE "
         "Canadian). An ISIN's first two letters say where the issuer is "
         "registered; the form asks for its country of residence, which "
         "can differ (a company registered in one country and managed "
         "from another): a T1135 line decides it then (the CRA's T1135 "
         "guidance says which). A CUSIP alone names no country and is "
         "not read. A Canadian corporation's shares are not foreign "
         "property unless a custodian outside Canada holds them "
         "(`custodian_country` of its account in taxjson.toml: category "
         "6 under that country). A listed option keeps its own listing's "
         "country, and a Canadian one is counted as the shares are.")
    if rep.get("futures_symbols"):
        item(f"Futures contracts ({len(rep['futures_symbols'])}: "
             f"{', '.join(rep['futures_symbols'][:6])}"
             f"{' ...' if len(rep['futures_symbols']) > 6 else ''}) "
             "carry no cost amount of their own (margin is a deposit): "
             "their notional is out of the cost columns and the "
             "threshold, and only a superficial loss added to one "
             "(s.53(1)(f)) is its cost; options on futures count at "
             "their premium.")
    if rep.get("short_only_symbols"):
        _so = rep["short_only_symbols"]
        item(f"Held only short in {rep['year']} ({', '.join(_so[:6])}"
             f"{' ...' if len(_so) > 6 else ''}): a written option or a "
             f"short sale is an obligation, not property held, so it is "
             f"not a row and adds nothing to the totals; its gain or "
             f"loss is in the capital gains (`tjs gains`). A position "
             f"held long at any time in the year keeps its row.")
    if rep.get("not_held_symbols"):
        item(f"Not held in {rep['year']} ({_few(rep['not_held_symbols'], 6)}): "
             f"an income or a gain of the year on a security the books hold at "
             f"no time of it (a dividend paid after the last sale) is on no row "
             f"and in no total here; it stays on the return. If you did hold "
             f"it, a purchase is missing from the files (`tjs "
             f"find-missing-history`).")
    if rep.get("crypto_symbols"):
        item("CRYPTO rows: crypto on a foreign exchange is generally "
             "SFP under that exchange's country (`T1135 SYMBOL <ISO3>` "
             "in ticker.map); on a Canadian platform it may not be "
             "(`T1135 SYMBOL CA` once checked). Until then it counts toward "
             "the threshold.")
    item("Registered accounts (RRSP/TFSA/...) are excluded by law and "
         "were not read.")
    item("Only these brokerage books: foreign bank accounts, cash held "
         "elsewhere, certificated shares or a foreign property count "
         "toward the same threshold; add their cost by hand.")
    _ca = rep.get("cash_accounts") or {}
    item("Cash in the books is counted where an account holds it outside "
         "Canada: a crypto account's (country CRYPTO unless its "
         "custodian_country says) and an account whose custodian_country "
         "is outside Canada — a row per account and currency, CAT 1, at "
         "its cost day by day (Canadian dollars where the books give the "
         "balance; another currency at the FX-on-cash ledger v2's pooled "
         "cost); cash at a broker in Canada is not foreign property"
         + (f". Read for: {', '.join(f'{a} ({c})' for a, c in sorted(_ca.items()))}."
            if _ca else "."))
    item("US property held only through Canadian funds is not US-situs "
         "property here.")
    item("Not tax advice; reconcile against broker statements before "
         "filing.")


# ---------------------------------------------------------------- main

def _custodian_arg(text: str) -> Tuple[str, Optional[str]]:
    """--custodian ACCOUNT=COUNTRY: (account, ISO alpha-3, None for
    Canada)."""
    from taxjson.lib.t1135_country import parse_custodian_country
    acct, sep, country = str(text).partition("=")
    if not sep or not acct.strip():
        raise argparse.ArgumentTypeError(
            f"{text!r}: expected ACCOUNT=COUNTRY, e.g. margin=USA")
    try:
        return acct.strip(), parse_custodian_country(country)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"{text!r}: {e}")


@guard_main("taxjson-t1135")
def main(argv: Optional[List[str]] = None, *, said: Optional[Said] = None) -> int:
    args = with_said(_parse_args(argv), said)
    global _DETAILS
    _DETAILS = not args.brief
    if args.year_wash_only:
        emit_line("taxjson-t1135: note: --year-wash-only is ignored — the "
                  "cost amounts are the gains engine's own pools, every "
                  "year's denied losses in them.", file=sys.stderr)

    extra = [args.incomplete_history] if args.incomplete_history else []
    extra += list(args.sheltered)
    if args.cash is not None:
        extra.append(args.cash)
    for p in args.files + args.gains + extra:
        if not p.exists():
            _out.put(f"taxjson-t1135: no such file: {p}", file=sys.stderr)
            return EXIT_INPUT
    if args.map is not None and not args.map.exists():
        _out.put(f"taxjson-t1135: no such ticker.map: {args.map}",
                 file=sys.stderr)
        return EXIT_INPUT

    overrides = load_overrides(args.map)
    categories = load_categories(args.map)
    cash = load_cash(args.cash)
    bad_cash = cash_mismatch(cash, args.year, args.base_currency,
                             args.tax_date)
    if bad_cash:
        # Its days on another basis than the walk's: the cash that paid
        # for shares counted with them (backlog TJ-0627); another year's
        # points or another base currency's costs read as this year's
        # Canadian dollars (backlog TJ-0772).
        from taxjson.lib.out import error as _error
        _error(f"{args.cash}: the T1135 cash document {bad_cash}",
               prog="taxjson-t1135",
               details=["`tjs t1135` writes it for the project's "
                        "year, base currency and tax_date: rebuild it "
                        "(`tjs t1135`) for the report you ask for."])
        return EXIT_INPUT
    # The interlisted pairs (lib/tobase_map): a foreign issuer's country,
    # the units and funds whose category is the user's, and the renames
    # a user T1135 key follows.
    issuer_countries: Dict[str, str] = {}
    kinds: Dict[str, str] = {}
    key_renames: Dict[str, str] = {}
    if args.map is not None:
        from taxjson.lib.tobase_map import t1135_countries, t1135_kinds
        issuer_countries = t1135_countries(args.map)
        kinds = t1135_kinds(args.map)
        try:
            from taxjson.lib.ticker_map_rules import merge_renames
            from taxjson.lib.map_file import parse_map_file
            key_renames = {str(k).upper(): str(v).upper() for k, v in
                           merge_renames(parse_map_file(args.map)[0],
                                         to_base=True).items()}
        except Exception:                               # noqa: BLE001
            key_renames = {}
    if args.option_premium_timing is None:
        # The T1135 test is Canadian; a Canada project's run uses grant
        # timing from the project year — say so instead of silently
        # disagreeing with it, as taxjson-gains does (re-audit A2-1361).
        emit_line("taxjson-t1135: note: --option-premium-timing not given — "
                  "using close timing. `tjs run` on a Canada project uses "
                  "grant timing from the project year; pass "
                  "--option-premium-timing grant --option-grant-since YEAR "
                  "to match it.", file=sys.stderr)
        args.option_premium_timing = "close"
    if args.base_currency.upper() != "CAD":
        # The thresholds are CAD amounts (ITA s.233.3): a USD book
        # tested against "100,000 USD" read 80,000 USD (about 110,000
        # CAD) as 'no T1135 required' at exit 0 (S052-17, re-audit
        # A2-0660). Refused, never relabelled.
        _out.put(f"taxjson-t1135: --base-currency "
                 f"{args.base_currency.upper()}: the T1135 test is in CAD "
                 f"(ITA s.233.3) — pass books converted to CAD (a Canada "
                 f"project's work/<account>_base.json; `tjs t1135` "
                 f"does).", file=sys.stderr)
        return EXIT_INPUT
    try:
        _timing, _income = _walk_options(args)
        rep = build_report(args.files, args.gains, args.year, overrides,
                           args.base_currency.upper(),
                           threshold=args.threshold,
                           detailed_threshold=args.detailed_threshold,
                           phantoms=args.incomplete_history,
                           tax_date=args.tax_date,
                           sheltered_paths=args.sheltered,
                           option_timing=_timing,
                           issuer_countries=issuer_countries,
                           key_renames=key_renames,
                           categories=categories, kinds=kinds,
                           custody=dict(args.custodian), cash=cash,
                           income_rules=_income)
    except (UnreadableGains, CurrencyMismatch, WrongCountryGains) as e:
        print(e.code, file=sys.stderr)
        return EXIT_INPUT
    except (OSError, ValueError) as e:
        from taxjson.lib.out import error as _error
        _error(f"could not read the base books: {e}",
               prog="taxjson-t1135",
               details=["Re-run `tjs run` to rebuild them."])
        return EXIT_INPUT
    # A live exact Doc: each line printed when it is added, as the
    # print() it replaces printed it.
    d = _out.Doc(exact=True, width_=0, live=True)
    if args.json:
        from taxjson.lib.json_contract import said_by
        from taxjson.lib.json_out import SORTED, json_out
        json_out(rep, schema="t1135", said=said_by(args), form=SORTED)
    elif args.brief:
        d.line(render_brief(rep))
    else:
        d.line(render_report(rep))
    return EXIT_OK


def _walk_options(args: argparse.Namespace) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """build_report's `option_timing` and `income_rules` of the flags: the
    project's options the form's walk takes (`_walk_request`), each read
    as every engine CLI reads its flag (lib/pipeline `engine_request`):
    the option timing and the transfer policy; the income dating and the
    ALLOWLOSS positions the books took (lib/loss_overrides: no ACB
    addition)."""
    from taxjson.lib.country import CANADA
    from taxjson.lib.pipeline import engine_request
    req = engine_request(args, country=CANADA, year=None)
    return ({k: getattr(req, k) for k in (
                "option_premium_timing", "option_grant_since",
                "option_buyback_loss_superficial", "transfers_as_acquisitions")},
            {k: getattr(req, k) for k in ("corporate_distributions", "loss_overrides")})


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
    """t1135: the command line, read, and the loss-override reader its
    options feed."""
    _doc = __doc__ or ""
    _cav = _doc[_doc.find("Caveats printed"):_doc.find("Usage:")].rstrip()
    parser = argparse.ArgumentParser(
        prog="taxjson-t1135",
        description="CRA T1135 foreign-property helper: filing-threshold "
                    "test + per-property/per-country tables from taxjson "
                    "base/gains files.",
        # The docstring's caveats, as it promises (S052-04).
        epilog=_cav or None,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE",
                        help="TAXABLE <account>_base.json files (full "
                             "history, base currency)")
    parser.add_argument("--gains", action="append", type=Path, default=[],
                        help="Year-scoped <account>_gains.json for the "
                             "income and gain(loss) columns (repeatable)")
    parser.add_argument("--year", type=tax_year, required=True,
                        help="Tax year")
    parser.add_argument("--map", type=Path, default=None,
                        help="The ticker.map whose `T1135 SYMBOL COUNTRY` "
                             "lines override a symbol's domicile")
    parser.add_argument("--base-currency", default="CAD",
                        type=norm_currency,
                        help="Label for amounts (default: CAD)")
    parser.add_argument("--threshold", type=positive_float_arg, default=FILING_THRESHOLD,
                        help="Filing threshold (default: 100000)")
    parser.add_argument("--detailed-threshold", type=positive_float_arg,
                        default=DETAILED_THRESHOLD,
                        help="Detailed-method threshold (default: 250000)")
    parser.add_argument("--json", action="store_true",
                        help="Emit the report as JSON instead of text")
    parser.add_argument("--tax-date", choices=("settle", "trade"),
                        default="settle",
                        help="Date basis the project's gains files use "
                             "(the wrapper passes the project's): the "
                             "gain column and the year-end position "
                             "follow it (default: settle, CRA).")
    parser.add_argument("--incomplete-history", type=Path, default=None,
                        metavar="DIR",
                        help="the project folder (its .tt OPENING "
                             "cost=unknown lines): add the same "
                             "missing-history openings the gains stage "
                             "adds (the project wrapper passes it)")
    # The full-history superficial-loss pass (S008-07) needs the same
    # inputs the filing pipeline's wash pass has; the wrapper passes the
    # project's.
    parser.add_argument("--sheltered", action="append", type=Path,
                        default=[], metavar="FILE",
                        help="Registered accounts' base book (wash-sale "
                             "context only — never counted as foreign "
                             "property); repeatable")
    parser.add_argument("--option-premium-timing", choices=["grant", "close"],
                        default=None,
                        help="Written-option premium timing the gains "
                             "files use (default close, with a note: "
                             "`tjs t1135` passes the project's)")
    parser.add_argument("--option-grant-since", type=tax_year, default=None,
                        metavar="YEAR",
                        help="With grant timing: contracts written before "
                             "YEAR keep close timing")
    parser.add_argument("--transfers-as-acquisitions", action="store_true",
                        help="Count a sheltered account's unmatched TRANSFER rows as "
                             "acquisitions/disposals for the superficial-loss / wash-sale "
                             "window (strict; [settings] transfers_as_acquisitions = true). "
                             "Default: a custody move, held but never a purchase.")
    parser.add_argument("--option-buyback-wash", action="store_true",
                        help="Grant timing: a written option's buy-back "
                             "loss can be superficial")
    from taxjson.lib.pipeline import add_loss_override_args
    add_loss_override_args(parser)
    parser.add_argument("--corporate-distribution", action="append",
                        default=None, metavar="SYMBOL",
                        help="A Canadian issuer whose distributions are a "
                             "corporation's (ROC dated when paid) in the "
                             "full-history pass; repeatable ([settings] "
                             "corporate_distributions)")
    parser.add_argument("--custodian", action="append", default=[],
                        type=_custodian_arg, metavar="ACCOUNT=COUNTRY",
                        help="The rows of ACCOUNT (their `account`) are "
                             "held with a custodian in COUNTRY (ISO "
                             "alpha-3; CAN: Canada, the default): its "
                             "Canadian issuers' shares and options are foreign "
                             "property, category 6, under COUNTRY; "
                             "repeatable (`tjs t1135` passes each "
                             "account's custodian_country)")
    parser.add_argument("--cash", type=Path, default=None, metavar="FILE",
                        help="The cash the accounts hold outside Canada, "
                             "day by day at its cost (a JSON document "
                             "`tjs t1135` writes from the FX-on-cash "
                             "ledger v2, lib/t1135_cash): a row per "
                             "account and currency, category 1, counted "
                             "toward the threshold")
    # Retired with the replay it chose (backlog TJ-0417): the cost
    # amounts are the engine's own pools. Accepted so old scripts run.
    parser.add_argument("--year-wash-only", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--brief", action="store_true",
                        help="The essentials only (what `tjs t1135` prints "
                             "without --details): the notes and each "
                             "message's detail are left out")
    args = parser.parse_args(argv)
    return args


if __name__ == "__main__":
    sys.exit(main())
