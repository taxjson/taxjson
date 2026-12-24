"""`tjs slip-audit`: the broker's T5 / T3 slips against the books'
income, per account and slip box (Canada; tax-logic CA-SLIP-01..03).

The slips come from inputs/slips/:

- `slips.toml`, typed from the PDFs (`tjs slip-audit --template`
  prints one per account) — one `[[slip]]` table per slip:

      [[slip]]
      type = "T5"               # T5 | T3 | T5008
      issuer = "RBC"            # a label; never a name
      account = "margin"        # the taxjson account the payments are in
      currency = "USD"          # the slip's currency (box 27 / its column)
      broker_account = "..."    # optional: the account number on the slip,
                                # only to tell two broker accounts of one
                                # label apart (hashed; never printed)
      security = "XYZQ.TO"      # optional: the one fund a T3 is for
      boxes = { 24 = 634.90, 15 = 12.00, 16 = 1.80 }

      [[slip.line]]             # optional per-security lines (an RBC
      symbol = "ABCQ.TO"        # summary, a split-corp page)
      date = 2025-03-14         # optional
      box = "18"
      amount = 5.50

- Interactive Brokers' dividends reports (`U*.YYYY.dividends.csv`,
  lib/ib_dividends): read as that account's T5 and its T3s, payment by
  payment; the report is matched to the project account whose books
  carry the IB account (the books keep a hash of it), or named in
  `[[ib_report]] file = "..." account = "margin"`.

The comparison, per account (and per broker account where the slips
name one) and per slip currency:

    category                 slip boxes              books
    Canadian dividends       T5 24+10, T3 49+23      dividends and payments in
                                                     lieu of a Canadian issuer
    Capital-gains dividends  T5 18                   [[capital_gains_dividends]]
    Trust capital gains      T3 21                   (split as the T3 does)
    Foreign income           T5 15, T3 24+25         a foreign issuer's
    Other income             T5 14, T3 26            (split as the T3 does)
    Foreign tax withheld     T5 16, T3 33+34         TAX rows
    Return of capital        T3 42                   ADJUST rows (roc-sum)
    Interest                 T5 13                   INTEREST credits

A slip in CAD is compared with the books' CAD (each payment at the Bank
of Canada rate of its date, CA-FX-01), and the payments converted from
another currency are also shown at the year's average rate (the mean
of the Bank's daily rates for the year in the FX cache), saying which
of the two the slip's figure is closer to. A slip in another currency
is compared in that currency; both CAD conversions are shown.

Nothing here changes a figure: the report lists what differs and the
exact lines (a [[capital_gains_dividends]] entry, ROC .tt lines) the
user may apply.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Tuple

from taxjson.project.accounts import accounts_of, typed_account
from taxjson.project.toml_io import parse_toml
from taxjson.project.settings import settings_of
from taxjson.lib import project_layout as _PL
from taxjson.lib.account_list import names_of
from taxjson.lib.futures_prefixes import canonical_futures_symbol
from taxjson.lib.json_contract import SCHEMAS
from taxjson.model import money as M
from taxjson.model.transaction import WITHHOLDING_ASSUMED, WITHHOLDING_STATED
from taxjson.lib import assumed_withholding as _AW

SCHEMA_VERSION = SCHEMAS["slip-audit"]
SLIPS_DIR = ("inputs", "slips")
SLIPS_FILE = "slips.toml"
DEFAULT_TOLERANCE = 1.00
# The broker converts a foreign payment at its own rate, not the Bank's:
# a CAD box holding converted money is allowed this share of the
# converted part on top of the tolerance.
FX_BAND = 0.005
# No T5 is issued for less than $50 of interest in a year.
INTEREST_SLIP_MIN = 50.0
# A payment and its book row are the same payment when their dates are
# this close (a broker's report date vs the export's posting date).
MATCH_DAYS = 7
SUGGEST_TT = "slip-audit.tt"

CATEGORIES = ("ca_div", "cg_div", "trust_cg", "foreign", "other",
              "foreign_tax", "roc", "interest")
CAT_WORDS = {
    "ca_div": "Canadian dividends",
    "cg_div": "capital-gains dividends",
    "trust_cg": "trust capital gains",
    "foreign": "foreign income",
    "other": "other income",
    "foreign_tax": "foreign tax withheld",
    "roc": "return of capital",
    "interest": "interest",
}
CAT_LABEL = {
    "ca_div": "Canadian dividends",
    "cg_div": "Capital-gains dividends",
    "trust_cg": "Trust capital gains",
    "foreign": "Foreign income",
    "other": "Other income",
    "foreign_tax": "Foreign tax withheld",
    "roc": "Return of capital",
    "interest": "Interest",
}
# The categories the books cannot tell apart from a trust's
# distribution: taken from the T3's own split (CA-SLIP-01).
SPLIT_CATS = ("ca_div", "trust_cg", "foreign", "other")
INCOME_CATS = ("ca_div", "cg_div", "trust_cg", "foreign", "other")

BOX_CAT: Dict[str, Dict[str, str]] = {
    "T5": {"24": "ca_div", "10": "ca_div", "18": "cg_div",
           "15": "foreign", "16": "foreign_tax", "13": "interest",
           "14": "other"},
    "T3": {"49": "ca_div", "23": "ca_div", "21": "trust_cg",
           "24": "foreign", "25": "foreign", "26": "other",
           "33": "foreign_tax", "34": "foreign_tax", "42": "roc"},
    "T5008": {"20": "cost", "21": "proceeds", "16": "quantity"},
}
# Boxes a slip carries that taxjson does not compare: amounts derived
# from others (the grossed-up taxable dividends, the credits) or ones
# the books never hold.
OTHER_BOXES: Dict[str, Tuple[str, ...]] = {
    "T5": ("11", "12", "17", "19", "20", "25", "26", "30"),
    "T3": ("22", "30", "31", "32", "35", "37", "38", "39", "40", "41",
           "45", "46", "47", "48", "50", "51"),
    "T5008": ("19",),
}
# Boxes that hold identifiers, not money: never typed into slips.toml.
ID_BOXES: Dict[str, Tuple[str, ...]] = {
    "T5": ("21", "22", "23", "27", "28", "29"),
    "T3": ("12", "14", "16", "18"),
    "T5008": ("12", "13", "14", "15", "17", "18"),
}
CAT_BOXES = {
    "ca_div": "T5 24/10, T3 49/23", "cg_div": "T5 18",
    "trust_cg": "T3 21", "foreign": "T5 15, T3 24/25",
    "other": "T5 14, T3 26", "foreign_tax": "T5 16, T3 33/34",
    "roc": "T3 42", "interest": "T5 13",
}
# lib/ib_dividends categories -> ours.
_IB_CAT = {"eligible": "ca_div", "non_eligible": "ca_div",
           "cg_div": "cg_div", "trust_cg": "trust_cg",
           "foreign": "foreign", "other": "other", "roc": "roc",
           "interest": "interest"}

_SLIP_KEYS = {"type", "issuer", "account", "broker_account", "broker_key",
              "currency", "security", "code", "boxes", "line", "note",
              "source", "status"}
SLIP_STATUSES = ("original", "amended")
# work/: the project's salt of the broker_key --import-cra writes (a
# random value; never in slips.toml, never in inputs/).
KEY_SALT_FILE = ".slip_key_salt"
_LINE_KEYS = {"symbol", "date", "box", "amount", "note"}
_TOP_KEYS = {"year", "slip", "ib_report", "annual_average"}


class SlipsError(ValueError):
    """slips.toml (or an IB report) cannot be used: one message naming
    the file and the entry."""


# ------------------------------------------------------------ model
@dataclass
class Line:
    symbol: str          # as typed (upper)
    root: str
    date: str            # ISO or ""
    box: str
    category: str
    amount: float


@dataclass
class Slip:
    where: str                       # "slips.toml [[slip]] #2", a file
    type: str                        # T5 | T3 | T5008
    issuer: str
    account: str
    currency: str
    broker_hashes: Tuple[str, ...] = ()
    broker_masked: str = ""
    security: str = ""               # the one security's root
    code: str = ""                   # T5008 type code
    amounts: Dict[str, float] = field(default_factory=dict)
    boxes: Dict[str, float] = field(default_factory=dict)
    lines: List[Line] = field(default_factory=list)
    payments: List[Any] = field(default_factory=list)   # ib Payment
    source: str = "typed"            # typed | ib
    empty: bool = False
    # The categories the slip's source can show (None: every one): IB's
    # dividends report has no interest.
    covers: Optional[Tuple[str, ...]] = None
    origin: str = ""                 # slips.toml `source` (cra:<file>)
    detail_only: bool = False        # an IB report beside its CRA slip
    status: str = ""                 # original | amended ("" not said)
    broker_key: str = ""             # slips.toml broker_key (salted)
    lines_only: bool = False         # typed as its lines: they are its boxes
    listing: str = ""                # `security`'s listing suffix (TO, US)

    @property
    def scope(self) -> str:
        return self.broker_hashes[0] if self.broker_hashes else "*"

    def short_label(self) -> str:
        iss = self.issuer or "?"
        if len(iss) > 28:
            iss = iss[:27].rstrip() + "…"
        bits = [self.type, iss] + ([self.security] if self.security else [])
        return " ".join(bits) + (" (payments only)" if self.detail_only
                                 else "")

    def label(self) -> str:
        bits = [self.type, self.issuer or "?"]
        if self.security:
            bits.append(self.security)
        if self.broker_masked:
            bits.append(self.broker_masked)
        return " ".join(bits) + f" ({self.currency})" + (
            ", payments only" if self.detail_only else "")


@dataclass
class BookRow:
    account: str
    id: str
    action: str
    symbol: str
    root: str
    currency: str        # the payment's own currency
    native: float        # in `currency`
    cad: float           # the books' base-currency amount
    pay_date: str
    tax_date: str
    source: str          # the masked input file name
    source_hash: str
    category: str
    cg_part: float = 0.0     # the box-18 share (native), DIVIDEND only
    pil: bool = False
    # The broker accounts the row may be from: its own, else every one
    # its input file names (an IB statement of two accounts).
    hashes: Tuple[str, ...] = ()
    description: str = ""
    record: str = ""         # the record date the row carries, if any
    # A dividend whose gross and foreign tax the parse inferred from its
    # net at an assumed rate: its payment, in its own currency, with its
    # own net, gross and tax (`_assumed_payment`; TJ-5548); None otherwise.
    assumed: Optional[Dict[str, Any]] = None
    # The same of a payment booked at the payer's rate a ticker.map
    # WITHHOLD line gives (TJ-6176).
    stated: Optional[Dict[str, Any]] = None


# ------------------------------------------------------------ helpers
def slips_dir(root: Path) -> Path:
    """The project's own inputs/slips/ — with exports shared by every
    year too: the year folder's inputs/slips/, since slips belong to one
    tax year (lib/project_layout.slips_dir)."""
    return _PL.slips_dir(root)


def _root(sym: str) -> str:
    from taxjson.lib.slip_symbols import norm_symbol, slip_symbol
    return norm_symbol(slip_symbol(str(sym or "")))


def _listing(sym: str) -> str:
    """The listing suffix a symbol is written with (SYN.TO: TO), "" for
    none."""
    from taxjson.lib.slip_symbols import slip_symbol, split_listing
    return split_listing(slip_symbol(str(sym or "")))[1] if sym else ""


def _same_market(sym: str, sfx: str) -> bool:
    """Whether a book symbol can be the listing `sfx` a slip names: the
    same suffix, one of the same country's exchange, or none."""
    from taxjson.lib.markets import suffix_country
    own = _listing(sym)
    if not own or own == sfx:
        return True
    c = suffix_country(own)
    return bool(c) and c == suffix_country(sfx)


def _proot(p: Any) -> str:
    """An IB report payment's security root as the books spell it: the
    project map's (`book_root`, set by map_report_roots), else IB's."""
    return getattr(p, "book_root", "") or _root(p.symbol)


def map_roots(root: Path) -> Dict[str, str]:
    """{root: the books' root} of each rename of the project's map that
    changes a security's root (`GLOBAL RAW.TO CANON.TO`: RAW -> CANON;
    TOBASE too, the books being in the base currency): the run's
    effective map (work/), else ticker.map. A root renamed to two
    roots is left out; {} for a map that cannot be read (`tjs run`
    says why)."""
    from taxjson.lib.ticker_map_rules import merge_renames
    from taxjson.lib.map_file import parse_map_file
    from taxjson.lib.project_layout import EFFECTIVE_MAP
    path = Path(root) / "work" / EFFECTIVE_MAP
    if not path.is_file():
        path = _PL.ticker_map_path(root)
    if not path.is_file():
        return {}
    try:
        renames = merge_renames(parse_map_file(path)[0], to_base=True)
    except Exception:                                   # noqa: BLE001
        return {}
    to: Dict[str, set] = {}
    for frm, dst in renames.items():
        a, b = _root(str(frm).upper()), _root(str(dst).upper())
        if a and b and a != b:
            to.setdefault(a, set()).add(b)
    return {a: next(iter(bs)) for a, bs in to.items() if len(bs) == 1}


def map_report_roots(rep: Any, roots: Dict[str, str],
                     book_roots: Iterable[str]) -> None:
    """Each payment of IB's report whose root the books never carry and
    the project's map renames to one they do: its `book_root`. IB's
    report keeps the broker's spelling (RAW) while a GLOBAL rule books
    the payment as CANON.TO; matched on the raw root, each was "missing"
    on the other side (backlog TJ-0801)."""
    have = set(book_roots)
    for p in rep.payments:
        rt = _root(p.symbol)
        if rt not in have and roots.get(rt) in have:
            p.book_root = roots[rt]


def _amount(v: Any, where: str) -> float:
    if isinstance(v, bool):
        raise SlipsError(f"{where}: {v!r} is not an amount")
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str):
        s = v.strip().replace("$", "")
        if not re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", s):
            raise SlipsError(
                f"{where}: {v!r} is not an amount — type it as a number "
                f"(1234.56; a thousands comma is fine, a decimal comma or "
                f"a space inside the number is not)")
        f = float(s.replace(",", ""))
    else:
        raise SlipsError(f"{where}: {v!r} is not an amount")
    if not math.isfinite(f):
        raise SlipsError(f"{where}: {v!r} is not an amount")
    return f


