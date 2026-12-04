"""T5 box 18 capital-gains dividends: the project's override list.

A split-share or mutual-fund corporation may designate part of a
dividend a CAPITAL-GAINS dividend (ITA s.130.1(4) / s.131(1); T5 box 18,
line 17400 of the return). It is a capital gain of the shareholder
(50% inclusion), not a taxable dividend: no gross-up, no dividend tax
credit. No broker export says which payments those are — IB prints
"(Ordinary Dividend)", RBC and Questrade a plain dividend — so the
books carry them as dividends. Only the slip (or IBKR's own dividends
report, "T5: Capital Gains") tells.

The `[[capital_gains_dividends]]` entries of the project's taxjson.toml
name them. Canada only (lib/country CONFIG_COUNTRY): a US project
refuses the table.

    [[capital_gains_dividends]]       # every 2025 ABD dividend
    symbol = "ABD.TO"
    year = 2025
    amount = "all"

    [[capital_gains_dividends]]       # 0.75 of the Jun-13 payment
    symbol = "SAMPMG.TO"
    date = 2025-06-13
    amount = 0.75

    [[capital_gains_dividends]]       # box 18 total for the year
    symbol = "SAMPMH.TO"
    year = 2024
    amount = 123.45
    account = "margin"

- symbol: the dividend row's symbol as the books spell it (after
  ticker.map); a bare root without a suffix (ABD) matches that root's
  Canadian listings only (ABD.TO, ABD.V ...) — never another class or
  preferred series (ABD.PR.B.TO) nor a foreign listing (ABD.US): name
  those in full.
- year or date (exactly one): a year (every dividend whose tax date is
  in it) or one date (the payment's pay date, or its record date when
  the books date it by the record date).
- amount: "all", or the box-18 amount in the row's currency (a
  positive number) — the TOTAL over the matching rows, shared among
  them pro rata.
- account: optional. Without it the entry covers the taxable accounts
  (only they get a T5); name an account to restrict it.

(Before, a project-root `capital_gains_dividends.map` held these as
`SYMBOL WHEN AMOUNT [ACCOUNT]` lines; `tjs migrate` converts it with
parse_map below.)

The ledger and ACB are never touched (a box-18 dividend does not change
ACB). Only the income views read the entries, all through box18_split:
`divs-sum` shows the amount apart from the dividends, the Canadian
estimate moves it from the grossed-up eligible dividends into capital
gains, `tjs carryover` and `tjs close-year` add it to its year's net, and
`tjs slip-audit` compares it with the T5's box 18.

An entry that matches no dividend row, an amount above the rows' total,
or matching rows in more than one currency is an error naming the entry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import (Any, Callable, Dict, Iterable, List, Mapping, Optional,
                    Sequence, Set, Tuple)
from taxjson.lib.futures_prefixes import canonical_futures_symbol
from taxjson.model import money as M

MAP_NAME = "capital_gains_dividends.map"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR_RE = re.compile(r"^\d{4}$")
# Digits with an optional decimal point; thousands commas only in
# groups of three before the point.
_AMOUNT_RE = re.compile(r"(?:[1-9]\d{0,2}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+")


TABLE = "capital_gains_dividends"
# The keys a [[capital_gains_dividends]] entry may carry (entries_from_config
# names any other; lib/config_template lists them).
CGD_KEYS = ("symbol", "year", "date", "amount", "account")


class CgDividendMapError(ValueError):
    """A [[capital_gains_dividends]] entry (or an old
    capital_gains_dividends.map line) the views cannot apply."""


@dataclass(frozen=True)
class Entry:
    line: int            # entry number (1-based; the old map's line)
    symbol: str          # upper-case
    when: str            # "YYYY" or "YYYY-MM-DD"
    amount: Optional[float]   # None = all
    account: str = ""
    legacy: bool = False      # parsed from the old map file

    def where(self) -> str:
        if self.legacy:
            return f"{MAP_NAME} line {self.line}"
        return f"taxjson.toml [[{TABLE}]] #{self.line}"

    def matches_symbol(self, symbol: str) -> bool:
        """Exact, or a bare root against ROOT.<Canadian listing suffix>:
        a preferred series or another class (FTN.PR.A.TO) and a foreign
        listing of a same-root issuer (SAMPMC.US for SAMPMC) are other securities
        and never carry a T5 box-18 dividend of this one (audit A2-0075,
        A2-0228)."""
        from taxjson.characterize.income_dating import CA_LISTING_SUFFIXES
        s = (symbol or "").upper()
        if s == self.symbol:
            return True
        if "." in self.symbol:
            return False
        root, _dot, suffix = s.partition(".")
        return root == self.symbol and suffix in CA_LISTING_SUFFIXES

    def matches_date(self, iso: str, pay: str = "") -> bool:
        """A year matches the income (tax) date's year; a date matches
        the pay date or the income date (the record date of a
        trust-dated row) — the documented pay date used to be refused
        for a record-dated row (audit A2-0560)."""
        if len(self.when) == 10:
            return self.when in (iso, pay)
        return iso[:4] == self.when


def _book_sym(sym: str, where: str) -> str:
    """An entry's symbol as the books spell it (a future's `/` or `\\`
    prefix `F:`: lib/futures_prefixes, backlog TJ-5150); a futures symbol
    that names no contract is refused, naming the entry."""
    try:
        return canonical_futures_symbol(sym.strip().upper())
    except ValueError as e:
        raise CgDividendMapError(f"{where}: {e}") from None


def parse_map(text: str) -> List[Entry]:
    out: List[Entry] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        where = f"{MAP_NAME} line {n}"
        if len(parts) not in (3, 4):
            raise CgDividendMapError(
                f"{where}: expected SYMBOL WHEN AMOUNT [ACCOUNT] (e.g. "
                f"`ABD.TO 2025 all` or `ABD.TO 2025-06-16 1.25`), got "
                f"{raw.strip()!r}")
        sym, when, amt = _book_sym(parts[0], where), parts[1], parts[2]
        if not (_YEAR_RE.match(when) or _DATE_RE.match(when)):
            raise CgDividendMapError(
                f"{where}: WHEN must be a year (2025) or a date "
                f"(2025-06-16), got {when!r}")
        if amt.lower() == "all":
            amount = None
        else:
            # A plain decimal: float(amt.replace(',', '')) read the
            # decimal comma '17,11' as 1711 and '1_0' as 10 (audit
            # A2-0227, A2-0987, A2-0990).
            if not _AMOUNT_RE.fullmatch(amt):
                raise CgDividendMapError(
                    f"{where}: AMOUNT must be `all` or a positive amount "
                    f"in the dividend's currency with a decimal POINT "
                    f"(e.g. 17.11 or 1,711.05; a decimal comma is "
                    f"refused), got {amt!r}")
            amount = float(amt.replace(",", ""))
            if not amount > 0 or amount != amount or amount == float("inf"):
                raise CgDividendMapError(
                    f"{where}: AMOUNT must be positive, got {amt!r}")
        out.append(Entry(n, sym, when, amount,
                         parts[3] if len(parts) == 4 else "", True))
    return out


def entries_from_config(cfg: dict) -> Optional[List[Entry]]:
    """The [[capital_gains_dividends]] entries of a taxjson.toml (parsed),
    or None when it has none. Raises CgDividendMapError naming the first
    entry that cannot be applied: a missing or unknown key, both or
    neither of year/date, an amount that is not "all" or a positive
    number, an account that is not configured, or an entry repeated."""
    from taxjson.lib.project_tables import iso_date
    v = cfg.get(TABLE)
    if v is None:
        return None
    if not isinstance(v, list) or not all(isinstance(e, dict) for e in v):
        raise CgDividendMapError(
            f"[[{TABLE}]] must be an array of tables (one [[{TABLE}]] "
            f"section per entry), got `{TABLE} = {v!r}`")
    accounts = cfg.get("accounts") if isinstance(cfg.get("accounts"),
                                                 dict) else {}
    out: List[Entry] = []
    seen: Dict[Tuple[str, str, str], int] = {}
    for n, e in enumerate(v, 1):
        where = f"taxjson.toml [[{TABLE}]] #{n}"
        extra = sorted(set(e) - set(CGD_KEYS))
        if extra:
            raise CgDividendMapError(
                f"{where}: unknown key(s) {', '.join(extra)} (an entry has "
                f"symbol, year or date, amount, and optionally account)")
        sym = e.get("symbol")
        if not isinstance(sym, str) or not sym.strip() \
                or len(sym.split()) != 1:
            raise CgDividendMapError(
                f"{where}: symbol must be the books' symbol as a string, "
                f"e.g. \"SAMPMI.TO\" (got {sym!r})")
        if ("year" in e) == ("date" in e):
            raise CgDividendMapError(
                f"{where}: give exactly one of `year = 2025` (every "
                f"dividend of that tax year) or `date = 2025-06-16` (one "
                f"payment)")
        if "year" in e:
            y = e["year"]
            if isinstance(y, bool) or not isinstance(y, int) \
                    or not 1900 <= y <= 2100:
                raise CgDividendMapError(
                    f"{where}: year must be a tax year such as 2025, "
                    f"unquoted (got {y!r})")
            when = f"{y:04d}"
        else:
            when = iso_date(e["date"]) or ""
            if not when:
                raise CgDividendMapError(
                    f"{where}: date must be a date such as 2025-06-16 "
                    f"(got {e['date']!r})")
        amt = e.get("amount")
        if isinstance(amt, str) and amt.strip().lower() == "all":
            amount = None
        elif (isinstance(amt, (int, float)) and not isinstance(amt, bool)
              and amt > 0 and amt != float("inf")):
            amount = float(amt)
        else:
            raise CgDividendMapError(
                f"{where}: amount must be \"all\" or the positive box 18 "
                f"amount in the dividend's currency, e.g. 1.25 (got "
                f"{amt!r})")
        acct = e.get("account", "")
        if not isinstance(acct, str):
            raise CgDividendMapError(f"{where}: account must be an account "
                                     f"name string (got {acct!r})")
        acct = acct.strip()
        if acct and accounts and acct not in accounts:
            raise CgDividendMapError(
                f"{where}: account {acct!r} is not an [accounts.*] section "
                f"of taxjson.toml")
        key = (_book_sym(sym, where), when, acct)
        if key in seen:
            raise CgDividendMapError(
                f"{where}: {key[0]} {when}"
                + (f" ({acct})" if acct else "")
                + f" repeats entry #{seen[key]} — one entry per payment "
                  f"or year")
        seen[key] = n
        out.append(Entry(n, key[0], when, amount, acct))
    return out


def row_amount(tx: dict) -> float:
    """The dividend's money, as divs-sum totals it (gross when given)."""
    return float(tx.get("gross_amount") or 0.0) \
        or float(tx.get("net_amount") or 0.0)


