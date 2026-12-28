"""Filing positions against the loss rule: `.tt` ALLOWLOSS lines.

The superficial-loss rule (Canada, s.54) and the wash-sale rule (USA,
§1091) are applied by the engines as the law's mechanical test. A user
may take a filing position against one specific denial (a replacement
counted inside the 30 days from the settlement date and outside them
from the trade date, say). That position is declared, never inferred:

    ALLOWLOSS <sale date> <symbol> [<qty>] [settled=<date>] reason="<text>"

one line in a `.tt` file of the TAXABLE account that realised the loss,
date first like the other dated lines (JOURNAL, RENAME). The reason is
required. The line names ONE sale: its date (trade or settlement date),
its symbol as the books spell it, and, when two sales of that symbol on
that day would both be denied, its units; with `settled=`, the date is
the trade date only and the sale settled on that date (TJ-6063).

What the engines do with it (tax-logic CA-SL-18 / US-WASH-25): the
denial is not applied to that sale — the loss stays allowed, the
replacement's ACB / basis is NOT raised by it (no double benefit) and
its holding period is not tacked (US). Everything else is computed as
without the line: the replacement units the denial would have used are
still used by it (every other sale's verdict is unchanged), and each
gains file records what the rule would have denied and why
(`loss_overrides`, and `loss_override` on the sale's rows).

What the run does: a line that matches no denied loss, or several,
stops it with a message naming the line (`problems`); every position
is said once per run as a Warning (`warning_message`), listed in
`tjs sum` (FILING POSITIONS, `filing_positions` in --json), in
`tjs wash-sales` and in the checklist's filing-positions step.

The run writes the project's lines to work/loss_overrides.json (STATE)
before any gains pass; every engine run of the project's books gets
them through `--loss-overrides` (`flags`).
"""
from __future__ import annotations


import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from taxjson.lib.futures_prefixes import canonical_futures_symbol
from taxjson.lib.loss_override_note import KEYWORD, SETTLED_KEY, _is_date, _money, parse_line
from taxjson.lib.sale_groups import disposition_groups
from taxjson.model import money as M

if TYPE_CHECKING:
    from decimal import Decimal

STATE = "loss_overrides.json"
SCHEMA = 1

STATUS_APPLIED = "applied"
STATUS_UNMATCHED = "unmatched"
STATUS_AMBIGUOUS = "ambiguous"

# Units: the pool's own tolerance is far below this; a declared quantity
# is what the broker printed. RELATIVE to the units: an absolute floor of
# 0.000001 let a line naming 0.00010050 units of a coin name a sale of
# 0.00010000 (backlog TJ-0921).
_QTY_TOL = 1e-6
# A sale this many calendar days from the line's date (by trade or
# settlement date) is "near" for the no-match message: the settlement
# gap (T+1, T+2 before May 2024) over a weekend.
NEAR_DAYS = 4
# The day's trades the no-match message lists besides the same root's
# (those are always listed).
DAY_SHOWN = 12


class LossOverrideError(ValueError):
    """One or more ALLOWLOSS lines cannot be read (each named)."""


# ---------------------------------------------------------- the project


def read_project(root: Path, accounts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every ALLOWLOSS line of the accounts' .tt files, in account order
    (each with `account` and `where`, "inputs/<acct>/<file>:<line>").
    Raises LossOverrideError listing each line that cannot be used: a
    malformed one, one in a sheltered account (its losses are not on
    the return), two lines naming the same sale."""
    from taxjson.lib.tt_format import tt_lines
    from taxjson.lib.cli_diag import read_text_utf8
    from taxjson.lib.dated_events import _where, tt_files
    # The project layer only here: the engine imports this module for the
    # plan and the records and loads no project module (TJ-4069;
    # tests/test_engine_layout.py).
    from taxjson.lib import project_layout as _PL
    from taxjson.project.accounts import configured_accounts
    out: List[Dict[str, Any]] = []
    problems: List[str] = []
    seen: Dict[Tuple, str] = {}
    # An entry that is no table is no account: its lines are not "not
    # taxable" (the config check names it).
    tables = configured_accounts(accounts)
    for acct in sorted(accounts or {}):
        typed = tables.get(acct)
        for tt in tt_files(_PL.inputs_dir(Path(root)) / acct):
            try:
                text = read_text_utf8(tt)
            except (OSError, ValueError):
                continue        # the .tt stage names an unreadable file
            for n, raw in enumerate(tt_lines(text), 1):
                if KEYWORD not in raw:
                    continue
                where = _where(acct, tt, n)
                try:
                    p = parse_line(raw, where)
                except ValueError as e:
                    problems.append(str(e))
                    continue
                if p is None:
                    continue
                if typed is not None and not typed.taxable:
                    problems.append(
                        f"{where}: {KEYWORD} names a loss on your return; "
                        f"account {acct} is {typed.type or 'not taxable'}"
                        f" (a registered account's losses are not on the "
                        f"return) — put the line in the taxable account that "
                        f"sold: {p['line']!r}")
                    continue
                k = (acct, p["date"], p["symbol"], p["qty"], p.get("settled"))
                if k in seen:
                    problems.append(
                        f"{where}: the same sale is named twice ({seen[k]} "
                        f"too) — keep one line: {p['line']!r}")
                    continue
                seen[k] = where
                p.update(account=acct, where=where)
                out.append(p)
    if problems:
        raise LossOverrideError("\n".join(problems))
    return out


# ------------------------------------------------------------ the state

def state_path(cache: Path) -> Path:
    return Path(cache) / STATE


def write_state(cache: Path, items: Sequence[Dict[str, Any]]) -> None:
    """work/loss_overrides.json: the run's lines. Rewritten only when
    they change (a declared input of the gains); a project that never
    had a line never gets the file, one whose lines were deleted keeps
    an empty list (its mtime tells the cached gains to rebuild).
    Written through safe_write: a symlink at the name (to a file outside
    the project, or dangling) is replaced by the state file, never
    written through (GitHub issue #19)."""
    from taxjson.lib.safe_write import note_unchanged, write_atomic
    p = state_path(cache)
    if not items and not p.exists():
        return
    text = json.dumps({"schema_version": SCHEMA,
                       "overrides": list(items)}, indent=2) + "\n"
    # (unchanged: noted as written, TJ-6186)
    if note_unchanged(p, text):
        return
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_atomic(p, text)


def read_state(cache: Path) -> List[Dict[str, Any]]:
    """The lines the last run recorded ([] when none or unreadable)."""
    try:
        return load_file(state_path(cache))
    except (OSError, ValueError):
        return []


def load_file(path) -> List[Dict[str, Any]]:
    """The overrides of a --loss-overrides file (the state's form, or a
    bare list). Raises ValueError on a file that is not one, or on an
    entry whose quantity, when given, is not a finite number of units
    above 0, as an ALLOWLOSS line's (loss_override_note.parse_line): a
    JSON number, or a string of one in plain digits (`_entry_qty`); or
    whose `settled`, when given, is not a date on or after its own
    (`_entry_settled`, TJ-6063)."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    items = doc.get("overrides") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise ValueError(f"{path}: not a loss-overrides file")
    out = []
    for i, it in enumerate(items):
        if not (isinstance(it, dict) and it.get("account")
                and it.get("date") and it.get("symbol")
                and str(it.get("reason") or "").strip()):
            raise ValueError(f"{path}: entry {i + 1} needs account, date, "
                             f"symbol and reason")
        # The symbol as the books spell it: a future's `/` or `\` prefix
        # is `F:`, as an ALLOWLOSS line's (backlog TJ-5150).
        out.append(dict(it, where=it.get("where") or f"{path}#{i + 1}",
                        symbol=_entry_symbol(it["symbol"], path, i + 1),
                        qty=_entry_qty(it.get("qty"), path, i + 1),
                        settled=_entry_settled(it, path, i + 1)))
    return out


# A quantity given as a string: digits, a point, a sign, an exponent; no
# `_` (Python's float reads `1_00` as 100), no thousands comma, no word.
_QTY_TEXT_RE = re.compile(r"[0-9.eE+-]+")


def _entry_symbol(raw: Any, path, n: int) -> Any:
    """An entry's symbol with a future's `/` or `\\` prefix `F:`; one
    that names no contract (`//QZM26.US`) refuses the entry, naming it."""
    try:
        return canonical_futures_symbol(raw)
    except ValueError as e:
        raise ValueError(f"{path}: entry {n}: {e}") from None


def _entry_qty(raw: Any, path, n: int) -> Optional[float]:
    """An entry's units sold (None when not given: the line names the
    sale by its date and symbol alone). `Infinity` matched every sale as
    equal and a 0 skipped the units test, so either widened the override
    to a sale it did not name (backlog TJ-4999): refused, as a bool, a
    NaN, a word, `1,000` or `1_00` is (the ALLOWLOSS line refuses the
    last too)."""
    if raw is None or raw == "":
        return None
    try:
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)) \
                or (isinstance(raw, str) and not _QTY_TEXT_RE.fullmatch(raw)):
            raise ValueError(raw)
        q = abs(float(raw))
    except (ValueError, OverflowError):
        q = None
    if q is None or not math.isfinite(q) or q == 0:
        raise ValueError(f"{path}: entry {n}: qty {raw!r} is not a number "
                         f"of units sold (a finite number above 0, or "
                         f"null when the line gives none)")
    return q


def _entry_settled(it: Dict[str, Any], path, n: int) -> Optional[str]:
    """An entry's settlement date (None when not given: the line names
    the sale by a date that may be its trade or its settlement date); a
    value that is not a YYYY-MM-DD date on or after the entry's date
    refuses the entry, as the ALLOWLOSS line does (TJ-6063): a malformed
    one never reads as none, which names more."""
    raw = it.get("settled")
    if raw is None:
        return None
    if not (isinstance(raw, str) and _is_date(raw)
            and raw >= str(it.get("date"))):
        raise ValueError(f"{path}: entry {n}: settled {raw!r} is not the "
                         f"sale's settlement date (a YYYY-MM-DD date on or "
                         f"after its date, or null when the line gives none)")
    return raw


def flags(cache: Path) -> List[str]:
    """The engine flag for the project's lines ([] when none)."""
    return (["--loss-overrides", str(state_path(cache))]
            if read_state(cache) else [])


