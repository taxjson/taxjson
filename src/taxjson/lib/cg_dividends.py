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
  them pro rata in whole cents (shares: the largest remainders take
  the cents left), so every view adds to it.
- account: optional. Without it the entry covers the taxable accounts
  (only they get a T5); name an account to restrict it.

(Before, a project-root `capital_gains_dividends.map` held these as
`SYMBOL WHEN AMOUNT [ACCOUNT]` lines; `tjs migrate` converts it with
parse_map below.)

The ledger and ACB are never touched (a box-18 dividend does not change
ACB). `tjs run` splits the entries once every account's books are built
(box18_split, written as SPLIT_FILE: the stage table's box18 row): each
`.sum` keeps the broker's gross dividend and says how much of it is box
18, and work/<account>_report.json carries it (backlog TJ-5651). Every
view reads that split (run_split, backlog TJ-5674): `divs-sum` shows the
amount apart from the dividends, the Canadian estimate moves it from the
grossed-up eligible dividends into capital gains, `tjs sum` shows it in a
CG-DIV column out of its DIVIDEND one, `tjs carryover` and `tjs
close-year` add it to its year's net, close-year records each account's
under `capital_gains_dividends` in the lock (its Income and `tjs years`'
leave it out; check-filed compares it: Box18Split `by_account`, backlog
TJ-5660), and `tjs slip-audit` compares it with the T5's box 18. A
missing or stale split is stale books (split_state). A run that stops at
corp-action elections (exit 3) applies none of the entries, and says so;
`tjs run --account` leaves out each entry reaching an account without
books (entries_without_books), naming it. Either split records what it
left out (LEFT_OUT_KEY, PENDING_KEY), and every `--account` run's that it
is one (ACCOUNT_RUN_KEY), whether or not it left an entry out: the
accounts it did not build keep the reports of an earlier run, which may
hold another split. Each is no full run's to split_status: the
`--account` run's is SPLIT_PARTIAL; the run stopped at elections did not
finish, so its split is stale by its record (SPLIT_STALE), and
SPLIT_PARTIAL read without one. The filing commands refuse the books, and
the views that warn show no box 18 part and say why, as on a missing
split: after an `--account` run that left an entry out they said the
split was applied, over dividends it left whole, and after one account's
run and then another's they showed the second run's split beside the
first account's `.sum`, which kept the first run's (TJ-5722's reviews).

An entry that matches no dividend row, an amount above the rows' total,
or matching rows in more than one currency is an error naming the entry.
A full `tjs run` refuses an entry no export names right after the parse,
before any account's books are built (unnamed_entries, TJ-5662).
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import (Any, Callable, Dict, FrozenSet, Iterable, List, Mapping,
                    Optional, Sequence, Set, Tuple)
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


def has_entries(cfg: Mapping[str, Any]) -> bool:
    """Whether taxjson.toml names [[capital_gains_dividends]] entries: the
    one test the run (its box18 row, run_state `box18`), every reader of
    its split (split_state, run_split, box18_split) and the lock
    (filed_locks `box18_of_run`) share, so that what the run writes is
    what they look for. An empty table (`capital_gains_dividends = []`)
    names none: no split is written and none is read (a reader that took
    `[]` for entries asked for a split the run never writes, and refused
    the books for good)."""
    return isinstance(cfg, Mapping) and bool(cfg.get(TABLE))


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


# Each kind's native book in work/, as the stage table names them (its raw
# row: the equity merge; crypto_filled: the crypto chain); every native
# transaction file a view may read, in the order a name is probed.
NATIVE_BOOKS = {False: "_raw.json", True: "_filled.json"}
NATIVE_SUFFIXES = ("_raw.json", "_filled.json", "_sorted.json")


def native_book(work: Path, account: str, crypto: bool) -> Path:
    """`account`'s native book in `work` for the kind taxjson.toml gives it
    (`crypto`): the one the run's split matches the entries against
    (run `_box18_build`), which every view reads (run_split). Never
    the other kind's file an earlier run left (an account renamed into the
    other kind under the same name), which a probe of the names took
    first. The caller reads it when it is a file."""
    return Path(work) / f"{account}{NATIVE_BOOKS[bool(crypto)]}"


def native_file(work: Path, account: str, crypto: Optional[bool] = None
                ) -> Optional[Path]:
    """`account`'s native transaction file in `work`, the one every view
    reads (pipeline/run `_native_tx_file`, slip-audit). `crypto`, the kind
    taxjson.toml gives the account: its native_book first (for a crypto
    account its sorted book after a failed fill), never a stale book of
    the other kind. Without one of its kind, or without `crypto` (an
    account the config does not name): the first NATIVE_SUFFIXES name that
    exists. None when there is none."""
    work = Path(work)
    own = () if crypto is None else (native_book(work, account, crypto),) + (
        (work / f"{account}_sorted.json",) if crypto else ())
    for p in own + tuple(work / f"{account}{suf}" for suf in NATIVE_SUFFIXES):
        if p.exists():
            return p
    return None


def no_dividend_message(e: Entry) -> str:
    """Why entry `e` cannot be applied when no dividend row matches it:
    allocate's refusal, and `tjs run`'s before the books are built
    (unnamed_entries)."""
    scope = (f"account {e.account!r}" if e.account
             else "the taxable accounts")
    return (f"{e.where()}: {e.symbol} {e.when} matches no dividend in "
            f"{scope} — check the symbol (as the books spell it, after "
            f"ticker.map) and the date (a year is the income year — "
            f"for a distribution dated by its record date, the "
            f"record date's year; a date is the pay date or that "
            f"record date)")


_WORD_RE = re.compile(r"[A-Z0-9]+")


def symbol_word(symbol: str) -> str:
    """The word an export spells a symbol of the books with: its first run
    of letters and digits, upper-case, after a future's `F:` (PARNT of
    PARNT.US, BRK of BRK-B.US, ZZQZ6 of F:ZZQZ6); '' for none. What the
    books add to it (a listing suffix, a class's spelling, the prefix)
    leaves the word as the export has it."""
    s = str(symbol or "").upper()
    m = _WORD_RE.search(s[2:] if s.startswith("F:") else s)
    return m.group(0) if m else ""


def unnamed_entries(cfg: dict, symbols: Iterable[str],
                    texts: Callable[[], Iterable[str]], *,
                    unparsed_crypto: Iterable[str] = ()) -> List[Entry]:
    """The [[capital_gains_dividends]] entries no export names, in order:
    the symbol's word (symbol_word) is a word of no parsed row's symbol
    (`symbols`) and of no file the books are built from (`texts`, read
    only when the symbols leave an entry unnamed: the exports, the .tt
    files, the maps, the elections; never taxjson.toml, which holds the
    entry). Every symbol of the books comes from those files, so no
    dividend can match the entry: `tjs run` refuses it before any
    account's books are built, as box18_split refuses it once they are
    (backlog TJ-5662). Not judged: an entry whose symbol has no word, and
    one with a bare symbol (no listing suffix) reaching an account of
    `unparsed_crypto` (crypto accounts whose parse is not in `symbols`):
    an exchange's parser renames its codes (Kraken's XXBT is BTC). []
    without entries; one that cannot be read raises CgDividendMapError."""
    from taxjson.project.accounts import accounts_of
    named = {w for s in symbols for w in _WORD_RE.findall(str(s or "").upper())}
    left = [e for e in entries_from_config(cfg) or []
            if symbol_word(e.symbol) and symbol_word(e.symbol) not in named]
    crypto = set(unparsed_crypto)
    if left and crypto:
        dflt = taxable_accounts(cfg)
        shared = {a for a in accounts_of(cfg) if dflt is None or a in dflt}
        left = [e for e in left if "." in e.symbol
                or not ({e.account} if e.account else shared) & crypto]
    for text in texts() if left else ():
        words = set(_WORD_RE.findall(text.upper()))
        left = [e for e in left if symbol_word(e.symbol) not in words]
        if not left:
            break
    return left


def allocate(entries: Iterable[Entry],
             rows: Iterable[Tuple[str, dict]], *,
             date_of: Callable[[dict], str],
             default_accounts: Optional[Iterable[str]] = None
             ) -> Dict[Tuple[str, str], float]:
    """{(account, row id): fraction of the row that is a box-18
    capital-gains dividend}. `rows`: (account, DIVIDEND row) over EVERY
    year in the books (an entry for another year must still find its
    rows). `default_accounts`: the accounts an entry without ACCOUNT
    covers (the taxable ones); None = every account. An amount's share
    of a row is whole cents (`shares`)."""
    return {k: f for k, (f, _c) in shares(entries, rows, date_of=date_of,
                                          default_accounts=default_accounts).items()}


Share = Tuple[float, Optional[float]]


def shares(entries: Iterable[Entry],
           rows: Iterable[Tuple[str, dict]], *,
           date_of: Callable[[dict], str],
           default_accounts: Optional[Iterable[str]] = None
           ) -> Dict[Tuple[str, str], Share]:
    """{(account, row id): (the fraction of the row that is box 18, its
    box 18 in whole cents of the row's currency or None)}: allocate's
    answer with the cents. An entry's amount is shared over its rows in
    whole cents, once (`_whole_cents`: the accounts, then each account's
    rows): every view then adds cents to the entry's amount (the owner's ruling on backlog TJ-5993: each row's
    share was kept unrounded, and `tjs sum` rounded it per account, so
    25.01 over two accounts read 12.50 + 12.50); "all", or an amount of
    at least the rows' total, is the rows whole (cents None, fraction 1)."""
    return {k: f for _e, _w, _h, frac in _entry_shares(
        entries, rows, date_of=date_of, default_accounts=default_accounts)
        for k, f in frac.items()}


# (entry, its amount in whole cents when it is shared in cents or None,
# its rows (account, row), their shares): one per entry (`_entry_shares`).
EntryShare = Tuple[Entry, Optional[int], List[Tuple[str, dict]],
                   Dict[Tuple[str, str], Share]]


def _entry_shares(entries: Iterable[Entry], rows: Iterable[Tuple[str, dict]], *,
                  date_of: Callable[[dict], str],
                  default_accounts: Optional[Iterable[str]]) -> List[EntryShare]:
    """`shares`, entry by entry (box18_split shares the base-currency
    figures over the same rows); a row two entries name is refused."""
    rows = [(a, t) for a, t in rows if t.get("action") == "DIVIDEND"]
    dflt = None if default_accounts is None else set(default_accounts)
    seen: set = set()
    out: List[EntryShare] = []
    for e in entries:
        hits = [(a, t) for a, t in rows
                if (a == e.account if e.account
                    else (dflt is None or a in dflt))
                and e.matches_symbol(str(t.get("symbol") or ""))
                and e.matches_date(str(date_of(t) or ""),
                                   str(t.get("date") or ""))]
        if not hits:
            raise CgDividendMapError(no_dividend_message(e))
        frac: Dict[Tuple[str, str], Share]
        want: Optional[int] = None
        if e.amount is None:
            frac = {(a, str(t.get("id"))): (1.0, None) for a, t in hits}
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
            if e.amount >= total:
                frac = {(a, str(t.get("id"))): (1.0, None) for a, t in hits}
            else:
                want = _in_cents(e.amount)
                frac = _whole_cents(e.amount, hits, date_of)
        if seen & set(frac):
            raise CgDividendMapError(
                f"{e.where()}: a {e.symbol} dividend it matches is "
                f"already named by an earlier entry — one entry per "
                f"payment")
        seen |= set(frac)
        out.append((e, want, hits, frac))
    return out


def _in_cents(amount: float) -> int:
    """`amount` in whole cents, half a cent up."""
    from decimal import ROUND_HALF_UP, Decimal
    return int((M.of(amount) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _whole_cents(amount: float, hits: Sequence[Tuple[str, dict]],
                 date_of: Callable[[dict], str]) -> Dict[Tuple[str, str], Share]:
    """`amount` (less than the rows' total) over `hits` (account, row) in
    whole cents, pro rata by row_amount, split once in two levels by
    largest remainder, in exact fractions: first the accounts, each its
    exact share's cents rounded down and the cents left one each to the
    largest remainders (between equal ones the account's earliest income
    date, then its name); then each account's cents over its own rows
    the same way (between equal remainders the earlier income date, then
    the row id). The cents add to the amount's, rounded half up to the
    cent, and each account is within a cent of its exact share: split by
    rows alone, an account of many dividends could take several of the
    cents left (the owner's ruling on backlog TJ-5993). A row's fraction
    is its cents over its amount (the base book's share of the same row:
    box18_split)."""
    from fractions import Fraction
    want = _in_cents(amount)
    amts = [Fraction(M.of(row_amount(t))) for _a, t in hits]
    total = sum(amts, Fraction(0))

    def day(i: int) -> str:
        return str(date_of(hits[i][1]) or "")
    rows_of: Dict[str, List[int]] = {}
    for i, (a, _t) in enumerate(hits):
        rows_of.setdefault(a, []).append(i)
    held = {a: sum((amts[i] for i in ix), Fraction(0)) for a, ix in rows_of.items()}
    per_account = _largest_remainder(
        want, {a: want * held[a] / total for a in rows_of},
        key=lambda a: (min(day(i) for i in rows_of[a]), a))
    cents = [0] * len(hits)
    for a, ix in rows_of.items():
        if held[a]:          # an account whose rows net to 0 takes 0
            got = _largest_remainder(
                per_account[a], {i: per_account[a] * amts[i] / held[a] for i in ix},
                key=lambda i: (day(i), str(hits[i][1].get("id"))))
            for i, c in got.items():
                cents[i] = c
    out: Dict[Tuple[str, str], Share] = {}
    for (a, t), c in zip(hits, cents):
        amt = row_amount(t)
        out[(a, str(t.get("id")))] = (c / 100 / amt if amt else 0.0, c / 100)
    return out


def _largest_remainder(whole: int, exact: Mapping[Any, Any], *,
                       key: Callable[[Any], Any]) -> Dict[Any, int]:
    """{k: an int} adding to `whole`: each `exact` share (a Fraction, the
    shares adding to `whole` to within one) rounded down (a reversal's
    negative share too), then the units left one each to the largest
    remainders, equal remainders in the order of `key`."""
    out = {k: math.floor(x) for k, x in exact.items()}
    order = sorted(exact, key=lambda k: (-(exact[k] - out[k]), key(k)))
    for k in order[:whole - sum(out.values())]:
        out[k] += 1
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
    box18: float         # its box 18 part: an amount's share in whole cents
                         # (shares); a row named whole: the row in its own
                         # currency, in whole cents in the base currency
                         # (`_whole_base_cents`, TJ-6106)
    canadian: bool       # the dividend split's issuer test (A2-0319)
    whole: bool = False  # its entry names it whole ("all", or an amount of
                         # at least its rows): its account's gross counts
                         # it at its part (counted_dividend, TJ-6106)


@dataclass
class Box18Split:
    """box18_split's answer. `rows`: {(account, row id): Box18Row}, the
    accounts in order, each in its book's order. `native`: the same rows
    as the native books carry them, in the row's own currency (what
    divs-sum and slip-audit total; `rows` is that too without base
    books)."""
    rows: Dict[Tuple[str, str], Box18Row] = field(default_factory=dict)
    native: Dict[Tuple[str, str], Box18Row] = field(default_factory=dict)
    # What the run that wrote it left out (LEFT_OUT_KEY, PENDING_KEY of its
    # document): [(entry number, the accounts without books it reaches
    # under --account)], and whether it stopped at corp-action elections;
    # whether it was a `tjs run --account` (ACCOUNT_RUN_KEY). A full run's:
    # none.
    left_out: List[Tuple[int, List[str]]] = field(default_factory=list)
    pending: bool = False
    account_run: bool = False

    @property
    def partial(self) -> bool:
        """Whether the run that wrote it was no full run: one that left
        entries out, or any `tjs run --account` (the other accounts'
        reports are an earlier run's). Not the split a full `tjs run`
        writes (split_status SPLIT_PARTIAL)."""
        return bool(self.left_out or self.pending or self.account_run)

    def of_year(self, year: Any) -> List[Box18Row]:
        """The rows whose tax date is in `year` (all of them for None)."""
        y = str(year or "")
        return [r for r in self.rows.values() if r.tax_date.startswith(y)]

    def by_year(self, accounts: Optional[Iterable[str]] = None) -> Dict[int, float]:
        """{tax year: box 18} over the accounts (`accounts`' only, when
        given). One currency: the base books' (box18_split's `base_books`)."""
        keep = None if accounts is None else set(accounts)
        out: Dict[int, float] = {}
        for r in self.rows.values():
            if keep is not None and r.account not in keep:
                continue
            if len(r.tax_date) >= 4 and r.tax_date[:4].isdigit():
                y = int(r.tax_date[:4])
                out[y] = out.get(y, 0.0) + r.box18
        return out

    def by_account(self, year: Any) -> Dict[str, float]:
        """{account: its box 18 of `year`}, its rows' parts added (an
        amount's in whole cents: shares): what close-year records per
        account (each to the cent) and check-filed recomputes (backlog
        TJ-5660)."""
        out: Dict[str, float] = {}
        for r in self.of_year(year):
            out[r.account] = out.get(r.account, 0.0) + r.box18
        return out

    def of_account(self, account: str) -> "AccountParts":
        """{row id: its box 18 part} of `account`'s rows: what that
        account's summaries say of its dividends; its `whole`, the rows
        whose entry names them whole (Box18Row `whole`)."""
        out = AccountParts((r.id, r.box18) for r in self.rows.values()
                           if r.account == account)
        out.whole = frozenset(r.id for r in self.rows.values()
                              if r.account == account and r.whole)
        return out


class AccountParts(Dict[str, float]):
    """{row id: its T5 box 18 part} of one account's dividends
    (Box18Split `of_account`) and `whole`, the ids of the rows an entry
    names whole, which the account's gross counts at their part
    (counted_dividend)."""
    whole: FrozenSet[str] = frozenset()


def counted_dividend(parts: Optional[Mapping[str, float]], row_id: Any,
                     dividend: float) -> float:
    """A dividend row's amount (`dividend`) as its account's gross counts
    it: its box 18 part when its entry names it whole (`parts`' `whole`,
    AccountParts), else `dividend`. The one rule of every figure an
    account's gross is added up in (lib/gain_summary `add_box18`, the
    gains files' rows; lib/filed_locks `aggregates_from_gains`, the same
    rows, for close-year's lock and check-filed's recompute;
    lib/income_summary `summarize_income`, the base book's): a row named
    whole is all box 18, none of it an ordinary dividend, and its part is
    in whole cents of the base currency (`_whole_base_cents`), so the
    gross moves by less than a cent an account where the part is not the
    row's converted amount; counted at that amount, USD 10.01 at 1.35
    (13.5135) whose part is 13.52 read a gross of 13.51 and an ordinary
    dividend of -0.01 (backlog TJ-6106)."""
    if parts is None or str(row_id) not in getattr(parts, "whole", ()):
        return dividend
    return parts[str(row_id)]


# The run's split (the stage table's box18 row: work/box18.json):
# box18_split over every account's books, the amounts from the base books,
# written once every account's books are built, as an amount is shared over
# every account's matching rows (backlog TJ-5651). Each account's summaries
# read it (the `.sum` reports and work/<account>_report.json), and so does
# every view (run_split): `tjs sum`, the estimate, divs-sum, carryover,
# close-year, plot-tax and slip-audit take this one figure, never a split of
# their own (backlog TJ-5674). `native` (a key added to the document, its
# schema_version kept): the same rows in their own currency, for divs-sum
# and slip-audit.
SPLIT_FILE = "box18.json"
NATIVE_KEY = "native"
# What a run that is not a full one says of its split (three keys added
# to the document only by a `tjs run --account` and by a run stopped at
# corp-action elections, its schema_version kept; a full run's document
# has none of them): LEFT_OUT_KEY, [{"entry": its number in taxjson.toml,
# "accounts": [...]}]: under `tjs run --account` the entries of
# entries_without_books, each with the accounts without books it reaches
# ([] when it left none out); for a run stopped at corp-action elections
# (PENDING_KEY true) every entry, no account named (it applies none,
# whatever they reach); ACCOUNT_RUN_KEY, whether the run was a `tjs run
# --account`. Without them a reader took such a split for the whole of
# it: the views said box 18 was applied over dividends the run left whole
# (TJ-5722's review), and after `--account` runs of two accounts in turn
# the second run's split, which left nothing out, read as a full run's
# beside the first account's reports, built on the first run's (its
# second review).
LEFT_OUT_KEY = "left_out"
PENDING_KEY = "elections_pending"
ACCOUNT_RUN_KEY = "account_run"
_ROW_TYPES = {f.name: (bool if f.type == "bool" else float if f.type == "float"
                       else str) for f in fields(Box18Row)}


def split_doc(split: Box18Split) -> Dict[str, Any]:
    """`split` as the run writes it (SPLIT_FILE): its rows, in order, and
    the same rows in their own currency (NATIVE_KEY); for a run that was
    no full one (`partial`), what it left out and why (LEFT_OUT_KEY,
    PENDING_KEY, ACCOUNT_RUN_KEY)."""
    doc: Dict[str, Any] = {"schema_version": 1,
                           "rows": [asdict(r) for r in split.rows.values()],
                           NATIVE_KEY: [asdict(r) for r in split.native.values()]}
    if split.partial:
        doc[LEFT_OUT_KEY] = [{"entry": n, "accounts": list(accts)}
                             for n, accts in split.left_out]
        doc[PENDING_KEY] = bool(split.pending)
        doc[ACCOUNT_RUN_KEY] = bool(split.account_run)
    return doc


def read_split(path: Path) -> Box18Split:
    """The split the run wrote (split_doc); its `native` rows when the
    document has them (an older taxjson's has none: split_state). A file
    that cannot be read or is not of that shape is an InputFileError
    naming it (exit 2 in a tool): its box 18 would be left out of the
    summaries."""
    from taxjson.lib.json_input import read_json_doc
    doc = read_json_doc(path, list_key=None, require_key="rows")
    out = Box18Split()
    _read_rows(path, doc["rows"], out.rows, "row")
    if NATIVE_KEY in doc:
        _read_rows(path, doc[NATIVE_KEY], out.native, f"{NATIVE_KEY} row")
    out.left_out, out.pending, out.account_run = _read_left_out(path, doc)
    return out


def _read_left_out(path: Path, doc: Mapping[str, Any]
                   ) -> Tuple[List[Tuple[int, List[str]]], bool, bool]:
    """(LEFT_OUT_KEY's entries, PENDING_KEY, ACCOUNT_RUN_KEY) of a split's
    document: none, False and False for a full run's, which has none of
    the keys; an InputFileError naming the file for one that is not of
    split_doc's shape (a split read as a whole one would leave the
    entries' box 18 in the dividends with no word)."""
    from taxjson.lib.json_input import InputFileError
    left, pending = doc.get(LEFT_OUT_KEY, []), doc.get(PENDING_KEY, False)
    account_run = doc.get(ACCOUNT_RUN_KEY, False)
    if not (isinstance(pending, bool) and isinstance(account_run, bool)
            and isinstance(left, list) and all(
            isinstance(e, dict) and isinstance(e.get("entry"), int)
            and not isinstance(e.get("entry"), bool)
            and isinstance(e.get("accounts"), list)
            and all(isinstance(a, str) for a in e["accounts"]) for e in left)):
        raise InputFileError(
            f"{path}: `{LEFT_OUT_KEY}` / `{PENDING_KEY}` / `{ACCOUNT_RUN_KEY}` "
            f"do not say which entries the run left out — re-run `tjs run`")
    return [(e["entry"], list(e["accounts"])) for e in left], pending, account_run


def _read_rows(path: Path, rows: Any, into: Dict[Tuple[str, str], Box18Row],
               what: str) -> None:
    """The Box18Rows of `rows` (a list of split_doc's row objects) into
    `into`, or an InputFileError naming the first that is not one."""
    from taxjson.lib.json_input import InputFileError
    for n, r in enumerate(rows if isinstance(rows, list) else [None]):
        if not (isinstance(r, dict) and set(r) == set(_ROW_TYPES)
                and all(_typed(r[k], t) for k, t in _ROW_TYPES.items())):
            raise InputFileError(
                f"{path}: {what} {n} is not a box 18 row "
                f"({', '.join(_ROW_TYPES)}) — re-run `tjs run`")
        row = Box18Row(**{k: float(v) if _ROW_TYPES[k] is float else v
                          for k, v in r.items()})
        into[(row.account, row.id)] = row


# Why a view's document carries no box 18 part (SPLIT_KEY's `why`; backlog
# TJ-5722): the run's split is missing, not the bytes the run wrote (edited,
# or an older taxjson's), damaged since so that it no longer reads as a
# split, the split of a run that was no full one (Box18Split `partial`:
# any `tjs run --account`, whether or not it left an entry out; a run
# stopped at corp-action elections too, when its record does not already
# say that run did not finish, which is SPLIT_STALE), or taxjson.toml names
# no [[capital_gains_dividends]].
(SPLIT_MISSING, SPLIT_STALE, SPLIT_UNREADABLE, SPLIT_PARTIAL, SPLIT_NO_ENTRIES) = (
    "missing", "stale", "unreadable", "partial", "no_entries")


class SplitStale(Exception):
    """The run's split (SPLIT_FILE) is missing, is not the one the last
    `tjs run` wrote, or is one a run that was no full run wrote
    (split_state): stale books, as the command's entry of the stale-books
    table treats them (cli/books_state). `code`: which (SPLIT_MISSING,
    SPLIT_STALE, SPLIT_UNREADABLE or SPLIT_PARTIAL: split_status)."""

    def __init__(self, why: str, code: str = SPLIT_STALE) -> None:
        super().__init__(why)
        self.code = code


def split_state(work: Path, cfg: dict) -> str:
    """Why `work`'s SPLIT_FILE is not the split a full `tjs run` of the
    project writes, "" when it is, when taxjson.toml names no
    [[capital_gains_dividends]] (no split is written) or when its entries
    cannot be read (the config's check says why): missing; bytes other than
    the ones the run that wrote it recorded (lib/records: edited, damaged
    or truncated since, or written by a run that did not finish); no
    NATIVE_KEY (an older taxjson's); or the split of a `tjs run --account`
    or of a run that left entries out (`partial`: no full run's). So a
    run's split that can no longer be read is stale books, as the
    stale-books table treats them (refused,
    exit 1, or warned of), not an input error: the run rebuilds it. A file
    with no record (not a run's: one written by hand, a work/ copied
    without work/.deps/) is not judged by its bytes (the books' own record
    is: cli/books_checks `_books_older_than_inputs`); one of those that
    cannot be read stops its reader (read_split, exit 2). Every check of
    the books asks it (the filing commands' refusal, the run-state banner
    of the views: backlog TJ-5674)."""
    return split_status(work, cfg)[1]


def split_status(work: Path, cfg: dict) -> Tuple[str, str]:
    """split_state's answer with which it is: ("", "") for a current split
    or none to judge; else (SPLIT_MISSING, why), (SPLIT_UNREADABLE, why)
    for a run's split changed since that no longer reads as one
    (read_split), (SPLIT_STALE, why) for one that does, or an older
    taxjson's (backlog TJ-5722), (SPLIT_PARTIAL, why) for the split of a
    run that was no full one (`_partial_why`: any `tjs run --account`, a
    run that left entries out). `why` is split_state's text, whichever."""
    if not has_entries(cfg):
        return "", ""
    try:
        entries_from_config(cfg)
    except CgDividendMapError:
        return "", ""
    from taxjson.lib.json_input import InputFileError
    from taxjson.lib.records import read_record, sha256_file
    p = Path(work) / SPLIT_FILE
    shown = f"work/{SPLIT_FILE}"
    if not p.is_file():
        return SPLIT_MISSING, (
            f"{shown} is missing: the T5 box 18 split of the "
            f"[[capital_gains_dividends]] entries a full `tjs run` writes")
    rec = read_record(p)
    if rec is not None and rec.get("out") != sha256_file(p):
        try:
            read_split(p)
            code = SPLIT_STALE
        except InputFileError:
            code = SPLIT_UNREADABLE
        return code, (f"{shown} is not the T5 box 18 split the last `tjs run` "
                      f"wrote (changed since, or that run did not finish)")
    try:
        import json
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", ""
    if isinstance(doc, dict) and NATIVE_KEY not in doc:
        return SPLIT_STALE, (f"{shown} was written by an older taxjson: it "
                             f"has no native-currency amounts")
    partial = _partial_why(doc) if isinstance(doc, dict) else ""
    if partial:
        return SPLIT_PARTIAL, f"{shown} {partial}"
    return "", ""


# split_state's words, after the file's name, on the split of a `tjs run
# --account` that left no entry out: the accounts it did not build keep an
# earlier run's reports (their `.sum`, their work/<account>_report.json),
# whose box 18 may be another split's.
ACCOUNT_RUN_WHY = ("was written by a `tjs run --account`: the reports of the "
                   "accounts that run did not build may hold another split")


def _partial_why(doc: Mapping[str, Any]) -> str:
    """What the split document `doc` of a run that was no full one says
    of it (LEFT_OUT_KEY, PENDING_KEY, ACCOUNT_RUN_KEY: split_doc), as
    split_state's text after the file's name; "" for a full run's. Read
    leniently (a key of another shape still says the split is not a whole
    one; read_split refuses it)."""
    left = doc.get(LEFT_OUT_KEY)
    if doc.get(PENDING_KEY):
        return (f"applies no [[{TABLE}]] entry: the run that wrote it stopped "
                f"at corp-action elections")
    if not left:
        # (it left no entry out, and built one account's reports only)
        return (ACCOUNT_RUN_WHY if doc.get(ACCOUNT_RUN_KEY) else "")
    named = []
    for e in left if isinstance(left, list) else []:
        accts = e.get("accounts") if isinstance(e, dict) else None
        if isinstance(e, dict) and "entry" in e:
            named.append(f"#{e['entry']}" + (
                f" ({', '.join(str(a) for a in accts)} not built)"
                if isinstance(accts, list) and accts else ""))
    return (f"leaves out [[{TABLE}]] {', '.join(named) or 'entries'}: the run "
            f"that wrote it was a `tjs run --account`")


def run_split(work: Path, cfg: dict) -> Optional[Box18Split]:
    """The run's split of taxjson.toml's [[capital_gains_dividends]]
    (SPLIT_FILE in `work`): the one figure every view takes (backlog
    TJ-5674). None without entries; SplitStale when split_state finds it
    missing, stale or the split of a run that was no full one; an entry
    that cannot be read is a CgDividendMapError, a split that cannot be
    read an InputFileError."""
    if not has_entries(cfg):
        return None
    entries_from_config(cfg)            # (an entry that cannot be read: said here)
    code, why = split_status(work, cfg)
    if why:
        raise SplitStale(why, code)
    return read_split(Path(work) / SPLIT_FILE)


# The key of a view's --json document that says whether the run's split was
# applied to it (`tjs divs-sum`, `tjs plot-tax`, `tjs slip-audit`: the views
# that warn on stale books and go on without a box 18 part; backlog TJ-5722).
# An added key: their schema_version stays.
SPLIT_KEY = "box18_split"


def split_applied(split: Optional[Box18Split],
                  stale: Optional[SplitStale] = None) -> Dict[str, Any]:
    """{SPLIT_KEY: its value}, for a view to add to its document: the one
    writer of the key, so every view has one shape: {"applied": true,
    "why": null} when the view took the run's `split`; else {"applied":
    false, "why": ...}: `stale`'s code (SPLIT_MISSING, SPLIT_STALE,
    SPLIT_UNREADABLE, SPLIT_PARTIAL), or SPLIT_NO_ENTRIES when there was
    no split to take (run_split's None: taxjson.toml names no
    [[capital_gains_dividends]]). A `split` of a run that was no full one
    (a `tjs run --account`, a run that left entries out) is never applied,
    whoever read it (SPLIT_PARTIAL).

    "applied" says the view took the split the last run wrote whole, not
    that the split is current: an entry edited since the run reads true
    here, under the view's warning that the inputs changed, while the
    filing commands refuse the books."""
    why = (stale.code if stale is not None
           else SPLIT_NO_ENTRIES if split is None
           else SPLIT_PARTIAL if split.partial else "")
    return {SPLIT_KEY: {"applied": not why, "why": why or None}}


def _typed(v: Any, t: type) -> bool:
    """`v` of type `t`, a float field taking an int (JSON's 100) but never
    a bool."""
    if t is float:
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, t)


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


def entries_without_books(cfg: dict, booked: Iterable[str]
                          ) -> List[Tuple[Entry, List[str]]]:
    """The entries that reach an account outside `booked` (the accounts
    with books), in order, each with those accounts: the one it names, or
    for an entry without `account` each account it is shared over
    (taxable_accounts; every account when none is typed), in the file's
    order. Its split over the books there would differ from a full
    run's (an amount shared over fewer dividends, an entry matching none),
    so `tjs run --account` leaves it out (box18_split's `omit`) and says
    so (TJ-5651's review)."""
    from taxjson.project.accounts import accounts_of
    have = set(booked)
    configured = list(accounts_of(cfg))
    dflt = taxable_accounts(cfg)
    shared = [a for a in configured if dflt is None or a in dflt]
    out: List[Tuple[Entry, List[str]]] = []
    for e in entries_from_config(cfg) or []:
        missing = [a for a in ([e.account] if e.account else shared)
                   if a not in have]
        if missing:
            out.append((e, missing))
    return out


def box18_split(cfg: dict, natives: Mapping[str, Sequence[dict]], *,
                date_of: Callable[[dict], str],
                accounts: Optional[Iterable[str]] = None,
                base_books: Optional[Path] = None,
                omit: Iterable[int] = ()) -> Optional[Box18Split]:
    """The T5 box 18 capital-gains dividends taxjson.toml's
    [[capital_gains_dividends]] names, row by row (account, tax date,
    currency, the box 18 part): the one answer
    divs-sum, the estimate (and plot-tax), `tjs sum`, carryover,
    close-year and slip-audit take (backlog TJ-5621), and the run writes
    for its summaries (SPLIT_FILE, TJ-5651). None without entries; an entry
    that cannot be applied is a CgDividendMapError naming it.

    `natives`: {account: its native book's rows} for every account in the
    books (an entry finds its rows in any year and account); `date_of`:
    the income (tax) date (lib/income_dating); `accounts`: only these
    accounts' rows (None: every account). The amounts are the native
    rows', or with `base_books` (the work/ folder) each account's base
    book's, in the base currency (the native row's id is the base row's).
    A base book that is missing or cannot be read is a Box18BookError,
    never left out. `omit`: the entries (their numbers) left out, which
    the caller says (`tjs run --account`: entries_without_books). The
    answer's `native` holds the native rows whatever `base_books`. None
    when has_entries says there are none (an empty table too)."""
    if not has_entries(cfg):
        return None
    entries = entries_from_config(cfg) or []
    skip = set(omit)
    entries = [e for e in entries if e.line not in skip]
    parts = _entry_shares(entries, ((a, t) for a, rows in natives.items()
                                    for t in rows),
                          date_of=date_of, default_accounts=taxable_accounts(cfg))
    share = {k: f for _e, _w, _h, frac in parts for k, f in frac.items()}
    whole = {k for _e, want, _h, frac in parts if want is None for k in frac}
    keep = None if accounts is None else set(accounts)
    out = Box18Split()
    named = sorted({a for a, _i in share})
    base = (None if base_books is None else
            {a: _base_rows(Path(base_books), a) for a in named})
    cents_of = None if base is None else {
        **_base_cents(parts, base, date_of),
        **_whole_base_cents(whole, base, date_of, taxable_accounts(cfg))}
    for acct in named:
        if keep is not None and acct not in keep:
            continue
        _split_book(out.native, acct, natives[acct], share, date_of, whole)
        if base is None:
            out.rows.update((k, r) for k, r in out.native.items() if k[0] == acct)
        else:
            _split_book(out.rows, acct, base[acct], share, date_of, whole,
                        cents_of=cents_of)
    return out


def _base_cents(parts: Sequence[EntryShare], base: Mapping[str, Sequence[dict]],
                date_of: Callable[[dict], str]) -> Dict[Tuple[str, str], float]:
    """{(account, row id): its box 18 in whole cents of the base currency}
    for each entry shared in cents, from the base books `base`. A row's
    exact part is the entry times its base amount over the rows' native
    total (its exact native share at its own rate), none for an account
    whose rows net to nothing in the entry's currency (it takes none of
    the entry: `_whole_cents`). The entry's total of those is rounded
    once, to the cent, then shared by largest remainder as the native
    split is: the accounts first (the earliest income date, then the
    name), then each account's rows (the income date, then the row id).
    The year's total is then the entry's exact total rounded once, and
    each account within a cent of its exact part (TJ-5993). An entry in
    the base currency keeps its native cents."""
    from fractions import Fraction
    out: Dict[Tuple[str, str], float] = {}
    for _e, want, hits, frac in parts:
        if want is None:
            continue
        idx = {a: {str(t.get("id")): t for t in base.get(a, ())
                   if t.get("action") == "DIVIDEND"} for a in {a for a, _t in hits}}
        held: Dict[str, Fraction] = {}
        keys: List[Tuple[str, str]] = []
        nat: List[Fraction] = []
        bas: List[Fraction] = []
        day: List[str] = []
        for a, t in hits:
            held[a] = held.get(a, Fraction(0)) + Fraction(M.of(row_amount(t)))
            b = idx[a].get(str(t.get("id")))
            if b is not None:
                keys.append((a, str(t.get("id"))))
                nat.append(Fraction(M.of(row_amount(t))))
                bas.append(Fraction(M.of(row_amount(b))))
                day.append(str(date_of(t) or ""))
        if nat == bas:
            out.update((k, float(frac[k][1] or 0.0)) for k in keys)
            continue
        total = sum(held.values(), Fraction(0))
        exact = [want * b / total if held[k[0]] else Fraction(0)
                 for k, b in zip(keys, bas)]
        rows_of: Dict[str, List[int]] = {}
        for i, (a, _r) in enumerate(keys):
            rows_of.setdefault(a, []).append(i)
        of_acct = {a: sum((exact[i] for i in ix), Fraction(0)) for a, ix in rows_of.items()}
        per = _largest_remainder(
            math.floor(sum(of_acct.values(), Fraction(0)) + Fraction(1, 2)), of_acct,
            key=lambda a: (min(day[i] for i in rows_of[a]), a))
        for a, ix in rows_of.items():
            got = ({i: 0 for i in ix} if not of_acct[a] else _largest_remainder(
                per[a], {i: per[a] * exact[i] / of_acct[a] for i in ix},
                key=lambda i: (day[i], keys[i][1])))
            for i, c in got.items():
                out[keys[i]] = c / 100
    return out


def _whole_base_cents(whole: Set[Tuple[str, str]], base: Mapping[str, Sequence[dict]],
                      date_of: Callable[[dict], str], taxable: Optional[Set[str]]
                      ) -> Dict[Tuple[str, str], float]:
    """{(account, row id): its box 18 in whole cents of the base currency}
    for the rows an entry names whole (`whole`), from the base books
    `base`: per tax year over every such row of every entry, the taxable
    accounts apart from the others (`taxable`; None: all together), the
    rows' exact total rounded once, half a cent away from zero, then shared
    by largest remainder of the rows' own amounts: the accounts first (the
    earliest income date, then the name), then each account's rows (the
    income date, then the row id). The year's box 18 over the taxable
    accounts is then their whole rows' exact total rounded once, however
    many entries name the rows and whatever the sign of the total, and
    each account is within a cent of its rows' exact total: every view
    adds the accounts' cents, where each row unrounded read two accounts'
    13.5135 as 13.51 + 13.51 in `tjs sum` (each account rounded) and 27.03
    in the estimate (the year rounded; backlog TJ-6106). In their own
    currency the rows stay whole: a part is the row's amount (divs-sum,
    slip-audit)."""
    from fractions import Fraction
    pools: Dict[Tuple[str, bool], List[Tuple[str, str, Fraction, str]]] = {}
    for a in sorted({a for a, _i in whole}):
        for t in base.get(a, ()):
            rid = str(t.get("id"))
            if t.get("action") == "DIVIDEND" and (a, rid) in whole:
                day = str(date_of(t) or "")
                pools.setdefault((day[:4], taxable is None or a in taxable), []).append(
                    (a, rid, Fraction(M.of(row_amount(t))) * 100, day))
    out: Dict[Tuple[str, str], float] = {}
    for rows in pools.values():
        out.update(_pool_cents(rows))
    return out


def _pool_cents(rows: Sequence[Tuple[str, str, Any, str]]) -> Dict[Tuple[str, str], float]:
    """One pool of `_whole_base_cents`, `rows` (account, row id, its exact
    amount in cents, a Fraction, its income date): {(account, row id): its
    cents, in the base currency's units}."""
    from fractions import Fraction
    held: Dict[str, Fraction] = {}
    first: Dict[str, str] = {}
    for a, _r, x, d in rows:
        held[a] = held.get(a, Fraction(0)) + x
        first[a] = min(first.get(a, d), d)
    total = sum(held.values(), Fraction(0))
    want = (1 if total >= 0 else -1) * math.floor(abs(total) + Fraction(1, 2))
    per = _largest_remainder(want, held, key=lambda a: (first[a], a))
    out: Dict[Tuple[str, str], float] = {}
    for a in held:
        got = _largest_remainder(per[a], {i: r[2] for i, r in enumerate(rows) if r[0] == a},
                                 key=lambda i: (rows[i][3], rows[i][1]))
        out.update(((a, rows[i][1]), c / 100) for i, c in got.items())
    return out


def _base_rows(work: Path, acct: str) -> Sequence[dict]:
    """`acct`'s base book rows, or Box18BookError naming the book."""
    from taxjson.lib.json_input import read_work_doc
    p = work / f"{acct}_base.json"
    try:
        return read_work_doc(p).get("transactions") or []
    except (OSError, ValueError) as e:
        raise Box18BookError(acct, p, e) from None


def _split_book(out: Dict[Tuple[str, str], Box18Row], acct: str, book: Sequence[dict],
                share: Dict[Tuple[str, str], Share],
                date_of: Callable[[dict], str], whole: Set[Tuple[str, str]], *,
                cents_of: Optional[Mapping[Tuple[str, str], float]] = None) -> None:
    """Add `acct`'s named DIVIDEND rows of `book` to `out`. An amount's
    share (`shares`' cents) is the native row's box 18 as allocated; with
    `cents_of` (`_base_cents`, `_whole_base_cents`), `book` is the base
    book and a row's box 18 is its cents there. "all" (or an amount of at
    least the rows: `whole`) is the row whole, in the base book its cents."""
    from taxjson.characterize.income_dating import is_canadian_issuer
    for t in book:
        if t.get("action") != "DIVIDEND":
            continue
        rid, d = str(t.get("id")), str(date_of(t) or "")
        amt = row_amount(t)
        s = share.get((acct, rid))
        if s is None:
            continue
        f, cents = s
        box = (cents_of[(acct, rid)] if cents_of is not None and (acct, rid) in cents_of
               else amt * f if cents is None else cents if cents_of is None
               else M.shown(amt * f, 2) + 0.0)
        out[(acct, rid)] = Box18Row(
            acct, rid, str(t.get("symbol") or ""), str(t.get("currency") or "?"),
            d, amt, box, is_canadian_issuer(t), (acct, rid) in whole)