def allocate(entries: Iterable[Entry],
             rows: Iterable[Tuple[str, dict]], *,
             date_of: Callable[[dict], str],
             default_accounts: Optional[Iterable[str]] = None
             ) -> Dict[Tuple[str, str], float]:
    """{(account, row id): fraction of the row that is a box-18
    capital-gains dividend}. `rows`: (account, DIVIDEND row) over EVERY
    year in the books (an entry for another year must still find its
    rows). `default_accounts`: the accounts an entry without ACCOUNT
    covers (the taxable ones); None = every account."""
    rows = [(a, t) for a, t in rows if t.get("action") == "DIVIDEND"]
    dflt = None if default_accounts is None else set(default_accounts)
    out: Dict[Tuple[str, str], float] = {}
    for e in entries:
        hits = [(a, t) for a, t in rows
                if (a == e.account if e.account
                    else (dflt is None or a in dflt))
                and e.matches_symbol(str(t.get("symbol") or ""))
                and e.matches_date(str(date_of(t) or ""),
                                   str(t.get("date") or ""))]
        if not hits:
            scope = (f"account {e.account!r}" if e.account
                     else "the taxable accounts")
            raise CgDividendMapError(
                f"{e.where()}: {e.symbol} {e.when} matches no dividend in "
                f"{scope} — check the symbol (as the books spell it, after "
                f"ticker.map) and the date (a year is the income year — "
                f"for a distribution dated by its record date, the "
                f"record date's year; a date is the pay date or that "
                f"record date)")
        if e.amount is None:
            frac = {(a, str(t.get("id"))): 1.0 for a, t in hits}
        else:
            curs = sorted({str(t.get("currency") or "?") for _a, t in hits})
            if len(curs) > 1:
                raise CgDividendMapError(
                    f"{e.where()}: {e.symbol} {e.when} matches dividends "
                    f"in {', '.join(curs)} — an amount is in ONE currency; "
                    f"give one line per date (or per account)")
            total = sum(row_amount(t) for _a, t in hits)
            if total <= 0 or e.amount > total + 0.005:
                raise CgDividendMapError(
                    f"{e.where()}: {M.shown(e.amount, 2):.2f} {curs[0]} is more than "
                    f"the {M.shown(total, 2):.2f} {curs[0]} of {e.symbol} dividends "
                    f"it matches ({e.when})")
            f = min(1.0, e.amount / total)
            frac = {(a, str(t.get("id"))): f for a, t in hits}
        for k, f in frac.items():
            if k in out:
                raise CgDividendMapError(
                    f"{e.where()}: a {e.symbol} dividend it matches is "
                    f"already named by an earlier entry — one entry per "
                    f"payment")
            out[k] = f
    return out