def _iso(v: Any, where: str) -> str:
    if isinstance(v, _dt.date):
        return v.isoformat()
    s = str(v or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            _dt.date.fromisoformat(s)
            return s
        except ValueError:
            pass
    raise SlipsError(f"{where}: date {v!r} is not YYYY-MM-DD")


def _days(a: str, b: str) -> int:
    try:
        return abs((_dt.date.fromisoformat(a[:10])
                    - _dt.date.fromisoformat(b[:10])).days)
    except ValueError:
        return 10 ** 6


def broker_hashes(number: str) -> Tuple[str, ...]:
    """The hashes a broker account number may carry in the books (as the
    export prints it, or without its spaces and dashes)."""
    from taxjson.lib.privacy import hash_broker_account
    raw = str(number or "").strip()
    out = [hash_broker_account(raw)]
    bare = re.sub(r"[\s-]", "", raw)
    if bare != raw:
        out.append(hash_broker_account(bare))
    return tuple(dict.fromkeys(out))


def _mask(number: str) -> str:
    from taxjson.lib.positions_reports import mask_account
    return mask_account(number)


def _shown(path: Path) -> str:
    from taxjson.lib.brokerages.base import shown_name
    return shown_name(path)


# ------------------------------------------------------------ broker_key
def _salt_in(p: Path) -> str:
    """The salt the file `p` holds; "" when there is none (or what it
    holds is not one)."""
    try:
        v = p.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return v if re.fullmatch(r"[0-9a-f]{32}", v) else ""


def key_salt(root: Path, create: bool = False) -> Optional[str]:
    """The project's broker_key salt (work/.slip_key_salt, 32 hex);
    `create` makes one when there is none. None: no salt.

    The salt is made under the lock work/.slip_key_salt.lock
    (lib/safe_write.file_lock) and the file read again inside it: two
    first imports at once (`slip-audit --import-cra` in two shells)
    each made a salt of its own and returned it, the last write won,
    and the keys written with the other salt could never be resolved
    (audit 2026-10-24 A43). Both now return the one salt the file
    holds."""
    p = Path(root) / "work" / KEY_SALT_FILE
    v = _salt_in(p)
    if v:
        return v
    if not create:
        return None
    import contextlib
    import os
    import secrets
    from taxjson.lib.safe_write import LockLinkError, file_lock, write_atomic
    p.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(
                file_lock(p.with_name(KEY_SALT_FILE + ".lock")))
        except LockLinkError as e:
            raise SlipsError(f"work/{KEY_SALT_FILE}.lock: {e}") from None
        v = _salt_in(p)             # another import wrote one meanwhile
        if v:
            return v
        v = secrets.token_hex(16)
        write_atomic(p, v + "\n")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return v


def broker_key(salt: str, book_hash: str) -> str:
    """The broker_key slips.toml carries for a broker account: the
    books' hash of it, salted with the project's work/ salt — unlike the
    books' own (unsalted) hash, it cannot be turned back into an account
    number by trying every number."""
    return hashlib.sha256(f"taxjson-slip-key:{salt}:{book_hash}"
                          .encode()).hexdigest()[:10]


def resolve_keys(slips: List["Slip"], hashes: Iterable[str],
                 salt: Optional[str], problems: List[str], *,
                 not_compared: Optional[List[Dict[str, Any]]] = None
                 ) -> List["Slip"]:
    """Each slip's broker_key turned back into the books' hash of its
    broker account (`hashes`: every one the books and IB's reports
    carry). A key no account matches is said and kept apart (its slip
    then has no books; with `not_compared`, it is listed there too)."""
    hashes = set(hashes)
    by_key = {broker_key(salt, h): h for h in hashes} if salt else {}
    out = []
    for s in slips:
        k = s.broker_key
        if not k:
            out.append(s)
        elif k in by_key:
            out.append(replace(s, broker_hashes=(by_key[k],)))
        elif k in hashes:
            problems.append(
                f"{s.where}: broker_key is the books' own hash of the "
                f"broker account (an earlier --import-cra wrote it; it can "
                f"be turned back into the account number) — delete the "
                f"table and import the slip again to write a salted key")
            out.append(s)
        else:
            text = (f"{s.where}: broker_key {k} is no broker account in "
                    f"the books — written with another salt (work/"
                    f"{KEY_SALT_FILE} deleted?) or for an account no "
                    f"longer in the books: delete the table and import "
                    f"the slip again, or type broker_account")
            problems.append(text)
            if not_compared is not None:
                not_compared.append({"kind": "broker-key",
                                     "account": s.account or None,
                                     "text": text})
            out.append(s)
    return out


# ------------------------------------------------------------ slips.toml
def load_slips_file(path: Path, cfg: Dict[str, Any], year: Optional[int]
                    ) -> Tuple[List[Slip], List[Dict[str, str]],
                               Dict[str, float]]:
    """(slips, [[ib_report]] entries, [annual_average] overrides) of a
    slips.toml. Raises SlipsError naming the file and the entry."""
    rel = "inputs/slips/" + path.name
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise SlipsError(f"{rel}: cannot read it ({e})") from None
    try:
        doc = parse_toml(text)
    except Exception as e:                              # noqa: BLE001
        raise SlipsError(f"{rel}: not valid TOML ({e})") from None
    unknown = sorted(set(doc) - _TOP_KEYS)
    if unknown:
        raise SlipsError(f"{rel}: unknown key(s) {', '.join(unknown)} — "
                         f"the file holds year, [[slip]] tables, "
                         f"[[ib_report]] and [annual_average]")
    fy = doc.get("year")
    if fy is not None and year is not None and str(fy) != str(year):
        raise SlipsError(f"{rel}: year = {fy}, but the project's year is "
                         f"{year} — last year's slips?")
    accounts = cfg.get("accounts") or {}
    slips: List[Slip] = []
    tables = doc.get("slip") or []
    if not isinstance(tables, list):
        raise SlipsError(f"{rel}: write each slip as a [[slip]] table")
    for i, t in enumerate(tables, 1):
        slips.append(_slip_from_table(t, f"{rel} [[slip]] #{i}", accounts))
    reports = []
    for i, t in enumerate(doc.get("ib_report") or [], 1):
        w = f"{rel} [[ib_report]] #{i}"
        if not isinstance(t, dict) or set(t) - {"file", "account"} \
                or not t.get("file") or not t.get("account"):
            raise SlipsError(f"{w}: give file = \"<the report's name in "
                             f"inputs/slips/>\" and account = \"<a "
                             f"taxjson account>\"")
        if str(t["account"]) not in accounts:
            raise SlipsError(f"{w}: account {t['account']!r} is not an "
                             f"[accounts.*] table of taxjson.toml")
        if str(t["account"]) not in slip_accounts({"accounts": accounts}):
            raise SlipsError(f"{w}: account {t['account']!r} gets no T5 "
                             f"or T3 (registered or crypto)")
        reports.append({"file": str(t["file"]), "account": str(t["account"])})
    avg: Dict[str, float] = {}
    for cur, v in (doc.get("annual_average") or {}).items():
        w = f"{rel} [annual_average] {cur}"
        if not re.fullmatch(r"[A-Z]{3}", str(cur)):
            raise SlipsError(f"{w}: a currency is three capital letters")
        f = _amount(v, w)
        if f <= 0:
            raise SlipsError(f"{w}: a rate is positive")
        avg[str(cur)] = f
    return slips, reports, avg


def _slip_sym(sym: str, where: str) -> str:
    """A slip's symbol as the books spell it (a future's `/` or `\\`
    prefix `F:`: lib/futures_prefixes, backlog TJ-5150); one that names
    no contract (`//QZM26.US`) refuses the entry, naming it."""
    try:
        return canonical_futures_symbol(sym)
    except ValueError as e:
        raise SlipsError(f"{where}: {e}") from None


def _slip_from_table(t: Any, where: str, accounts: Dict[str, Any]) -> Slip:
    if not isinstance(t, dict):
        raise SlipsError(f"{where}: not a table")
    unknown = sorted(set(t) - _SLIP_KEYS)
    if unknown:
        raise SlipsError(f"{where}: unknown key(s) {', '.join(unknown)} "
                         f"(known: {', '.join(sorted(_SLIP_KEYS))})")
    typ = str(t.get("type") or "").strip().upper()
    if typ == "NR4":
        raise SlipsError(f"{where}: an NR4 is a non-resident's slip — "
                         f"slip-audit compares T5, T3 and T5008 slips")
    if typ not in BOX_CAT:
        raise SlipsError(f"{where}: type = {t.get('type')!r}; give "
                         f"\"T5\", \"T3\" or \"T5008\"")
    acct = str(t.get("account") or "").strip()
    if not acct:
        raise SlipsError(f"{where}: account is required — the taxjson "
                         f"account ([accounts.<name>]) the slip's "
                         f"payments are in")
    if acct not in accounts:
        raise SlipsError(f"{where}: account {acct!r} is not an "
                         f"[accounts.*] table of taxjson.toml")
    a = typed_account(accounts.get(acct), acct)
    if a.sheltered:
        raise SlipsError(f"{where}: {acct} is a registered (sheltered) "
                         f"account — it gets no {typ}; leave it out")
    if a.crypto and typ != "T5008":
        raise SlipsError(f"{where}: {acct} is a crypto account — staking "
                         f"rewards are on no {typ}; leave it out")
    cur = str(t.get("currency") or "CAD").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", cur):
        raise SlipsError(f"{where}: currency {t.get('currency')!r} is not "
                         f"a three-letter code (CAD, USD)")
    boxes_in = t.get("boxes") or {}
    if not isinstance(boxes_in, dict):
        raise SlipsError(f"{where}: boxes = {{ 24 = 1.00, ... }} (box "
                         f"number = amount)")
    boxes: Dict[str, float] = {}
    amounts: Dict[str, float] = {}
    spelled: Dict[str, str] = {}
    for k, v in boxes_in.items():
        box = str(k).strip().lstrip("0") or "0"
        w = f"{where} box {box}"
        # "024" and "24" are one box: typed twice, the audit would
        # count both and show one (backlog TJ-1004).
        if box in spelled:
            raise SlipsError(f"{w}: typed twice ({spelled[box]!r} and "
                             f"{str(k)!r}) — keep one, with the slip's "
                             f"amount")
        spelled[box] = str(k)
        if box in ID_BOXES.get(typ, ()):
            raise SlipsError(f"{w}: an identifier, not an amount — leave "
                             f"it out (never type an account number or "
                             f"a SIN here)")
        if box not in BOX_CAT[typ] and box not in OTHER_BOXES.get(typ, ()):
            raise SlipsError(f"{w}: not a {typ} amount box (compared: "
                             f"{', '.join(sorted(BOX_CAT[typ], key=int))})")
        f = _amount(v, w)
        boxes[box] = f
        cat = BOX_CAT[typ].get(box)
        if cat:
            amounts[cat] = amounts.get(cat, 0.0) + f
    # A future's `/` or `\` prefix is `F:`, as the books spell it
    # (lib/futures_prefixes, backlog TJ-5150).
    sec = _slip_sym(str(t.get("security") or "").strip(), where)
    lines: List[Line] = []
    for j, ln in enumerate(t.get("line") or [], 1):
        w = f"{where} line #{j}"
        if not isinstance(ln, dict):
            raise SlipsError(f"{w}: not a table")
        bad = sorted(set(ln) - _LINE_KEYS)
        if bad:
            raise SlipsError(f"{w}: unknown key(s) {', '.join(bad)} "
                             f"(known: {', '.join(sorted(_LINE_KEYS))})")
        sym = _slip_sym(
            str(ln.get("symbol") or "").strip().upper(), w)
        if not sym:
            raise SlipsError(f"{w}: symbol is required (as the books "
                             f"spell it, or its root)")
        box = str(ln.get("box") or "").strip()
        cat = BOX_CAT[typ].get(box)
        if not cat or typ == "T5008":
            raise SlipsError(f"{w}: box {ln.get('box')!r} is not a {typ} "
                             f"income box (compared: "
                             f"{', '.join(sorted(BOX_CAT[typ], key=int))})")
        lines.append(Line(symbol=sym, root=_root(sym),
                          date=(_iso(ln["date"], w) if ln.get("date")
                                else ""),
                          box=box, category=cat,
                          amount=_amount(ln.get("amount"), w)))
    lines_only = bool(lines and not boxes)
    if lines_only:
        # A slip typed as its per-security lines only: the lines are the
        # slip's boxes.
        for ln in lines:
            amounts[ln.category] = amounts.get(ln.category, 0.0) + ln.amount
            boxes[ln.box] = boxes.get(ln.box, 0.0) + ln.amount
    number = str(t.get("broker_account") or "").strip()
    key = str(t.get("broker_key") or "").strip().lower()
    if key and not re.fullmatch(r"[0-9a-f]{10}", key):
        raise SlipsError(f"{where}: broker_key {t.get('broker_key')!r} is "
                         f"not the books' 10-character key (`tjs "
                         f"slip-audit --import-cra` writes it; type "
                         f"broker_account instead)")
    if key and number:
        raise SlipsError(f"{where}: give broker_account or broker_key, "
                         f"not both")
    src = str(t.get("source") or "").strip()
    status = str(t.get("status") or "").strip().lower()
    if status and status not in SLIP_STATUSES:
        raise SlipsError(f"{where}: status = {t.get('status')!r}; give "
                         f"\"original\" or \"amended\" (a cancelled slip: "
                         f"delete its table)")
    return Slip(where=where, type=typ, status=status, broker_key=key,
                issuer=str(t.get("issuer") or "").strip(), account=acct,
                currency=cur,
                broker_hashes=(broker_hashes(number) if number
                               else (key,) if key else ()),
                broker_masked=_mask(number) if number else "",
                origin=src,
                security=_root(sec) if sec else "",
                listing=_listing(sec),
                code=str(t.get("code") or "").strip().upper(),
                amounts=amounts, boxes=boxes, lines=lines,
                lines_only=lines_only, empty=not boxes and not lines)


def apply_amendments(slips: List[Slip], problems: List[str],
                     not_compared: List[Dict[str, Any]]) -> List[Slip]:
    """The typed slips with each original an amended slip replaces left
    out (`status = "amended"`, settings.md): the same type, account,
    fund, broker account, issuer and currency. Before, the two were
    added (backlog TJ-0793). Where which slip it replaces cannot be
    told — two amended slips of one slip, or two originals it may
    amend — none is left out: said in `not_compared`. A T3's fund is its
    `security`, or the funds its [[slip.line]]s name: a broker issues one
    T3 per fund under its own name, so a T3 that names no fund, or
    another one, is not the slip amended (backlog TJ-1050); said."""
    def norm(text: str) -> str:
        return " ".join(re.findall(r"[A-Z0-9]+", str(text).upper()))

    def funds(s: Slip) -> set:
        return {s.security} if s.security else {ln.root for ln in s.lines}
    by_issuer: Dict[Tuple, List[int]] = {}
    for i, s in enumerate(slips):
        if s.source == "typed" and s.type != "T5008":
            by_issuer.setdefault((s.type, s.account,
                                  "" if s.type == "T3" else s.security,
                                  tuple(s.broker_hashes), norm(s.issuer),
                                  s.currency), []).append(i)
    groups: List[List[int]] = []
    for idx in by_issuer.values():
        if slips[idx[0]].type != "T3":
            groups.append(idx)
            continue
        # One group per fund: T3s sharing a fund, directly or through
        # another's lines.
        parts: List[Tuple[set, List[int]]] = []
        for i in idx:
            fs, mine = set(funds(slips[i])), [i]
            if fs:
                for part in [x for x in parts if x[0] & fs]:
                    parts.remove(part)
                    fs |= part[0]
                    mine = part[1] + mine
            parts.append((fs, mine))
        groups += [sorted(part[1]) for part in parts]
        for i in idx:
            if slips[i].status == "amended" and not funds(slips[i]):
                others = [slips[j].where for j in idx
                          if j != i and slips[j].status != "amended"]
                if others:
                    problems.append(
                        f"{slips[i].where}: an amended T3 that names no fund "
                        f"replaces no slip, so {', '.join(others)} stay(s) "
                        f"compared beside it — if it amends one of them, "
                        f"give both the same `security`, or comment out the "
                        f"replaced table")
    drop = set()
    for idx in groups:
        amd = [i for i in idx if slips[i].status == "amended"]
        if not amd:
            continue
        orig = [i for i in idx if slips[i].status != "amended"]
        if len(amd) == 1 and len(orig) <= 1:
            for o in orig:
                drop.add(o)
                problems.append(
                    f"{slips[o].where}: {slips[o].label()} is replaced by "
                    f"the amended slip {slips[amd[0]].where} — compared "
                    f"as the amended slip alone")
            continue
        names = ", ".join(slips[i].where for i in idx)
        text = (f"{names}: {slips[amd[0]].label()} — "
                + (f"{len(amd)} amended slips of one slip"
                   if len(amd) > 1 else
                   f"an amended slip and {len(orig)} originals")
                + " — which one replaces which cannot be told; all are "
                  "added: comment out the replaced table(s)")
        problems.append(text)
        not_compared.append({"kind": "amended-slip",
                             "account": slips[idx[0]].account,
                             "text": text})
    return [s for i, s in enumerate(slips) if i not in drop]


_TABLE_RE = re.compile(r"^\s*\[")
_SLIP_HEAD_RE = re.compile(r"^\s*\[\[\s*slip\s*\]\]\s*(?:#.*)?$")
_SLIP_SUB_RE = re.compile(r"^\s*\[{1,2}\s*slip\s*\.")


def slip_table_spans(text: str) -> List[Tuple[int, int]]:
    """[(first line, end line)) of each [[slip]] table of a slips.toml,
    in order — its [slip.boxes] / [[slip.line]] parts included, the
    comments and blank lines after it not."""
    lines = text.splitlines()
    spans: List[Tuple[int, int]] = []
    cur: Optional[int] = None

    def close(end: int) -> None:
        e = end
        while e > cur + 1 and (not lines[e - 1].strip()
                               or lines[e - 1].lstrip().startswith("#")):
            e -= 1
        spans.append((cur, e))
    for i, ln in enumerate(lines):
        if _SLIP_HEAD_RE.match(ln):
            if cur is not None:
                close(i)
            cur = i
        elif cur is not None and _TABLE_RE.match(ln) \
                and not _SLIP_SUB_RE.match(ln):
            close(i)
            cur = None
    if cur is not None:
        close(len(lines))
    return spans


def comment_out_tables(text: str, which: Dict[int, str]) -> str:
    """slips.toml with the [[slip]] tables numbered in `which` (1-based)
    turned into comments under the line `which` gives. Raises SlipsError
    when the tables cannot be told apart in the text."""
    spans = slip_table_spans(text)
    try:
        n = len(parse_toml(text).get("slip") or [])
    except Exception:                                   # noqa: BLE001
        n = -1
    if n != len(spans):
        raise SlipsError(f"inputs/slips/{SLIPS_FILE}: its [[slip]] tables "
                         f"cannot be told apart in the text — delete the "
                         f"replaced table by hand")
    lines = text.splitlines()
    for idx in sorted(which, reverse=True):
        a, b = spans[idx - 1]
        lines[a:b] = (["# " + which[idx]]
                      + ["# " + ln if ln.strip() else "#"
                         for ln in lines[a:b]])
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


# ------------------------------------------------------------ IB reports
def ib_slips(rep: Any, account: str, year: Optional[int],
             fx_cache: Optional[dict] = None) -> List[Slip]:
    """IB's dividends report as slips: the account's T5 (every payment,
    for the per-payment match) and one T3 per fund, in CAD — the
    report's base amounts (IB's own rate, GrossInBase) when the base is
    CAD; for a USD-base account each payment at the Bank of Canada rate
    of its pay date (CA-FX-01; a Canadian slip is in CAD). Raises
    SlipsError when a rate is not in the FX cache."""
    where = _shown(rep.path)
    to_cad = _report_to_cad(rep, where, fx_cache)
    covers = tuple(c for c in CATEGORIES if c != "interest")
    t5 = Slip(where=where, type="T5", issuer="IB", account=account,
              currency="CAD", broker_hashes=(rep.account_hash,),
              broker_masked=rep.account_masked, source="ib",
              payments=list(rep.payments), covers=covers)
    t3s: Dict[str, Slip] = {}
    for p in rep.payments:
        for c in p.components:
            cat = _IB_CAT.get(c.category or "")
            if cat is None:
                continue
            if year is not None and slip_year(p, c) != str(year):
                # A payment of another year in the report (a download
                # spanning two years, last year's report in this year's
                # inputs/slips/): not on this year's slip. It stays in
                # the T5's payments for the per-payment match, which
                # names it (audit 2026-10-24 B31).
                continue
            if c.slip == "T3":
                tgt = t3s.setdefault(p.symbol, Slip(
                    where=where, type="T3", issuer="IB", account=account,
                    currency="CAD", broker_hashes=(rep.account_hash,),
                    broker_masked=rep.account_masked, source="ib",
                    security=_proot(p), covers=covers))
            else:
                tgt = t5
            g, w = to_cad(p, c)
            tgt.amounts[cat] = tgt.amounts.get(cat, 0.0) + g
            if w:
                tgt.amounts["foreign_tax"] = (
                    tgt.amounts.get("foreign_tax", 0.0) + w)
    return [t5] + [t3s[k] for k in sorted(t3s)]


def slip_year(payment: Any, component: Any) -> str:
    """The tax year a report component is income of (the slip it is
    on): a T3 component — a trust's distribution — by the year of its
    ex-date, the record date's (CA-INC-DATE-TRUST: IB's report for a
    year lists a December distribution paid in January); every other
    by its pay date. "" when the report gives no date."""
    if component.slip == "T3" and payment.ex_date:
        return str(payment.ex_date)[:4]
    return str(payment.pay_date or "")[:4]


def _report_to_cad(rep: Any, where: str, fx_cache: Optional[dict]):
    """(gross, withheld) of a report component in CAD: a function."""
    if rep.base_currency == "CAD":
        return lambda p, c: (c.gross_base, c.withheld_base)
    from taxjson.lib import rate_cache as T
    cache = fx_cache if fx_cache is not None else T.load_cache()
    rates: Dict[str, Dict[str, float]] = {}
    for cur in sorted({p.currency for p in rep.payments} - {"CAD"}):
        dates = sorted(p.pay_date for p in rep.payments
                       if p.currency == cur and p.pay_date)
        if not dates:
            continue
        lo = (_dt.date.fromisoformat(dates[0])
              - _dt.timedelta(days=10)).isoformat()
        rows = T.resolve_rows(cache, cur, "CAD", lo, dates[-1],
                              _dt.date.today().isoformat())
        rates[cur] = {d: float(v) for d, v, _src in rows}

    def conv(p, c):
        if p.currency == "CAD":
            return c.gross, c.withheld
        r = rates.get(p.currency, {}).get(p.pay_date)
        if r is None:
            raise SlipsError(
                f"inputs/slips/{where}: IB's report is in "
                f"{rep.base_currency} (the account's base currency) and "
                f"the FX cache has no Bank of Canada {p.currency} rate "
                f"for {p.symbol}'s payment of {p.pay_date or '?'} — run "
                f"`tjs run` (it fills the cache), then slip-audit")
        return c.gross * r, c.withheld * r
    return conv


def report_identity(rep: Any) -> Tuple:
    """What two copies of one dividends report share: the account, the
    years and every payment, each component with its slip, category and
    amounts in the payment and the base currency (the CAD slips are built
    from the base amounts, so a corrected GrossInBase is another report)."""
    return (rep.account_hash, tuple(rep.years), rep.base_currency,
            tuple((p.symbol, p.pay_date, p.ex_date, p.pil, p.currency,
                   tuple((c.slip, c.category, c.label, M.units(c.gross, 4),
                          M.units(c.gross_base, 4), M.units(c.withheld, 4),
                          M.units(c.withheld_base, 4))
                         for c in p.components))
                  for p in rep.payments))


def find_ib_reports(root: Path) -> List[Path]:
    from taxjson.lib.ib_dividends import is_dividends_report
    d = slips_dir(root)
    if not d.is_dir():
        return []
    return sorted((p for p in d.iterdir()
                   if p.is_file() and p.suffix.lower() == ".csv"
                   and is_dividends_report(p)),
                  key=lambda p: p.name.lower())


# ------------------------------------------------------------ FX
def annual_average(currency: str, year: Any,
                   cache: Optional[dict] = None) -> Optional[Dict[str, Any]]:
    """The year's average rate: the mean of the Bank of Canada's daily
    rates for the year in the FX cache (~/.currency_price_cache.json; no
    download). None when the cache has none."""
    if cache is None:
        from taxjson.lib import rate_cache as T
        cache = T.load_cache()
    blk = ((cache.get("_boc") or {}).get(f"{currency}CAD") or {})
    obs = blk.get("obs") if isinstance(blk, dict) else None
    if not isinstance(obs, dict):
        return None
    vals = []
    for d, v in obs.items():
        if not str(d).startswith(f"{year}-"):
            continue
        if isinstance(v, bool):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        # A positive finite rate (to_base_curr._good_rate): a damaged
        # cache's Infinity would make the average infinite.
        if math.isfinite(f) and f > 0:
            vals.append(f)
    if not vals:
        return None
    return {"rate": M.units(sum(vals) / len(vals), 6),
            "observations": len(vals),
            "source": f"the mean of the {len(vals)} Bank of Canada daily "
                      f"rates of {year} in the FX cache"}


# ------------------------------------------------------------ the books
def _row_amount(t: dict) -> float:
    return float(t.get("gross_amount") or 0.0) \
        or float(t.get("net_amount") or 0.0)


def _load_doc(p: Path) -> Optional[dict]:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _native_doc(cache: Path, acct: str, crypto: Optional[bool] = None
                ) -> Tuple[str, Optional[Dict[str, dict]]]:
    """(the name of `acct`'s native transaction file, {row id: row} of it):
    the file the views read (lib/cg_dividends native_file, of the kind
    `crypto`), each row's own currency and amount; None for the rows when
    it is missing or cannot be read. Then the account is not compared
    (load_books), as when its base book cannot be read: its rows were
    compared in the base currency as if native, with no word (backlog
    TJ-0305, TJ-5674)."""
    from taxjson.lib.cg_dividends import native_book, native_file
    p = native_file(cache, acct, crypto)
    doc = _load_doc(p) if p is not None else None
    name = (p if p is not None else native_book(cache, acct, bool(crypto))).name
    if doc is None:
        return name, None
    return name, {str(t.get("id")): t for t in doc.get("transactions") or []
                  if isinstance(t, dict)}


def slip_accounts(cfg: Dict[str, Any]) -> List[str]:
    """The accounts that get T5/T3 slips: taxable, not crypto."""
    return sorted(n for n, a in accounts_of(cfg).items()
                  if str(a.type or "") == "taxable" and not a.crypto)


def year_sales(root: Path, cfg: Dict[str, Any], year: int
               ) -> Dict[str, List[Tuple[str, str, float]]]:
    """{security root: [(trade date, account, units)]}: the year's sales
    in every account that gets slips (one ACB pool across the taxable
    accounts, s.47). A typed T3 dates no return of capital: placed
    after a sale, it leaves the units sold at an ACB it should have
    lowered (backlog TJ-0420)."""
    out: Dict[str, List[Tuple[str, str, float]]] = {}
    ystr = str(year)
    for acct in slip_accounts(cfg):
        doc = _load_doc(Path(root) / "work" / f"{acct}_base.json")
        for t in (doc or {}).get("transactions") or []:
            if not isinstance(t, dict) \
                    or str(t.get("action") or "") != "BUYSELL":
                continue
            try:
                q = float(t.get("quantity") or 0.0)
            except (TypeError, ValueError):
                continue
            d = str(t.get("date") or "")[:10]
            sym = str(t.get("symbol") or "")
            if q < 0 and d.startswith(ystr) and sym:
                out.setdefault(_root(sym), []).append((d, acct, -q))
    for v in out.values():
        v.sort()
    return out


def _run_box18(cache: Path, cfg: Dict[str, Any]
               ) -> Tuple[Dict[Tuple[str, str], Any], Dict[str, Any]]:
    """({(account, row id): its Box18Row in the row's own currency}, the
    report's key saying whether it was applied: lib/cg_dividends
    `split_applied`): the T5 box 18 split the last `tjs run` wrote
    (lib/cg_dividends `run_split`), the one figure every view takes
    (backlog TJ-5674); {} without entries, and for a split that is
    missing, stale or a run's that was no full one (stale books: the
    run-state banner before the audit names it, as slip-audit's entry of
    the stale-books table warns; its --json says why, TJ-5722). A split that cannot be read is a SlipsError."""
    from taxjson.lib import cg_dividends as CGD
    from taxjson.lib.json_input import InputFileError
    try:
        split = CGD.run_split(cache, cfg)
    except CGD.SplitStale as e:
        return {}, CGD.split_applied(None, e)
    except InputFileError as e:
        raise SlipsError(str(e)) from None
    return (split.native if split is not None else {}), CGD.split_applied(split)


def _no_books_text(acct: str, book: Optional[str] = None) -> str:
    """Why `acct` is not compared: no readable `book` in work/ (its base
    book by default)."""
    return f"{acct}: no readable work/{book or acct + '_base.json'} — run `tjs run`"


def load_books(root: Path, cfg: Dict[str, Any], year: int,
               accounts: Iterable[str], *,
               unread: Optional[List[Tuple[str, str]]] = None,
               box18: Optional[Dict[str, Any]] = None
               ) -> Tuple[List[BookRow], List[str]]:
    """The year's income rows of `accounts` (BookRow), and the problems
    (an account with no books). Dividends and payments in lieu by their
    tax date (a Canadian trust's by its record date, CA-INC-DATE-TRUST),
    withholding with its payment, ROC by its ACB date, interest when
    paid. `unread` gets (account, why) for each account with inputs and no
    readable books, its base book or beside it its native book (in its
    own currency: `_native_doc`): its income was not compared (backlog
    TJ-0305, TJ-5674). `box18` gets the report's key saying whether the
    run's box 18 split was applied to the rows (`_run_box18`, TJ-5722)."""
    from taxjson.characterize.income_dating import (is_canadian_issuer,
                                                    is_return_of_capital)
    from taxjson.lib.income_dating import IncomeRules
    cache = Path(root) / "work"
    rules = IncomeRules.from_settings(settings_of(cfg))
    problems: List[str] = []
    accounts = list(accounts)
    kinds = {n: bool(a.crypto) for n, a in accounts_of(cfg).items()}
    cg_rows, applied = _run_box18(cache, cfg)
    if box18 is not None:
        box18.update(applied)
    ystr = str(year)
    out: List[BookRow] = []
    for acct in accounts:
        base = _load_doc(cache / f"{acct}_base.json")
        if base is None:
            if (_PL.inputs_dir(Path(root)) / acct).is_dir():
                problems.append(_no_books_text(acct))
                if unread is not None:
                    unread.append((acct, problems[-1]))
            continue
        native, nat = _native_doc(cache, acct, kinds.get(acct))
        if nat is None:
            # Not compared, said: never its rows in the base currency as if
            # they were the slip's (TJ-5674).
            problems.append(_no_books_text(acct, native))
            if unread is not None:
                unread.append((acct, problems[-1]))
            continue
        rows = [t for t in base.get("transactions") or []
                if isinstance(t, dict)]
        file_hashes = _file_hashes(base)
        wh = rules.withholding_dates(rows)
        paid, at_rate = _assumed_payments(acct, native, rows, nat, rules)
        units = rules.trust_units(rows)
        for t in rows:
            act = str(t.get("action") or "")
            if act in ("DIVIDEND", "DIVIDEND_IN_LIEU"):
                d = rules.income_date(t)
                amt = _row_amount(t)
                cat = ("ca_div" if is_canadian_issuer(t)
                       and not _is_receipt(t) else "foreign")
                if cat == "ca_div" and rules.pil_on_trust_unit(t, units):
                    # A payment in lieu on a Canadian trust's unit is
                    # ordinary income, never a dividend: T5 box 14 / T3
                    # box 26, as dil-sum and the estimate count it
                    # (backlog TJ-0805, CA-INC-07).
                    cat = "other"
            elif act == "TAX":
                d = wh.get(id(t)) or str(t.get("date") or "")
                amt = float(t.get("net_amount") or 0.0) \
                    or float(t.get("gross_amount") or 0.0)
                cat = "foreign_tax"
            elif act == "ADJUST":
                # Only a return of capital is T3 box 42: a reinvested
                # [[distributions]] entry or RBC's notional distribution
                # raises the ACB, a spin-off's parent cost reduction
                # moves it (2026-10-23 audit #5, #11).
                if not is_return_of_capital(t):
                    continue
                d = rules.roc_date(t)
                if str(t.get("id") or "").startswith("DIST-"):
                    d = str(t.get("date_settle") or t.get("date") or "")
                amt = -float(t.get("net_amount") or 0.0)
                cat = "roc"
            elif act == "INTEREST":
                d = str(t.get("date") or "")
                amt = float(t.get("net_amount") or 0.0) \
                    or float(t.get("gross_amount") or 0.0)
                if amt <= 0:
                    continue        # debit (margin) interest: not on a slip
                cat = "interest"
            else:
                continue
            pay = str(t.get("date") or "")
            # Rows of the year, and payments paid in the year but dated
            # in another (kept for the per-payment match).
            if not (str(d).startswith(ystr) or pay.startswith(ystr)):
                continue
            n = nat.get(str(t.get("id")))
            if n is not None:
                ncur = str(n.get("currency") or "CAD").upper()
                if act in ("DIVIDEND", "DIVIDEND_IN_LIEU"):
                    namt = _row_amount(n)
                elif act == "ADJUST":
                    namt = -float(n.get("net_amount") or 0.0)
                else:
                    namt = float(n.get("net_amount") or 0.0) \
                        or float(n.get("gross_amount") or 0.0)
            else:
                ncur, namt = str(t.get("currency") or "CAD").upper(), amt
            b18 = cg_rows.get((acct, str(t.get("id")))) \
                if act == "DIVIDEND" else None
            sym = str(t.get("symbol") or "")
            out.append(BookRow(
                account=acct, id=str(t.get("id") or ""), action=act,
                symbol=sym, root=_root(sym) if sym and sym != "CASH" else "",
                currency=ncur, native=namt, cad=amt, pay_date=pay[:10],
                tax_date=str(d)[:10],
                source=str(t.get("source") or ""),
                source_hash=str(t.get("source_account") or ""),
                category=cat, cg_part=b18.box18 if b18 is not None else 0.0,
                pil=(act == "DIVIDEND_IN_LIEU"),
                hashes=((str(t["source_account"]),)
                        if t.get("source_account")
                        else file_hashes.get(str(t.get("source") or ""),
                                             ())),
                description=str(t.get("description") or ""),
                record=str(t.get("record_date") or "")[:10],
                assumed=_assumed_leg(paid, t, cat),
                stated=_assumed_leg(at_rate, t, cat)))
        _redate_prior_roc([r for r in out if r.account == acct], year,
                          problems)
    return out, problems


def _assumed_payments(acct: str, native: str, rows: List[Dict[str, Any]],
                      nat: Dict[str, dict], rules: Any
                      ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """load_books: the account's payments whose gross and tax were inferred
    at an assumed rate, in their own currency (lib/assumed_withholding
    `payments` over the whole native book: each payment's own net, gross
    and tax as the parser booked them, its income and tax dated as the
    books date them), by the id of each leg; then the same of those
    booked at the payer's rate a ticker.map WITHHOLD line gives (TJ-6176).
    Every row's mark is checked, the base book's and the native one's, by
    the one reader (another value stops the audit, naming the file and
    row; TJ-5548); a native row with no mark is marked when its base twin
    is (same id), so an older native book never drops the mark its base
    rows carry."""
    try:
        marked = {str(t.get("id") or "") for i, t in enumerate(rows)
                  if _AW.is_assumed(t, f"work/{acct}_base.json: row {i} ({t.get('id')})")}
        nrows = [dict(n, account=acct, **({"withholding_basis": WITHHOLDING_ASSUMED}
                                          if _AW.stated_rate(n, f"work/{native}: row {n.get('id')}")
                                          is None and not n.get("withholding_basis")
                                          and str(n.get("id") or "") in marked else {}))
                 for n in nat.values()]
        wh = rules.withholding_dates(nrows)
        found = [_AW.payments(nrows, income_date=rules.income_date,
                              tax_date=lambda r: wh.get(id(r)), ctx=f"work/{native}:",
                              basis=basis)
                 for basis in (WITHHOLDING_ASSUMED, WITHHOLDING_STATED)]
    except _AW.WithholdingBasisError as e:
        raise SlipsError(str(e)) from None
    out: Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]] = ({}, {})
    for by_id, es in zip(out, found):
        for e in es:
            by_id[e["id"]] = e
            if e["tax_id"]:
                by_id[e["tax_id"]] = e
    return out