# ------------------------------------------------- engine-side matching

class _Reading:
    """The rows read into sales by one grouping (`groups`): each row's
    sale, and each sale's units and fill count over ALL its fills (2026-10
    audit #88: fills of one sale settling on different days let a line
    dated one fill's settle day name that fill alone). The units exactly
    as the rows hold them: a line the messages give carries the sale's
    own units (backlog TJ-6108)."""

    def __init__(self, rows: List[Any],
                 groups: Callable[[List[Any]], Dict[int, int]]):
        self.of = groups(rows)
        self.units: Dict[int, Decimal] = {}
        self.count: Dict[int, int] = {}
        for t in rows:
            g = self.of.get(id(t))
            if g is not None:
                self.units[g] = self.units.get(g, M.of(0)) + M.of(t.quantity or 0)
                self.count[g] = self.count.get(g, 0) + 1

    def key(self, t: Any) -> int:
        """Row `t`'s sale (a row of its own the grouping leaves out)."""
        return self.of.get(id(t), id(t))

    def total(self, s: List[Any]) -> float:
        """Sale `s`'s units, over all its fills."""
        g = self.of.get(id(s[0]))
        return float(self.units[g] if g is not None
                     else M.exact_sum(t.quantity for t in s))

    def fills(self, s: List[Any]) -> int:
        """Sale `s`'s fill count."""
        g = self.of.get(id(s[0]))
        return self.count[g] if g is not None else len(s)

    def whole(self, trades: Sequence[Any], s: List[Any]) -> List[Any]:
        """Every row among `trades` of the sale row `s[0]` is in."""
        k = self.key(s[0])
        return [t for t in trades if self.key(t) == k]

    def names(self, trades: Sequence[Any], day: str, symbol: str,
              qty: Optional[float], settled: Optional[str]) -> List[List[Any]]:
        """The whole sales of `symbol` among `trades` a line of `day`
        (its `settled=` and units `qty` when given) names before the
        denial: every fill matching its dates (`_on`), the sale's total
        its units."""
        return [s for s in _sales_on(trades, self, day, symbol, settled)
                if len(s) == self.fills(s)
                and (not qty or _same_units(self.total(s), qty))]


class Plan:
    """Which rows each override may name: `row_of` {row id: override
    index}; `groups` {index: [[rows of one sale], ...]} — the candidate
    sales; `day_rows` {index: [the account's trades that day]} for the
    message when none is denied."""

    def __init__(self, overrides: Sequence[Dict[str, Any]]):
        self.overrides = list(overrides)
        self.row_of: Dict[str, int] = {}
        self.groups: Dict[int, List[List[Any]]] = {}
        self.day_rows: Dict[int, List[Any]] = {}
        # {index: [units of each same-day sale one of whose fills, not
        # the sale, has the declared quantity]} (the message's hint).
        self.fill_of: Dict[int, List[float]] = {}
        # {index: [the account's sales of the line's root, on any
        # listing, a few days off (NEAR_DAYS)]} (the message's hint).
        self.near_rows: Dict[int, List[Any]] = {}
        # {index: [(settlement date, units, row ids) of each sale of the
        # symbol traded on the line's date, when they settle on
        # different days and their units add to the declared quantity]}
        # (the message's hint: such fills are separate sales since
        # TJ-5995; summarize and stamp_entries add each one's denied
        # amount).
        self.settle_apart: Dict[int, List[Tuple[str, float, List[str]]]] = {}
        # {index: the account's trades} and the rows read into sales by
        # the engine's grouping: summarize works out from them the line
        # that names each sale alone (`_line_of`, backlog TJ-6046,
        # TJ-6063).
        self.trades: Dict[int, List[Any]] = {}
        self.now: Optional[_Reading] = None
        # {index: [the trade date of each sale only some of whose fills
        # the line's dates match]}: a grouping that keeps a trade day's
        # fills settling apart in one sale (the US's, TJ-6045) has such
        # sales; the line names none of them (a line names a whole sale).
        self.some_fills: Dict[int, List[str]] = {}
        # With a grouping that keeps a trade day's fills settling apart in
        # one sale (the US's), {index: [(rows, how) of each sale the line
        # touches and does not name]}: how is "dates" (its dates match
        # only some fills), "fill" (its units are one fill's), "settled
        # <date>" (the units of the fills settling that day) or "units" (a
        # sale traded on its date, of other units): the message gives the
        # sale's own line (TJ-6045); summarize keeps the disposals.
        self.part: Dict[int, List[Tuple[List[Any], str]]] = {}

    def __bool__(self) -> bool:
        return bool(self.overrides)


def _same_units(a: float, q: float) -> bool:
    """Units `a` are the line's `q` (the plan's tolerance)."""
    return abs(abs(a) - q) <= _QTY_TOL * max(abs(a), q)


def _on(t: Any, day: str, settled: Optional[str]) -> bool:
    """Row `t` is one a line of `day` names: traded or settled on it;
    with `settled`, traded on `day` and settled on `settled` (TJ-6063)."""
    st = t.date_settle or t.date
    if settled is None:
        return day in (t.date, st)
    return (t.date, st) == (day, settled)