class Box18BookError(Exception):
    """A base book box18_split reads (`path`, `account`'s) is missing or
    cannot be read (`cause`). The views stop on it (exit 2), naming the
    book and `tjs run`: carryover and close-year left that account's box
    18 out of the year's net without a word, where the estimate stopped
    (backlog TJ-5621)."""

    def __init__(self, account: str, path: Path, cause: BaseException):
        super().__init__(str(cause))
        self.account, self.path, self.cause = account, path, cause


@dataclass(frozen=True)
class Box18Row:
    """One DIVIDEND row [[capital_gains_dividends]] names, as the book
    box18_split read carries it: the native book in the row's own
    currency, the base book in the base currency."""
    account: str
    id: str
    symbol: str
    currency: str
    tax_date: str        # its income (tax) date: the row's tax year
    amount: float        # the dividend (row_amount)
    box18: float         # its box 18 part: amount x the entry's share
    canadian: bool       # the dividend split's issuer test (A2-0319)


@dataclass
class Box18Split:
    """box18_split's answer. `rows`: {(account, row id): Box18Row}, the
    accounts in order, each in its book's order."""
    rows: Dict[Tuple[str, str], Box18Row] = field(default_factory=dict)

    def of_year(self, year: Any) -> List[Box18Row]:
        """The rows whose tax date is in `year` (all of them for None)."""
        y = str(year or "")
        return [r for r in self.rows.values() if r.tax_date.startswith(y)]

    def by_year(self) -> Dict[int, float]:
        """{tax year: box 18} over the accounts. One currency: the base
        books' (box18_split's `base_books`)."""
        out: Dict[int, float] = {}
        for r in self.rows.values():
            if len(r.tax_date) >= 4 and r.tax_date[:4].isdigit():
                y = int(r.tax_date[:4])
                out[y] = out.get(y, 0.0) + r.box18
        return out