def _assumed_leg(paid: Dict[str, Dict[str, Any]], t: Dict[str, Any],
                 cat: str) -> Optional[Dict[str, Any]]:
    """load_books: the payment (`_assumed_payments`) a book row is a leg of,
    None for a row of none; an income leg gives it the category the books
    book it in (`category`: the slip's boxes, CAT_BOXES)."""
    e = paid.get(str(t.get("id") or ""))
    if e is not None and t.get("action") in _AW.INCOME_ACTIONS:
        e["category"] = cat
    return e


def assumed_withholding(books: List[BookRow], year: int
                        ) -> List[Dict[str, Any]]:
    """The year's payments whose gross and foreign tax the books hold at
    an assumed withholding rate (BookRow.assumed: the export gave only
    the net; TJ-5548), one per payment whose income or tax the books
    count in the year (`income_date`, `tax_date`: a TAX leg the books
    keep on its pay date in another year than its income is in both), in
    its own currency: `account`, `symbol`, `date` (paid), `income_date`,
    `tax_date`, `currency`, its own `net`, `gross` and `tax`, `rate` (the
    rate the rule assumed, as booked), `source` (the export), `action`
    (its income leg's: the noun the text uses) and `category` (the one
    the books book its income in, CATEGORIES: the slip's boxes; "" when
    its income leg is not read)."""
    return _year_payments([r.assumed for r in books], year)


def _year_payments(legs: List[Optional[Dict[str, Any]]], year: int,
                   keep: Tuple[str, ...] = ()) -> List[Dict[str, Any]]:
    """The payments of `legs` (BookRow.assumed or .stated) whose income
    or tax the books count in `year`, once each, as `assumed_withholding`
    gives them (and `keep`'s keys of each), less a reversal that took its
    payment's rate and that payment, both of the year (lib/
    assumed_withholding `unreversed`, as the run's message: TJ-6176)."""
    ystr = str(year)
    seen: Dict[str, Dict[str, Any]] = {}
    for e in legs:
        if e is not None and ystr in (e["income_date"][:4], e["tax_date"][:4]):
            seen.setdefault(e["id"], e)
    return [dict(j, action=e["action"], category=e.get("category", ""),
                 **{k: e[k] for k in keep})
            for e in _AW.unreversed(sorted(seen.values(), key=lambda e: (
                e["account"], e["date"], e["symbol"], e["source"], e["gross"])))
            for j in _AW.json_entries([e])]


def _withholding_keys(books: List[BookRow], year: int) -> Dict[str, Any]:
    """audit's `assumed_withholding` and, only where a ticker.map WITHHOLD
    line gave a payment of the year its rate, `stated_withholding`."""
    stated = stated_withholding(books, year)
    return {"assumed_withholding": assumed_withholding(books, year),
            **({"stated_withholding": stated} if stated else {})}


def stated_withholding(books: List[BookRow], year: int) -> List[Dict[str, Any]]:
    """The year's payments booked at the payer's rate a ticker.map WITHHOLD
    line gives (BookRow.stated; TJ-6176), as `assumed_withholding` gives
    its own, `rate` the line's, with `line` the one its rows record, as
    it read when the parse applied it (`ticker.map:3: WITHHOLD ZZQX.US
    20`), never the map's line now (TJ-6176)."""
    return _year_payments([r.stated for r in books], year, keep=("line",))


def _redate_prior_roc(rows: List[BookRow], year: int,
                      problems: List[str]) -> None:
    """A hand-entered ROC line (.tt ADJUST) with no record= is dated by
    its pay date; when the distribution paid that day belongs to another
    year by its record date (a December record date paid in January),
    the line is that year's T3 box 42: it is counted there, never netted
    against this year's slip, and said (CA-INC-DATE-ROC-TRUST). The
    distribution is the line's own listing's (its symbol and currency);
    another listing of its root only when its own has none paid within
    3 days (an interlisted fund's ROC typed on the other listing)."""
    ystr = str(year)
    divs = [r for r in rows if r.action == "DIVIDEND" and r.root]
    for r in rows:
        if not (r.action == "ADJUST" and r.category == "roc"
                and not r.record and r.source.lower().endswith(".tt")
                and r.root):
            continue
        near = [d for d in divs if d.root == r.root
                and _days(d.pay_date, r.pay_date) <= 3]
        own = [d for d in near if d.symbol.upper() == r.symbol.upper()
               and d.currency == r.currency]
        hits = [d for d in (own or near)
                if d.tax_date[:4] != r.tax_date[:4]]
        if not hits:
            continue
        d = min(hits, key=lambda x: _days(x.pay_date, r.pay_date))
        problems.append(
            f"{r.account}: {r.symbol} ADJUST {r.pay_date} ({r.source}) "
            f"has no record= and is dated by its pay date, but the "
            f"distribution paid {d.pay_date} has record date "
            f"{d.tax_date}: it is {d.tax_date[:4]}'s return of capital, "
            f"not compared with the {ystr} slip — add `record="
            f"{d.tax_date}` to the line (CA-INC-DATE-ROC-TRUST)")
        r.tax_date = d.tax_date


def _is_receipt(t: dict) -> bool:
    """A depositary receipt (a CDR): written on a venue that lists
    receipts (markets.toml `receipts = true`) or named one in the
    export ([lists] receipt_words). Its dividends are the underlying
    foreign company's: T5 box 15, not a Canadian dividend."""
    from taxjson.lib.markets import receipt_suffixes, receipt_words
    from taxjson.lib.markets_data import suffix_of
    if suffix_of(str(t.get("symbol") or "")) in receipt_suffixes():
        return True
    words = set(re.findall(r"[A-Z]+", str(t.get("description") or "")
                           .upper()))
    return bool(words & receipt_words())


def _file_hashes(doc: dict) -> Dict[str, Tuple[str, ...]]:
    """{input file's shown name: the broker-account hashes the parse
    recorded for it} from a book's metadata."""
    out: Dict[str, set] = {}
    meta = doc.get("metadata") if isinstance(doc, dict) else None
    srcs = (meta or {}).get("sources") if isinstance(meta, dict) else None
    for e in srcs or []:
        om = (e or {}).get("original_metadata") if isinstance(e, dict) \
            else None
        sa = (om or {}).get("source_accounts") if isinstance(om, dict) \
            else None
        for f, hs in (sa or {}).items():
            if isinstance(hs, list):
                out.setdefault(str(f), set()).update(str(h) for h in hs)
    return {k: tuple(sorted(v)) for k, v in out.items()}


def broker_account_files(root: Path, accounts: Iterable[str]
                         ) -> Dict[str, Tuple[str, ...]]:
    """{broker-account hash: the input files naming it} from the parse
    metadata of `accounts`' books (work/<account>_base.json): every
    broker account an export names, also one no income row carries."""
    out: Dict[str, set] = {}
    for acct in accounts:
        base = _load_doc(Path(root) / "work" / f"{acct}_base.json")
        for f, hs in _file_hashes(base or {}).items():
            for h in hs:
                out.setdefault(h, set()).add(Path(f).name)
    return {h: tuple(sorted(v)) for h, v in out.items()}


def suggest_tt_file(root: Path, acct: str) -> Dict[str, Any]:
    """{"file", "shared"}: the .tt file the suggested lines of `acct` go
    in, as a path from the project folder (where every command runs):
    the folder the project reads its exports from, `inputs/<account>/`
    of its own, or the shared `../inputs/<account>/` an open year of
    the one-folder-of-exports layout reads (`[settings] inputs_dir`;
    its own inputs/<account>/ is never read there: backlog TJ-0429).
    `shared`: that folder is outside the project, so every year reading
    it reads the line."""
    root = Path(root).resolve()
    folder = _PL.inputs_dir(root)
    return {"file": _PL.shown(folder / acct / SUGGEST_TT, root)
            .replace("\\", "/"), "shared": _PL.shared_inputs(root)}


# ------------------------------------------------------------ audit
@dataclass
class Money:
    """A books figure in one comparison currency, with the CAD bucket's
    alternatives: `fx` is the part converted from another currency at
    the daily rates, `alt` the same figure with that part at the annual
    average instead."""
    amt: float = 0.0
    fx: float = 0.0
    alt: float = 0.0
    alt_ok: bool = True

    def add(self, other: "Money", k: float = 1.0) -> None:
        self.amt += other.amt * k
        self.fx += other.fx * k
        self.alt += other.alt * k
        self.alt_ok = self.alt_ok and other.alt_ok


def _row_money(r: BookRow, bucket: str, avg: Dict[str, Optional[float]],
               amount: Optional[float] = None) -> Money:
    """The row's money in the bucket's currency; `amount` (native) for a
    part of the row (the box-18 share), scaled to CAD by the row's own
    rate."""
    nat = r.native if amount is None else amount
    if bucket != "CAD":
        return Money(amt=nat, alt=nat)
    if r.currency == "CAD":
        cad = r.cad if amount is None else amount
        return Money(amt=cad, alt=cad)
    cad = r.cad if amount is None else (
        amount * (r.cad / r.native) if r.native else 0.0)
    rate = avg.get(r.currency)
    return Money(amt=cad, fx=cad, alt=(nat * rate) if rate else cad,
                 alt_ok=rate is not None)


def _tol_in(tol: float, cur: str, avg: Dict[str, Optional[float]],
            rows: Iterable[BookRow] = ()) -> float:
    """The CAD tolerance in `cur`: at the year's average rate, else the
    rate of the books' rows in that currency, else unchanged (backlog
    TJ-1001)."""
    if cur == "CAD":
        return tol
    r = avg.get(cur)
    if not r:
        nat = sum(x.native for x in rows if x.currency == cur)
        cad = sum(x.cad for x in rows if x.currency == cur)
        r = cad / nat if nat and cad and cad / nat > 0 else None
    return tol / r if r else tol