def _sales_on(trades: Sequence[Any], rd: _Reading, day: str,
              symbol: str, settled: Optional[str] = None) -> List[List[Any]]:
    """The sales (each its rows, by reading `rd`) of `symbol` among
    `trades` whose rows a line of `day` (and `settled`) names (`_on`):
    what the line names before its units, once every fill of each
    matches (`some_fills`)."""
    by_g: Dict[int, List[Any]] = {}
    for t in trades:
        if t.symbol == symbol and _on(t, day, settled):
            by_g.setdefault(rd.key(t), []).append(t)
    return list(by_g.values())


def _settles(s: Sequence[Any]) -> List[str]:
    """The days sale `s`'s fills settle on, in order."""
    return sorted({str(t.date_settle or t.date) for t in s})


# The order a sale's lines are tried in (`_alone_dates`' kinds): a line
# naming several denied sales gives each its trade date, with `settled=`
# where that date names another (the owner's decision on backlog
# TJ-6063); the total of sales settling apart gives each its settlement
# date first, as TJ-5995's message says, then the others; a sale a US
# line touches without naming it (`_brief`) is given a line as one of
# several (TJ-6045).
ALONE_ORDER = {"several": ("trade", "both"),
               "apart": ("settle", "trade", "both")}


def _alone_dates(s: List[Any], total: float, kinds: Sequence[str]
                 ) -> List[Tuple[str, Optional[float], Optional[str]]]:
    """Sale `s`'s lines, each (date, units or None, settled or None), in
    the order of `kinds`: its trade date with its units `total`
    ("trade"); when every fill settles on one day (a US sale's fills
    may settle apart: no line of a settlement date names it), that date
    ("settle", when not its trade date) and its trade date with
    `settled=` it ("both") (backlog TJ-6046, TJ-6063)."""
    day, days = str(s[0].date), _settles(s)
    one = days[0] if len(days) == 1 else None
    lines: Dict[str, Tuple[str, Optional[float], Optional[str]]] = {"trade": (day, total, None)}
    if one is not None:
        lines["both"] = (day, total, one)
        if one != day:
            lines["settle"] = (one, total, None)
    return [lines[k] for k in kinds if k in lines]


def _part_how(s: List[Any], q: float, day: str) -> Optional[str]:
    """How units `q` touch sale `s` they do not name: one fill's
    ("fill"), the fills' settling on one day ("settled <date>") or,
    for a sale traded on the line's date `day`, other units ("units");
    None otherwise (TJ-6045)."""
    if any(_same_units(float(t.quantity), q) for t in s):
        return "fill"
    by: Dict[str, List[Any]] = {}
    for t in s:
        by.setdefault(str(t.date_settle or t.date), []).append(t.quantity)
    hit = [x for x, f in sorted(by.items()) if _same_units(float(M.exact_sum(f)), q)]
    if hit:
        return f"settled {hit[0]}"
    return "units" if str(s[0].date) == day else None


def plan(overrides: Sequence[Dict[str, Any]], rows_in_order: Iterable[Any],
         groups: Callable[[List[Any]], Dict[int, int]] = disposition_groups) -> Plan:
    """Resolve each override to the sales it can name in `rows_in_order`
    (the engine's processing order): rows of its account and symbol
    traded or settled on its date (with `settled`, traded on its date and
    settled on that one, TJ-6063), grouped into sales by the engine's
    `groups` — Canada's formula by default (lib/sale_groups.
    disposition_groups: one account's uninterrupted same-day sell-down
    that settles on one day is one sale); the US engine passes its own,
    a trade day's sell-down whatever day each fill settles (TJ-6045) —,
    kept when every fill of the sale matches (`some_fills`) and the
    sale's total units equal the declared quantity (one fill's units name
    no sale: a line overrides a whole sale or none). With the US's
    grouping, `part` keeps what a line touches without naming it."""
    pl = Plan(overrides)
    if not pl:
        return pl
    rows = list(rows_in_order)
    now = pl.now = _Reading(rows, groups)
    for i, ov in enumerate(pl.overrides):
        d, settled = ov["date"], ov.get("settled")
        trades = pl.trades[i] = [
            t for t in rows if t.account == ov["account"]
            and t.action in ("BUYSELL", "ASSIGN") and abs(float(t.quantity or 0)) > 0]
        # The day's trades: with `settled=` the line's date is the trade
        # date only (TJ-6063).
        mine = [t for t in trades
                if (t.date == d if settled else d in (t.date, t.date_settle or t.date))]
        pl.day_rows[i] = mine
        root = listing_root(ov["symbol"])
        today = {id(t) for t in mine}
        pl.near_rows[i] = [
            t for t in trades
            if root and id(t) not in today and float(t.quantity) < 0
            and _near(d, t.date, t.date_settle or t.date)
            and listing_root(t.symbol) == root]
        sales = _sales_on(mine, now, d, ov["symbol"], settled)
        # A sale only some of whose fills the line's dates match names
        # nothing; the message gives its line (TJ-6045).
        part = [(now.whole(trades, s), "dates") for s in sales if len(s) != now.fills(s)]
        pl.some_fills[i] = [str(s[0].date) for s, _h in part]
        sales = [s for s in sales if len(s) == now.fills(s)]
        q = ov.get("qty")
        if q:
            # The units name a WHOLE sale: its total. A quantity equal
            # to one fill of a several-fill sale used to name the whole
            # sale (pre-release review) — a line written for one fill
            # overrode the denial on all of them. Such a line names no
            # sale; the message says which sale the fill belongs to.
            whole = [s for s in sales if _same_units(now.total(s), q)]
            sold = [s for s in sales
                    if now.total(s) < 0 and str(s[0].date) == d]
            if (not whole and len(sold) > 1
                    and len({s[0].date_settle or s[0].date for s in sold}) > 1
                    and _same_units(sum(now.total(s) for s in sold), q)):
                pl.settle_apart[i] = [(str(s[0].date_settle or s[0].date),
                                       abs(now.total(s)), [t.id for t in s])
                                      for s in sold]
            pl.fill_of[i] = [
                abs(now.total(s)) for s in sales
                if not _same_units(now.total(s), q) and now.fills(s) > 1
                and any(_same_units(float(t.quantity), q) for t in s)]
            part += [(s, how) for s in sales if not _same_units(now.total(s), q)
                     for how in [_part_how(s, q, d)] if how]
            sales = whole
        if groups is not disposition_groups:
            pl.part[i] = part
        pl.groups[i] = sales
        for s in sales:
            for t in s:
                # A row two overrides name: the first keeps it (the run
                # refuses two lines of one sale before the engine).
                pl.row_of.setdefault(t.id, i)
    return pl


def listing_root(sym: Any) -> str:
    """The root a share listing's spellings share (QZL.TO, QZL.US and a
    bare QZL: QZL; a class share keeps its letter, QZL.B.TO: QZL.B); ""
    for an option (its own contract, never a spelling of a share)."""
    from taxjson.lib.option_symbols import is_option_symbol
    from taxjson.lib.map_hygiene import symbol_root
    sym = str(sym or "").upper()
    if not sym or is_option_symbol(sym):
        return ""
    return symbol_root(sym)[0]


def _near(day: str, *dates: str) -> bool:
    """`day` within NEAR_DAYS of any of `dates` (and not one of them)."""
    for x in dates:
        n = _days(day, x)
        if n is not None and 0 < abs(n) <= NEAR_DAYS:
            return True
    return False