def taxable_accounts(cfg: dict) -> Optional[Set[str]]:
    """The accounts an entry without `account` covers: the taxable ones
    (only they get a T5); None (every account) when taxjson.toml types no
    account."""
    from taxjson.project.accounts import accounts_of
    types = {n: str(a.type or "").strip().lower()
             for n, a in accounts_of(cfg).items()}
    if not any(t in ("taxable", "sheltered") for t in types.values()):
        return None
    return {n for n, t in types.items() if t == "taxable"}


def box18_split(cfg: dict, natives: Mapping[str, Sequence[dict]], *,
                date_of: Callable[[dict], str],
                accounts: Optional[Iterable[str]] = None,
                base_books: Optional[Path] = None) -> Optional[Box18Split]:
    """The T5 box 18 capital-gains dividends taxjson.toml's
    [[capital_gains_dividends]] names, row by row (account, tax date,
    currency, the box 18 part): the one answer
    divs-sum, the estimate (and plot-tax), carryover, close-year and
    slip-audit take (backlog TJ-5621). None without entries; an entry
    that cannot be applied is a CgDividendMapError naming it.

    `natives`: {account: its native book's rows} for every account in the
    books (an entry finds its rows in any year and account); `date_of`:
    the income (tax) date (lib/income_dating); `accounts`: only these
    accounts' rows (None: every account). The amounts are the native
    rows', or with `base_books` (the work/ folder) each account's base
    book's, in the base currency (the native row's id is the base row's).
    A base book that is missing or cannot be read is a Box18BookError,
    never left out."""
    entries = entries_from_config(cfg)
    if entries is None:
        return None
    frac = allocate(entries, ((a, t) for a, rows in natives.items()
                              for t in rows),
                    date_of=date_of, default_accounts=taxable_accounts(cfg))
    keep = None if accounts is None else set(accounts)
    out = Box18Split()
    for acct in sorted({a for a, _i in frac}):
        if keep is not None and acct not in keep:
            continue
        book = (natives[acct] if base_books is None
                else _base_rows(Path(base_books), acct))
        _split_book(out, acct, book, frac, date_of)
    return out


def _base_rows(work: Path, acct: str) -> Sequence[dict]:
    """`acct`'s base book rows, or Box18BookError naming the book."""
    from taxjson.lib.json_input import read_work_doc
    p = work / f"{acct}_base.json"
    try:
        return read_work_doc(p).get("transactions") or []
    except (OSError, ValueError) as e:
        raise Box18BookError(acct, p, e) from None


def _split_book(out: Box18Split, acct: str, book: Sequence[dict],
                frac: Dict[Tuple[str, str], float],
                date_of: Callable[[dict], str]) -> None:
    """Add `acct`'s DIVIDEND rows of `book` to `out`."""
    from taxjson.characterize.income_dating import is_canadian_issuer
    for t in book:
        if t.get("action") != "DIVIDEND":
            continue
        rid, d = str(t.get("id")), str(date_of(t) or "")
        cur, amt = str(t.get("currency") or "?"), row_amount(t)
        f = frac.get((acct, rid))
        if f:
            out.rows[(acct, rid)] = Box18Row(
                acct, rid, str(t.get("symbol") or ""), cur, d, amt, amt * f,
                is_canadian_issuer(t))