def _payer_issues_t5(b_slips, b_rows, bucket, rate, interest,
                     least=INTEREST_SLIP_MIN) -> bool:
    """Whether the broker owes a T5 for the bucket's interest though it
    is under 50: its T5 shows another box, or the interest and its other
    T5 income in the books (dividends, foreign income, other; a fund's
    T3 distributions aside) come to 50 or more (`least`: 50 CAD in the
    bucket's currency) (backlog TJ-0996). A group of no broker account
    spans the account's brokers: with rows of two payers (broker accounts,
    else input files) the minimum is each one's, and a T5 is the one of a
    payer with other income (backlog TJ-1210)."""
    shows = any(s.type == "T5" and any(
        abs(v) >= 0.005 for c, v in s.amounts.items()
        if c not in ("interest", "foreign_tax"))
        for s in b_slips)
    # A T3's fund: named by `security` or by its lines. A T3 naming none
    # takes its own income and return of capital out of the total instead
    # (backlog TJ-1209).
    t3: set = set()
    unnamed = 0.0
    for s in b_slips:
        if s.type != "T3":
            continue
        roots = {s.security} | {ln.root for ln in s.lines}
        roots.discard("")
        t3 |= roots
        if not roots:
            unnamed += sum(s.amounts.get(c, 0.0)
                           for c in SPLIT_CATS + ("roc",))

    def income(rows) -> float:
        return sum(_row_money(r, bucket, rate).amt for r in rows
                   if r.category in ("ca_div", "cg_div", "foreign", "other")
                   and r.root not in t3)

    def payer(r: BookRow) -> Tuple[str, ...]:
        return r.hashes or (r.source,)
    cats = ("ca_div", "cg_div", "foreign", "other", "interest")
    payers = {payer(r) for r in b_rows if r.category in cats} - {("",)}
    if len(payers) <= 1:
        return shows or interest + max(0.0, income(b_rows) - unnamed) >= least
    for who in {payer(r) for r in b_rows if r.category == "interest"}:
        mine = [r for r in b_rows if payer(r) == who]
        paid = sum(_row_money(r, bucket, rate).amt for r in mine
                   if r.category == "interest")
        if shows and any(r.category in cats[:4] and r.root not in t3
                         for r in mine):
            return True
        # A T3 naming no fund comes off this payer only as far as the other
        # payers' income cannot hold it: taken off each payer's whole, a
        # second payer's income vanished (backlog TJ-1305). A net negative
        # payer holds none of it, and never makes it more than its own
        # amount (backlog TJ-1334), nor nets against another payer's
        # (backlog TJ-1339).
        off = max(0.0, unnamed - sum(
            max(0.0, income([r for r in b_rows if payer(r) == o]))
            for o in {payer(r) for r in b_rows} - {who}))
        if paid + max(0.0, income(mine) - off) >= least:
            return True
    return False


def _audit_accounts(cfg: Dict[str, Any], account: Any
                    ) -> Tuple[Optional[Tuple[str, ...]], List[str]]:
    """(the names `account` gives, None for every one; the accounts the
    audit reads): each name an [accounts.*] table that gets slips, else
    SlipsError."""
    accts = slip_accounts(cfg)
    names = names_of(account)
    for one in names or ():
        if one not in (cfg.get("accounts") or {}):
            raise SlipsError(f"account {one!r} is not an [accounts.*] "
                             f"table of taxjson.toml")
        if one not in accts:
            raise SlipsError(f"account {one!r} gets no T5 or T3: only "
                             f"a taxable, non-crypto account does")
    return names, ([a for a in accts if a in names] if names is not None
                   else accts)


def audit(root: Path, cfg: Dict[str, Any], *,
          tolerance: float = DEFAULT_TOLERANCE,
          account: Any = None,
          fx_cache: Optional[dict] = None) -> Dict[str, Any]:
    """The whole audit as a JSON-ready dict (schema_version 1; the text
    report and the checklist read it). Raises SlipsError for an input
    that cannot be used. `account`: None (every account that gets
    slips) | a name | names (lib/account_list.names_of: a comma list,
    `tjs slip-audit margin,ib`), each one checked."""
    from taxjson.lib.cg_dividends import CgDividendMapError
    settings = settings_of(cfg)
    year = settings.year
    if year is None:
        raise SlipsError("taxjson.toml has no [settings] year")
    year = int(year)
    names, accts = _audit_accounts(cfg, account)
    d = slips_dir(root)
    sf = d / SLIPS_FILE
    slips: List[Slip] = []
    reports_map: List[Dict[str, str]] = []
    avg_override: Dict[str, float] = {}
    sources: List[Dict[str, Any]] = []
    if sf.is_file():
        slips, reports_map, avg_override = load_slips_file(sf, cfg, year)
        sources.append({"kind": "slips.toml", "file": f"inputs/slips/"
                        f"{SLIPS_FILE}", "slips": len(slips)})
    unread: List[Tuple[str, str]] = []
    box18: Dict[str, Any] = {}          # (the box 18 split's key: TJ-5722)
    try:
        books, problems = load_books(root, cfg, year, accts, unread=unread, box18=box18)
    except CgDividendMapError as e:
        raise SlipsError(str(e)) from None
    # The problems that leave part of the slips or the books uncompared:
    # they make the audit incomplete (its status, exit 1, the
    # checklist's t5-t3 step; backlog TJ-0305). The rest of `problems`
    # are notices: a second copy of a report (read once), a pay-dated
    # ROC line counted in its record year, a broker_key written
    # unsalted.
    not_compared: List[Dict[str, Any]] = [
        {"kind": "no-books", "account": a, "text": why} for a, why in unread]
    # An amended slip replaces its original (backlog TJ-0793).
    slips = apply_amendments(slips, problems, not_compared)
    # IB reports: matched to the account whose books carry the IB account.
    fx_notes: List[str] = []
    roots_map = map_roots(root)
    seen_reports: Dict[Tuple, Tuple[Path, Tuple]] = {}
    report_hashes: set = set()
    for p, rep, acct in _reports(root, books, reports_map, problems,
                                 not_compared):
        report_hashes.add(rep.account_hash)
        # Two copies of one report (`... (1).csv`): read once; two
        # different reports of one account and year: which is right
        # cannot be told.
        ident = report_identity(rep)
        k = (rep.account_hash, tuple(rep.years))
        if k in seen_reports:
            first, ident0 = seen_reports[k]
            if ident0 == ident:
                problems.append(
                    f"inputs/slips/{_shown(p)}: the same IB dividends report "
                    f"as {_shown(first)} (IB account {rep.account_masked}) "
                    f"— read once; delete one of them")
                continue
            raise SlipsError(
                f"inputs/slips/{_shown(p)} and {_shown(first)}: two "
                f"different IB dividends reports of IB account "
                f"{rep.account_masked} for {', '.join(rep.years) or year} "
                f"— keep the newer download only")
        seen_reports[k] = (p, ident)
        if names is not None and acct not in names:
            continue
        # The years its income is of: a pay year, or a T3 component's
        # by its ex-date (slip_year) — a trust's December distribution
        # paid in January, the report's one payment, is this year's T3
        # income (backlog TJ-0795, CA-INC-DATE-TRUST).
        yrs = sorted((set(rep.years)
                      | {slip_year(p_, c) for p_ in rep.payments
                         for c in p_.components}) - {""})
        if yrs and str(year) not in yrs:
            raise SlipsError(f"inputs/slips/{_shown(p)}: IB's report for "
                             f"{', '.join(yrs)}, not {year}")
        map_report_roots(rep, roots_map, {r.root for r in books})
        new = ib_slips(rep, acct, year, fx_cache)
        slips += new
        src = {"kind": "ib-dividends", "file": "inputs/slips/" + _shown(p),
               "account": acct, "broker_account": rep.account_masked,
               "payments": len(rep.payments),
               "unknown_components": [
                   {"component": k, "amount": M.shown(v, 2)}
                   for k, v in rep.unknown],
               "problems": list(rep.problems)}
        if rep.base_currency != "CAD":
            src["converted_from"] = rep.base_currency
            fx_notes.append(_usd_base_note(rep, acct, year, fx_cache, new))
        sources.append(src)
        # A payment whose components do not add up to its Summary row:
        # the slip boxes read from them are in doubt — never certified
        # as agreeing (backlog TJ-0796). One per payment of the year.
        odd: Dict[int, Tuple[Any, List[str]]] = {}
        for pay, detail in rep.mismatched:
            if str(year) in ({str(pay.pay_date)[:4]}
                             | {slip_year(pay, c) for c in pay.components}):
                odd.setdefault(id(pay), (pay, []))[1].append(detail)
        for pay, details in odd.values():
            text = (f"inputs/slips/{_shown(p)}: {pay.symbol} "
                    f"{pay.pay_date}: {'; '.join(details)} — IB's report "
                    f"does not add up, so its slip boxes for the payment "
                    f"are in doubt: download the report again")
            problems.append(text)
            not_compared.append({"kind": "report-mismatch",
                                 "account": acct, "text": text})
        for k, v in rep.unknown:
            text = (f"inputs/slips/{_shown(p)}: IB component {k!r} "
                    f"({M.shown(v, 2):.2f} {rep.base_currency}) is not one taxjson "
                    f"knows — not compared")
            problems.append(text)
            if abs(v) >= 0.005:
                # (a component of no amount leaves nothing out)
                not_compared.append({"kind": "unknown-component",
                                     "account": acct, "text": text})
    # Every broker account an export names, also one with no income
    # rows (a Webull export: trades only) — a slip --import-cra keyed to
    # it is that account's.
    known_files = broker_account_files(root, slip_accounts(cfg))
    slips = resolve_keys(slips, {h for r in books for h in r.hashes}
                         | report_hashes | set(known_files),
                         key_salt(root), problems,
                         not_compared=not_compared)
    if names is not None:
        slips = [s for s in slips if s.account in names]
    slips = [s for s in slips
             if s.account in accts or (names is None and s.account is None)]
    # Averages for every foreign currency in sight.
    curs = sorted({r.currency for r in books if r.currency != "CAD"}
                  | {s.currency for s in slips if s.currency != "CAD"})
    avgs: Dict[str, Optional[Dict[str, Any]]] = {}
    for c in curs:
        if c in avg_override:
            avgs[c] = {"rate": avg_override[c], "observations": None,
                       "source": "slips.toml [annual_average]"}
        else:
            avgs[c] = annual_average(c, year, fx_cache)
    rate = {c: (v["rate"] if v else None) for c, v in avgs.items()}
    res_accounts = []
    issues: List[Dict[str, Any]] = []
    sugg_cgd: List[Dict[str, Any]] = []
    sugg_tt: Dict[str, List[str]] = {}
    notes: List[str] = []
    coverage_no_slip: List[Dict[str, Any]] = []
    slips_no_books: List[Dict[str, Any]] = []
    sales = year_sales(root, cfg, year)
    for acct in accts:
        a_slips = [s for s in slips if s.account == acct]
        a_rows = [r for r in books if r.account == acct]
        acc = _audit_account(acct, a_slips, a_rows, year, tolerance, rate,
                             issues, sugg_cgd, sugg_tt, notes,
                             coverage_no_slip, slips_no_books,
                             known_files=known_files, sales=sales)
        if acc is not None:
            res_accounts.append(acc)
    t5008 = _t5008(root, slips, year, tolerance, rate)
    status = _audit_status(slips, issues, not_compared)
    return {
        "schema_version": SCHEMA_VERSION,
        "year": year,
        "country": "canada",
        "tolerance": tolerance,
        "fx_band": FX_BAND,
        "sources": sources,
        "annual_average": avgs,
        "accounts": res_accounts,
        "coverage": {"no_slip": coverage_no_slip,
                     "slips_without_books": slips_no_books},
        "t5008": t5008,
        "suggestions": {
            "capital_gains_dividends": sugg_cgd,
            "tt_lines": [dict(suggest_tt_file(root, a), account=a, lines=ls)
                         for a, ls in sorted(sugg_tt.items()) if ls],
            "notes": fx_notes + notes},
        "problems": problems,
        "not_compared": not_compared,
        "issues": issues, "status": status,
        **_withholding_keys(books, year),
        **box18,
    }


def _audit_status(slips: List[Slip], issues: List[Dict[str, Any]],
                  not_compared: List[Dict[str, Any]]) -> str:
    """The audit's status: something not compared is never "ok" (backlog
    TJ-0305); a finding still leads."""
    if not slips:
        return "incomplete" if not_compared else "no-slips"
    return ("attention" if issues
            else "incomplete" if not_compared else "ok")


def _reports(root: Path, books: List[BookRow],
             reports_map: List[Dict[str, str]], problems: List[str],
             not_compared: Optional[List[Dict[str, Any]]] = None):
    """(path, report, project account) of every IB dividends report in
    inputs/slips/: the account named in [[ib_report]], else the one
    whose books carry the IB account (a report no account carries is
    not compared: said in `problems` and `not_compared`). Raises
    SlipsError."""
    from taxjson.lib.ib_dividends import IBReportError, read_report
    hashes_of: Dict[str, set] = {}
    for r in books:
        for h in r.hashes:
            hashes_of.setdefault(h, set()).add(r.account)
    named = {m["file"]: m["account"] for m in reports_map}
    for p in find_ib_reports(root):
        try:
            rep = read_report(p)
        except IBReportError as e:
            raise SlipsError(str(e)) from None
        acct = named.get(p.name)
        if acct is None:
            owners = sorted(hashes_of.get(rep.account_hash, ()))
            if len(owners) == 1:
                acct = owners[0]
            elif len(owners) > 1:
                raise SlipsError(
                    f"inputs/slips/{_shown(p)}: IB account "
                    f"{rep.account_masked} is in the books of "
                    f"{', '.join(owners)} — name one in slips.toml: "
                    f"[[ib_report]] file = \"<this file's name>\" "
                    f"account = \"<account>\"")
            else:
                text = (f"inputs/slips/{_shown(p)}: no taxable account's "
                        f"books carry IB account {rep.account_masked} (a "
                        f"registered account gets no T5/T3; else an IB "
                        f"statement for it in inputs/<account>/?) — not "
                        f"compared; name the account in slips.toml: "
                        f"[[ib_report]] file = \"<this file's name>\" "
                        f"account = \"<account>\"")
                problems.append(text)
                if not_compared is not None:
                    not_compared.append({"kind": "report-no-account",
                                         "account": None, "text": text})
                continue
        yield p, rep, acct


def _usd_base_note(rep: Any, acct: str, year: int, fx_cache, slips
                   ) -> str:
    from taxjson.lib.report_fmt import fmt_money
    daily = sum(sum(v for c, v in s.amounts.items() if c in INCOME_CATS)
                for s in slips)
    avg = annual_average(rep.base_currency, year, fx_cache)
    alt_cad = 0.0
    ok = avg is not None
    for p in rep.payments:
        for c in p.components:
            if _IB_CAT.get(c.category or "") not in INCOME_CATS:
                continue
            if slip_year(p, c) != str(year):
                continue            # not this year's slip (ib_slips)
            if p.currency == "CAD":
                alt_cad += c.gross
            elif p.currency == rep.base_currency and avg:
                alt_cad += c.gross * avg["rate"]
            else:
                ok = False
    alt = (f"; at the {year} average rate ({avg['rate']:.4f}) "
           f"{fmt_money(alt_cad)} CAD") if ok else ""
    return (f"{acct} ({rep.account_masked}): IB's dividends report is in "
            f"{rep.base_currency}, the account's base currency — each "
            f"payment is converted to CAD at the Bank of Canada rate of "
            f"its pay date (a Canadian slip is in CAD): income "
            f"{fmt_money(daily)} CAD{alt}")


def _issue(issues: List[Dict[str, Any]], acct: str, kind: str,
           text: str) -> None:
    issues.append({"account": acct, "kind": kind, "text": text})


def _audit_account(acct, a_slips, a_rows, year, tol, rate, issues,
                   sugg_cgd, sugg_tt, notes, coverage_no_slip,
                   slips_no_books, known_files=None, sales=None
                   ) -> Optional[Dict[str, Any]]:
    ystr = str(year)
    in_year = [r for r in a_rows if r.tax_date.startswith(ystr)]
    income = _income_by_source(in_year)
    live = [s for s in a_slips if not s.empty and s.type != "T5008"]
    # A CRA slip (--import-cra) and IB's report of one broker account
    # are one slip: the CRA copy's boxes are compared; the report keeps
    # its payments for the per-payment match. So is a slip typed for
    # that broker account (broker_account / broker_key) with a box the
    # report also covers — one typed for its interest only (box 13, which
    # the report has none of) is compared beside it.
    whole = [s for s in live if s.source != "ib" and s.broker_hashes and (
        s.origin.startswith("cra:") or any(
            abs(v) >= 0.005 and c != "interest"
            for c, v in s.amounts.items()))]
    for i, s in enumerate(live):
        if s.source == "ib" and any(
                c.type == s.type and set(c.broker_hashes)
                & set(s.broker_hashes)
                and (s.type == "T5" or c.security == s.security)
                for c in whole):
            live[i] = replace(s, amounts={}, covers=(), detail_only=True)
    # A slip keyed by the books' broker-account key shows its input files.
    files: Dict[str, set] = {}
    for r in a_rows:
        for h in r.hashes:
            files.setdefault(h, set()).add(r.source or "?")
    for i, s in enumerate(live):
        if s.broker_hashes and not s.broker_masked:
            live[i] = replace(s, broker_masked=", ".join(sorted(
                files.get(s.broker_hashes[0], ()) or set(
                    (known_files or {}).get(s.broker_hashes[0], ())) or {
                    "#" + (s.broker_key or "?")[:6]})))
    for s in a_slips:
        if s.empty:
            _issue(issues, acct, "empty-slip",
                   f"{s.where}: {s.label()} has no boxes yet — type them "
                   f"from the slip")
    if not live:
        if any(abs(v) > 0.005 for src in income.values()
               for v in src["amounts"].values()):
            only_small_interest = all(
                set(k for k, v in src["amounts"].items() if abs(v) > 0.005)
                <= {"interest"} for src in income.values()) and sum(
                    src["amounts"].get("interest", 0.0)
                    for src in income.values()) < INTEREST_SLIP_MIN
            entry = {"account": acct, "sources": sorted(income),
                     "income": {k: M.shown(v, 2) for k, v in
                                _sum_amounts(income).items()},
                     "small_interest_only": only_small_interest}
            coverage_no_slip.append(entry)
            if not only_small_interest:
                _issue(issues, acct, "no-slip",
                       f"{acct}: income in the books "
                       f"({_fmt_amounts(entry['income'])}) and no T5/T3 "
                       f"slip for it")
        return None if not a_slips else {
            "account": acct, "groups": [], "status": "no-slip"}
    # Groups: the broker accounts the slips name — joined when one
    # input file holds several of them (an IB statement of two
    # accounts: their rows cannot be told apart) — or the whole label.
    unscoped = any(not s.broker_hashes for s in live)
    parent: Dict[str, str] = {}

    def find(h: str) -> str:
        while parent.setdefault(h, h) != h:
            parent[h] = parent[parent[h]]
            h = parent[h]
        return h

    def union(hs: Iterable[str]) -> None:
        hs = list(hs)
        for h in hs[1:]:
            parent[find(h)] = find(hs[0])

    named = {h for s in live for h in s.broker_hashes}
    for s in live:
        union(s.broker_hashes)
    for r in a_rows:
        hs = [h for h in r.hashes if h in named]
        if len(hs) > 1:
            union(hs)
    groups: Dict[str, Dict[str, Any]] = {}
    for s in live:
        key = find(s.broker_hashes[0]) if s.broker_hashes else "*"
        g = groups.setdefault(key, {"slips": [], "rows": [],
                                    "masked": []})
        g["slips"].append(s)
        if s.broker_masked and s.broker_masked not in g["masked"]:
            g["masked"].append(s.broker_masked)
    for g in groups.values():
        g["masked"] = " + ".join(sorted(g["masked"]))
    uncovered: List[BookRow] = []
    unattributed: List[BookRow] = []
    # A row with no broker account (a .tt line, a [[distributions]]
    # adjustment) goes where its security is held: the one group (or
    # the rows of no slip) holding it, else the one group whose slips
    # name it; held in several places with no slip naming it, it is
    # listed apart.
    held: Dict[str, set] = {}
    placed: List[Tuple[BookRow, Optional[str]]] = []
    for r in a_rows:
        hs = [h for h in r.hashes if h in named]
        g = find(hs[0]) if hs else ("*" if unscoped and r.hashes else None)
        if r.root and r.hashes:
            held.setdefault(r.root, set()).add(g or "-")
        placed.append((r, g))
    slip_roots: Dict[str, set] = {}
    for key, gg in groups.items():
        for sl in gg["slips"]:
            names = {sl.security} | {ln.root for ln in sl.lines} | {
                _proot(p) for p in sl.payments}
            for n in names - {""}:
                slip_roots.setdefault(n, set()).add(key)
    for r, g in placed:
        if g is None and not r.hashes and r.root:
            # The distribution it belongs to: the same security's broker
            # row on its record date or within a week of its pay date.
            near = {gx or "-" for x, gx in placed
                    if x.hashes and x.root == r.root
                    and x.action in ("DIVIDEND", "ADJUST")
                    and ((r.record and x.tax_date == r.record)
                         or _days(x.pay_date, r.pay_date) <= MATCH_DAYS)}
            if len(near) == 1:
                g = next(iter(near))
                if g == "-":
                    uncovered.append(r)
                    continue
                groups[g]["rows"].append(r)
                continue
        if g is None and not r.hashes:
            where_held = held.get(r.root, set()) if r.root else set()
            if len(where_held) == 1:
                g = next(iter(where_held))
                g = None if g == "-" else g
                if g is None:
                    uncovered.append(r)
                    continue
            elif len(slip_roots.get(r.root, ())) == 1:
                g = next(iter(slip_roots[r.root]))
            elif r.category == "roc" and len(_roc_match(r, groups)) == 1:
                # A hand-entered return of capital (a T3's box 42) goes
                # with the one slip of its fund showing that amount.
                g = _roc_match(r, groups)[0]
            elif not where_held and len(groups) == 1 and not any(
                    x.hashes and gx is None for x, gx in placed):
                g = next(iter(groups))
            elif unscoped:
                g = "*"
            else:
                unattributed.append(r)
                continue
        if g is None:
            g = "*" if unscoped else None
        if g is None:
            uncovered.append(r)
        else:
            groups[g]["rows"].append(r)
    if unattributed:
        inc = _income_by_source([r for r in unattributed
                                 if r.tax_date.startswith(ystr)])
        for src, e in sorted(inc.items()):
            notes.append(f"{acct}: {_fmt_amounts(e['amounts'])} from {src} "
                         f"is not tied to one broker account (its "
                         f"securities are held at several) — compared "
                         f"with no slip")
    if uncovered:
        inc = _income_by_source([r for r in uncovered
                                 if r.tax_date.startswith(ystr)])
        if inc:
            total = _sum_amounts(inc)
            coverage_no_slip.append({"account": acct, "sources": sorted(inc),
                                     "income": {k: M.shown(v, 2) for k, v
                                                in total.items()},
                                     "small_interest_only": False})
            _issue(issues, acct, "no-slip",
                   f"{acct}: income from {', '.join(sorted(inc))} "
                   f"({_fmt_amounts(total)}) is on no slip — every slip of "
                   f"the account names another broker account")
    out_groups = []
    for key in sorted(groups):
        g = groups[key]
        g["acct_rows"] = a_rows
        g["sales"] = sales or {}
        out_groups.append(_audit_group(acct, key, g, year, tol, rate, issues,
                                       sugg_cgd, sugg_tt, notes,
                                       slips_no_books))
    st = ("differences" if any(i["account"] == acct for i in issues)
          else "ok")
    return {"account": acct, "groups": out_groups, "status": st}