def _trade(t, symbol: str) -> Dict[str, Any]:
    return {"symbol": t.symbol, "date": t.date,
            "date_settle": t.date_settle or t.date,
            "qty": float(t.quantity),
            "same_root": bool(listing_root(symbol))
            and listing_root(t.symbol) == listing_root(symbol)}


def _day_trades(symbol: str, rows: Sequence[Any]) -> List[Dict[str, Any]]:
    """The day's trades for the no-match message: every trade of the
    line's root, on any listing, first and never cut; then the others
    in the engine's order, DAY_SHOWN in all (a busy day's list cut at a
    fixed count once left out the very sale the line meant)."""
    recs = [_trade(t, symbol) for t in rows]
    same = [r for r in recs if r["same_root"]]
    rest = [r for r in recs if not r["same_root"]]
    return same + rest[:max(0, DAY_SHOWN - len(same))]


def new_record() -> Dict[str, Any]:
    return {"qty": 0.0, "loss": M.of(0.0), "disallowed": M.of(0.0),
            "permanent": M.of(0.0), "replacements": []}


# A gain row's own share of the denial the rule would have made, as the
# US walk leaves it on the row ([disallowed, permanent]): a sale over
# several lots is several rows with one id, each lot matched on its own,
# so the fill's record (`rows`) is not each row's. stamp_entries reads
# the keys and takes them off, so no gains file carries them. A Canadian
# row is one per fill: its share is the fill's (TJ-3095).
ROW_DISALLOWED = "_ov_disallowed"
ROW_PERMANENT = "_ov_permanent"


def row_share(e: Dict[str, Any]) -> Optional[List[Any]]:
    """The share the walk left on gain row `e` (ROW_DISALLOWED,
    ROW_PERMANENT), taken off the row and rounded like `rows`; None
    when it left none."""
    if ROW_DISALLOWED not in e:
        return None
    return [M.present(e.pop(k, M.of(0.0)), 6)
            for k in (ROW_DISALLOWED, ROW_PERMANENT)]


def add_replacement(rec: Dict[str, Any], trg: Any, units: float, amount: Decimal,
                    holder: str) -> None:
    """One replacement the denial would have used (merged per row)."""
    for r in rec["replacements"]:
        if r["id"] == trg.id:
            r["units"] += units
            r["amount"] += amount
            return
    rec["replacements"].append({
        "id": trg.id, "date": trg.date,
        "date_settle": trg.date_settle or trg.date,
        "account": trg.account, "symbol": trg.symbol,
        "units": units, "amount": amount, "holder": holder})


def _days(a: str, b: str) -> Optional[int]:
    try:
        return (datetime.strptime(str(b)[:10], "%Y-%m-%d")
                - datetime.strptime(str(a)[:10], "%Y-%m-%d")).days
    except ValueError:
        return None


def _denied_amount(would: Dict[Optional[str], Dict[str, Any]],
                   entries: Iterable[Dict[str, Any]]) -> Callable[[List[str]], Decimal]:
    """A sale's (its row ids) denied amount: a row a line names by what
    the rule would deny (`would`), any other by the `disallowed_amount`
    its gain rows booked (`entries`)."""
    booked: Dict[Any, Any] = {}
    for e in entries:
        if e.get("id") is not None and e.get("disallowed_amount"):
            booked[e["id"]] = booked.get(e["id"], M.of(0.0)) + M.of(e["disallowed_amount"])

    def amount(ids: List[str]) -> Decimal:
        return sum(((M.of(would[r]["disallowed"]) if r in would else booked.get(r, M.of(0.0)))
                    for r in ids), M.of(0.0))
    return amount


def _denied(would: Dict[Optional[str], Dict[str, Any]],
            entries: Iterable[Dict[str, Any]]) -> Callable[[List[str]], bool]:
    """Whether a sale (its row ids) is denied: a row a line names by what
    the rule would deny (`would`), any other by the `disallowed_amount`
    its gain rows booked (`entries`)."""
    amount = _denied_amount(would, entries)

    def denied(ids: List[str]) -> bool:
        return any(amount([r]) > M.of(0.005) for r in ids)
    return denied


LineOf = Optional[Tuple[str, Optional[float], Optional[str]]]


def _line_of(pl: Plan, i: int, s: List[Any], denied: Callable[[List[str]], bool],
             order: Sequence[str]) -> LineOf:
    """The first of sale `s`'s lines (`_alone_dates`, in `order`) that
    names it and no other denied sale: (date, units or None, settled or
    None); None when another denied sale shares each (backlog TJ-6046,
    TJ-6063, TJ-6045)."""
    rd = pl.now
    if rd is None:
        return None
    trades, sym, ids = pl.trades.get(i, []), str(s[0].symbol), {t.id for t in s}
    for day, qty, settled in _alone_dates(s, abs(rd.total(s)), order):
        named = rd.names(trades, day, sym, qty, settled)
        if not any({t.id for t in x} != ids and denied([t.id for t in x]) for x in named):
            return day, qty, settled
    return None


def _sale_record(s: List[Any], would: Dict[Optional[str], Dict[str, Any]]
                 ) -> Dict[str, Any]:
    """A named sale as the gains file records it: its rows, dates, units,
    loss, what the rule would deny and each replacement it would use
    (`settles`: the days its fills settle on, when more than one)."""
    recs = [(t, would[t.id]) for t in s if t.id in would]
    first = s[0]
    reps: Dict[str, Dict[str, Any]] = {}
    for _t, r in recs:
        for rp in r["replacements"]:
            cur = reps.setdefault(rp["id"], dict(rp, units=0.0,
                                                 amount=M.of(0.0)))
            cur["units"] += rp["units"]
            cur["amount"] += rp["amount"]
    for rp in reps.values():
        rp["days_settle"] = _days(first.date_settle or first.date,
                                  rp["date_settle"])
        rp["days_trade"] = _days(first.date, rp["date"])
        rp["units"] = M.units(rp["units"], 9)
        rp["amount"] = M.present(rp["amount"], 6)
    dis = sum(r["disallowed"] for _t, r in recs)
    perm = sum(r["permanent"] for _t, r in recs)
    out = {
        "ids": [t.id for t in s],
        "account": first.account, "symbol": first.symbol,
        "date": first.date,
        "date_settle": first.date_settle or first.date,
        # The sale's own units, whole: cut to nine places, a coin
        # sale of 0.0000123456 was advised as 1.2346e-05, which
        # names no sale (backlog TJ-6108).
        "qty": abs(float(M.exact_sum(t.quantity for t in s))),
        "loss_units": M.units(sum(r["qty"] for _t, r in recs), 9),
        "loss": M.present(sum(r["loss"] for _t, r in recs), 6),
        "would_disallow": M.present(dis, 6),
        "would_permanent": M.present(perm, 6),
        "would_defer": M.present(dis - perm, 6),
        "replacements": sorted(reps.values(),
                               key=lambda r: (r["date"], r["id"])),
        # Each fill's own share (a several-fill sale's rows
        # each carry theirs: the per-row notes sum to the
        # sale's). A US fill over several lots is several rows
        # with one id: each carries its own (row_share).
        "rows": {t.id: [M.present(x, 6) for x in (r["disallowed"],
                                                  r["permanent"])]
                 for t, r in recs},
    }
    if len(_settles(s)) > 1:
        out["settles"] = _settles(s)
    return out


def _brief(pl: Plan, i: int, s: List[Any], amount: Callable[[List[str]], Decimal],
           denied: Callable[[List[str]], bool]) -> Dict[str, Any]:
    """A sale of the engine's grouping for a message: its trade date, the
    days its fills settle on, units, denied amount and the line that
    names it alone (`ALONE_ORDER["several"]`; None, and `why`
    "undenied" when it has no denied loss) (TJ-6045)."""
    ids = [t.id for t in s]
    line, why = ((_line_of(pl, i, s, denied, ALONE_ORDER["several"]), "") if denied(ids)
                 else (None, "undenied"))
    return {"date": str(s[0].date), "settles": _settles(s),
            "qty": abs(pl.now.total(s)) if pl.now else 0.0,
            "denied": M.present(amount(ids), 2), "ids": ids,
            "line": list(line) if line else None, "why": why}


def _parts(pl: Plan, i: int, would: Dict[Optional[str], Dict[str, Any]],
           entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The sales a US line names none of but touches (`part`, TJ-6045),
    each `_brief` with how: only disposals with a loss, rows with a gain
    row below 0 before its denial (a sale or a cover) — never a purchase,
    nor a row the walk books nothing for (a fill under its units)."""
    disposed = {e.get("id") for e in entries
                if M.of(e.get("gain") or 0) < M.of(e.get("disallowed_amount") or 0)}
    amount, denied = _denied_amount(would, entries), _denied(would, entries)
    return [dict(_brief(pl, i, s, amount, denied), how=how)
            for s, how in pl.part.get(i, []) if any(t.id in disposed for t in s)]


def summarize(pl: Plan, would: Dict[Optional[str], Dict[str, Any]], *,
              country: str, entries: Iterable[Dict[str, Any]] = ()
              ) -> List[Dict[str, Any]]:
    """The gains file's `loss_overrides`: per override its status
    (applied | unmatched | ambiguous) and the sale(s) its line names
    with the denial the rule would have made (`would` {row id: record}
    from the engine's last pass); each sale of `settle_apart` as
    [settlement date, units, denied, row ids, the date of the line that
    names it alone or None, that line's `settled=` or None], its denied
    amount the `would` of a row a line names (stamp_entries adds the gain
    rows').
    Each sale of an ambiguous line gets `alone` and `alone_settled`: the
    date of the line, with its units, that names it and no other denied
    sale, and the line's `settled=` (None when its trade date alone
    does; `entries`: the gain rows, whose booked denials say which other
    sales are denied), or None when none does (backlog TJ-6046, TJ-6063).
    A US line that names nothing gets `part` (`_parts`, TJ-6045)."""
    out = []
    entries = list(entries)
    denied = _denied(would, entries)
    for i, ov in enumerate(pl.overrides):
        named = [s for s in pl.groups.get(i, [])
                 if any(would[t.id]["disallowed"] > M.of(0.005)
                        for t in s if t.id in would)]
        sales = [_sale_record(s, would) for s in named]
        status = (STATUS_APPLIED if len(sales) == 1 else
                  STATUS_UNMATCHED if not sales else STATUS_AMBIGUOUS)
        if status == STATUS_AMBIGUOUS:
            for sale, s in zip(sales, named):
                line = _line_of(pl, i, s, denied, ALONE_ORDER["several"])
                sale["alone"], sale["alone_settled"] = (line[0], line[2]) if line else (None, None)
        apart = []
        for d, q, ids in pl.settle_apart.get(i, []):
            rows = [t for t in pl.trades.get(i, []) if t.id in ids]
            line = _line_of(pl, i, rows, denied, ALONE_ORDER["apart"])
            apart.append([d, q, M.present(sum(
                (M.of(would[r]["disallowed"]) for r in ids if r in would),
                M.of(0.0)), 2), list(ids),
                line[0] if line else None, line[2] if line else None])
        item = {
            "where": ov.get("where") or "", "line": ov.get("line") or "",
            "account": ov["account"], "date": ov["date"],
            "symbol": ov["symbol"], "qty": ov.get("qty"),
            "settled": ov.get("settled"),
            "reason": ov.get("reason") or "", "country": country,
            "status": status, "sales": sales,
            "fill_of": list(pl.fill_of.get(i, [])),
            "some_fills": list(pl.some_fills.get(i, [])),
            "settle_apart": apart,
            "day_trades": _day_trades(ov["symbol"],
                                      pl.day_rows.get(i, [])),
            "near_trades": [_trade(t, ov["symbol"])
                            for t in pl.near_rows.get(i, [])],
            # Every symbol sold that day (a ticker.map spelling of the
            # line's symbol need not share its root: spelling_hint).
            "day_sales": sorted({str(t.symbol) for t in
                                 pl.day_rows.get(i, [])
                                 if float(t.quantity) < 0}),
        }
        parts = _parts(pl, i, would, entries) if status == STATUS_UNMATCHED else []
        if parts:
            item["part"] = parts
        out.append(item)
    return out


def entry_note(item: Dict[str, Any], sale: Dict[str, Any],
               rid: Optional[str] = None,
               share: Optional[Sequence[Any]] = None) -> Dict[str, Any]:
    """The `loss_override` stamped on gain row `rid` of the sale: the
    row's own share of the denial (`would_*`: `share`, what the walk
    left on the row, else the fill's from `rows`) and the sale's
    (`sale_would_*`)."""
    if share is not None:
        dis, perm = share
    elif "rows" in sale:
        dis, perm = sale["rows"].get(rid) or (0.0, 0.0)
    else:
        dis, perm = sale["would_disallow"], sale["would_permanent"]
    return {"where": item["where"], "reason": item["reason"],
            "would_disallow": dis, "would_permanent": perm,
            "sale_would_disallow": sale["would_disallow"],
            "sale_would_permanent": sale["would_permanent"]}


def _settle_apart_denied(entries: Iterable[Dict[str, Any]],
                         items: Sequence[Dict[str, Any]]) -> None:
    """Add to each `settle_apart` sale's denied amount (its third
    field) the `disallowed_amount` its gain rows booked (TJ-5995's hint
    names only the denied sales)."""
    apart = [x for it in items for x in it.get("settle_apart") or []]
    if not apart:
        return
    booked: Dict[str, Any] = {}
    for e in entries:
        if e.get("id") is not None and e.get("disallowed_amount"):
            booked[e["id"]] = M.of(booked.get(e["id"], 0)) + M.of(e["disallowed_amount"])
    for x in apart:
        x[2] = M.present(M.of(x[2]) + sum((M.of(booked[r]) for r in x[3] if r in booked),
                                          M.of(0.0)), 2)


def stamp_entries(entries: Iterable[Dict[str, Any]],
                  items: Sequence[Dict[str, Any]]) -> None:
    """Mark the gain rows of every applied override's sale, each with
    its own share (row_share), and take the walk's share keys off every
    row (a line that matched no sale, or two, left them too). Each
    `settle_apart` sale's denied amount gains its rows' booked
    `disallowed_amount` (a row no line names: summarize had none)."""
    if not items:
        return      # no line: the walk left no share on any row
    entries = list(entries)
    _settle_apart_denied(entries, items)
    by_id: Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]] = {}
    for it in items:
        if it["status"] != STATUS_APPLIED:
            continue
        for s in it["sales"]:
            for rid in s["ids"]:
                by_id[rid] = (it, s)
    for e in entries:
        share = row_share(e)
        hit = by_id.get(e.get("id"))
        if hit is None or "qty" not in e or "gain" not in e:
            continue
        if share is not None and not share[0] and e["gain"] >= 0:
            continue    # a lot of the sale that gained: no loss claimed (TJ-3108)
        e["loss_override"] = entry_note(hit[0], hit[1], e.get("id"), share)


# ----------------------------------------------------- run-side views

def gather(files: Dict[str, Path]) -> List[Dict[str, Any]]:
    """The overrides recorded in the final gains files (one per line:
    its own account's file)."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for acct, p in files.items():
        try:
            doc = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for it in (doc.get("loss_overrides") or []
                   if isinstance(doc, dict) else []):
            if not isinstance(it, dict) or it.get("account") != acct:
                continue
            k = it.get("where") or json.dumps(it, sort_keys=True)
            if k in seen:
                continue
            seen.add(k)
            out.append(it)
    out.sort(key=lambda it: (str(it.get("date")), str(it.get("account")),
                             str(it.get("symbol")), str(it.get("where"))))
    return out


def _units(x) -> str:
    return f"{float(x or 0):,.8g}"


# A gains file an older taxjson wrote has no `alone`: the message
# claims no line for its sales and names the run that works them out.
_RERUN_FOR_LINES = "re-run `tjs run` for the line that names each alone"


def _days_text(days: Sequence[str]) -> str:
    """"A", "A and B", "A, B and C"."""
    days = [str(d) for d in days]
    return days[0] if len(days) == 1 else ", ".join(days[:-1]) + " and " + days[-1]


def _line_for(it: Dict[str, Any], alone: Optional[str], settled: Optional[str],
              qty: Any, one_day: bool, apart: bool = False) -> str:
    """The line that names a sale alone (`alone`, its date, and
    `settled`, its `settled=` when the date alone names another denied
    sale), or why none does: another denied sale of the same units
    shares each date a line can give it, or (a US sale, `apart`) its
    trade date while its fills settle on different days (backlog TJ-6046,
    TJ-6063, TJ-6045)."""
    if alone:
        return (f"`{KEYWORD} {alone} {it.get('symbol')} {_units(qty)}"
                + (f" {SETTLED_KEY}={settled}" if settled else "") + " ...`")
    tail = (", and its fills settle on different days (no "
            f"`{SETTLED_KEY}=` names it)" if apart else "")
    if apart:
        return "none, a denied sale of the same units shares its trade date" + tail
    return ("none, a denied sale of the same units shares "
            + ("its date" if one_day else "each of its dates"))


def _name_each(it: Dict[str, Any]) -> str:
    """After "names N denied sales of ...": each sale with its trade and
    settlement dates (every day its fills settle on: a US sale's may be
    several) and the line that names it alone (`alone` and
    `alone_settled`, worked out against every denied sale of the account
    and symbol, the sales the line names set aside), or that none does
    (backlog TJ-6046, TJ-6063, TJ-6045)."""
    out = []
    sales = it.get("sales") or []
    for s in sales:
        day = str(s["date"])
        days = [str(x) for x in s.get("settles") or [s.get("date_settle") or day]]
        out.append((f"{day} settling {_days_text(days)} ({_units(s['qty'])} units, "
                    f"{_money(s['would_disallow'])} denied)",
                    s.get("alone"), s.get("alone_settled"), s["qty"],
                    days == [day], len(days) > 1))
    if any("alone" not in s for s in sales):
        return f": {'; '.join(h for h, *_ in out)}; {_RERUN_FOR_LINES}"
    return ("; the line that names each alone: "
            + "; ".join(f"{h}: {_line_for(it, *x)}" for h, *x in out))


def _settle_apart_message(it: Dict[str, Any]) -> Optional[str]:
    """A line with a trade date and the total units of sales that settle
    apart (TJ-5995), one of them denied: it names none; each denied one
    takes a line of its own, dated its settlement date unless another
    denied sale of the same units shares that date (then the line that
    names it alone — its trade date, or its trade date with `settled=` —,
    or that none does: backlog TJ-6046, TJ-6063). None when none is
    denied."""
    apart = it.get("settle_apart") or []
    den = [float(x[2]) if len(x) > 2 else 0.0 for x in apart]
    if not any(d > 0.005 for d in den):
        return None
    heads = [f"{x[0]}: {_units(x[1])} units, "
             + (f"{d:,.2f} denied" if d > 0.005 else "no denied loss")
             for x, d in zip(apart, den)]
    lead = (f"{it.get('where')}: {it.get('line')!r} — the "
            f"{_units(it.get('qty'))} units of {it.get('symbol')} sold "
            f"{it.get('date')} in account {it.get('account')} are "
            f"{len(apart)} sales that settle on different days: ")
    if any(len(x) < 5 for x in apart):
        return lead + f"one line per denied sale ({'; '.join(heads)}); {_RERUN_FOR_LINES}"
    if all(x[4] == x[0] and (x[5] if len(x) > 5 else None) is None
           for x, d in zip(apart, den) if d > 0.005):
        return lead + f"one line per denied sale, dated its settlement date ({'; '.join(heads)})"
    return lead + "one line per denied sale (" + "; ".join(
        h + (f": {_line_for(it, x[4], x[5] if len(x) > 5 else None, x[1], x[0] == it.get('date'))}"
             if d > 0.005 else "")
        for h, x, d in zip(heads, apart, den)) + ")"


# A US sale, as the message of a line naming none says it (tax-logic
# US-WASH-25, TJ-6045).
_US_SALE = ("in the US a sale is the account's sell-down of one trade day, "
            "whatever day each fill settles: tax-logic US-WASH-25")


def _sale_words(it: Dict[str, Any], b: Dict[str, Any], whose: str = "") -> str:
    """"the N-unit sale [of SYM traded D in account A], settling ... (X
    denied)" for `_brief`'s sale `b` (`whose`: " of SYM", with the
    account, the first time a message names one)."""
    return (f"the {_units(b['qty'])}-unit sale{whose} traded {b['date']}"
            + (f" in account {it.get('account')}," if whose else "")
            + f" settling {_days_text(b['settles'])} "
            + (f"({float(b['denied']):,.2f} denied)" if float(b["denied"]) > 0.005
               else "(no denied loss)"))


def _write_line(it: Dict[str, Any], b: Dict[str, Any]) -> str:
    """"write `<the line>`" for `_brief`'s sale `b`, or why there is none."""
    if b.get("line"):
        day, qty, settled = b["line"]
        return (f"write `{KEYWORD} {day} {it.get('symbol')}"
                + (f" {_units(qty)}" if qty else "")
                + (f" {SETTLED_KEY}={settled}" if settled else "") + " ...`")
    why = str(b.get("why") or "")
    if why == "undenied":
        return "no line (no denied loss)"
    return "no line names it alone (another denied sale shares its trade date" + (
        "; its fills settle on different days" if len(b["settles"]) > 1 else "") + ")"


def _part_message(it: Dict[str, Any]) -> str:
    """A US line that names no sale but touches one or more (`part`,
    TJ-6045): how, and each sale's own line."""
    settled, sym, out = it.get("settled"), f" of {it.get('symbol')}", []
    for b in it["part"]:
        how, sale = b["how"], _sale_words(it, b, sym)
        out.append((f"{settled or it.get('date')} is the settlement date of only some "
                    f"fills of {sale}" if how == "dates" else
                    f"{_units(it.get('qty'))} units is one fill of {sale}" if how == "fill"
                    else f"{_units(it.get('qty'))} units are the fills settling "
                    f"{how.split()[-1]} of {sale}" if how.startswith("settled ")
                    else f"{_units(it.get('qty'))} units are not {sale}")
                   + f": {_write_line(it, b)}")
    return (f"{it.get('where')}: {it.get('line')!r} — " + "; ".join(out)
            + f" (a line names a whole sale; {_US_SALE})")


def problems(items: Sequence[Dict[str, Any]],
             expected: Sequence[Dict[str, Any]] = (),
             spellings: Optional[Tuple[Dict[str, str], Iterable]] = None
             ) -> List[str]:
    """One line per override that names no denied loss, or several (and
    per line of the project the final books never saw).
    `spellings`: (ticker.map's renames, its DISTINCT pairs) — map_view —
    so a line naming a sale the books spell another way says how."""
    out = []
    recorded = {it.get("where") for it in items}
    # Two lines naming one sale in different spellings (with and without
    # the units, by trade and by settlement date): read_project only
    # catches the same spelling twice (pre-release review). The engine
    # resolved both to the same rows; the second line is refused.
    named: Dict[str, Dict[str, Any]] = {}
    for it in items:
        if it.get("status") != STATUS_APPLIED:
            continue
        first = None
        for s in it.get("sales") or []:
            for rid in s.get("ids") or []:
                first = first or named.get(rid)
        if first is not None and first.get("where") != it.get("where"):
            out.append(f"{it.get('where')}: {it.get('line')!r} — names the "
                       f"same sale as {first.get('where')} "
                       f"({first.get('line')!r}): keep one line")
            continue
        for s in it.get("sales") or []:
            for rid in s.get("ids") or []:
                named.setdefault(rid, it)
    for ov in expected:
        if ov.get("where") not in recorded:
            out.append(f"{ov.get('where')}: {ov.get('line')!r} — no final "
                       f"gains file of account {ov.get('account')} "
                       f"recorded it (re-run `tjs run`)")
    for it in items:
        st = it.get("status")
        if st == STATUS_APPLIED:
            continue
        settled = it.get("settled")
        what = (f"{it.get('symbol')} sold {it.get('date')}"
                + (f" settling {settled}" if settled else "")
                + (f" ({_units(it.get('qty'))} units)" if it.get("qty")
                   else ""))
        if st == STATUS_AMBIGUOUS:
            # Sales of one trade day settling apart (TJ-5995) can sell
            # the same units: each sale's line, from every denied sale
            # of the account and symbol (backlog TJ-6046).
            out.append(f"{it.get('where')}: {it.get('line')!r} — names "
                       f"{len(it.get('sales') or [])} denied sales of "
                       f"{what}{_name_each(it)}")
            continue
        # Sales of the line's trade day that settle apart (TJ-5995), at
        # least one of them denied: the line names none; each denied one
        # takes a line of its own. None denied: no denied loss matches.
        apart_msg = _settle_apart_message(it)
        if apart_msg:
            out.append(apart_msg)
            continue
        # A US line touching sales it does not name: each one's line
        # (TJ-6045).
        if it.get("part"):
            out.append(_part_message(it))
            continue
        # A sale only some of whose fills the line's dates match: its
        # trade date names it (TJ-6045; a gains file without `part`).
        part = it.get("some_fills") or []
        if part:
            out.append(f"{it.get('where')}: {it.get('line')!r} — "
                       + (f"only some fills of the sale of {it.get('symbol')} "
                          f"traded {part[0]} in account {it.get('account')} "
                          f"settled {settled}" if settled else
                          f"{it.get('date')} is the settlement date of only "
                          f"some fills of the sale of {it.get('symbol')} "
                          f"traded {part[0]} in account {it.get('account')}")
                       + " (its fills settle on different days; a line names "
                       f"a whole sale): date the line {part[0]}"
                       + (f", without {SETTLED_KEY}=" if settled else ""))
            continue
        fills = it.get("fill_of") or []
        if fills:
            out.append(f"{it.get('where')}: {it.get('line')!r} — "
                       f"{_units(it.get('qty'))} units is one fill of "
                       f"the {' / '.join(_units(q) for q in fills)}-unit "
                       f"sale of {it.get('symbol')} that day in account "
                       f"{it.get('account')} (one same-day sell-down that "
                       f"settles on one day is one sale): a line names a "
                       f"whole sale — write its units, {_units(fills[0])}, "
                       f"or none")
            continue
        days = it.get("day_trades") or []
        # With `settled=`: the day's trades by trade date, each with its
        # settlement date (TJ-6063).
        seen_txt = ("; that day's trades in account "
                    f"{it.get('account')}: "
                    + ", ".join(f"{d['symbol']} {d['qty']:+,.8g}"
                                + (f" settled {d['date_settle']}" if settled else "")
                                for d in days)
                    if days else
                    f"; account {it.get('account')} has no trade traded "
                    + ("" if settled else "or settled ") + "that day")
        hint = spelling_hint(it, spellings)
        out.append(f"{it.get('where')}: {it.get('line')!r} — no denied "
                   f"loss matches {what} in account {it.get('account')}"
                   + seen_txt + (f"; {hint}" if hint else "")
                   + " (`tjs wash-sales` lists the "
                   "denied ones; the symbol as the books spell it)")
    return out


def map_view(root: Path) -> Tuple[Dict[str, str], set]:
    """(the renames the run's books were merged with — the effective map,
    else ticker.map —, ticker.map's DISTINCT pairs), upper-cased: the
    `spellings` problems() reads."""
    from taxjson.lib.map_file import _map_rules
    try:
        return _map_rules(Path(root), Path(root) / "work")
    except Exception:                                   # noqa: BLE001
        return {}, set()


def _settled_for(it: Dict[str, Any], symbol: str) -> str:
    """The ` settled=<date>` a hint's line for the day's sale of `symbol`
    carries: the line's own when that sale settled on it, else the one
    day that sale's fills settled on, else none (TJ-6063)."""
    if not it.get("settled"):
        return ""
    days = {str(d.get("date_settle")) for d in it.get("day_trades") or []
            if str(d.get("symbol")).upper() == symbol and d.get("qty", 0) < 0}
    day = (str(it["settled"]) if str(it["settled"]) in days
           else next(iter(days)) if len(days) == 1 else "")
    return f" {SETTLED_KEY}={day}" if day else ""


def spelling_hint(it: Dict[str, Any],
                  spellings: Optional[Tuple[Dict[str, str], Iterable]]
                  = None) -> str:
    """How the books spell the sale a no-match line meant, or "": a
    ticker.map rule that books the line's symbol under another one, or a
    sale of the same root on another listing that day — or, failing
    those, on a date a few days off (the trade and settlement dates
    apart by the settlement gap). A `settled=` line gets the first two
    with the settlement date of the sale they point at, and, for a sale
    of its symbol traded that day that settled on one other day, a line
    with that date; never one a few days off (TJ-6063)."""
    sym = str(it.get("symbol") or "").upper()
    day = str(it.get("date") or "")
    qty = f" {_units(it.get('qty'))}" if it.get("qty") else ""
    renames, distinct = spellings or ({}, ())
    renames = {str(k).upper(): str(v).upper() for k, v in renames.items()}
    distinct = {frozenset(str(x).upper() for x in p) for p in distinct}
    sales = [d for d in it.get("day_trades") or [] if d.get("qty", 0) < 0]
    booked = renames.get(sym)
    sold = {str(x).upper() for x in it.get("day_sales") or []} | {
        str(d.get("symbol")).upper() for d in sales}
    if booked and booked != sym and booked in sold:
        return (f"ticker.map books {sym} as {booked} — write `{KEYWORD} "
                f"{day} {booked}{qty}{_settled_for(it, booked)} ...`")
    other = [d for d in sales if d.get("same_root")
             and str(d.get("symbol")).upper() != sym]
    near = [d for d in it.get("near_trades") or [] if d.get("same_root")]
    if other:
        o = str(other[0]["symbol"]).upper()
        if qty:
            qty = f" {_units(_listing_sale_units(sales, o, float(it['qty'])))}"
        return (f"the books spell this sale {o} — write `{KEYWORD} {day} "
                f"{o}{qty}{_settled_for(it, o)} ...`" + _join_hint(o, sym, it, renames,
                                                              distinct))
    if it.get("settled"):
        when = _settled_for(it, sym).split("=")[-1]
        if not when or when == str(it["settled"]):
            return ""
        units = abs(float(M.exact_sum(
            d.get("qty") or 0 for d in sales
            if str(d.get("symbol")).upper() == sym and str(d.get("date_settle")) == when)))
        return (f"the books have a sale of {sym} traded {day}, settled {when} — "
                f"write `{KEYWORD} {day} {sym}" + (f" {_units(units)}" if qty else "")
                + f" {SETTLED_KEY}={when} ...`")
    if near:
        n = near[0]
        o = str(n["symbol"]).upper()
        # A fill of the line's own trade day that settles on another day
        # is a sale of its own (TJ-5995): its line takes its settlement
        # date, as the trade date names the day's other sales too.
        own = {str(d.get("date")) for d in sales if d.get("same_root")}
        when = (n["date_settle"] if str(n["date"]) in own - {day}
                else n["date"])
        # The line's units go into the proposed line only when they are
        # that sale's; else the sale's own (its fills of that trade and
        # settlement day): two lines dated the two fills' settlement days
        # with the day's total units pointed at each other.
        units = abs(sum(float(d.get("qty") or 0)
                        for d in it.get("near_trades") or []
                        if (d.get("symbol"), str(d.get("date")),
                            str(d.get("date_settle")))
                        == (n["symbol"], str(n["date"]),
                            str(n["date_settle"]))))
        line_q = float(it.get("qty") or 0)
        if qty and abs(line_q - units) > _QTY_TOL * max(line_q, units):
            qty = f" {_units(units)}"
        return (f"the books have a sale of {o} traded {n['date']}, "
                f"settled {n['date_settle']} — write `{KEYWORD} "
                f"{when} {o}{qty} ...`"
                + (_join_hint(o, sym, it, renames, distinct)
                   if o != sym else ""))
    return ""


def _listing_sale_units(sales: Sequence[Dict[str, Any]], symbol: str,
                        q: float) -> float:
    """The units for the line that names the day's sale of `symbol` on the
    line's units `q`: `q` where they are a sale's (its fills of one
    settlement day), else the sale's whose fill they are. The line written
    with one fill's units named one fill of the sale and stopped once more
    (backlog TJ-6108)."""
    by_settle: Dict[str, List[float]] = {}
    for d in sales:
        if str(d.get("symbol")).upper() == symbol:
            by_settle.setdefault(str(d.get("date_settle")), []).append(
                float(d.get("qty") or 0))
    totals = [(abs(float(M.exact_sum(f))), f) for f in by_settle.values()]
    if any(_same_units(tot, q) for tot, _f in totals):
        return q
    return next((tot for tot, f in totals
                 if any(_same_units(x, q) for x in f)), q)


def _join_hint(books: str, line: str, it: Dict[str, Any],
               renames: Dict[str, str], distinct: set) -> str:
    """", or if the two listings are one security add `TOBASE ...`" —
    unless ticker.map keeps them apart or already joins them."""
    if frozenset((books, line)) in distinct or renames.get(line) == books \
            or renames.get(books) == line:
        return ""
    from taxjson.lib.cross_listings import tobase_direction
    base = "USD" if str(it.get("country") or "") in ("usa", "us") else "CAD"
    frm, to = tobase_direction(books, line, base)
    return (f", or if the two listings are one security add `TOBASE "
            f"{frm} {to}` to ticker.map")


def _why(sale: Dict[str, Any], country: str) -> str:
    us = country == "usa"
    parts = []
    for rp in sale.get("replacements") or []:
        holder = rp.get("holder")
        kind = ("" if holder == "taxable" else
                (" (an IRA: disallowed for good)" if us else
                 " (registered: denied for good)") if holder == "sheltered"
                else " (affiliated)")
        ds, dt = rp.get("days_settle"), rp.get("days_trade")
        if us:
            when = (f"{abs(dt)} day(s) {'after' if (dt or 0) >= 0 else 'before'}"
                    f" the sale on trade dates" if dt is not None else "")
        else:
            when = (f"{abs(ds)} day(s) {'after' if (ds or 0) >= 0 else 'before'}"
                    f" the sale on settle dates" if ds is not None else "")
            if dt is not None and ds is not None and dt != ds:
                when += f", {abs(dt)} on trade dates"
        parts.append(f"{rp.get('symbol')} bought {rp.get('date')} in "
                     f"{rp.get('account')}{kind}, {when}")
    return "; ".join(parts) or "a replacement in the window"


def describe(it: Dict[str, Any]) -> List[str]:
    """One line per sale of an applied override: the sale, the denial
    the rule would make and why, the user's reason and the line."""
    country = it.get("country") or "canada"
    us = country == "usa"
    out = []
    for s in it.get("sales") or []:
        perm, defer = s["would_permanent"], s["would_defer"]
        fate = ("for good" if defer < 0.005 else
                ("deferred to the replacement's "
                 + ("basis" if us else "ACB")) if perm < 0.005 else
                f"{_money(perm)} of it for good, {_money(defer)} deferred")
        out.append(f"{s['account']} {s['date']} {s['symbol']} "
                   f"{_units(s['qty'])} units: loss {_money(s['loss'])} "
                   f"claimed; the {'wash-sale' if us else 'superficial-loss'}"
                   f" rule would {'disallow' if us else 'deny'} "
                   f"{_money(s['would_disallow'])} {fate} — "
                   f"{_why(s, country)}. Reason: \"{it.get('reason')}\" "
                   f"({it.get('where')})")
    return out


def warning_message(items: Sequence[Dict[str, Any]],
                    country: str) -> Tuple[str, List[str]]:
    """The run's one Warning: (headline, detail lines)."""
    us = country == "usa"
    applied = [it for it in items if it.get("status") == STATUS_APPLIED]
    n = len(applied)
    head = (f"{n} filing position(s) taken against the "
            f"{'wash-sale rule (§1091)' if us else 'superficial-loss rule (s.54)'}"
            f" ({KEYWORD} lines): the loss is allowed although the rule "
            f"would {'disallow' if us else 'deny'} it")
    details = []
    for it in applied:
        details += [f"- {ln}" for ln in describe(it)]
    details.append(
        "This is your position, not the rule's test: the numbers include "
        "it and no " + ("basis" if us else "ACB") + " is raised for it. "
        "`tjs sum` lists it under FILING POSITIONS; delete the line to "
        "apply the rule.")
    return head, details


def in_year(it: Dict[str, Any], year, basis: str) -> bool:
    """Whether the override's sale falls in `year` on the date basis."""
    y = str(year or "")
    if not y:
        return True
    for s in it.get("sales") or []:
        d = s.get("date_settle") if basis == "settle" else s.get("date")
        if str(d or s.get("date") or "").startswith(y):
            return True
    return not it.get("sales") and str(it.get("date") or "").startswith(y)


def positions(items: Sequence[Dict[str, Any]], year=None,
              basis: str = "settle") -> List[Dict[str, Any]]:
    """`sum --json` filing_positions: one record per applied override,
    flat, marked whether its sale is in the year."""
    out = []
    for it in items:
        if it.get("status") != STATUS_APPLIED:
            continue
        for s in it.get("sales") or []:
            out.append({
                "account": s["account"], "date": s["date"],
                "date_settle": s["date_settle"], "symbol": s["symbol"],
                "qty": s["qty"], "loss": M.shown(s["loss"], 2),
                "would_disallow": M.shown(s["would_disallow"], 2),
                "would_permanent": M.shown(s["would_permanent"], 2),
                "would_defer": M.shown(s["would_defer"], 2),
                "replacements": s["replacements"],
                "why": _why(s, it.get("country") or "canada"),
                "reason": it.get("reason"), "where": it.get("where"),
                "line": it.get("line"),
                "in_year": in_year(it, year, basis),
            })
    return out