def _roc_match(r: BookRow, groups: Dict[str, Dict[str, Any]]) -> List[str]:
    """The groups whose slips give the row's fund this return of capital
    (a T3's box 42, or an IB report's T3 component)."""
    out = []
    for key, g in groups.items():
        for sl in g["slips"]:
            amts = []
            if sl.type == "T3" and sl.security == r.root:
                amts.append(sl.amounts.get("roc", 0.0))
            for p in sl.payments:
                if _proot(p) == r.root:
                    amts.append(p.amount("roc", base=True))
            if any(a and abs(a - r.cad) <= 0.01 for a in amts):
                out.append(key)
                break
    return out


def _income_by_source(rows: List[BookRow]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        src = r.source or "(corporate action: no export row)"
        e = out.setdefault(src, {"amounts": {}})
        e["amounts"][r.category] = e["amounts"].get(r.category, 0.0) + r.cad
    return {k: v for k, v in out.items()
            if any(abs(x) > 0.005 for x in v["amounts"].values())}


def _sum_amounts(inc: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
    t: Dict[str, float] = {}
    for v in inc.values():
        for k, x in v["amounts"].items():
            t[k] = t.get(k, 0.0) + x
    return t


def _fmt_amounts(d: Dict[str, float]) -> str:
    from taxjson.lib.report_fmt import fmt_money
    return ", ".join(f"{CAT_WORDS.get(k, k)} {fmt_money(v)} CAD"
                     for k, v in sorted(d.items(), key=lambda kv:
                                        CATEGORIES.index(kv[0])
                                        if kv[0] in CATEGORIES else 99)
                     if abs(v) > 0.005)


def _audit_group(acct, key, g, year, tol, rate, issues, sugg_cgd, sugg_tt,
                 notes, slips_no_books) -> Dict[str, Any]:
    from taxjson.lib.report_fmt import fmt_money
    ystr = str(year)
    slips: List[Slip] = g["slips"]
    rows: List[BookRow] = g["rows"]
    in_year = [r for r in rows if r.tax_date.startswith(ystr)]
    where = acct + (f" ({g['masked']})" if g["masked"] else "")
    if not in_year:
        for s in slips:
            slips_no_books.append({"account": acct, "slip": s.label(),
                                   "where": s.where})
        _issue(issues, acct, "no-books",
               f"{where}: {len(slips)} slip(s) and no income in the books "
               f"for {year} — an export missing from inputs/{acct}/?")
    foreign_curs = sorted({s.currency for s in slips} - {"CAD"})
    # Per-security T3 split (and every per-security slip figure).
    splits: Dict[str, Dict[str, float]] = {}
    for s in slips:
        if s.type == "T3" and s.security:
            sp = splits.setdefault(s.security, {})
            for c in SPLIT_CATS:
                if s.amounts.get(c):
                    sp[c] = sp.get(c, 0.0) + s.amounts[c]
    buckets: List[Dict[str, Any]] = []
    for bucket in ["CAD"] + foreign_curs:
        b_slips = [s for s in slips if s.currency == bucket]
        b_rows = [r for r in in_year
                  if (r.currency == bucket if bucket != "CAD"
                      else r.currency not in foreign_curs)]
        if not b_slips:
            tot = sum(r.cad for r in b_rows)
            if abs(tot) >= 0.005:
                _issue(issues, acct, "no-slip",
                       f"{where}: {bucket} income in the books "
                       f"({fmt_money(tot)} CAD) and no {bucket} slip")
            continue
        books: Dict[str, Money] = {c: Money() for c in CATEGORIES}
        per_root: Dict[str, Dict[str, Money]] = {}
        for r in b_rows:
            m = _row_money(r, bucket, rate)
            cat = r.category
            if r.cg_part:
                cg = _row_money(r, bucket, rate, r.cg_part)
                books["cg_div"].add(cg)
                per_root.setdefault(r.root, {}).setdefault(
                    "cg_div", Money()).add(cg)
                books[cat].add(m)
                books[cat].add(cg, -1.0)
                rest = Money()
                rest.add(m)
                rest.add(cg, -1.0)
                per_root.setdefault(r.root, {}).setdefault(
                    cat, Money()).add(rest)
            else:
                books[cat].add(m)
                per_root.setdefault(r.root, {}).setdefault(
                    cat, Money()).add(m)
        # A T3 splits a trust's distribution the books carry as one
        # dividend: take the books' income of that security in the
        # T3's proportions (CA-SLIP-01).
        split_notes = []
        for sec, sp in sorted(splits.items()):
            tot = sum(sp.values())
            pr = per_root.get(sec) or {}
            sec_rows = [r for r in b_rows if r.root == sec]
            # A T3 naming one listing splits that listing's rows, when the
            # books hold it: SYN.US's foreign dividends are no part of
            # SYN.TO's trust distribution (backlog TJ-1216).
            lst = {sl.listing for sl in slips
                   if sl.type == "T3" and sl.security == sec}
            if len(lst) == 1 and "" not in lst:
                sfx = next(iter(lst))
                if any(r.root == sec and _same_market(r.symbol, sfx)
                       for r in in_year):
                    sec_rows = [r for r in sec_rows
                                if _same_market(r.symbol, sfx)]
                    pr = {}
                    for r in sec_rows:
                        if r.category not in ("ca_div", "foreign"):
                            continue
                        got = pr.setdefault(r.category, Money())
                        got.add(_row_money(r, bucket, rate))
                        if r.cg_part:
                            got.add(_row_money(r, bucket, rate, r.cg_part),
                                    -1.0)
            base = Money()
            for c in ("ca_div", "foreign"):
                if c in pr:
                    base.add(pr[c])
            if tot <= 0 or abs(base.amt) < 0.005:
                continue
            # The books carry a trust's distribution as the cash paid:
            # net of the foreign tax the trust withheld (T3 box 34) when
            # no TAX row holds it, and with the T3's return of capital
            # inside it when no ADJUST row books that. The T3's income
            # boxes are gross: split the cash grossed up by box 34, and
            # leave the return of capital to the ROC line.
            s_roc = sum(sl.amounts.get("roc", 0.0) for sl in b_slips
                        if sl.type == "T3" and sl.security == sec)
            s_tax = sum(sl.amounts.get("foreign_tax", 0.0) for sl in b_slips
                        if sl.type == "T3" and sl.security == sec)
            b_roc = sum(_row_money(r, bucket, rate).amt for r in sec_rows
                        if r.category == "roc")
            b_tax = sum(_row_money(r, bucket, rate).amt for r in sec_rows
                        if r.category == "foreign_tax")
            missing = max(0.0, s_roc - b_roc)
            gross_up = max(0.0, s_tax - b_tax)
            k = 1.0
            implied_tax = 0.0
            for gu in ([gross_up, 0.0] if gross_up else [0.0]):
                if base.amt and any(
                        abs(base.amt + gu - (tot + m))
                        <= max(tol, 0.005 * (tot + m))
                        for m in {0.0, missing, s_roc}):
                    k = tot / base.amt
                    implied_tax = gu
                    break
            if implied_tax:
                part = Money(amt=implied_tax, alt=implied_tax)
                books["foreign_tax"].add(part)
                notes.append(f"{where}: {sec}'s distributions are booked "
                             f"net of the {fmt_money(implied_tax)} {bucket} "
                             f"of foreign tax the trust withheld (T3 box "
                             f"34): counted here as withheld; claim it "
                             f"from the T3")
            for c in ("ca_div", "foreign"):
                if c in pr:
                    books[c].add(pr[c], -1.0)
                    pr[c] = Money()
            for c, v in sp.items():
                part = Money()
                part.add(base, k * v / tot)
                books[c].add(part)
                pr.setdefault(c, Money()).add(part)
            split_notes.append(sec)
        lines = []
        # The tolerance is CAD: a slip in another currency is compared
        # in that currency, with the tolerance's worth in it (backlog
        # TJ-1001).
        b_tol = _tol_in(tol, bucket, rate, b_rows)
        b_min = _tol_in(INTEREST_SLIP_MIN, bucket, rate, b_rows)
        for c in CATEGORIES:
            slip_amt = sum(s.amounts.get(c, 0.0) for s in b_slips)
            bm = books[c]
            if all(s.covers is not None and c not in s.covers
                   for s in b_slips):
                if abs(bm.amt) >= 0.005:
                    notes.append(
                        f"{where}: {CAT_WORDS[c]} in the books "
                        f"{fmt_money(bm.amt)} {bucket} — IB's dividends "
                        f"report has none; type the T5's box 13 into "
                        f"inputs/slips/{SLIPS_FILE} (type = \"T5\", the "
                        f"IB account as broker_account, boxes = {{ 13 = "
                        f"... }}) to compare it")
                continue
            if abs(slip_amt) < 0.005 and abs(bm.amt) < 0.005:
                continue
            diff = M.shown(bm.amt - slip_amt, 2) + 0.0
            allowed = b_tol + FX_BAND * abs(bm.fx)
            closest = None
            if bucket == "CAD" and abs(bm.fx) >= 0.005 and bm.alt_ok:
                closest = ("daily" if abs(bm.amt - slip_amt)
                           <= abs(bm.alt - slip_amt) else "annual")
            line = {"category": c, "label": CAT_LABEL[c],
                    "boxes": CAT_BOXES[c], "slip": M.shown(slip_amt, 2),
                    "books": M.shown(bm.amt, 2), "diff": M.shown(diff, 2),
                    "tolerance": M.shown(allowed, 2),
                    "converted": M.shown(bm.fx, 2),
                    "books_annual_average": (M.shown(bm.alt, 2)
                                             if bm.alt_ok and abs(bm.fx)
                                             >= 0.005 else None),
                    "closest": closest}
            if bucket != "CAD":
                r_ = rate.get(bucket)
                cad_daily = sum(_row_money(r, "CAD", rate).amt
                                for r in b_rows if r.category == c)
                line["books_cad_daily"] = M.shown(cad_daily, 2)
                line["slip_cad_annual_average"] = (M.shown(slip_amt * r_, 2)
                                                   if r_ else None)
            ok = abs(diff) <= allowed + 1e-9
            # No T5 is issued when the payer paid under 50 in all: not
            # when its T5 shows other income, nor when its other income
            # in the books (a trust's T3 aside) brings it to 50 (backlog
            # TJ-0996).
            if (not ok and c == "interest" and abs(slip_amt) < 0.005
                    and 0 < bm.amt < b_min
                    and not _payer_issues_t5(b_slips, b_rows, bucket,
                                             rate, bm.amt, b_min)):
                ok = True
                line["note"] = (f"under {M.shown(INTEREST_SLIP_MIN, 0):.0f} of "
                                f"interest: no T5 is issued")
            line["status"] = ("under-50" if line.get("note")
                              else "ok" if ok else "differs")
            if not ok:
                _issue(issues, acct, "differs",
                       f"{where} {bucket}: {CAT_WORDS[c]} "
                       f"({CAT_BOXES[c]}) slip {fmt_money(slip_amt)}, "
                       f"books {fmt_money(bm.amt)} ({M.shown(diff, 2):+,.2f})")
            lines.append(line)
            if c == "cg_div" and not ok and slip_amt > bm.amt and not any(
                    ln.category == "cg_div" for sl in b_slips
                    for ln in sl.lines) and not any(
                    sl.source == "ib" for sl in b_slips):
                notes.append(
                    f"{where}: box 18 capital-gains dividends on the slip "
                    f"({fmt_money(slip_amt)} {bucket}) are "
                    f"{fmt_money(slip_amt - bm.amt)} more than "
                    f"[[capital_gains_dividends]] names — name the "
                    f"split-share or fund corporations they came from "
                    f"(the broker's per-security summary lists them), or "
                    f"type them as [[slip.line]] box 18 lines for the "
                    f"exact tables")
        buckets.append({"currency": bucket,
                        "slips": [s.short_label() for s in b_slips],
                        "lines": lines, "split_by_t3": split_notes})
    payments = _match_payments(acct, where, slips, rows, year, issues)
    securities = _securities(acct, where, slips, rows, year, tol,
                             sugg_cgd, sugg_tt, notes,
                             g.get("acct_rows") or rows,
                             sales=g.get("sales"))
    # A fund's return of capital on its slip against the books' ADJUST
    # rows of that fund: when the total agrees (another fund's error
    # offsets it), the difference was only a note and the audit "ok" —
    # a finding (backlog TJ-0806). When the total differs, that
    # finding stands for it.
    if not any(ln["category"] == "roc" and ln["status"] == "differs"
               for b in buckets for ln in b["lines"]):
        t3_funds = {s.security for s in slips
                    if s.type == "T3" and s.security}
        for rec in securities:
            s_roc = rec["slip"].get("roc", 0.0)
            b_roc = rec["books"].get("roc", 0.0)
            if abs(b_roc - s_roc) <= _tol_in(
                    tol, rec["currency"], rate, rows) or not (
                    "roc" in rec["slip"] or _root(rec["symbol"]) in t3_funds):
                continue
            rec["roc_status"] = "differs"
            _issue(issues, acct, "security-differs",
                   f"{where}: {rec['symbol']} return of capital (T3 42) "
                   f"slip {fmt_money(s_roc)}, books {fmt_money(b_roc)} "
                   f"{rec['currency']} ({M.shown(b_roc - s_roc, 2):+,.2f}) — the "
                   f"account's total agrees, so another fund's ADJUST "
                   f"rows offset it: check them (`tjs roc-sum`)")
    record_year = [{"symbol": r.symbol, "paid": r.pay_date,
                    "counted_in": r.tax_date[:4]}
                   for r in rows
                   if r.category in ("ca_div", "foreign") and r.pay_date
                   and r.tax_date and r.pay_date[:4] != r.tax_date[:4]
                   and (r.pay_date.startswith(ystr)
                        or r.tax_date.startswith(ystr))]
    slip_interest = sum(s.amounts.get("interest", 0.0) for s in slips)
    if slip_interest and not any(r.category == "interest" for r in rows):
        notes.append(f"{where}: the slips show interest (T5 box 13 "
                     f"{fmt_money(slip_interest)}) and the books have no "
                     f"INTEREST rows (the export has none): line 12100 "
                     f"takes it from the slip — taxjson leaves interest "
                     f"out of its figures (CA-RPT-06)")
    return {"key": "*" if key == "*" else g["masked"], "account": acct,
            "broker_account": g["masked"] or None,
            "slips": [{"label": s.label(), "where": s.where,
                       "type": s.type, "currency": s.currency,
                       "source": s.source,
                       "boxes": {k: M.shown(v, 2) for k, v in
                                 sorted(s.boxes.items(),
                                        key=lambda kv: int(kv[0]))}
                       if s.source == "typed" else
                       {c: M.shown(v, 2) for c, v in s.amounts.items()}}
                      for s in slips],
            "buckets": buckets, "payments": payments,
            "securities": securities, "record_year": record_year}


def _pair_in_order(a: List[str], b: List[str]) -> List[Tuple[int, int]]:
    """Index pairs (i, j) of two date-sorted lists, each date used once,
    within MATCH_DAYS: the most pairs, then the fewest days apart in all.
    An order-preserving pairing loses nothing: two crossed pairs within
    the window uncross into two pairs within it."""
    n, m = len(a), len(b)
    # best[i][j]: (pairs, -days) over a[i:] and b[j:]
    best = [[(0, 0)] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            c = max(best[i + 1][j], best[i][j + 1])
            d = _days(a[i], b[j])
            if d <= MATCH_DAYS:
                n1, nd = best[i + 1][j + 1]
                c = max(c, (n1 + 1, nd - d))
            best[i][j] = c
    out: List[Tuple[int, int]] = []
    i = j = 0
    while i < n and j < m:
        d = _days(a[i], b[j])
        n1, nd = best[i + 1][j + 1]
        if d <= MATCH_DAYS and best[i][j] == (n1 + 1, nd - d):
            out.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def _match_payments(acct, where, slips, rows, year, issues
                    ) -> Dict[str, List[Dict[str, Any]]]:
    """IB's payments (and dated slip lines) against the books' rows of
    the same security, kind, currency and date (within MATCH_DAYS). A
    payment whose only book row within reach is in another currency is
    a currency mismatch, neither a match nor two missing payments."""
    ystr = str(year)
    out = {"missing_from_books": [], "missing_from_slip": [],
           "amount_differs": [], "currency_differs": [], "other_year": [],
           "matched": 0}
    pays = [p for s in slips if s.source == "ib" for p in s.payments]
    if not pays:
        return out
    # The report's payments of one security, kind and currency paid on
    # one day (a regular and a special dividend, two ex-dates) are one
    # payment, as the books' rows of that day are below: matched apart,
    # one was compared with both rows and the other "missing" (backlog
    # TJ-0804).
    from taxjson.lib.ib_dividends import Payment
    same_day: Dict[Tuple[str, bool, str, str], List[Any]] = {}
    for p in pays:
        same_day.setdefault((_proot(p), p.pil, p.currency, p.pay_date),
                            []).append(p)
    count: Dict[int, int] = {}
    pays = []
    for ps in same_day.values():
        p = ps[0]
        if len(ps) > 1:
            p = Payment(symbol=p.symbol, country=p.country,
                        currency=p.currency, pay_date=p.pay_date,
                        ex_date=p.ex_date, pil=p.pil,
                        shares=sum(q.shares for q in ps),
                        components=[c for q in ps for c in q.components],
                        book_root=p.book_root)
        count[id(p)] = len(ps)
        pays.append(p)
    # Book payments: one per (root, kind, currency, pay date) — a
    # reversal and its repost on one day are one payment.
    bgroups: Dict[Tuple[str, bool, str, str], List[BookRow]] = {}
    for r in rows:
        if r.action in ("DIVIDEND", "DIVIDEND_IN_LIEU"):
            bgroups.setdefault((r.root, r.pil, r.currency, r.pay_date),
                               []).append(r)
    # Each payment's book group, paired per security, kind and currency
    # in date order: nearest-first per payment left a weekly payer's
    # second payment with nothing in reach when the dates drift 4+ days,
    # though an in-order pairing matched both (finding 99).
    paired: Dict[int, Tuple[str, bool, str, str]] = {}
    by_kind: Dict[Tuple[str, bool, str], List[Any]] = {}
    for p in pays:
        by_kind.setdefault((_proot(p), p.pil, p.currency),
                           []).append(p)
    for (rt, pil, cur), ps in by_kind.items():
        ps.sort(key=lambda p: (p.pay_date, p.symbol))
        ks = sorted(k for k in bgroups if k[:3] == (rt, pil, cur))
        for i, j in _pair_in_order([p.pay_date for p in ps],
                                   [k[3] for k in ks]):
            paired[id(ps[i])] = ks[j]
    # The payments left against the book payments left in another
    # currency (same security and kind): a currency mismatch.
    taken = set(paired.values())
    crossed: Dict[int, Tuple[str, bool, str, str]] = {}
    for (rt, pil, cur), ps in sorted(by_kind.items()):
        left = [p for p in ps if id(p) not in paired
                and abs(p.gross) >= 0.005]
        ks = sorted(k for k in bgroups if k[:2] == (rt, pil)
                    and k[2] != cur and k not in taken)
        for i, j in _pair_in_order([p.pay_date for p in left],
                                   [k[3] for k in ks]):
            crossed[id(left[i])] = ks[j]
            taken.add(ks[j])
    used = set()
    for p in sorted(pays, key=lambda p: (p.pay_date, p.symbol)):
        k = paired.get(id(p))
        x = crossed.get(id(p))
        if x is not None:
            grp = bgroups[x]
            used.add(x)
            book_amt = sum(r.native for r in grp)
            out["currency_differs"].append({
                "symbol": p.symbol, "date": p.pay_date,
                "currency": p.currency, "slip": M.shown(p.gross, 2),
                "books": M.shown(book_amt, 2), "books_currency": x[2],
                "books_date": x[3], "books_symbol": grp[0].symbol})
            _issue(issues, acct, "currency-differs",
                   f"{where}: {p.symbol} {p.pay_date} IB's report: "
                   f"{M.shown(p.gross, 2):,.2f} {p.currency}; books: {M.shown(book_amt, 2):,.2f} "
                   f"{x[2]} on {x[3]} ({grp[0].symbol}) — a currency "
                   f"mismatch: check the currency of the books' row")
            continue
        if k is None:
            if abs(p.gross) < 0.005:
                continue        # a withholding adjustment, no payment
            if p.pay_date.startswith(ystr) or not p.pay_date:
                out["missing_from_books"].append({
                    "symbol": p.symbol, "date": p.pay_date,
                    "currency": p.currency, "amount": M.shown(p.gross, 2),
                    "pil": p.pil})
                _issue(issues, acct, "missing-from-books",
                       f"{where}: {p.symbol} {p.pay_date} "
                       f"{'payment in lieu' if p.pil else 'dividend'} "
                       f"{M.shown(p.gross, 2):,.2f} {p.currency} is on IB's report and "
                       f"not in the books")
            else:
                out["other_year"].append({
                    "symbol": p.symbol, "date": p.pay_date,
                    "currency": p.currency, "amount": M.shown(p.gross, 2),
                    "note": f"paid in {p.pay_date[:4]}; IB's {year} report "
                            f"includes it"})
            continue
        grp = bgroups[k]
        used.add(k)
        out["matched"] += count.get(id(p), 1)
        book_amt = sum(r.native for r in grp)
        # The books may hold the payment without its return of capital
        # (a DIVIDEND line taking it back out, a suggestion applied).
        roc = sum(c.gross for c in p.components
                  if _IB_CAT.get(c.category or "") == "roc")
        if all(abs(book_amt - want) > 0.01 + 0.0005 * abs(p.gross)
               for want in ((p.gross, p.gross - roc) if roc
                            else (p.gross,))):
            out["amount_differs"].append({
                "symbol": p.symbol, "date": p.pay_date,
                "currency": p.currency, "slip": M.shown(p.gross, 2),
                "books": M.shown(book_amt, 2),
                "diff": M.shown(book_amt - p.gross, 2)})
            _issue(issues, acct, "amount-differs",
                   f"{where}: {p.symbol} {p.pay_date} IB's report "
                   f"{M.shown(p.gross, 2):,.2f}, books {M.shown(book_amt, 2):,.2f} {p.currency}")
        tds = {r.tax_date[:4] for r in grp}
        if p.pay_date.startswith(ystr) and ystr not in tds:
            out["other_year"].append({
                "symbol": p.symbol, "date": p.pay_date,
                "currency": p.currency, "amount": M.shown(p.gross, 2),
                "note": f"the books count it in {', '.join(sorted(tds))} "
                        f"(record date, CA-INC-DATE-TRUST)"})
    for k, grp in sorted(bgroups.items()):
        if k in used:
            continue
        r0 = grp[0]
        if not any(r.tax_date.startswith(ystr) for r in grp):
            continue
        amt = sum(r.native for r in grp)
        if abs(amt) < 0.005:
            continue
        out["missing_from_slip"].append({
            "symbol": r0.symbol, "date": r0.pay_date,
            "currency": r0.currency, "amount": M.shown(amt, 2),
            "pil": r0.pil})
        _issue(issues, acct, "missing-from-slip",
               f"{where}: {r0.symbol} {r0.pay_date} "
               f"{'payment in lieu' if r0.pil else 'dividend'} "
               f"{M.shown(amt, 2):,.2f} {r0.currency} is in the books and not on IB's "
               f"report")
    return out


def _securities(acct, where, slips, rows, year, tol, sugg_cgd, sugg_tt,
                notes, acct_rows=(), sales=None) -> List[Dict[str, Any]]:
    """Per-security figures where the slips have them: box 18 against
    [[capital_gains_dividends]], ROC against the books' ADJUST rows,
    and a T3's split. Suggestions are the lines that bring the books to
    the slip."""
    from taxjson.lib.markets import suffix_country
    from taxjson.lib.report_fmt import fmt_money
    ystr = str(year)
    in_year = [r for r in rows if r.tax_date.startswith(ystr)]
    # Per (security root, currency): a slip's CAD and USD amounts of one
    # security are two comparisons, never one sum in the last currency.
    sec_slip: Dict[Tuple[str, str], Dict[str, float]] = {}
    dated_cg: Dict[Tuple[str, str], List[Tuple[Any, float]]] = {}
    dated_roc: Dict[Tuple[str, str], List[Tuple[Any, float]]] = {}
    # A typed slip's dated box-42 lines: (date, amount, symbol).
    typed_roc: Dict[Tuple[str, str], List[Tuple[str, float, str]]] = {}
    # A security a slip names with neither box 18 nor ROC: one row
    # (in CAD) when no slip gives it an amount.
    bare: set = set()
    # A fund with its own T3 slip (typed, or --import-cra): its return of
    # capital is that slip's box 42, not IB's report's again.
    t3_typed = {s.security for s in slips
                if s.type == "T3" and s.source != "ib" and s.security}
    # The listing suffixes the slips giving a security's box 18 or ROC
    # name it by ("" for none): one suffix keeps another market's
    # listing of the same root out (SYN.TO's slip is not SYN.US's
    # dividend: backlog TJ-1016).
    listings: Dict[Tuple[str, str], set] = {}
    cg_listed: Dict[Tuple[str, str], Dict[str, float]] = {}
    roc_by_listing: Dict[Tuple[str, str], Dict[str, float]] = {}
    for s in slips:
        if s.source == "ib":
            if s.type != "T5":
                continue
            for p in s.payments:
                rt = _proot(p)
                for c in p.components:
                    cat = _IB_CAT.get(c.category or "")
                    if cat == "roc" and rt in t3_typed:
                        continue
                    # Only this year's slip, as ib_slips: a prior year's
                    # payment in the report (a December distribution
                    # paid in January is last year's T3) is neither this
                    # year's figure nor a line to add to this year's
                    # books (backlog TJ-1049, TJ-1124).
                    if slip_year(p, c) != ystr:
                        continue
                    if cat in ("cg_div", "roc"):
                        k = (rt, p.currency)
                        listings.setdefault(k, set()).add("")
                        d = sec_slip.setdefault(k, {})
                        d[cat] = d.get(cat, 0.0) + c.gross
                        (dated_cg if cat == "cg_div" else dated_roc
                         ).setdefault(k, []).append((p, c.gross))
            continue
        # A slip's [[slip.line]]s are the detail of its boxes: a fund's
        # T3 (`security`) with a box-42 line of that fund counts its
        # return of capital once — the box, or the lines when they add
        # up to more (said) — never the box and the line again
        # (backlog TJ-0791).
        per: Dict[Tuple[str, str], float] = {}
        for ln in s.lines:
            if ln.category in ("cg_div", "roc"):
                k = (ln.root, ln.category)
                per[k] = per.get(k, 0.0) + ln.amount
            if ln.category == "roc" and ln.date:
                # Its date places the return of capital before or after
                # a sale (backlog TJ-0792).
                typed_roc.setdefault((ln.root, s.currency), []).append(
                    (ln.date, ln.amount, ln.symbol))
        if s.security:
            bare.add(s.security)
            for c in ("cg_div", "roc"):
                box = s.amounts.get(c, 0.0) if not s.lines_only else 0.0
                if not box:
                    continue
                lt = per.get((s.security, c), 0.0)
                if lt - box > 0.005:
                    notes.append(f"{where}: {s.where}: the [[slip.line]]s "
                                 f"of {s.security} add up to "
                                 f"{fmt_money(lt)} of {CAT_WORDS[c]}, the "
                                 f"slip's box to {fmt_money(box)} — check "
                                 f"the lines")
                per[(s.security, c)] = max(box, lt)
                listings.setdefault((s.security, s.currency), set()).add(
                    s.listing)
        for ln in s.lines:
            if ln.category in ("cg_div", "roc"):
                listings.setdefault((ln.root, s.currency), set()).add(
                    _listing(ln.symbol) or (
                        s.listing if ln.root == s.security else ""))
        for (rt, c), v in per.items():
            d = sec_slip.setdefault((rt, s.currency), {})
            d[c] = d.get(c, 0.0) + v
            # This slip's box 18 or return of capital by the one listing it
            # names ("" for no one listing): each listing's slip drafts its
            # own lines (backlog TJ-1215, TJ-1276).
            own = {_listing(ln.symbol) or (
                s.listing if ln.root == s.security else "")
                for ln in s.lines if ln.root == rt and ln.category == c}
            if rt == s.security and not s.lines_only and s.amounts.get(c):
                own.add(s.listing)
            one = next(iter(own)) if len(own) == 1 else ""
            by = (cg_listed if c == "cg_div" else roc_by_listing).setdefault(
                (rt, s.currency), {})
            by[one] = by.get(one, 0.0) + v
    for rt in bare - {k[0] for k in sec_slip}:
        sec_slip[(rt, "CAD")] = {}
    out = []
    for rt, cur in sorted(sec_slip):
        sl = sec_slip[(rt, cur)]
        rrows = [r for r in in_year if r.root == rt]
        lst = listings.get((rt, cur)) or set()
        if len(lst) == 1 and "" not in lst:
            sfx = next(iter(lst))
            rrows = [r for r in rrows if _same_market(r.symbol, sfx)] \
                or rrows
        crows = [r for r in rrows if r.currency == cur]
        sym = next((r.symbol for rs in (crows, rrows) for r in rs
                    if r.category in ("ca_div", "foreign")), "") \
            or next((r.symbol for r in crows + rrows), "") or rt
        bk_cg = sum(r.cg_part for r in crows)
        bk_roc = sum(r.native for r in crows if r.category == "roc")
        rec = {"symbol": sym, "currency": cur,
               "slip": {k: M.shown(v, 2) for k, v in sl.items()},
               "books": {"cg_div": M.shown(bk_cg, 2),
                         "roc": M.shown(bk_roc, 2)}}
        out.append(rec)
        # Box 18: with slips of two markets' listings, each listing's own
        # against its own rows.
        by_listing = cg_listed.get((rt, cur)) or {}
        cg_parts = [(sym, sl.get("cg_div", 0.0), bk_cg, rrows)]
        if (len(lst) > 1 and "" not in lst and by_listing
                and "" not in by_listing
                and len({suffix_country(x) or x for x in lst}) > 1):
            cg_parts = []
            for sfx, amt in sorted(by_listing.items()):
                same = [r for r in rrows if _same_market(r.symbol, sfx)]
                same = [r for r in same if _listing(r.symbol) == sfx] or same
                # Two listings' slips that meet one row (a row of no listing,
                # one exchange's of two) are one draft: one entry per symbol
                # and year (backlog TJ-1306).
                lsym = next((r.symbol for r in same
                             if r.category in ("ca_div", "foreign")),
                            "") or f"{rt}.{sfx}"
                # An entry of a bare root also takes that root's Canadian
                # listing, so `tjs run` refuses it beside the listing's own
                # entry: one draft too (backlog TJ-1335).
                twin = next((i for i, p in enumerate(cg_parts)
                             if any(r is q for r in same for q in p[3])
                             or _entry_covers(lsym, p[0])
                             or _entry_covers(p[0], lsym)), None)
                if twin is not None:
                    p_sym, p_amt, _b, p_rows = cg_parts[twin]
                    same = p_rows + [r for r in same
                                     if not any(r is q for q in p_rows)]
                    if _entry_covers(lsym, p_sym):
                        p_sym = lsym
                    # _suggest_cgd names its first row: the bare one.
                    same.sort(key=lambda r: r.symbol != p_sym)
                    cg_parts[twin] = (p_sym, p_amt + amt,
                                      sum(r.cg_part for r in same
                                          if r.currency == cur), same)
                    continue
                cg_parts.append((lsym, amt, sum(r.cg_part for r in same
                                                if r.currency == cur), same))
        for p_sym, s_cg, b_cg, p_rows in cg_parts:
            if s_cg - b_cg > max(0.005, min(tol, 0.01 * s_cg) if s_cg else 0):
                _suggest_cgd(acct, rt, p_sym, cur, s_cg, b_cg, p_rows,
                             dated_cg.get((rt, cur)), year, sugg_cgd, notes,
                             where)
            elif b_cg - s_cg > tol:
                notes.append(f"{where}: [[capital_gains_dividends]] names "
                             f"{fmt_money(b_cg)} {cur} of {p_sym} and the slip "
                             f"{fmt_money(s_cg)} — check the entry's amount")
        # ROC: as box 18, each listing's slip against its own rows when
        # the books hold rows of each: merged, one T3's return of capital
        # landed on the other listing (backlog TJ-1276). Dated lines stay
        # with their whole-root path.
        roc_listed = roc_by_listing.get((rt, cur)) or {}
        roc_parts = [(sym, sl.get("roc", 0.0), bk_roc, rrows, slips)]
        if (len(lst) > 1 and "" not in lst and roc_listed
                and "" not in roc_listed
                and not typed_roc.get((rt, cur))
                and len({suffix_country(x) or x for x in lst}) > 1):
            split: List[List[Any]] = []
            for sfx, amt in sorted(roc_listed.items()):
                same = [r for r in rrows if _same_market(r.symbol, sfx)]
                same = [r for r in same if _listing(r.symbol) == sfx] or same
                twin = next((e for e in split if any(
                    r is q for r in same for q in e[3])), None)
                if twin is not None:
                    twin[1] += amt
                    twin[3] += [r for r in same
                                if not any(r is q for q in twin[3])]
                    twin[4].add(sfx)
                    continue
                split.append([next((r.symbol for r in same if r.category
                                    in ("ca_div", "foreign")), ""), amt, 0.0,
                              same, {sfx}])
            if all(e[0] for e in split):
                roc_parts = [
                    (e[0], e[1], sum(r.native for r in e[3]
                                     if r.currency == cur
                                     and r.category == "roc"), e[3],
                     [x for x in slips if x.security != rt
                      or x.listing in e[4]])
                    for e in split]
        for r_sym, s_roc, b_roc, r_rows, r_slips in roc_parts:
            if s_roc - b_roc > max(0.005, 0.0):
                _suggest_roc(acct, rt, r_sym, cur, s_roc - b_roc, r_rows,
                             dated_roc.get((rt, cur)), year, sugg_tt, notes,
                             where, r_slips, acct_rows,
                             sales=(sales or {}).get(rt, ()),
                             typed_dated=typed_roc.get((rt, cur)),
                             root_rows=rrows)
            elif b_roc - s_roc > tol and s_roc:
                notes.append(f"{where}: the books return {fmt_money(b_roc)} "
                             f"{cur} of {r_sym}'s capital and the slip "
                             f"{fmt_money(s_roc)} — check the ADJUST rows "
                             f"(`tjs roc-sum`)")
    # A T3's split, said once per security.
    for s in slips:
        if s.type == "T3" and s.security and s.source == "typed":
            parts = [f"{CAT_WORDS[c]} {fmt_money(v)}"
                     for c, v in s.amounts.items() if c in SPLIT_CATS
                     and abs(v) > 0.005]
            if len(parts) > 1:
                notes.append(f"{where}: the T3 for {s.security} splits its "
                             f"distribution ({', '.join(parts)}); the books "
                             f"carry it as one dividend — file the T3's "
                             f"boxes (CA-INC-02); taxjson's estimate counts "
                             f"the whole as eligible dividends "
                             f"(CA-EST-TRUST)")
    t3_ib = {}
    for s in slips:
        if s.type == "T3" and s.source == "ib" and not s.detail_only:
            t3_ib[s.security] = s
    for sec, s in sorted(t3_ib.items()):
        parts = [f"{CAT_WORDS[c]} {fmt_money(v)}"
                 for c, v in s.amounts.items() if abs(v) > 0.005]
        notes.append(f"{where}: IB's T3 for {sec}: {', '.join(parts)} "
                     f"{s.currency}; the books carry the distribution as "
                     f"one dividend — file the T3's boxes (CA-INC-02)")
    return out


def _entry_covers(symbol: str, other: str) -> bool:
    """Whether a [[capital_gains_dividends]] entry of `symbol` also takes
    the dividends of `other`, another symbol."""
    from taxjson.lib.cg_dividends import Entry
    return symbol != other and Entry(0, symbol.upper(), "", None
                                     ).matches_symbol(other)


def _suggest_cgd(acct, rt, sym, cur, s_cg, bk_cg, rrows, dated, year,
                 sugg_cgd, notes, where) -> None:
    from taxjson.lib.report_fmt import fmt_money
    divs = [r for r in rrows if r.action == "DIVIDEND"
            and r.currency == cur]
    if dated:
        # One book date's payments against that date's entry, as one total:
        # one at a time, each 20 passed beside an entry of 20 for both, and
        # with no entry the draft repeated one that `tjs run` refuses
        # (backlog TJ-1151).
        by_day: Dict[str, List[Any]] = {}
        for p, amt in dated:
            if p.pil:
                notes.append(f"{where}: {p.symbol} {p.pay_date}: "
                             f"{fmt_money(amt)} {p.currency} of a payment "
                             f"in lieu is a box-18 capital-gains dividend "
                             f"on the slip; [[capital_gains_dividends]] "
                             f"covers dividends only, so the books keep it "
                             f"as income")
                continue
            hit = [r for r in divs if _days(r.pay_date, p.pay_date)
                   <= MATCH_DAYS]
            if not hit:
                continue
            r0 = min(hit, key=lambda r: _days(r.pay_date, p.pay_date))
            by_day.setdefault(r0.pay_date, [0.0, r0])[0] += amt
        for amt, r0 in by_day.values():
            booked = sum(r.cg_part for r in divs if r.pay_date == r0.pay_date)
            if amt - booked <= 0.005:
                continue
            if booked > 0:
                notes.append(f"{where}: change the [[capital_gains_"
                             f"dividends]] entry for {r0.symbol} "
                             f"{r0.pay_date} to amount = {M.shown(amt, 2):.2f}")
                continue
            sugg_cgd.append(_cgd_entry(r0.symbol, f"date = {r0.pay_date}",
                                       amt, acct, r0.pay_date, None))
        return
    if not divs:
        notes.append(f"{where}: the slip shows a box-18 capital-gains "
                     f"dividend of {fmt_money(s_cg)} {cur} for {sym} and "
                     f"the books have no {cur} dividend of it to name")
        return
    if bk_cg > 0:
        notes.append(f"{where}: [[capital_gains_dividends]] names "
                     f"{fmt_money(bk_cg)} {cur} of {sym}; the slip says "
                     f"{fmt_money(s_cg)} — change the entry")
        return
    total = sum(r.native for r in divs)
    if s_cg > total + 0.005:
        notes.append(f"{where}: the slip's box 18 for {sym} "
                     f"({fmt_money(s_cg)} {cur}) is more than its "
                     f"dividends in the books ({fmt_money(total)})")
        return
    sugg_cgd.append(_cgd_entry(divs[0].symbol, f"year = {year}", s_cg, acct,
                               None, year))


def _cgd_entry(symbol, when, amount, acct, date, year) -> Dict[str, Any]:
    toml = (f"[[capital_gains_dividends]]\nsymbol = \"{symbol}\"\n{when}\n"
            f"amount = {M.shown(amount, 2):.2f}\naccount = \"{acct}\"")
    return {"symbol": symbol, "date": date, "year": year,
            "amount": M.shown(amount, 2), "account": acct, "toml": toml}


def _merge_same_day(dated, near, slips, rt, cur, ystr):
    """IB's return-of-capital payments of one fund as _suggest_roc's
    entries, one per pay date and distribution the books date it by:
    (dated, near, parts of each pay date). Two payments paid the same
    day gave two identical lines, one dropped, and a day's rows compared
    with one payment's gross (backlog TJ-1125). An entry's gross is what
    its rows hold: where the books date the day's payments by one record
    date (or none), every payment of the day, also one with no return of
    capital, as _match_payments counts them (TJ-0804)."""
    groups: Dict[Tuple[str, str], List[Any]] = {}
    for (p, amt), r0 in zip(dated, near):
        e = groups.setdefault((p.pay_date, r0.tax_date if r0 else ""),
                              [0.0, r0, []])
        e[0] += amt
        e[2].append(p)
    parts: Dict[str, int] = {}
    for pay, _td in groups:
        parts[pay] = parts.get(pay, 0) + 1
    out_dated, out_near = [], []
    # Pay dates whose payments all resolve to one dividend row are one line
    # too, of their total: two made one text, and one was dropped (backlog
    # TJ-1275).
    on_row: Dict[int, Any] = {}
    for (pay, _td), (amt, r0, ps) in groups.items():
        gross = sum(p.gross for p in ps)
        if parts[pay] == 1:
            gross += sum(
                q.gross for s in slips if s.source == "ib" and s.type == "T5"
                for q in s.payments
                if q.pay_date == pay and _proot(q) == rt and q.currency == cur
                and not q.pil and all(q is not p for p in ps)
                and any(slip_year(q, c) == ystr for c in q.components))
        first = on_row.get(id(r0)) if r0 is not None and parts[pay] == 1 \
            else None
        if first is not None:
            first[0].gross += gross
            out_dated[first[1]] = (first[0], out_dated[first[1]][1] + amt)
            continue
        entry = SimpleNamespace(pay_date=pay, gross=gross)
        if r0 is not None and parts[pay] == 1:
            on_row[id(r0)] = (entry, len(out_dated))
        out_dated.append((entry, amt))
        out_near.append(r0)
    return out_dated, out_near, parts


def _suggest_roc(acct, rt, sym, cur, missing, rrows, dated, year, sugg_tt,
                 notes, where, slips, acct_rows=(), sales=(),
                 typed_dated=None, root_rows=None) -> None:
    from taxjson.lib.report_fmt import fmt_money
    lines = sugg_tt.setdefault(acct, [])
    # Never a line the books already hold (in another broker account's
    # rows, another year by its record date, or not yet counted here):
    # applying it would book the return of capital twice. `root_rows`: the
    # other listing's rows are counted against its own slip.
    counted = {id(x) for x in (rrows if root_rows is None else root_rows)}

    def held_already(action: str, amt: float) -> Optional[BookRow]:
        for r in acct_rows:
            if r.root != rt or r.currency != cur or id(r) in counted:
                continue
            if action == "ADJUST" and r.category == "roc" \
                    and abs(r.native - amt) <= 0.01:
                return r
            if action == "DIVIDEND" and r.action == "DIVIDEND" \
                    and abs(r.native + amt) <= 0.01:
                return r
        return None

    def add(line: str, action: str, amt: float) -> None:
        r = held_already(action, amt)
        if r is not None:
            # Its pay and record dates: a row of a prior year's
            # distribution shows as one.
            rec = f", record date {r.record}" if r.record else ""
            notes.append(f"{where}: {sym}: the books already hold "
                         f"{action} {fmt_money(abs(amt))} {cur} paid "
                         f"{r.pay_date}{rec} ("
                         f"{r.source or 'corporate action: no export row'}"
                         f"), not counted against this slip — check its "
                         f"date (record=) and account rather than adding "
                         f"it again")
        elif line not in lines:
            lines.append(line)
    divs = [r for r in rrows if r.category in ("ca_div", "foreign")
            and r.currency == cur and r.action == "DIVIDEND"]
    def roc_row(r: BookRow) -> str:
        return (f"ADJUST {r.pay_date} {fmt_money(-r.native)} "
                + (f"in {r.source}" if r.source
                   else "(a corporate action: no export row)"))

    if dated:
        # Each payment's dividend row, and the return of capital the
        # books already hold for it (ADJUST type=roc within MATCH_DAYS of
        # the payment, or on its record date; a row counts once, for the
        # nearest payment): only the rest is suggested.
        near: List[Optional[BookRow]] = []
        for p, _amt in dated:
            hit = [r for r in divs if _days(r.pay_date, p.pay_date)
                   <= MATCH_DAYS]
            near.append(min(hit, key=lambda r: (
                _days(r.pay_date, p.pay_date),
                _days(r.tax_date, p.ex_date or r.tax_date)))
                        if hit else None)
        dated, near, day_parts = _merge_same_day(dated, near, slips, rt, cur,
                                                 str(year))
        held: Dict[int, List[BookRow]] = {}
        loose: List[BookRow] = []
        for r in rrows:
            if r.category != "roc" or r.currency != cur:
                continue
            cand = [(_days(r.pay_date, p.pay_date),
                     near[i] is None or near[i].tax_date != r.tax_date, i)
                    for i, (p, _amt) in enumerate(dated)
                    if _days(r.pay_date, p.pay_date) <= MATCH_DAYS
                    or (near[i] is not None
                        and near[i].tax_date != near[i].pay_date
                        and near[i].tax_date in (r.pay_date, r.tax_date))]
            if cand:
                held.setdefault(min(cand)[2], []).append(r)
            else:
                loose.append(r)
        topped = False
        for i, (p, amt) in enumerate(dated):
            r0 = near[i]
            hit = [r for r in divs if _days(r.pay_date, p.pay_date)
                   <= MATCH_DAYS]
            s = r0.symbol if r0 else sym
            d = r0.pay_date if r0 else p.pay_date
            # The distribution's record date when the books date it by
            # that (a Canadian trust's): without it the ADJUST lowered
            # the ACB on the pay date, after a sale between the record
            # date and the payment (backlog TJ-0794,
            # CA-INC-DATE-ROC-TRUST).
            rec = (f" record={r0.tax_date}"
                   if r0 is not None and r0.tax_date != r0.pay_date else "")
            have = held.get(i, [])
            roc_booked = sum(r.native for r in have)
            rest = amt - roc_booked
            if rest > 0.005:
                line = (f"ADJUST {d} 09:30:00 {s} {cur} -{M.shown(rest, 2):.2f} "
                        f"type=roc{rec}")
                add(line, "ADJUST", rest)
                topped = True
                if have:
                    notes.append(
                        f"{where}: {s} {d}: IB's report returns "
                        f"{fmt_money(amt)} {cur} of capital and the books "
                        f"hold {fmt_money(roc_booked)} of it "
                        f"({', '.join(map(roc_row, have))}); "
                        f"the suggested line adds the "
                        f"{fmt_money(rest)} rest — or change the existing "
                        f"line to -{M.shown(amt, 2):.2f} instead of adding it")
            if r0 is not None:
                booked = sum(r.native for r in hit
                             if r.pay_date == r0.pay_date
                             and (day_parts[p.pay_date] == 1
                                  or r.tax_date == r0.tax_date))
                tol = 0.01 + 0.0005 * abs(p.gross)
                if abs(booked - p.gross) <= tol:
                    # The dividend row holds the whole payment, ROC
                    # included: take the ROC back out of income.
                    add(f"DIVIDEND {d} 09:30:00 {s} 0 {cur} 0 -{M.shown(amt, 2):.2f}"
                        + (f"{rec} label=distribution" if rec else ""),
                        "DIVIDEND", amt)
                elif roc_booked > 0.005 and rest > 0.005 and abs(
                        booked - (p.gross - roc_booked)) <= tol:
                    # The booked part is out of income already: the rest.
                    add(f"DIVIDEND {d} 09:30:00 {s} 0 {cur} 0 -{M.shown(rest, 2):.2f}"
                        + (f"{rec} label=distribution" if rec else ""),
                        "DIVIDEND", rest)
        if loose and topped:
            notes.append(
                f"{where}: {sym}: the books' return of capital "
                f"{', '.join(map(roc_row, loose))} "
                f"is on none of the payment dates in IB's report — date "
                f"it on its payment, or remove it when adding the "
                f"suggested lines, or the return of capital is counted "
                f"twice")
        return
    # A typed T3: no date on the slip — the year's last distribution
    # (with its record date when the books date it by that,
    # CA-INC-DATE-TRUST / CA-INC-DATE-ROC-TRUST).
    ystr = str(year)
    yrows = [r for r in divs if r.tax_date.startswith(ystr)]
    lr = max(yrows, key=lambda r: (r.tax_date, r.pay_date)) \
        if yrows else None
    last = lr.pay_date if lr else f"{year}-12-31"
    rec = (f" record={lr.tax_date}" if lr and lr.tax_date != lr.pay_date
           else "")
    s = lr.symbol if lr else sym
    # A dated [[slip.line]] of box 42 (a fund's per-distribution page):
    # its return of capital on its own distribution — the books'
    # dividend paid within MATCH_DAYS of the line's date, or with it as
    # the record date — with that distribution's record date; only what
    # the lines leave undated goes to the fallback below. Before, the
    # date was dropped and the amount spread over the year: an ACB at
    # an intervening sale it should not have had (backlog TJ-0792).
    undated = missing
    if typed_dated:
        taken: set = set()
        added = 0.0
        pending: List[List[Any]] = []
        for dt, amt, lsym in sorted(typed_dated):
            hit = [r for r in divs if _days(r.pay_date, dt) <= MATCH_DAYS
                   or r.tax_date == dt]
            r0 = min(hit, key=lambda r: (min(_days(r.pay_date, dt),
                                             _days(r.tax_date, dt)),
                                         r.pay_date)) if hit else None
            have = [r for r in rrows if r.category == "roc"
                    and r.currency == cur and id(r) not in taken
                    and (_days(r.pay_date, dt) <= MATCH_DAYS
                         or r.tax_date == dt
                         or (r0 is not None and r.tax_date == r0.tax_date))]
            taken.update(id(r) for r in have)
            pending.append([amt - sum(r.native for r in have), dt, r0, lsym])
        # The lines never add up to more than the books lack (`missing`):
        # a return of capital booked on neither line's date (or above its
        # line's amount) already counts toward the slip, so it takes the
        # part of the lines nearest it first. Before, each line was
        # suggested whole and the draft overshot the slip (backlog
        # TJ-1051).
        loose = [r for r in rrows if r.category == "roc"
                 and r.currency == cur and id(r) not in taken]
        over = sum(max(0.0, e[0]) for e in pending) - missing
        for r in sorted(loose, key=lambda x: (x.pay_date, x.tax_date)):
            left = min(over, r.native)
            for e in sorted(pending, key=lambda e: _days(r.pay_date, e[1])):
                take = min(left, max(0.0, e[0]))
                if take > 0.0:
                    e[0] -= take
                    left -= take
                    over -= take
        for e in reversed(pending):
            take = min(over, max(0.0, e[0]))
            if take > 0.0:
                e[0] -= take
                over -= take
        # Lines of one distribution are one ADJUST of their total: two
        # with the same text counted once, and the draft returned half the
        # slip's return of capital (backlog TJ-1253; TJ-1125 for IB's).
        merged: Dict[Tuple[str, str, str], float] = {}
        for rest, dt, r0, lsym in pending:
            if rest <= 0.005:
                continue
            d = r0.pay_date if r0 else dt
            r_ = (f" record={r0.tax_date}"
                  if r0 and r0.tax_date != r0.pay_date else "")
            k = (d, r0.symbol if r0 else lsym, r_)
            merged[k] = merged.get(k, 0.0) + rest
        for (d, s_, r_), rest in merged.items():
            add(f"ADJUST {d} 16:00:00 {s_} {cur} -{M.shown(rest, 2):.2f} type=roc{r_}",
                "ADJUST", rest)
            added += rest
        if loose:
            notes.append(
                f"{where}: {sym}: the books' return of capital "
                f"{', '.join(map(roc_row, loose))} is on none of the dates "
                f"of the slip's box-42 lines — counted toward the slip, so "
                f"the suggested lines add only what the books still lack "
                f"({fmt_money(missing)} {cur}); its date decides the ACB of "
                f"units sold around it: date it on its distribution")
        undated = missing - added
    # Units sold between the year's first distribution and its last: the
    # return of capital's dates decide the ACB of the units sold, and the
    # slip gives none. All of it on the last distribution, after the
    # sale, left the units sold at an ACB it should have lowered
    # (backlog TJ-0420): it is spread over the year's distributions in
    # proportion to each one's amount, the fund's own breakdown of its
    # distributions asked for (CA-SLIP-03, CA-INC-DATE-ROC-TRUST).
    dists: Dict[Tuple[str, str], List[Any]] = {}
    for r in yrows:
        e = dists.setdefault((r.tax_date, r.pay_date), [0.0, r.symbol])
        e[0] += r.native
    first = min(dists)[0] if dists else ""
    sold = [x for x in sales or () if lr and first <= x[0] < lr.tax_date]
    total = sum(v[0] for v in dists.values())
    if undated <= 0.005:
        pass
    elif sold and len(dists) > 1 and total > 0.005 \
            and all(v[0] > 0 for v in dists.values()):
        keys = sorted(dists)
        parts = [M.shown(undated * dists[k][0] / total, 2) for k in keys[:-1]]
        parts.append(M.shown(undated - sum(parts), 2))
        for (td, pd), part in zip(keys, parts):
            if part <= 0.005:
                continue
            r_ = f" record={td}" if td != pd else ""
            add(f"ADJUST {pd} 16:00:00 {dists[(td, pd)][1]} {cur} "
                f"-{M.shown(part, 2):.2f} type=roc{r_}", "ADJUST", part)
        d0, a0, q0 = sold[0]
        more = f" and {len(sold) - 1} more sale(s)" if len(sold) > 1 else ""
        notes.append(
            f"{where}: {sym}: {q0:g} unit(s) sold on {d0} ({a0}){more}, "
            f"between the year's first distribution ({first}) and its "
            f"last ({lr.tax_date}): the dates of the return of capital "
            f"decide the ACB of the units sold, and the T3 gives none — "
            f"the suggested lines spread its {fmt_money(undated)} {cur} "
            f"over the year's {len(keys)} distributions in proportion to "
            f"each one's amount; the fund's breakdown of each "
            f"distribution (its tax breakdown notice) is authoritative: "
            f"change the ADJUST amounts to it")
    else:
        add(f"ADJUST {last} 16:00:00 {s} {cur} -{M.shown(undated, 2):.2f} "
            f"type=roc{rec}", "ADJUST", undated)
    div_line = (f"DIVIDEND {last} 16:00:00 {s} 0 {cur} 0 -{M.shown(missing, 2):.2f}"
                + (f"{rec} label=distribution" if rec else ""))
    slip_income = sum(sl.amounts.get(c, 0.0) for sl in slips
                      if sl.security == rt and sl.currency == cur
                      for c in SPLIT_CATS)
    # The cash paid, grossed up by the foreign tax the trust withheld
    # (T3 box 34) when no TAX row holds it.
    s_tax = sum(sl.amounts.get("foreign_tax", 0.0) for sl in slips
                if sl.security == rt and sl.type == "T3"
                and sl.currency == cur)
    b_tax = sum(r.native for r in rrows if r.category == "foreign_tax"
                and r.currency == cur and r.tax_date.startswith(ystr))
    book_income = sum(r.native for r in yrows) + max(0.0, s_tax - b_tax)
    if slip_income and abs(book_income - slip_income - missing) <= max(
            0.02, 0.0005 * slip_income):
        add(div_line, "DIVIDEND", missing)
    elif not slip_income:
        notes.append(f"{where}: {sym}'s return of capital "
                     f"({fmt_money(missing)} {cur}) — if the books' "
                     f"dividend includes it, also add `{div_line}`")


# ------------------------------------------------------------ T5008
def _t5008(root: Path, slips: List[Slip], year: int, tol: float,
           rate: Dict[str, Optional[float]]) -> List[Dict[str, Any]]:
    """Aggregated T5008 slips (per type code, IB's 'Various') against the
    account's computed dispositions: options (OPC) apart from the rest.
    Information only — `tjs reconcile-slips` reconciles per
    security (the checklist's t5008 step)."""
    t = [s for s in slips if s.type == "T5008" and not s.empty]
    if not t:
        return []
    from taxjson.lib.slip_symbols import load_computed
    from taxjson.lib.report_model import resolve_gains_files
    from taxjson.lib.ticker_map import is_option_ticker
    out = []
    cache = Path(root) / "work"
    for acct in sorted({s.account for s in t}):
        gf = resolve_gains_files(cache, acct).get(acct)
        comp = load_computed([gf], year) if gf else {}
        books = {"options": {"proceeds": 0.0, "cost": 0.0},
                 "securities": {"proceeds": 0.0, "cost": 0.0}}
        for rt, rec in comp.items():
            k = "options" if is_option_ticker(rt) else "securities"
            books[k]["proceeds"] += float(rec.get("proceeds_gross") or 0.0)
            books[k]["cost"] += float(rec.get("cost") or 0.0)
        for k in ("options", "securities"):
            ss = [s for s in t if s.account == acct
                  and (s.code == "OPC") == (k == "options")]
            if not ss:
                continue
            p_cad = c_cad = 0.0
            approx = False
            no_rate = set()
            for s in ss:
                r = 1.0 if s.currency == "CAD" else rate.get(s.currency)
                if r is None:
                    no_rate.add(s.currency)
                    continue
                approx = approx or s.currency != "CAD"
                p_cad += s.amounts.get("proceeds", 0.0) * r
                c_cad += s.amounts.get("cost", 0.0) * r
            # A slip with no rate to convert it was left out of the sums
            # and the class shown as a slip total of 0.00 (finding 98):
            # with one missing, the slip total is unknown.
            row = {"account": acct, "class": k,
                   "codes": sorted({s.code or "?" for s in ss}),
                   "slip_proceeds": None if no_rate else M.shown(p_cad, 2),
                   "books_proceeds": M.shown(books[k]["proceeds"], 2),
                   "slip_cost": None if no_rate else M.shown(c_cad, 2),
                   "books_cost": M.shown(books[k]["cost"], 2),
                   "at_annual_average": approx}
            if no_rate:
                row["no_rate"] = sorted(no_rate)
            out.append(row)
    return out


# ------------------------------------------------------------ questions
def question_keys(rep: Dict[str, Any]) -> List[str]:
    """One checklist question per account with findings: the account
    and a digest of its findings (a later, different finding is a new
    question; lib/checklist QUESTION_STEPS)."""
    by: Dict[str, List[str]] = {}
    for i in rep.get("issues") or []:
        by.setdefault(i["account"], []).append(i["kind"] + ":" + i["text"])
    out = []
    for a, items in sorted(by.items()):
        h = hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()[:8]
        out.append(f"{a}|{len(items)}|{h}")
    return out


def key_text(key: str) -> str:
    p = key.split("|")
    if len(p) == 3:
        return f"{p[0]} ({p[1]} finding{'s' if p[1] != '1' else ''})"
    return key


# ------------------------------------------------------------ template
def template(root: Path, cfg: Dict[str, Any]) -> str:
    """A slips.toml to fill in: a T5 per taxable account and currency
    with income in the books, the boxes the books suggest commented
    out (type the slip's figures; never the books')."""
    settings = settings_of(cfg)
    year = int(settings.year)
    accts = slip_accounts(cfg)
    books, _p = load_books(root, cfg, year, accts)
    ystr = str(year)
    # The broker accounts IB's dividends reports cover: read as their
    # T5 and T3s, so no table is printed for them.
    reports_map: List[Dict[str, str]] = []
    sf = slips_dir(root) / SLIPS_FILE
    if sf.is_file():
        reports_map = load_slips_file(sf, cfg, year)[1]
    covered: Dict[str, Dict[str, str]] = {}
    for _path, rep, acct in _reports(root, books, reports_map, []):
        covered.setdefault(acct, {})[rep.account_hash] = rep.account_masked
    out = [f"# T5 / T3 slips for {year}, typed from the PDFs "
           f"(`tjs slip-audit` compares them with the books).",
           "# One [[slip]] per slip. Type each box as the slip prints it; "
           "leave out the boxes it leaves blank.",
           "# Never type a name, a SIN, an address or an account number "
           "here except in broker_account",
           "# (only to tell two broker accounts of one account label "
           "apart; it is hashed, never printed).",
           f"year = {year}", ""]
    t5_boxes = (("24", "ca_div", "actual amount of eligible dividends"),
                ("10", "ca_div", "actual amount of other than eligible "
                 "dividends"),
                ("18", "cg_div", "capital gains dividends"),
                ("13", "interest", "interest from Canadian sources"),
                ("15", "foreign", "foreign income"),
                ("16", "foreign_tax", "foreign tax paid"))
    any_slip = False
    for acct in accts:
        rows = [r for r in books if r.account == acct
                and r.tax_date.startswith(ystr)]
        cov = covered.get(acct) or {}
        if cov:
            out += [f"# {acct}: IB's dividends report of "
                    f"{', '.join(sorted(cov.values()))} is read as that "
                    f"broker account's T5 and T3 slips — no table for it.",
                    "# (It has no interest: a T5 box 13 from IB goes in a "
                    "table of its own with the IB account as "
                    "broker_account.)", ""]
            rows = [r for r in rows if not set(r.hashes) & set(cov)]
        if not rows:
            continue
        for cur in sorted({r.currency for r in rows}):
            cats = {r.category for r in rows if r.currency == cur}
            any_slip = True
            out += ["[[slip]]", 'type = "T5"', 'issuer = ""',
                    f'account = "{acct}"', f'currency = "{cur}"',
                    '# broker_account = ""', "[slip.boxes]"]
            for box, cat, what in sorted(t5_boxes,
                                         key=lambda b: b[1] not in cats):
                seen = "  (the books have some)" if cat in cats else ""
                out.append(f"# {box} = 0.00   # {what}{seen}")
            out.append("")
        out += ["# A T3 per fund:",
                "# [[slip]]", '# type = "T3"', '# issuer = ""',
                f'# account = "{acct}"', '# currency = "CAD"',
                '# security = "XYZQ.TO"',
                "# boxes = { 49 = 0.00, 21 = 0.00, 25 = 0.00, 26 = 0.00, "
                "34 = 0.00, 42 = 0.00 }", ""]
    if not any_slip:
        out.append("# The books have no taxable income for this year.")
    return "\n".join(out).rstrip() + "\n"


# ------------------------------------------------------------ text
def _m(v: Any) -> str:
    from taxjson.lib.report_fmt import fmt_money
    return "" if v is None else fmt_money(v)


def render(rep: Dict[str, Any], width_: Optional[int] = None,
           details: bool = False) -> List[str]:
    """The report in the house style (lib/out.Doc). The default view is
    the essentials (docs/output-style.md): the slips read, the tables,
    the findings and the lines to add, each said in one line; `details`
    adds the annual-average rates, the per-payment notes, each
    suggestion's reason and the Notes section."""
    from taxjson.lib.out import Doc, act, act_list
    d = Doc(f"SLIP AUDIT — tax year {rep['year']}, CAD, tolerance "
            f"{M.shown(rep['tolerance'], 2):.2f}", width_=width_)
    d.section("SLIPS")
    if not rep["sources"]:
        if details:
            d.para("No slips in inputs/slips/: type them into inputs/slips/"
                   f"{SLIPS_FILE} (`tjs slip-audit --template` prints "
                   "one to fill in), or add IB's dividends report "
                   "(U*.YYYY.dividends.csv).")
        else:
            d.line(act("No slips in inputs/slips/: type them into "
                       f"{SLIPS_FILE}", "tjs slip-audit --template"))
    for s in rep["sources"]:
        if s["kind"] == "slips.toml":
            d.item(f"{s['file']}: {s['slips']} slip(s)")
        elif details:
            d.item(f"{s['file']}: IB's dividends report for "
                   f"{s['broker_account']}, read as account "
                   f"{s['account']}'s T5 and T3 slips ({s['payments']} "
                   f"payments, amounts at IB's rate)")
        else:
            d.item(f"{s['file']}: IB's dividends report, account "
                   f"{s['account']} ({s['payments']} payments)")
    for cur, a in sorted((rep.get("annual_average") or {}).items()):
        if not details:
            break
        if a:
            d.item(f"Annual average {cur}/CAD {a['rate']:.4f}: "
                   f"{a['source']}")
        else:
            d.item(f"Annual average {cur}/CAD: none (no {rep['year']} "
                   f"Bank of Canada rates in the FX cache; `tjs run` "
                   f"fetches them)")
    _render_accounts(rep, d, details)
    _render_coverage(rep, d, details)
    _render_assumed(rep, d, details)
    _render_stated(rep, d, details)
    _render_t5008(rep, d)
    sg = rep["suggestions"]
    if sg["capital_gains_dividends"] or sg["tt_lines"]:
        d.section("SUGGESTIONS")
        if sg["capital_gains_dividends"]:
            d.para("Add to taxjson.toml (T5 box 18 is a capital gain, "
                   "CA-INC-06; `tjs divs-sum` then shows it apart):"
                   if details else "Add to taxjson.toml (T5 box 18):")
            for e in sg["capital_gains_dividends"]:
                d.blank()
                for ln in e["toml"].splitlines():
                    d.line("  " + ln)
            d.blank()
        for e in sg["tt_lines"]:
            # The folder the project reads (a shared ../inputs/: every
            # year reading it reads the line; backlog TJ-0429).
            where = ("; the exports folder every year shares: each year "
                     "reading it reads the line" if e.get("shared") else "")
            d.para(f"Add to {e['file']} (return of capital lowers the "
                   f"ACB, T3 box 42; a DIVIDEND line with a negative "
                   f"amount takes it out of the dividend income; "
                   f"`tjs roc-sum` then shows it{where}):" if details
                   else f"Add to {e['file']} (T3 box 42, return of "
                   f"capital{where}):")
            for ln in e["lines"]:
                d.line("  " + ln)
            d.blank()
    if sg["notes"] and details:
        d.section("NOTES")
        for n in sg["notes"]:
            d.item(n)
    if rep.get("problems"):
        d.section("NOT COMPARED")
        d.items(rep["problems"])
    d.blank()
    issues = rep.get("issues") or []
    nc = rep.get("not_compared") or []
    # "apply the suggestions" only when SUGGESTIONS was printed (it said
    # so with none to apply: backlog TJ-0179).
    suggested = bool(sg["capital_gains_dividends"] or sg["tt_lines"])
    if issues:
        by: Dict[str, int] = {}
        for i in issues:
            by[i["account"]] = by.get(i["account"], 0) + 1
        if details:
            d.para(f"{len(issues)} finding(s) ("
                   + ", ".join(f"{a} {n}" for a, n in sorted(by.items()))
                   + ("): apply the suggestions, or explain each difference "
                      if suggested else
                      "): correct the books or slips.toml where one is "
                      "wrong, or explain each difference ")
                   + "and mark the checklist's t5-t3 step done.")
        else:
            if sg["notes"]:
                d.line(f"{len(sg['notes'])} note(s) on these findings — "
                       f"tjs slip-audit --details")
            _by = ", ".join(f"{a} {n}" for a, n in sorted(by.items())[:3])
            d.line(act(f"{len(issues)} finding(s) ({_by}"
                       + (" ..." if len(by) > 3 else "")
                       + ("): apply or explain each" if suggested
                          else "): correct or explain each"),
                       "tjs slip-audit --details"))
    elif not rep["sources"]:
        if details:
            d.para("No slips to compare yet.")
    else:
        if sg["notes"] and not details:
            d.line(f"{len(sg['notes'])} note(s) — tjs slip-audit --details")
        # "Every slip" only when nothing was left out (backlog TJ-0305).
        d.para("The slips compared agree with the books within the "
               "tolerance." if nc else
               "Every slip agrees with the books within the tolerance.")
    # What was not compared makes the audit incomplete: said last, as
    # what to do (NOT COMPARED lists each).
    unread = [e["account"] for e in nc if e["kind"] == "no-books"]
    if unread:
        d.line(act_list("Incomplete: income not compared, no readable "
                        "books", unread, "tjs run"))
    if len(nc) > len(unread):
        d.line(act(f"Incomplete: {len(nc) - len(unread)} slip input(s) "
                   f"not compared (NOT COMPARED above)"))
    return d.lines()


def _render_accounts(rep: Dict[str, Any], d: Any, details: bool) -> None:
    """render: each account's groups, a section each: the tables by
    currency (the legend before the first), the payments on IB's
    report, return of capital per fund and the years by record
    date."""
    legend = True
    for acc in rep["accounts"]:
        for g in acc["groups"]:
            head = acc["account"].upper() + (
                f" — {g['broker_account']}" if g["broker_account"] else "")
            d.section(head)
            for b in g["buckets"]:
                # The currency and its slips as a `label:  value` line,
                # not prose: one per bucket kept the default view over
                # its budget (backlog TJ-0179).
                d.kv([(b["currency"], ", ".join(b["slips"]))])
                if legend:
                    # The legend, before the first table (Essentials
                    # first).
                    d.line("SLIP: the slip's boxes; BOOKS: the books' "
                           "income; DIFF = BOOKS − SLIP.")
                    legend = False
                if b["currency"] == "CAD":
                    hdr = ["ITEM", "BOXES", "SLIP", "BOOKS", "DIFF",
                           "STATUS", "AT AVERAGE", "CLOSER TO"]
                    body = [[ln["label"], ln["boxes"], _m(ln["slip"]),
                             _m(ln["books"]), f"{M.shown(ln['diff'], 2):+,.2f}",
                             ln["status"].replace("-", " "),
                             _m(ln.get("books_annual_average")),
                             ln.get("closest") or ""] for ln in b["lines"]]
                    d.table(hdr, body, drop=(1, 6, 7))
                else:
                    cur = b["currency"]
                    hdr = ["ITEM", "BOXES", f"SLIP {cur}", f"BOOKS {cur}",
                           "DIFF", "STATUS", "BOOKS CAD DAILY",
                           "SLIP CAD AVERAGE"]
                    body = [[ln["label"], ln["boxes"], _m(ln["slip"]),
                             _m(ln["books"]), f"{M.shown(ln['diff'], 2):+,.2f}",
                             ln["status"].replace("-", " "),
                             _m(ln.get("books_cad_daily")),
                             _m(ln.get("slip_cad_annual_average"))]
                            for ln in b["lines"]]
                    d.table(hdr, body, drop=(1, 7, 6))
                if b["split_by_t3"] and details:
                    d.para("The books' income of "
                           + ", ".join(b["split_by_t3"])
                           + " is split as its T3 splits it.")
                d.blank()
            p = g["payments"]
            items = []
            for e in p["missing_from_books"]:
                items.append(f"Not in the books: {e['symbol']} {e['date']} "
                             f"{_m(e['amount'])} {e['currency']}"
                             + (" (payment in lieu)" if e["pil"] else ""))
            for e in p["missing_from_slip"]:
                items.append(f"Not on the slip: {e['symbol']} {e['date']} "
                             f"{_m(e['amount'])} {e['currency']}"
                             + (" (payment in lieu)" if e["pil"] else ""))
            for e in p["amount_differs"]:
                items.append(f"Amount differs: {e['symbol']} {e['date']} "
                             f"slip {_m(e['slip'])}, books {_m(e['books'])} "
                             f"{e['currency']}")
            for e in p.get("currency_differs") or []:
                items.append(f"Currency differs: {e['symbol']} {e['date']} "
                             f"slip {_m(e['slip'])} {e['currency']}, books "
                             f"{_m(e['books'])} {e['books_currency']} on "
                             f"{e['books_date']}")
            for e in p["other_year"]:
                items.append(f"Another year: {e['symbol']} {e['date']} "
                             f"{_m(e['amount'])} {e['currency']}"
                             + (f" — {e['note']}" if details else ""))
            if (p.get("matched") and details) or items:
                d.para(f"Payments on IB's report: {p.get('matched', 0)} "
                       f"matched to the books' rows"
                       + (":" if items else "."))
                d.items(items)
            off = [f"Return of capital differs: {e['symbol']} slip "
                   f"{_m(e['slip'].get('roc', 0.0))}, books "
                   f"{_m(e['books'].get('roc', 0.0))} {e['currency']}"
                   for e in g.get("securities") or []
                   if e.get("roc_status") == "differs"]
            if off:
                d.para("Per fund (the account's total agrees):")
                d.items(off)
            ry = [f"Counted in {e['counted_in']}: {e['symbol']} paid "
                  f"{e['paid']} (record date, CA-INC-DATE-TRUST; a slip "
                  f"dated by the pay date counts it in {e['paid'][:4]})"
                  for e in g["record_year"]]
            if ry and details:
                d.para("Dated by the record date:")
                d.items(ry)



def _render_assumed(rep: Dict[str, Any], d: Any, details: bool) -> None:
    """render: the year's payments booked at an assumed withholding rate
    (`assumed_withholding`), every account's, a slip or none: one `! `
    line, or with `details` a section naming each payment's account,
    export, own figures and the boxes of the category the books use. The
    audit compares the year's totals by category and currency, so it
    cannot confirm a payment's rate: a statement that gives each
    payment's gross and tax does (TJ-5548)."""
    from taxjson.lib.out import act_list
    rows = rep.get("assumed_withholding") or []
    if not rows:
        return
    what = _AW.noun(rows)
    if not details:
        d.line(act_list(_AW.head(len(rows), what),
                        [f"{e['account']} {e['symbol']} {e['date']}" for e in rows],
                        "tjs slip-audit --details"))
        return
    d.section("ASSUMED WITHHOLDING")
    d.para(f"{_AW.fact(len(rows), what)}: each export gave only the net. This "
           f"audit compares the year's totals, in the category and currency "
           f"the books use, so agreement cannot confirm any one payment's "
           f"rate: a statement that gives each payment's gross and tax does. "
           f"A difference can also come from the dates, the category, a "
           f"conversion or the input. {_AW.GIVE_RATE}")

    def _where(e: Dict[str, Any]) -> str:
        cat = e.get("category") or ""
        if not cat:
            return ""
        return (f"; in {CAT_WORDS.get(cat, cat)} ({CAT_BOXES.get(cat, '?')}), its "
                f"tax in foreign tax withheld ({CAT_BOXES['foreign_tax']})")

    def _when(e: Dict[str, Any]) -> str:
        iy, ty = e["income_date"][:4], e["tax_date"][:4]
        return ((f", income of {iy}" if iy != e["date"][:4] else "")
                + (f", tax of {ty}" if ty != iy else ""))
    d.items([f"{e['account']} {e['symbol']} {e['date']}"
             + (f" ({e['source']}{_when(e)})" if e["source"] or _when(e) else "")
             + f": net {_m(e['net'])}, gross {_m(e['gross'])}, foreign tax "
             f"{_m(e['tax'])} {e['currency']}{_where(e)}" for e in rows])


def _render_stated(rep: Dict[str, Any], d: Any, details: bool) -> None:
    """render, with `details` only: the year's payments booked at the
    payer's rate a ticker.map WITHHOLD line gives (`stated_withholding`),
    each with its figures, its rate, its line and the boxes of the
    category the books use; nothing by default (TJ-6176)."""
    rows = rep.get("stated_withholding") or []
    if not (rows and details):
        return
    d.section("WITHHOLDING AT YOUR RATE")
    d.para(f"{len(rows)} {_AW.plural(len(rows), 'payment')} with the gross and "
           f"foreign tax at the payer's rate a ticker.map WITHHOLD line gives "
           f"(the export gave only the net):")
    d.items([f"{e['account']} {e['symbol']} {e['date']}"
             + (f" ({e['source']})" if e["source"] else "")
             + f": net {_m(e['net'])}, gross {_m(e['gross'])}, foreign tax "
             f"{_m(e['tax'])} {e['currency']} at your rate of "
             f"{_AW.percent_text(e['rate'])}%"
             + (f" ({e['line']})" if e["line"] else " (ticker.map WITHHOLD)")
             + (f"; in {CAT_WORDS.get(e['category'], e['category'])} "
                f"({CAT_BOXES.get(e['category'], '?')})" if e.get("category") else "")
             for e in rows])


def _render_coverage(rep: Dict[str, Any], d: Any, details: bool) -> None:
    """render: COVERAGE, the income on no slip and the slips with no
    income in the books."""
    cov = rep["coverage"]
    if cov["no_slip"] or cov["slips_without_books"]:
        d.section("COVERAGE")
        for e in cov["no_slip"]:
            what = ", ".join(e["sources"])
            amt = _fmt_amounts(e["income"])
            if e.get("small_interest_only"):
                if details:
                    d.item(f"{e['account']}: only {amt} (from {what}) — no "
                           f"T5 is issued below {M.shown(INTEREST_SLIP_MIN, 0):.0f} of "
                           f"interest; it is still income")
                else:
                    d.item(f"{e['account']}: only {amt}, below the T5 "
                           f"minimum; still income")
            elif details:
                d.item(f"{e['account']}: {amt} from {what} is on no slip")
            else:
                d.item(f"{e['account']}: {amt} is on no slip")
        for e in cov["slips_without_books"]:
            d.item(f"{e['account']}: {e['slip']} ({e['where']}) has no "
                   f"income in the books")


def _render_t5008(rep: Dict[str, Any], d: Any) -> None:
    """render: the T5008 table, the aggregated slips against the
    books."""
    if rep.get("t5008"):
        d.section("T5008 (aggregated slips; `tjs reconcile-slips` "
                  "reconciles per security)")
        if any(t["at_annual_average"] for t in rep["t5008"]):
            d.line("*: converted at the annual average.")
        missing = sorted({c for t in rep["t5008"]
                          for c in t.get("no_rate") or ()})
        if missing:
            d.line(f"—: no {'/'.join(missing)} rate for {rep['year']} in "
                   f"the FX cache (`tjs run` fetches them).")
        hdr = ["ACCOUNT", "CLASS", "CODES", "SLIP PROCEEDS",
               "BOOKS PROCEEDS", "SLIP COST", "BOOKS COST"]
        body = [[t["account"], t["class"], "/".join(t["codes"]),
                 ("—" if t.get("no_rate") else _m(t["slip_proceeds"])
                  + ("*" if t["at_annual_average"] else "")),
                 _m(t["books_proceeds"]),
                 "—" if t.get("no_rate") else _m(t["slip_cost"]),
                 _m(t["books_cost"])] for t in rep["t5008"]]
        d.table(hdr, body, drop=(2, 5, 6))
