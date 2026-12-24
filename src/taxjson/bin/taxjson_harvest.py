#!/usr/bin/env python3
"""
taxjson_harvest.py

Unrealized gain/(loss) per OPEN position at current prices — the
tax-loss-harvest view. "If I sold this today, is it a loss?"

Positions (quantity + base-currency book cost, post ticker.map and post
split/wash adjustments) come from the canonical per-account gains files'
`inventory` — the same basis `tjs list` shows. Current prices resolve
through the shared chain: IBKR -> yfinance -> price cache. Each LOSS row
is annotated with the wash radar's advisory when a radar JSON sidecar is
supplied, so "is it a loss?" and "may I claim it?" land on one line.

Rows sort harvestable-losses-first. For a usa project, LT IN shows the
days until the position turns long-term — an approximation from the
position's start date (per-lot terms are decided by the engine at sale
time; a position built across dates can split ST/LT).

CASH.* rows, futures and futures options are always skipped. OCC
option positions (e.g. LEAPS) are skipped by default; `--options`
includes them, priced ONLY through the IBKR tier (+ cache) with a DTE
column — no gateway means "unpriced", never a mark from a bad source.

Usage:
    taxjson-harvest work/margin_gains_wash.json [more ...]
        [--radar reports/wash_radar_margin.json]
        [--symbol AAA.TO] [--json]

Or through the project wrapper: `tjs harvest [SYMBOL]`.
"""

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from taxjson.lib import out as _out
from taxjson.lib.cli_diag import error, warn
from taxjson.lib.exchange_rates import norm_currency
from taxjson.lib.country import add_country_argument
from taxjson.lib.json_contract import Said, said_by, with_said
from taxjson.lib.json_out import SORTED, json_out
from taxjson.lib.json_input import (InputFileError, check_row_types, read_json_doc, rerun_advice,
                                    require_object_lists)
from taxjson.lib.option_symbols import (is_option_symbol, parse_option_expiry,
                                        parse_option_underlying)
from taxjson.lib.price_chain import (DEFAULT_IBKR_HOST, DEFAULT_IBKR_PORT,
                                     DEFAULT_MAX_CACHE_AGE_DAYS,
                                     fetch_option_prices, fetch_prices,
                                     latest_rate, load_crypto_overrides,
                                     load_fx_history, load_yf_map,
                                     minor_unit_listing, quote_currency,
                                     yf_symbol_for)
from taxjson.lib.ticker_map import is_future_ticker
from taxjson.lib.report_fmt import fmt_money
from taxjson.model.result import Holding
from taxjson.model import money as M
from taxjson.lib.exit_codes import EXIT_FAILURE, EXIT_INPUT, EXIT_OK

# Equity options premium-quote in per-share terms; a standard contract
# covers 100 shares and the books carry the x100 amounts. A contract
# size the rows DECLARED (the inventory's `multiplier`, e.g. a x10 mini)
# wins — the same rule as `tjs list` and the holdings export
# (audit A2-0367 / A2-1177).
OPTION_MULTIPLIER = 100.0


def _declared_multiplier(h: Dict[str, Any]) -> Optional[float]:
    """The contract size an inventory line declares, or None."""
    if h.get("multiplier_conflict"):
        return None
    try:
        m = float(h.get("multiplier") or 0)
    except (TypeError, ValueError):
        return None
    return m if m > 0 else None
from taxjson.lib.report_model import gains_basis_label

PROG = "taxjson-harvest"

_GAINS_SUFFIXES = ("_gains_wash.json", "_gains.json")


def _account_of(path: Path) -> str:
    for suf in _GAINS_SUFFIXES:
        if path.name.endswith(suf):
            return path.name[: -len(suf)]
    return path.stem


from taxjson.lib.report_fmt import fmt_qty as _qfmt  # noqa: E402


def _read_input(p: Path, what: str) -> Dict[str, Any]:
    """A named input this tool cannot read stops it with one line (exit
    2). It used to warn and carry on: a missing gains file printed 'No
    open positions.', a truncated --sheltered file turned SH_QTY/SH_ADD
    into '-' — the cells that warn of a PERMANENT denial — all at exit 0
    (audit S033-22, S034-08, S051-11, S079-11)."""
    try:
        return read_json_doc(p, list_key=None)
    except InputFileError as e:
        from taxjson.lib.cli_diag import error
        error(PROG, rerun_advice(f"{what} {e}"))
        sys.exit(EXIT_INPUT)


def _inventory(doc: Dict[str, Any], p: Path) -> List[Dict[str, Any]]:
    """The gains file's `inventory` rows, or one line and exit 2. A
    document without the list (a book of another stage: transactions,
    no inventory), or with it null, is refused by name: read as no
    positions it said "No open positions." at exit 0 (backlog TJ-5054).
    An empty list is an empty portfolio."""
    from taxjson.lib.cli_diag import error
    inv = doc.get("inventory")
    if inv is None:
        why = ("it is null" if "inventory" in doc else "keys: " + (
            ", ".join(sorted(map(str, doc))) or "none"))
        error(PROG, f'{p}: no "inventory" list ({why}): not a gains file '
                    f"— pass work/<account>_gains_wash.json (or "
                    f"_gains.json)")
        sys.exit(EXIT_INPUT)
    if not isinstance(inv, list) or any(not isinstance(h, dict)
                                         for h in inv):
        error(PROG, f'{p}: "inventory" must be a list of JSON objects')
        sys.exit(EXIT_INPUT)
    # A text qty / total_cost is one line naming the file and row, like
    # every other reader of a gains file (re-audit A2-0793).
    try:
        check_row_types(inv, p, "inventory")
    except InputFileError as e:
        error(PROG, str(e))
        sys.exit(EXIT_INPUT)
    return inv


# The run's intermediate gains files (stage_table: raw_gains,
# raw_base_gains), never an input: an account's positions are in its
# _gains_wash.json (or _gains.json) already (backlog TJ-5055).
_STAGE_SUFFIXES = ("_raw_base_gains.json", "_raw_gains.json")


def _book_account(path: Path) -> str:
    """The account a gains file of work/ is a book of: `_account_of`,
    a stage file's and the full history's (`_gains_all.json`) too."""
    for suf in _STAGE_SUFFIXES + ("_gains_all.json",) + _GAINS_SUFFIXES:
        if path.name.endswith(suf):
            return path.name[: -len(suf)]
    return path.stem


def _input_problem(files: List[Path], sheltered: List[Path]) -> Optional[str]:
    """The refusal of the inputs (one line), else None: a stage file of
    the run (`_STAGE_SUFFIXES`), a file named twice (`_named_twice`), or
    two books of one account (`_book_account`: a glob over work/ gave
    _gains.json, _gains_wash.json and the raw ones, each counted, the
    totals 2 to 4 times the account's; backlog TJ-5055)."""
    named = [(f, False) for f in files] + [(f, True) for f in sheltered]
    for p, _shelt in named:
        if p.name.endswith(_STAGE_SUFFIXES):
            a = _book_account(p)
            return (f"{p}: an intermediate file of the run (the raw books' "
                    f"gains), not a gains file to pass — pass "
                    f"work/{a}_gains_wash.json (or {a}_gains.json)")
    twice = _named_twice(files, sheltered)
    if twice:
        return twice
    seen: Dict[str, Tuple[Path, bool]] = {}
    for p, shelt in named:
        a = _book_account(p)
        if a in seen:
            first, was = seen[a]
            where = (", one as a taxable input and one as --sheltered"
                     if was != shelt else "")
            return (f"{first} and {p} are two books of account {a}{where} — "
                    f"its positions would count twice: pass one "
                    f"({a}_gains_wash.json, else {a}_gains.json)")
        seen[a] = (p, shelt)
    return None


def _named_twice(files: List[Path], sheltered: List[Path]) -> Optional[str]:
    """The refusal of an input file named twice (once as a taxable input
    and once as --sheltered too), by one spelling or two (a glob and the
    name, dir/./name, a link): its positions were counted twice, every
    total doubled (backlog TJ-5055). None when each file is named once.
    A file that is not there is the reader's to refuse."""
    seen: Dict[Any, Tuple[Path, bool]] = {}
    for p, shelt in [(f, False) for f in files] + [(f, True) for f in sheltered]:
        try:
            st = p.stat()
            key: Any = (st.st_dev, st.st_ino)
        except OSError:
            key = str(p.resolve())
        if key in seen:
            first, was = seen[key]
            alias = f" (as {first} too)" if str(first) != str(p) else ""
            where = (", as a taxable input and as --sheltered"
                     if was != shelt else "")
            return (f"{p} is given twice{alias}{where} — its positions "
                    f"would count twice: name each file once")
        seen[key] = (p, shelt)
    return None


def load_positions(files: List[Path],
                   include_options: bool = False,
                   base_currency: Optional[str] = None,
                   skipped_options: Optional[List[str]] = None
                   ) -> List[Dict[str, Any]]:
    """Open positions from each gains file's `inventory`: one dict per
    (account, symbol) with qty, base-currency book cost and start date.
    CASH rows are always skipped. OCC option rows are skipped unless
    `include_options` (they price only through the IBKR tier), each
    skipped symbol appended to `skipped_options` when given; futures
    and futures options stay out either way — no live tier serves
    them."""
    out: List[Dict[str, Any]] = []
    base = (base_currency or "").strip().upper()
    for p in files:
        data = _read_input(Path(p), "gains file")
        acct = _account_of(p)
        for h in _inventory(data, Path(p)):
            sym = str(h.get("symbol") or "")
            v = Holding(h)
            qty = float(v.quantity or 0)
            if not sym or qty == 0:
                continue
            if sym.startswith("CASH.") or is_future_ticker(sym):
                continue
            cur = str(h.get("currency") or "").strip().upper()
            if base and cur and cur != base:
                # A native-currency book (work/<acct>_raw_gains.json
                # matches the _gains.json suffix too): its USD cost read
                # as CAD showed the whole FX factor as a GAIN and hid
                # real losses (audit S034-12).
                from taxjson.lib.cli_diag import error
                error(PROG, f"{p}: {sym}'s book cost is in {cur}, not the "
                            f"base currency {base} — pass the canonical "
                            f"work/<acct>_gains_wash.json (or _gains.json), "
                            f"not a native-currency (_raw) file.")
                sys.exit(EXIT_INPUT)
            is_opt = is_option_symbol(sym)
            if is_opt and not include_options:
                if skipped_options is not None:
                    skipped_options.append(sym)
                continue
            out.append({
                "account": acct,
                "symbol": sym,
                "qty": qty,
                "cost": float(v.total_cost or 0),
                "deferred_wash": float(v.deferred_wash or 0),
                # A written option's premium already taxed at the write
                # (grant timing): not part of what a buy-back recovers.
                "recognised_premium": float(v.recognised_premium or 0),
                "start": str(h.get("position_start_date") or "") or None,
                # The holding period's start (a wash-sale replacement's
                # tacked one, US-WASH-10): LT_IN counts from it (backlog
                # TJ-0138). Books written before it fall back to start.
                "holding_start": (str(h.get("holding_start_date") or "")
                                  or str(h.get("position_start_date") or "")
                                  or None),
                "is_option": is_opt,
                "multiplier": ((_declared_multiplier(h) or OPTION_MULTIPLIER)
                               if is_opt else 1.0),
                # A lot whose basis the books do not have: total_cost
                # leaves it out (TJ-0598), so no definite unrealized
                # result can be computed (backlog TJ-0710).
                "unknown_cost": bool(h.get("unknown_cost")),
            })
    return out


def load_inventory_agg(files: List[Path], column: str,
                       include_sold: bool = False
                       ) -> Dict[str, Dict[str, Any]]:
    """Per-symbol aggregate over a set of gains files' inventories:
    {symbol: {qty, last_add}}. `last_add` is the most recent acquisition
    across those accounts (`last_acq_settle` in Canada — the settle date
    s.54 counts from — else `last_acq_date`) — the date the 30-day
    superficial-loss / wash window measures from. Used for both sides:
    the TAXABLE inputs feed TX_ADD, the --sheltered files feed
    SH_QTY/SH_ADD (a recent add on EITHER side extends the clear date).

    NO position_start_date fallback: the position may have opened long
    before its latest add (DRIP/auto-buys), so the fallback could only
    OVERSTATE the age — reading "34d, clear of the window" when the
    true answer is "13d, permanently denied" (a real user hit exactly
    this). Files predating the field show '-' and a warning instead.

    `include_sold` (the US sheltered side): a purchase the account has
    since SOLD still counts — an IRA buy within 30 days of a loss sale
    makes it a wash sale whether or not the IRA still holds the shares
    (no still-held test in §1091; re-audit A2-1298). Its date comes
    from the dispositions' `acquired_date`. Canada keeps held units
    only: s.54 denies a loss only for units still held on day 30."""
    out: Dict[str, Dict[str, Any]] = {}
    stale: List[str] = []
    for p in files:
        data = _read_input(Path(p), f"{column} input")
        file_has_field = False
        for h in _inventory(data, Path(p)):
            sym = str(h.get("symbol") or "")
            qty = float(Holding(h).quantity or 0)
            if not sym or qty == 0:
                continue
            if "last_acq_date" in h:
                file_has_field = True
            # Canada's inventory also carries the acquisition's SETTLE
            # date — the s.54 window's own basis (CA-SL-01, A2-0958); the
            # US inventory has trade dates only, which is the US basis.
            add = str(h.get("last_acq_settle")
                      or h.get("last_acq_date") or "") or None
            rec = out.setdefault(sym, {"qty": 0.0, "last_add": None})
            rec["qty"] += qty
            if add and (rec["last_add"] is None or add > rec["last_add"]):
                rec["last_add"] = add
        if include_sold:
            for t in (data.get("transactions") or []):
                if not isinstance(t, dict) or "gain" not in t:
                    continue
                if str(t.get("direction") or "LONG").upper() != "LONG":
                    continue
                sym = str(t.get("symbol") or "")
                add = str(t.get("acquired_date") or "") or None
                if not sym or not add:
                    continue
                rec = out.setdefault(sym, {"qty": 0.0, "last_add": None})
                if rec["last_add"] is None or add > rec["last_add"]:
                    rec["last_add"] = add
        if not file_has_field and (data.get("inventory") or []):
            stale.append(Path(p).name)
    if stale:
        warn(PROG, f"{', '.join(stale)} predate the last_acq_date field — "
                   f"{column} shows '-' for those holdings; re-run "
                   f"`tjs run` to refresh.")
    return out


def _option_quote_symbols(option_tickers: List[str], files: List[Path],
                          ticker_map: Optional[Path]) -> Dict[str, Optional[str]]:
    """{position symbol: symbol to QUOTE} for option positions. The
    pipeline moves an option onto its underlying's ticker.map rule
    (TOBASE SAMPLK.US SAMPLJ.TO books SAMPLK...US calls as SAMPLJ...TO), so the wash
    inventory can name a contract nobody holds — pricing it quoted the
    Montreal contract in CAD (2026-09 audit S034-11). The contract held
    is the account's native inventory (<acct>_raw_gains.json next to
    the gains file) mapped the same way. None = cannot tell which
    listing is held: the row is omitted with a warning, never marked
    from a different contract."""
    out: Dict[str, Optional[str]] = {t: t for t in option_tickers}
    if not option_tickers or ticker_map is None or not Path(ticker_map).exists():
        return out
    # The map read strictly: the lenient loader DROPS a line it cannot
    # parse, and without a dropped `GLOBAL OLD.TO NEW.TO` the books'
    # NEW contract was quoted for the OLD one held — a loss shown as a
    # gain (backlog TJ-0352, audit TJ-0399). A map with a problem line,
    # or one that cannot be read, cannot say which contract is held:
    # the option rows are omitted, never quoted from another contract.
    try:
        from taxjson.lib.ticker_map_rules import map_symbol, merge_renames
        from taxjson.lib.map_file import load_map_file, map_file_problems
        _problems = map_file_problems(Path(ticker_map))
        if _problems:
            raise ValueError(f"{len(_problems)} problem line(s), first "
                             f"{_problems[0]}")
        renames = merge_renames(load_map_file(Path(ticker_map)),
                                to_base=True)
    except Exception as e:
        warn(PROG, f"could not read {ticker_map} ({e}) — "
                   f"{len(option_tickers)} option position(s) omitted: "
                   f"which contract is held cannot be told; fix the map.")
        return {t: None for t in option_tickers}
    if not renames:
        return out
    sources: Dict[str, set] = {}
    seen_raw = False
    for f in files:
        acct = _account_of(Path(f))
        raw = Path(f).parent / f"{acct}_raw_gains.json"
        if not raw.is_file():
            continue
        seen_raw = True
        try:
            # Only its inventory is read, so only that is checked: a
            # damaged one is read as none, and said (backlog TJ-2948,
            # TJ-2957, TJ-2958).
            doc = read_json_doc(raw, list_key=None)
            require_object_lists(doc, raw, ["inventory"], empty_ok=True)
            check_row_types(doc.get("inventory"), raw, "inventory")
        except InputFileError as e:
            warn(PROG, f"the native inventory is not read: {e}")
            continue
        for h in doc.get("inventory") or []:
            sym = str(h.get("symbol") or "")
            if not sym or not Holding(h).quantity \
                    or not is_option_symbol(sym):
                continue
            sources.setdefault(map_symbol(sym, renames), set()).add(sym)
    targets = {v.strip().upper() for v in renames.values()}
    for t in option_tickers:
        und = (parse_option_underlying(t) or "").strip().upper()
        src = sources.get(t)
        if src and len(src) == 1:
            out[t] = next(iter(src))
        elif src and len(src) > 1:
            warn(PROG, f"{t}: the books consolidate several contracts "
                       f"onto it ({', '.join(sorted(src))}) — omitted; "
                       f"price them with `tjs harvest` per account "
                       f"or check ticker.map.")
            out[t] = None
        elif und in targets:
            warn(PROG, f"{t}: its underlying is a ticker.map rename "
                       f"target and the native inventory "
                       f"({'no matching row' if seen_raw else 'no <acct>_raw_gains.json'}) "
                       f"does not say which listing's contract is held "
                       f"— omitted rather than quoted from another "
                       f"contract.")
            out[t] = None
    return out


def _days_from_today(iso: Optional[str],
                     today: Optional[date] = None) -> Optional[int]:
    """Signed day offset from today: negative in the past ("-13d" =
    13 days ago), positive in the future. One sign convention across
    TX_ADD/SH_ADD (adds, negative) and ADVISORY clears (future,
    positive)."""
    if not iso:
        return None
    try:
        return (date.fromisoformat(iso) - (today or date.today())).days
    except ValueError:
        return None


def _add_display(rec: Optional[Dict[str, Any]]) -> str:
    """`DATE(-Nd)` cell for a last-acquisition aggregate; '-' when
    unknown. Single token — the report table splits on whitespace."""
    add = (rec or {}).get("last_add")
    d = _days_from_today(add)
    if add is None or d is None:
        return "-"
    return f"{add}({d:+d}d)"


def load_radar(paths: List[Path]) -> Dict[str, Dict[str, Any]]:
    """{ticker: {category, advisory, clears_at}} from wash-radar JSON
    sidecars (the pipeline writes one per taxable equity account)."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in paths:
        doc = _read_input(Path(p), "radar sidecar")
        for sec in doc.get("sections") or []:
            if not isinstance(sec, dict):
                continue
            for r in sec.get("rows") or []:
                if not isinstance(r, dict):
                    continue
                t = r.get("ticker")
                if t and t not in out:
                    out[t] = {"category": r.get("category") or "",
                              "advisory": r.get("advisory") or "",
                              "clears_at": r.get("clears_at"),
                              # LOCKED: taxable units whose loss a sale
                              # today would lose (the rest is claimable).
                              "at_risk_qty": r.get("at_risk_qty"),
                              "taxable_qty": r.get("taxable_qty"),
                              # VIOLATION: who must sell to rescue the
                              # loss, per holder, and the taxable units a
                              # sale today would lose to a registered
                              # holder's buy in its own window (backlog
                              # TJ-0908, TJ-1039).
                              "rescue": (r.get("rescue")
                                         if isinstance(r.get("rescue"),
                                                       list) else None),
                              "registered_window_qty": r.get(
                                  "registered_window_qty"),
                              "registered_window_last_add": r.get(
                                  "registered_window_last_add"),
                              # The engine's warn-only flags (a warrant,
                              # an adjusted-series call, a futures
                              # option, a US long call): the ADVISORY
                              # cell is starred and the flags listed
                              # (audit A2-0445).
                              "notes": [str(n) for n in
                                        (r.get("notes") or [])]}
    return out


def _locked_fraction(rec: Optional[Dict[str, Any]],
                     row_qty: Any = None) -> float:
    """Share of a LOCKED position's loss that a sale today would lose
    (1.0 when the radar does not say — an older sidecar). Each sale is
    judged on its own (CA-SL-08), so the share is of `row_qty`, the units
    of this account's row, not of every account's (backlog TJ-1279)."""
    try:
        risk = float((rec or {}).get("at_risk_qty"))
        tq = abs(float(row_qty if row_qty
                       else (rec or {}).get("taxable_qty")))
    except (TypeError, ValueError):
        return 1.0
    if tq <= 1e-9:
        return 1.0
    return max(0.0, min(1.0, risk / tq))


# Source marks on the PRICE cell (replaces the SRC column):
#   ^ IBKR live   + yfinance   * price cache   ? anything else
_SOURCE_MARKS = {"ibkr": "^", "yfinance": "+", "cache": "*"}


def _price_display(price_base: float, source: Optional[str]) -> str:
    _src = source or ""
    if _src.startswith("cache"):
        # price_chain labels cache quotes "cache:{age}d" — exact-key
        # lookup rendered them as '?' (unknown source) instead of the
        # legend's '*' (2026-09 audit).
        _src = "cache"
    return f"{M.shown(price_base, 4):,.4f}{_SOURCE_MARKS.get(_src, '?')}"


def _recovery_schedule(rows: List[Dict[str, Any]],
                       today: Optional[date] = None) -> Dict[str, float]:
    """CUMULATIVE harvestable-loss amounts by wait time, from each LOSS
    row's radar clear date: `now` (no lock, or already cleared), then
    within 7/14/30 days, `later` (clears past 30d), and `no_clear`
    (no radar data, or an unparseable clear date). RISK counts as
    `now`: s.40(2)(g) needs an acquisition inside the window, so with
    no buys in the past 30 days the loss is claimable TODAY — the
    sheltered holding is a forward-window caveat (pause DRIPs for 30
    days after selling), not a lock. Estimates: today's prices, and
    any NEW buy pushes a clear date out."""
    t = today or date.today()
    out = {"now": 0.0, "7d": 0.0, "14d": 0.0, "30d": 0.0,
           "later": 0.0, "no_clear": 0.0}
    for r in rows:
        if r.get("verdict") != "LOSS":
            continue
        loss = abs(float(r.get("unrealized") or 0.0))
        rec = r.get("radar")
        if r.get("wash_exempt"):
            # US crypto account: outside §1091 (US-WASH-13, US-PLAN-05)
            # — claimable now, whatever any radar says.
            out["now"] += loss
            continue
        cat = (rec or {}).get("category") or ""
        clears = (rec or {}).get("clears_at")
        if rec is None:
            # NO radar data ≠ no lock: without the sidecar (partial
            # run, direct invocation) a genuinely LOCKED position —
            # where harvesting now is permanently denied — was summed
            # into "claimable now". Unknown goes to no_clear, and the
            # advisory column shows the gap.
            out["no_clear"] += loss
            continue
        if cat == "LOCKED":
            # Only the units a registered account bought in the window
            # and still holds are denied (s.54, per holder); the rest of
            # the loss is claimable TODAY. Bucketing the whole loss at
            # the clear date deferred 96% claimable losses (2026-09
            # audit R1-232).
            frac = _locked_fraction(rec, r.get("qty"))
            out["now"] += loss * (1.0 - frac)
            loss *= frac
            if loss <= 1e-9:
                continue
        if cat == "VIOLATION" and _deadline_passed(clears, t):
            # The rescue deadline has passed: the earlier loss is denied
            # and no sale rescues it. A loss sale TODAY is itself
            # superficial while a registered buy from the past 30 days
            # is still held — claimable once that buy ages out (the
            # radar's LOCKED rule: last add + 31 days). Counting it
            # 'now' contradicted the advisory cell (audit A2-0365).
            age_out = _registered_age_out(r)
            if age_out is None:
                out["no_clear"] += loss
                continue
            clears, cat = age_out, "LOCKED-AGE-OUT"
        elif cat == "VIOLATION":
            # Before the deadline a full exit rescues the units a
            # TAXABLE rebuy backs — claimable now. The units a
            # registered account bought in the window and still holds
            # are not: a sale today is superficial for them as well and
            # the denial is permanent, unless that account sells too.
            # They wait for its buy to age out (last add + 31 days), as
            # past the deadline (backlog TJ-0908; sell-check says
            # UNSAFE).
            frac = _registered_backed_fraction(rec, r.get("qty"))
            if frac > 1e-9:
                out["now"] += loss * (1.0 - frac)
                loss *= frac
                age_out = _registered_age_out(r)
                if age_out is None:
                    out["no_clear"] += loss
                    continue
                clears, cat = age_out, "LOCKED-AGE-OUT"
        if cat in ("CLEAR", "RISK", "VIOLATION", "EXITABLE", "CAUTION",
                   "BLOCKED", "WASHED"):
            # RISK = sellable now with a forward-window caveat — the
            # loss is claimable today; only a sheltered add in the 30
            # days AFTER the sale would (permanently) deny it.
            # VIOLATION/EXITABLE/CAUTION: claimable NOW by a FULL
            # exit — their clears_at is a deadline/expiry, not an
            # availability date. Bucketing them by clears_at planned
            # the harvest for AFTER the point of no return (a
            # VIOLATION's date is the LAST day the loss can be
            # rescued; 2026-09 audit).
            # BLOCKED = a recent loss with NO in-window acquisition,
            # still holding: a further loss sale TODAY is clean too
            # (s.40(2)(g) needs an acquisition inside the window) —
            # its clears_at is the "don't REBUY before" date, not a
            # lock on selling. Treating it like LOCKED pushed the
            # loss into the 30d bucket (2026-09 audit).
            # WASHED (US §1091) = an EARLIER loss was disallowed into
            # this holding's basis; selling the holding now realizes it
            # (its clears_at is a no-rebuy date).
            days = 0
        elif clears:
            try:
                days = max(0, (date.fromisoformat(clears) - t).days)
            except ValueError:
                out["no_clear"] += loss
                continue
        else:
            out["no_clear"] += loss
            continue
        if days <= 0:
            out["now"] += loss
        elif days <= 7:
            out["7d"] += loss
        elif days <= 14:
            out["14d"] += loss
        elif days <= 30:
            out["30d"] += loss
        else:
            out["later"] += loss
    # Cumulative: what's claimable now is also claimable by +7d, etc.
    out["7d"] += out["now"]
    out["14d"] += out["7d"]
    out["30d"] += out["14d"]
    out["later"] += out["30d"]
    return {k: M.shown(v, 2) for k, v in out.items()}


def _registered_backed_fraction(rec: Optional[Dict[str, Any]],
                                row_qty: Any = None) -> float:
    """Share of an open VIOLATION's taxable units a registered account
    backs for a loss sale TODAY: what it bought in that sale's own
    window and still holds (s.54, per holder; the radar's
    registered_window_qty). The sale is superficial for those units and
    the denial is permanent (CA-SL-02): they are not harvestable now
    (backlog TJ-0908). The units it held from before that window deny
    nothing: the rescue list's quantity is its whole holding, what it
    must sell to rescue the EARLIER loss, so it stands in only for a
    sidecar without the field (backlog TJ-1039). Each sale is judged on
    its own (CA-SL-08), so the share is of `row_qty`, the units of this
    account's row, not of every account's (backlog TJ-1242). 0.0 when
    the radar names no registered holder (an older sidecar has no rescue
    list)."""
    reg = 0.0
    win = (rec or {}).get("registered_window_qty")
    if win is not None:
        try:
            reg = abs(float(win))
        except (TypeError, ValueError):
            win = None
    if win is None:
        for x in (rec or {}).get("rescue") or []:
            if not isinstance(x, dict) or x.get("call"):
                continue
            if x.get("holder") != "sheltered":
                continue
            try:
                reg += abs(float(x.get("qty") or 0.0))
            except (TypeError, ValueError):
                continue
    if reg <= 1e-9:
        return 0.0
    try:
        tq = abs(float(row_qty if row_qty
                       else (rec or {}).get("taxable_qty")))
    except (TypeError, ValueError):
        return 1.0
    if tq <= 1e-9:
        return 1.0
    return max(0.0, min(1.0, reg / tq))


def _deadline_passed(clears: Optional[str], today: date) -> bool:
    """A VIOLATION's clears_at is the LAST trade date that rescues the
    loss (inclusive); past it, no sale does."""
    try:
        return bool(clears) and date.fromisoformat(clears) < today
    except ValueError:
        return False


def _registered_age_out(row: Dict[str, Any]) -> Optional[str]:
    """The date a sale today stops being superficial on account of the
    registered side's last buy (last add + 31 days; today or earlier =
    already clear). None when the registered side is unknown (no
    --sheltered input). The holdings name shares only: the radar's
    registered_window_last_add also has a long call (backlog TJ-1177)."""
    if not row.get("sheltered_known"):
        return None
    add = row.get("sheltered_last_add")
    window_add = (row.get("radar") or {}).get("registered_window_last_add")
    if isinstance(window_add, str) and (not add or window_add > str(add)):
        add = window_add
    if not add:
        return date.min.isoformat()          # nothing registered: clear
    try:
        return (date.fromisoformat(add) + timedelta(days=31)).isoformat()
    except ValueError:
        return None


def _advisory_display(rec: Optional[Dict[str, Any]],
                      today: Optional[date] = None) -> str:
    """Short advisory cell: CATEGORY plus the absolute clear date and a
    VIEW-TIME countdown from the sidecar's clears_at (never the stale
    generation-day text) — "clears on DATE, in Nd", matching the radar
    report's CLEARS column. Single token — the report table splits
    cells on whitespace."""
    if not rec:
        return "no-radar-data"
    cell = _advisory_cell(rec, today)
    # '*': a warn-only flag the engine names for a manual check — listed
    # under the table (audit A2-0445).
    return cell + "*" if rec.get("notes") else cell


def _advisory_cell(rec: Dict[str, Any],
                   today: Optional[date] = None) -> str:
    cat = rec.get("category") or "-"
    clears = rec.get("clears_at")
    if clears:
        try:
            days = (date.fromisoformat(clears) - (today or date.today())).days
        except ValueError:
            days = None
        if cat == "VIOLATION" and days is not None and days >= 0:
            # clears_at is the LAST trade date that rescues the loss —
            # inclusive: on the day itself an exit still rescues it
            # (2026-09 audit S033-24).
            return f"{cat}(sell-by:{clears},{days:+d}d)"
        if days is not None and days > 0:
            if cat == "LOCKED" and _locked_fraction(rec) < 1.0 - 1e-9:
                return (f"{cat}(at-risk:{_qfmt(float(rec['at_risk_qty']))}/"
                        f"{_qfmt(abs(float(rec['taxable_qty'])))}sh,"
                        f"clears:{clears},{days:+d}d)")
            if cat == "BLOCKED":
                # Sellable at a loss NOW; the date is the earliest
                # safe REBUY. "clears:" read as "cannot sell until".
                return f"{cat}(sell-ok,no-rebuy-until:{clears},{days:+d}d)"
            return f"{cat}(clears:{clears},{days:+d}d)"
        if days is not None and days <= 0 and cat in ("LOCKED", "BLOCKED",
                                                      "COOLING"):
            # The window has passed since the sidecar was generated —
            # bare "LOCKED" misled; say it cleared.
            return f"{cat}(cleared:{clears})"
        if days is not None and days < 0 and cat == "VIOLATION":
            return f"{cat}(deadline-passed:{clears})"
    return cat


_STALE_RATE_DAYS = 7

# Break-even exit buffer: the EXIT@ column adds 2% above the strict
# no-loss price to absorb fees, slippage, and FX drift between the
# quoted rate and the actual fill/settlement conversion.
_BREAKEVEN_BUFFER = 1.02


def _days_to_long_term(start: Optional[str],
                       today: Optional[date] = None) -> Optional[int]:
    """Days until the position's holding turns long-term (>1 year from
    the position start date). 0 means already long-term. Approximation:
    per-lot terms are decided by the engine at sale time — so the
    boundary is the ENGINE's `held_more_than_one_year` (Pub 550 "more
    than one year" = disposition AFTER the anniversary; Rev. Rul. 66-7
    end-of-month rule), not a fixed 366-day offset, which was a day
    EARLY whenever the year after acquisition held a Feb 29 (acq
    2023-06-01 showed LT on 2024-06-01; the engine termed that sale
    SHORT_TERM)."""
    if not start:
        return None
    try:
        acquired = datetime.strptime(start, "%Y-%m-%d").date()
    except ValueError:
        return None
    from taxjson.engine.us.terms import held_more_than_one_year
    # First date the engine calls long-term: the anniversary (or the
    # 1st of the following month for an end-of-month buy) is never LT
    # itself, so start there and step forward — at most a few days.
    lt_from = acquired.replace(year=acquired.year + 1,
                               day=min(acquired.day, 28))
    for _ in range(40):
        if held_more_than_one_year(start, lt_from.isoformat()):
            break
        lt_from += timedelta(days=1)
    return max(0, (lt_from - (today or date.today())).days)


def _act_item(text: str, cmd: Optional[str] = None):
    """Doc.item() arguments for an `! ` act-on line (lib/out.act): one
    line at the house width, wrapped under itself only on a terminal
    narrower than it."""
    from taxjson.lib import out
    return out.act(text, cmd)[len(out.ACT):], "", out.ACT


def _print_json(doc: Dict[str, Any], args: argparse.Namespace) -> None:
    """The --json document as harvest prints it (`harvest`,
    lib/json_contract), through the one writer (lib/json_out `json_out`):
    sorted, indented, a non-finite figure refused, the command's
    `books_state` when `tjs harvest` runs it. Written by the writer itself,
    not as a Doc's line of its text: the same bytes, and a document `tjs
    watch --harvest` takes as an object (cli/plan `_harvest_doc`, TJ-5921)."""
    json_out(doc, schema="harvest", said=said_by(args), form=SORTED)


def _project_map(files: List[Path]) -> Optional[Path]:
    """The project's ticker.map beside the inputs or one folder up (the
    project root for work/ files), as the QUOTE lines are found."""
    for f in files:
        for d in (f.resolve().parent, f.resolve().parent.parent):
            if (d / "ticker.map").is_file():
                return d / "ticker.map"
    return None


def _booked_as(symbols, ticker_map: Optional[Path]) -> Dict[str, str]:
    """{symbol: the symbol the books hold it under} for each share
    listing of `symbols` a ticker.map (tobase.map read with it) rename
    moves — `TOBASE ZZX.US ZZX.TO`: {ZZX.US: ZZX.TO}. {} without a map
    or when it cannot be read (the wrapper refuses a broken one)."""
    if not symbols or ticker_map is None or not Path(ticker_map).is_file():
        return {}
    try:
        from taxjson.lib.ticker_map_rules import merge_renames
        from taxjson.lib.map_file import load_map_file
        final = merge_renames(load_map_file(Path(ticker_map)),
                              to_base=True)
    except (OSError, ValueError):
        return {}
    out = {}
    for s in symbols:
        b = str(final.get(s) or final.get(s.upper()) or "").upper()
        if b and b != s.upper():
            out[s.upper()] = b
    return out


def main(argv: Optional[List[str]] = None,
         fetchers: Optional[List] = None,
         option_fetchers: Optional[List] = None, *, said: Optional[Said] = None) -> int:
    p = _harvest_parser()
    args = with_said(p.parse_args(argv), said)
    if args.ticker_map is not None and not Path(args.ticker_map).exists():
        # A named input that does not exist is refused, not silently
        # skipped (re-audit A2-1436).
        from taxjson.lib.cli_diag import error as _error
        _error(PROG, f"no such file: --ticker-map {args.ticker_map}")
        return EXIT_INPUT

    is_usa, wash_exempt_accounts = _harvest_country(args)
    from taxjson.lib.wash_scope import scope_more, scope_note
    _scope = scope_note(args.country)

    files = [Path(f) for f in args.files]
    refused = _input_problem(files, [Path(f) for f in args.sheltered])
    if refused:
        error(PROG, refused)
        return EXIT_INPUT
    skipped_options: List[str] = []
    positions = load_positions(files, include_options=args.options,
                               base_currency=args.base_currency,
                               skipped_options=skipped_options)
    # A future's `/` or `\` prefix is `F:`, as the books spell it
    # (lib/futures_prefixes, backlog TJ-5150).
    from taxjson.lib.futures_prefixes import canonical_futures_symbol
    args.symbol = [canonical_futures_symbol(s) for s in args.symbol or []]
    if args.symbol:
        want = {s.upper() for s in args.symbol}
        held = {r["symbol"].upper() for r in positions}
        # A listing the ticker map books under another (TOBASE ZZX.US
        # ZZX.TO: the books hold ZZX.TO) is that row: `harvest ZZX.US`
        # said "No open positions" for a listing the broker shows
        # (backlog TJ-0450), while buy-check / sell-check resolve it.
        for _s, _b in sorted(_booked_as(
                want - held, args.ticker_map or _project_map(files))
                .items()):
            if _b in held:
                from taxjson.lib.cli_diag import note as _note_b
                _note_b(PROG, f"{_s} is booked as {_b} (one security: "
                              f"ticker.map / tobase.map) — its row is "
                              f"{_b}.")
            want.add(_b)
        # `harvest margn` filtered on a SYMBOL "margn" and said "No open
        # positions for margn." with rc 0 (audit A2-0684): a bare token
        # (no .TO/.US listing suffix) that matches nothing is named.
        bare = [s for s in args.symbol
                if s.upper() not in held and "." not in s]
        positions = [r for r in positions if r["symbol"].upper() in want]
        if bare:
            (warn if positions else error)(
                PROG, f"no open position for symbol(s) {', '.join(bare)}",
                details=["harvest takes listed symbols such as AAA.TO / "
                         "BBB.US (not account names)."])
            if not positions:
                return EXIT_FAILURE
    _harvest_skipped_note(args, skipped_options)
    if not positions:
        scope = (f" for {', '.join(args.symbol)}" if args.symbol else "")
        if args.json:
            _print_json({"rows": [], "totals": {}, "omitted": [],
                         "scope_note": _scope}, args)
        else:
            # A live exact Doc: the line written where the print() was.
            _out.Doc(exact=True, width_=0, live=True).line(f"No open positions{scope}.")
        return EXIT_OK

    radar = load_radar([Path(r) for r in args.radar])
    # TX_ADD: last acquisition across the TAXABLE inputs themselves — a
    # taxable rebuy extends the wash window too (a margin
    # buy pushed the clear date past what the sheltered adds implied).
    taxable_agg = load_inventory_agg(files, "TX_ADD")
    sheltered = load_inventory_agg([Path(f) for f in args.sheltered],
                                   "SH_QTY/SH_ADD", include_sold=is_usa)
    show_sheltered = bool(args.sheltered)
    # `tjs harvest` gives the label of what the run's record says is
    # checked (cli/common._basis_label); alone, the file names.
    basis = args.basis_label or gains_basis_label(files, checks=None)

    tickers = sorted({r["symbol"] for r in positions
                      if not r.get("is_option")})
    option_tickers = sorted({r["symbol"] for r in positions
                             if r.get("is_option")})
    total = len(tickers) + len(option_tickers)
    # Progress, on stderr: stdout is the report (or the --json document).
    from taxjson.lib.cli_diag import note as _note
    if not args.brief or args.verbose:
        _note(PROG, f"pricing {total} symbol(s): IBKR -> yfinance -> "
              f"cache{' (options: IBKR -> cache)' if option_tickers else ''}")

    # The project's ticker.map QUOTE lines: next to the inputs, then the
    # project root above work/ — the cwd only last. Looking in the cwd first
    # lost the map whenever the tool ran from elsewhere (audit R1-246).
    _dirs: List[Path] = []
    for f in files:
        for d in (f.resolve().parent, f.resolve().parent.parent):
            if d not in _dirs:
                _dirs.append(d)
    if args.ticker_map is not None:
        # The map NAMED is the one whose QUOTE / CRYPTO lines pick each
        # quote's identity: it was used for the option renames only,
        # and a ticker.map found beside the inputs (or none) quoted the
        # equities (backlog TJ-0911).
        try:
            from taxjson.lib.ticker_map import (map_problem_line,
                                                read_side_rules,
                                                say_map_message)
            _side = read_side_rules(args.ticker_map)
        except (OSError, ValueError) as e:
            error(PROG, f"cannot read --ticker-map {args.ticker_map}: {e}")
            return EXIT_INPUT
        for _msg in _side.problems:
            say_map_message(map_problem_line(_msg))
        external_map = dict(_side.quote)
        crypto_overrides = dict(_side.crypto)
    else:
        external_map = load_yf_map(_dirs + [Path(".")])
        # The coin spellings the books were priced with: fill-crypto's
        # ids, the project's ticker.map CRYPTO lines (A2-0364).
        # Project root first — `tjs run` reads the map from there.
        crypto_overrides = load_crypto_overrides(
            [d for d in reversed(_dirs)])
    yf_map, quote_ratio, quotes, opt_quote = _harvest_prices(
        args, files, tickers, option_tickers, external_map, crypto_overrides,
        _dirs, fetchers, option_fetchers)

    # FX: book costs are BASE currency; quotes arrive in the quoted
    # symbol's native currency. Convert every non-base quote or drop the
    # row loudly — a USD price against CAD basis overstated a real
    # user's SAMPLL.US loss by the full FX factor.
    base = args.base_currency.upper()
    rates_path = args.rates or (files[0].parent / "to_base.csv")
    try:
        fx_history = load_fx_history(rates_path, base)
    except (OSError, ValueError) as e:
        # An unreadable or damaged to_base.csv: one line, whether run
        # as taxjson-harvest or `tjs harvest` (re-audit A2-0790).
        error(PROG, str(e))
        return EXIT_INPUT
    rows, omitted, tot_cost, tot_gross, tot_value = _harvest_rows(
        positions, quotes, opt_quote, quote_ratio, yf_map, base, fx_history,
        rates_path, radar, taxable_agg, sheltered, show_sheltered, is_usa,
        wash_exempt_accounts)

    return _harvest_report(args, rows, omitted, tot_cost, tot_gross, tot_value,
                           basis, _scope, scope_more, is_usa, sheltered,
                           show_sheltered, taxable_agg)


def _harvest_rows(positions: List[Dict[str, Any]], quotes: Dict[str, Any],
                  opt_quote: Dict[str, Optional[str]],
                  quote_ratio: Dict[str, float], yf_map: Dict[str, str],
                  base: str, fx_history: Dict[str, Dict[str, Any]],
                  rates_path: Path, radar: Dict[str, Dict[str, Any]],
                  taxable_agg: Dict[str, Dict[str, Any]],
                  sheltered: Dict[str, Dict[str, Any]], show_sheltered: bool,
                  is_usa: bool, wash_exempt_accounts: Set[str]
                  ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]],
                             float, float, float]:
    """main, the rows: one per position (its quote and rate, cost and
    value, verdict, the radar's advisory and the last buys), the
    positions left out and why, the notes on unknown bases and on
    currencies without a rate, the rows sorted by UNREALIZED; and
    the totals."""
    today_iso = date.today().isoformat()
    stale_warned: set = set()
    # The positions left out, and why: --json lists them, and a quote
    # currency with no rate is said once, naming its symbols (backlog
    # TJ-0024: it was said per row, the symbol cut off the one-line
    # view, and --json had no trace of the row).
    omitted: List[Dict[str, Any]] = []
    no_rate: Dict[str, List[str]] = {}

    def _omit(r: Dict[str, Any], reason: str) -> None:
        omitted.append({"account": r["account"], "symbol": r["symbol"],
                        "reason": reason})

    rows: List[Dict[str, Any]] = []
    tot_cost = tot_value = 0.0
    # The TOTAL row's PCT divides by the GROSS capital at stake: a
    # short's (negative) credited proceeds netted against long cost made
    # every-row -10% read -50%, or flip sign (audit S034-05).
    tot_gross = 0.0
    unknown_basis: List[str] = []
    for r in positions:
        q = quotes.get(r["symbol"])
        if q is None:
            _omit(r, "no price")
            continue
        if r.get("unknown_cost"):
            # Part of the holding's cost is unknown (an OPENING with
            # cost=unknown): the known part's cost against the whole
            # holding's value read as a definite GAIN and swelled the
            # totals (backlog TJ-0710). Left out, with the reason.
            _omit(r, "cost basis unknown for part of the holding")
            if r["symbol"] not in unknown_basis:
                unknown_basis.append(r["symbol"])
            continue
        if r.get("is_option"):
            # Premium currency follows the UNDERLYING's listing — the
            # OCC string itself may carry no suffix (or embed it before
            # the contract block), which would misread as USD. The
            # listing is the contract QUOTED (a ticker.map rename's
            # source), not the pipeline's consolidated code.
            _qs = opt_quote.get(r["symbol"]) or r["symbol"]
            qcur = quote_currency(parse_option_underlying(_qs) or _qs)
        else:
            # The source's own currency when it reports one (Yahoo's
            # metadata; minor units already normalized), else the quote
            # spelling's (audit S077-00/-04, R1-150).
            _spelled = yf_map.get(r["symbol"], r["symbol"])
            if q.currency is None and minor_unit_listing(_spelled):
                # An LSE line's quote may be in pence: one that does not
                # say (a cache entry written before S077-04, or a tier
                # with no unit) is never valued as pounds (audit
                # A2-0379 / A2-0692).
                warn(PROG, f"the {q.source} quote for {r['symbol']} "
                           f"({_spelled}) does not say whether it is in "
                           f"pence or pounds — omitted. Refresh it online "
                           f"(Yahoo names the unit).")
                _omit(r, "quote unit unknown (pence or pounds)")
                continue
            qcur = q.currency or quote_currency(_spelled)
        if qcur is None:
            warn(PROG, f"cannot tell which currency the quote for "
                       f"{r['symbol']} ({yf_map.get(r['symbol'], r['symbol'])}"
                       f") is in — omitted. Map it with a ticker.map QUOTE line to a "
                       f"listing with a known suffix (.US/.TO/.L/...).")
            _omit(r, "quote currency unknown")
            continue
        fx = 1.0
        if qcur != base:
            fx, rate_date = latest_rate(fx_history, qcur, today_iso)
            if fx is None:
                _omit(r, f"no {qcur}->{base} rate")
                syms = no_rate.setdefault(qcur, [])
                if r["symbol"] not in syms:
                    syms.append(r["symbol"])
                continue
            age = (date.today() - date.fromisoformat(rate_date)).days
            if age > _STALE_RATE_DAYS and qcur not in stale_warned:
                stale_warned.add(qcur)
                warn(PROG, f"{qcur}->{base} rate is {age}d old "
                           f"({rate_date}) — run `tjs run` to refresh.")
        mult = (float(r.get("multiplier") or OPTION_MULTIPLIER)
                if r.get("is_option") else 1.0)
        ratio = (1.0 if r.get("is_option")
                 else quote_ratio.get(r["symbol"], 1.0))
        if (ratio != 1.0 and q.listing
                and q.listing != yf_map.get(r["symbol"])):
            # The source priced the book symbol's own listing (an IBKR
            # hit: that tier never sees a QUOTE remap), so the quote is
            # already per book share: the QUOTE line's ratio is for its
            # target's quote only (backlog TJ-1038).
            ratio = 1.0
        value = r["qty"] * ratio * q.price * mult * fx
        # A written option's premium already recognised at the write
        # (grant timing) is not recovered by the buy-back: the close
        # books the whole buy-back cost as the loss. Netting it against
        # the buy-back value showed a GAIN where the engine books a loss
        # (2026-09 audit R1-230).
        cost_basis = r["cost"] + (r.get("recognised_premium") or 0.0)
        unreal = value - cost_basis
        pct = (unreal / abs(cost_basis) * 100) if cost_basis else 0.0
        verdict = ("LOSS" if unreal < -0.005
                   else "GAIN" if unreal > 0.005 else "FLAT")
        # NATIVE-currency price at which a full exit TODAY books no
        # base-currency loss: the (base-CCY) book cost converted back
        # into the trading currency at today's rate, per share/contract
        # unit, plus the 2% buffer. Long positions only — a short's
        # exit is a cover with inverted semantics.
        exit_native = None
        if (unreal < -0.005 and r["qty"] > 0 and r["cost"] > 0
                and fx > 0):
            # In the QUOTED listing's units (a QUOTE ratio's).
            exit_native = M.shown(
                r["cost"] / (r["qty"] * ratio * mult * fx)
                * _BREAKEVEN_BUFFER, 4)
        expiry = (parse_option_expiry(r["symbol"])
                  if r.get("is_option") else None)
        dte = None
        if expiry:
            try:
                dte = (date.fromisoformat(expiry) - date.today()).days
            except ValueError:
                pass
        sh = sheltered.get(r["symbol"])
        tx = taxable_agg.get(r["symbol"])
        rows.append({
            **r,
            "cost_basis": cost_basis,
            "multiplier": mult,
            "quote_symbol": (opt_quote.get(r["symbol"])
                             if r.get("is_option") else None),
            "expiry": expiry,
            "dte": dte,
            "taxable_last_add": (tx or {}).get("last_add"),
            "taxable_last_add_days": _days_from_today((tx or {}).get(
                "last_add")),
            "sheltered_qty": (sh or {}).get("qty", 0.0),
            "sheltered_last_add": (sh or {}).get("last_add"),
            "sheltered_last_add_days": _days_from_today((sh or {}).get(
                "last_add")),
            "price": q.price,
            # Per BOOK share, beside COST/SH: a QUOTE ratio's quote is
            # per quoted unit.
            "price_base": q.price * fx * ratio,
            "quote_ratio": ratio,
            "price_currency": qcur,
            "fx_rate": fx,
            "breakeven_exit_native": exit_native,
            "breakeven_exit_currency": (qcur if exit_native is not None else None),
            "price_source": q.source,
            "value": value,
            "unrealized": unreal,
            "pct": pct,
            "verdict": verdict,
            # A stand-alone short sale is short-term whenever it is
            # covered (US-HOLD-03): no countdown to LT (audit A2-1176).
            "days_to_long_term": (_days_to_long_term(r["holding_start"])
                                  if is_usa and r["qty"] > 0 else None),
            "short": r["qty"] < 0,
            "radar": radar.get(r["symbol"]),
            "sheltered_known": show_sheltered,
            "wash_exempt": r["account"] in wash_exempt_accounts,
        })
        tot_cost += cost_basis
        tot_gross += abs(cost_basis)
        tot_value += value
    if unknown_basis:
        warn(PROG, f"{', '.join(unknown_basis)} omitted: the books do not "
                   f"have the cost of part of the holding (an `OPENING "
                   f"... cost=unknown` line, a transfer in with no "
                   f"cost), so its gain or loss cannot be told — give "
                   f"that cost, then `tjs run`.")
    for qcur, syms in sorted(no_rate.items()):
        # `tjs run` fetches the rates of [settings] source_currencies
        # only: a currency only a QUOTE line's listing is in is never
        # fetched, so "run `tjs run`" alone fixed nothing (TJ-0024).
        warn(PROG, f"{', '.join(syms)} omitted: no {qcur}->{base} rate — "
                   f"add \"{qcur}\" to source_currencies in taxjson.toml, "
                   f"then `tjs run`",
             details=[f"{rates_path} has no {qcur} rate: `tjs run` "
                      f"fetches the rates of the [settings] "
                      f"source_currencies only, not the currency of a "
                      f"ticker.map QUOTE line's listing."])
    rows.sort(key=lambda x: x["unrealized"])    # harvestable losses first
    return rows, omitted, tot_cost, tot_gross, tot_value


def _harvest_report(args: argparse.Namespace, rows: List[Dict[str, Any]],
                    omitted: List[Dict[str, Any]], tot_cost: float,
                    tot_gross: float, tot_value: float, basis: str,
                    _scope: str, scope_more: Any, is_usa: bool,
                    sheltered: Dict[str, Dict[str, Any]],
                    show_sheltered: bool,
                    taxable_agg: Dict[str, Dict[str, Any]]) -> int:
    """main, the report: the recovery schedule and the totals, then the
    --json document or the text report (the table, the harvestable
    losses and what to do, the legend and the notes)."""
    schedule = _recovery_schedule(rows)
    totals = {
        "cost": M.shown(tot_cost, 2),
        "gross_cost": M.shown(tot_gross, 2),
        "value": M.shown(tot_value, 2),
        "unrealized": M.shown(tot_value - tot_cost, 2),
        "currency": args.base_currency,
        "positions": len(rows),
        "basis": basis,
        "harvestable": schedule,
    }
    if args.json:
        # CA-PLAN-04 / US-PLAN-04 in the JSON too (audit A2-1171).
        _print_json({"rows": rows, "totals": totals,
                     "omitted": omitted, "scope_note": _scope}, args)
        return 0

    show_options, _bc, header, aligns, body, total_cells = \
        _harvest_table(args, is_usa, rows, sheltered, show_sheltered,
                       taxable_agg, tot_cost, tot_gross, tot_value)

    from taxjson.lib import out
    from taxjson.lib.wash_scope import advisory_parts
    doc = _harvest_doc(args, basis, out, _bc, header, aligns, body, total_cells)

    # When can the paper losses become CLAIMED losses? Cumulative
    # schedule from the radar's clear dates.
    if any(r["verdict"] == "LOSS" for r in rows):
        cur = args.base_currency
        parts = [f"now {fmt_money(schedule['now'])}"]
        for k in ("7d", "14d", "30d"):
            parts.append(f"<={k} {fmt_money(schedule[k])}")
        if schedule["later"] > schedule["30d"]:
            parts.append(f"later {fmt_money(schedule['later'])}")
        line = f"HARVESTABLE LOSSES ({cur}, cumulative): " + \
               " | ".join(parts)
        if schedule["no_clear"]:
            line += (f"  [+{fmt_money(schedule['no_clear'])} with no "
                     f"clear date — see ADVISORY]")
        doc.blank()
        doc.line("\n".join(out.wrap(line, doc.w, "", "  ")))
        _risk_now = sum(abs(float(r.get("unrealized") or 0.0))
                        for r in rows
                        if r.get("verdict") == "LOSS"
                        and ((r.get("radar") or {}).get("category")
                             == "RISK"))
        _blocked_now = sum(abs(float(r.get("unrealized") or 0.0))
                           for r in rows
                           if r.get("verdict") == "LOSS"
                           and ((r.get("radar") or {}).get("category")
                                == "BLOCKED"))
        _flag_n = len({r["symbol"] for r in rows
                       if r.get("verdict") == "LOSS"
                       and (r.get("radar") or {}).get("notes")})
        if args.brief:
            _hd = "tjs harvest --details"
            if _risk_now > 0.005:
                doc.item(*_act_item(
                    f"RISK rows ({fmt_money(_risk_now)}): no "
                    + ("IRA buy" if is_usa else "sheltered buy or DRIP")
                    + " for 30 days after selling", _hd))
            if _blocked_now > 0.005:
                doc.item(*_act_item(
                    f"BLOCKED rows ({fmt_money(_blocked_now)}): no rebuy "
                    f"before the clear date", _hd))
            if _flag_n:
                doc.item(*_act_item(f"{_flag_n} position(s) flagged for a "
                                 f"manual check", _hd))
            doc.para(scope_more(_hd, args.country))
            doc.print()
            return 0
        if _risk_now > 0.005:
            _pause = ("IRA buys and dividend reinvestment" if is_usa
                      else "DRIPs/sheltered adds")
            doc.item(f"RISK rows ({fmt_money(_risk_now)}) count as "
                     f"claimable now — no buys inside the past 30 days; "
                     f"pause {_pause} for 30 days AFTER "
                     f"selling or the denial is permanent.")
        if _blocked_now > 0.005:
            doc.item(f"BLOCKED rows ({fmt_money(_blocked_now)}) count as "
                     f"claimable now — a recent loss with no buys inside "
                     f"its window; selling more at a loss today is clean. "
                     f"Do NOT rebuy before the no-rebuy-until date or "
                     f"BOTH losses are denied.")
        doc.item("Estimates at today's prices; any new buy on either side "
                 "pushes a clear date out.")

    if args.brief:
        # No loss: no action line; the long form is --details.
        doc.blank()
        doc.para(scope_more("tjs harvest --details", args.country))
        doc.print()
        return 0
    _harvest_columns_notes(doc, rows, show_options, show_sheltered, is_usa, out,
                           advisory_parts)
    # CA-PLAN-04 / US-PLAN-04 (audit S054-22).
    doc.blank()
    doc.para(_scope)
    doc.print()
    return 0


def _harvest_columns_notes(doc: Any, rows: List[Dict[str, Any]],
                           show_options: bool, show_sheltered: bool,
                           is_usa: bool, out: Any, advisory_parts: Any) -> None:
    """main, the text report's COLUMNS legend (the columns shown) and
    its NOTES: written options, crypto accounts, a deferred wash and
    the positions flagged for a manual check. `out` and
    `advisory_parts` are main's imports."""
    # What the columns mean.
    legend: List[str] = [
        "TX_ADD: last buy in the taxable accounts; a rebuy within 30 days "
        "of a loss sale defers the loss into the new shares and extends "
        "the clear date.",
        "EXIT@: the native price of a full exit today with no "
        "base-currency loss (book cost at today's FX, plus 2% for fees "
        "and drift); LOSS rows only."]
    if show_options:
        legend.append("Options: PRICE and COST/SH are per-share premium; "
                      "UNREALIZED uses the declared contract size (100 "
                      "when none); DTE = days to expiry. Rebuying the SAME "
                      "contract within 30 days of a loss sale still "
                      "triggers the rule.")
    if show_sheltered:
        # The two countries' rules differ (re-audit A2-1299): an IRA
        # buy in the window washes the loss for good whether or not
        # the IRA still holds it (Rev. Rul. 2008-5); a registered
        # account's buy denies it only for the units it still holds
        # 30 days after the sale (s.54 / s.40(2)(g), CA-SL-02/08).
        if is_usa:
            legend.append("SH_QTY: shares held in sheltered accounts; "
                          "SH_ADD: last IRA buy (held or since sold), one "
                          "within 30 days either side of a loss sale makes "
                          "the loss PERMANENTLY disallowed.")
        else:
            legend.append("SH_QTY: shares held in sheltered accounts; "
                          "SH_ADD: last registered-account buy, one within "
                          "30 days either side of a loss sale makes the "
                          "loss PERMANENTLY denied for the units the "
                          "registered account still holds 30 days after "
                          "the sale.")
    legend.append("Signed days: -Nd = N days ago, +Nd = N days ahead "
                  "(ADVISORY clear dates), from the most recent buy on "
                  "either side.")
    if is_usa:
        legend.append("LT_IN approximates from the earliest lot's "
                      "holding period (a wash-sale replacement's includes "
                      "the loss shares' days, US-WASH-10); per-lot ST/LT "
                      "is decided by the engine at sale time; an open "
                      "short shows ST (US-HOLD-03).")
    doc.section("COLUMNS")
    doc.items(legend)

    notes: List[str] = []
    if any(abs(r.get("recognised_premium") or 0) > 0.005 for r in rows):
        notes.append("Written options under grant timing: the premium "
                     "was taxed when the option was written, so COST "
                     "leaves it out and UNREALIZED is the capital loss "
                     "a buy-back books today (the whole buy-back cost).")
    if any(r.get("wash_exempt") for r in rows):
        notes.append("no-wash-rule(crypto): a crypto account is not "
                     "subject to the wash-sale rule (US-WASH-13) — its "
                     "losses are claimable now and a rebuy does not "
                     "defer them; TX_ADD does not apply to those rows.")
    tot_deferred = sum(float(r.get("deferred_wash") or 0) for r in rows)
    if tot_deferred > 0.005:
        carriers = sum(1 for r in rows
                       if float(r.get("deferred_wash") or 0) > 0.005)
        notes.append(f"DEFERRED WASH: {fmt_money(tot_deferred)} of the "
                     f"book cost across {carriers} position(s) is "
                     f"prior DENIED losses — UNREALIZED on those rows "
                     f"includes recycled loss, not only new loss "
                     f"(per-row amounts in --json / `tjs list`).")
    _flagged = [(r["symbol"], n) for r in rows
                for n in ((r.get("radar") or {}).get("notes") or [])
                if r.get("verdict") == "LOSS"]
    if notes or _flagged:
        doc.section("NOTES")
        doc.items(notes)
    if _flagged:
        # CA-SL-14/15, US-WASH-12/14/15: the engine only warns, so the
        # loss still counts as claimable — but check it by hand.
        doc.item("ADVISORY '*': flagged for a manual check (the "
                 "engine only warns; the loss is counted as "
                 "claimable):")
        for sym, n in dict.fromkeys(_flagged):
            body, more = advisory_parts(f"{sym}: {n}",
                                        out.label("note", doc.w))
            for t in [body] + [out.label("note", doc.w) + str(m)
                               for m in more]:
                doc.item(t, indent="  ")


def _harvest_doc(args: argparse.Namespace, basis: str, out: Any, _bc: str,
                 header: List[str], aligns: List[str],
                 body: List[List[str]], total_cells: List[str]
                 ) -> Any:
    """main, the text report: the document, its title and legend line,
    and the table fitted to the width (as few tables as fit, each led
    by ACCOUNT and SYMBOL; unwrapped, the one full table). `out` is
    main's import of taxjson.lib.out."""
    doc = out.Doc(f"HARVEST — unrealized open positions, "
                  f"{args.base_currency}, basis: {basis}")
    if args.brief:
        # The legend, before the table (docs/output-style.md).
        doc.para("Losses first. PRICE: ^ IBKR, + yfinance, * cache. "
                 "ADVISORY: the wash radar's.")
    else:
        doc.para("Losses first. PRICE marks its source: ^ IBKR, + "
                 "yfinance, * cache. ADVISORY is the wash radar's.")
        doc.blank()
    # Too wide for the width: the columns are packed into as few tables
    # as fit, each led by ACCOUNT and SYMBOL — the position and its
    # verdict; the radar's advisory and the last buys; the cost and the
    # break-even price — a group split only when it cannot fit whole;
    # the TOTAL row stays under UNREALIZED. A table that cannot fit even
    # one column goes one block per position. Unwrapped (TAXJSON_WIDTH=0,
    # a captured run): the one full table, as before.
    def _fit(cols, per_record=True):
        foot = ([[total_cells[i] for i in cols]]
                if header.index(f"UNREALIZED\n{_bc}") in cols else ())
        return out.fit_table(
            [header[i] for i in cols], [[r[i] for i in cols] for r in body],
            aligns=[aligns[i] for i in cols], foot=foot,
            width_=doc.w, key=(0, 1), per_record=per_record)

    def _fits(cols):
        return max(map(len, _fit([0, 1] + cols, per_record=False))) <= doc.w

    full = _fit(list(range(len(header))), per_record=False)
    if doc.w <= 0 or max(map(len, full)) <= doc.w:
        doc.line("\n".join(full))
    else:
        def _idx(*names):
            return [header.index(h) for h in names if h in header]
        wash = _idx("ADVISORY", "TX_ADD", "SH_ADD")
        cost = _idx(f"COST/SH\n{_bc}", "EXIT@\nnative")
        core = [i for i in range(2, len(header))
                if i not in wash and i not in cost]
        tables: List[List[int]] = []
        cur: List[int] = []
        for group in (core, wash, cost):
            if cur and _fits(cur + group):
                cur += group
                continue
            if cur:
                tables.append(cur)
                cur = []
            for i in group:
                if cur and not _fits(cur + [i]):
                    tables.append(cur)
                    cur = []
                cur.append(i)
        tables.append(cur)
        for k, cols in enumerate(tables):
            if k:
                doc.blank()
            doc.line("\n".join(_fit([0, 1] + cols)))
    return doc


def _harvest_country(args: argparse.Namespace) -> Tuple[bool, Set[str]]:
    """main: US or Canada, the base currency (the country's own when
    none is given, set on args) and the crypto accounts outside the
    wash-sale rule (US only)."""
    from taxjson.lib.country import is_usa as _country_is_usa
    from taxjson.lib.country import home_currency as _home_currency
    is_usa = _country_is_usa(args.country)
    # The books are in the country's currency unless told otherwise —
    # a CAD default refused a US project's own USD books (re-audit
    # A2-0433 / A2-0746, the COMMANDS-14 twin).
    if not args.base_currency:
        args.base_currency = _home_currency(args.country)
    # US-PLAN-05: a US crypto account is outside §1091 (US-WASH-13).
    # Canada has no such carve-out (crypto is property under s.54), so
    # the set stays empty there — the two countries never mix.
    wash_exempt_accounts = (set(args.crypto_account) if is_usa
                            else set())
    return is_usa, wash_exempt_accounts


def _harvest_skipped_note(args: argparse.Namespace,
                          skipped_options: List[str]) -> None:
    """main: the note naming the option positions left out (pass
    --options to include them), with --symbol only those of the
    symbols asked."""
    if args.symbol:
        skipped_options = [s for s in skipped_options
                           if s.upper() in {w.upper() for w in args.symbol}]
    if skipped_options:
        # Said like the crypto accounts the wrapper leaves out: a book
        # holding only a written put showed "No open positions." with no
        # word of the option (backlog TJ-0167).
        _opts = sorted(set(skipped_options))
        from taxjson.lib.cli_diag import note as _note_opts
        _note_opts(PROG, f"{len(skipped_options)} option position(s) "
                         f"excluded (pass --options to include them): "
                         f"{', '.join(_opts[:3])}"
                         + (f" +{len(_opts) - 3} more"
                            if len(_opts) > 3 else "") + ".")


def _harvest_prices(args: argparse.Namespace, files: List[Path],
                    tickers: List[str], option_tickers: List[str],
                    external_map: Dict[str, Any],
                    crypto_overrides: Dict[str, str], _dirs: List[Path],
                    fetchers: Optional[List[Any]],
                    option_fetchers: Optional[List[Any]]
                    ) -> Tuple[Dict[str, str], Dict[str, float],
                               Dict[str, Any], Dict[str, Optional[str]]]:
    """main, the prices: each listing's Yahoo spelling and QUOTE ratio,
    its quote through IBKR -> yfinance -> cache, the contract quoted
    for each option and its price, and the warnings for those left
    unpriced."""
    yf_map: Dict[str, str] = {}
    # A QUOTE line's QTY_RATIO: the quoted ticker's units per book share
    # (`QUOTE ZZOLD.TO ZZNEW.TO 0.25`: 4 old = 1 new). Ignored, 100 old
    # shares were valued as 100 new ones (backlog TJ-0709).
    quote_ratio: Dict[str, float] = {}
    for t in tickers:
        if t in external_map:
            yf_map[t] = external_map[t][0]
            try:
                _ratio = float(external_map[t][1])
            except (TypeError, ValueError, IndexError):
                _ratio = 1.0
            quote_ratio[t] = _ratio if _ratio > 0 else 1.0
            continue
        yf = yf_symbol_for(t, crypto_overrides)
        if yf is not None:
            yf_map[t] = yf

    cache_path = args.price_cache or (files[0].parent / ".price_cache.json")
    quotes = fetch_prices(yf_map, cache_path=cache_path,
                          max_cache_age_days=args.price_cache_age,
                          use_ibkr=not args.no_ibkr,
                          ibkr_host=args.ibkr_host,
                          ibkr_port=args.ibkr_port,
                          verbose=args.verbose,
                          fetchers=fetchers)
    # The contract to QUOTE for each option position (see --ticker-map).
    # Not named (the console script run on <project>/work/*_gains_wash.
    # json): the project's ticker.map next to the inputs or one level
    # up, as for the QUOTE lines — without it a TOBASE-renamed option was
    # quoted as the other listing's contract (re-audit A2-0885).
    _tmap = args.ticker_map
    if _tmap is None and option_tickers:
        _tmap = next((d / "ticker.map" for d in _dirs
                      if (d / "ticker.map").is_file()), None)
    opt_quote = _option_quote_symbols(option_tickers, files, _tmap)
    if option_tickers:
        _oq = fetch_option_prices(
            sorted({opt_quote[t] for t in option_tickers
                    if opt_quote.get(t)}),
            cache_path=cache_path,
            max_cache_age_days=args.price_cache_age,
            use_ibkr=not args.no_ibkr,
            ibkr_host=args.ibkr_host, ibkr_port=args.ibkr_port,
            verbose=args.verbose, fetchers=option_fetchers)
        for t in option_tickers:
            if opt_quote.get(t) and opt_quote[t] in _oq:
                quotes[t] = _oq[opt_quote[t]]
    unpriced = sorted(set(tickers) - set(quotes))
    if unpriced:
        warn(PROG, f"no price from any tier for: {', '.join(unpriced)} "
                   f"— rows omitted.")
    unpriced_opts = sorted(t for t in set(option_tickers) - set(quotes)
                           if opt_quote.get(t))
    if unpriced_opts:
        warn(PROG, f"{len(unpriced_opts)} option position(s) unpriced "
                   f"(options quote only through IBKR — start TWS/"
                   f"Gateway): {', '.join(unpriced_opts)} — rows "
                   f"omitted.")
    return yf_map, quote_ratio, quotes, opt_quote


def _harvest_table(args: argparse.Namespace, is_usa: bool,
                   rows: List[Dict[str, Any]],
                   sheltered: Dict[str, Dict[str, Any]],
                   show_sheltered: bool,
                   taxable_agg: Dict[str, Dict[str, Any]],
                   tot_cost: float, tot_gross: float,
                   tot_value: float
                   ) -> Tuple[bool, str, List[str], List[str],
                              List[List[str]], List[str]]:
    """main, the text report's table: the columns shown, the header
    and its alignments, a row of cells per position and the TOTAL
    row."""
    # Everything is BASE currency: PRICE is the native quote x FX, with
    # its source marked (^ IBKR, + yfinance, * cache). TX_QTY is this
    # taxable account's shares; SH_QTY (with --sheltered) is the
    # sheltered side's total. TX_ADD / SH_ADD name the last acquisition
    # on each side as DATE(-Nd): BOTH extend the wash window — a
    # taxable rebuy defers the loss, a sheltered add denies it
    # permanently. Signed days: negative = past (adds), positive =
    # future (ADVISORY clear dates).
    show_options = bool(args.options)
    # Money columns carry their currency on a SECOND header line
    # ("CAD" under COST/SH etc.) — stacked, so the label never widens
    # a column the data hasn't already widened. EXIT@ values embed
    # their own (native) currency per row.
    _bc = args.base_currency
    header = ["ACCOUNT", "SYMBOL", "TX_QTY"]
    if show_sheltered:
        header.append("SH_QTY")
    header += [f"COST/SH\n{_bc}", f"PRICE\n{_bc}", "EXIT@\nnative",
               f"UNREALIZED\n{_bc}", "PCT", "VERDICT"]
    if show_options:
        header.append("DTE")
    if is_usa:
        header.append("LT_IN")
    header.append("TX_ADD")
    if show_sheltered:
        header.append("SH_ADD")
    header.append("ADVISORY")
    aligns = ["<", "<", ">"] + ([">"] if show_sheltered else []) \
        + [">", ">", ">", ">", ">", "<"] \
        + (["<"] if show_options else []) \
        + (["<"] if is_usa else []) + ["<"] \
        + (["<"] if show_sheltered else []) + ["<"]
    body = []
    for r in rows:
        # Per-share terms for BOTH cells: an option's book cost covers
        # qty contracts x 100 shares, so divide by the multiplier too —
        # COST/SH then compares 1:1 against the per-share premium.
        denom = r["qty"] * r.get("multiplier", 1.0)
        cps = r.get("cost_basis", r["cost"]) / denom if denom else 0.0
        cells = [r["account"], r["symbol"], _qfmt(r["qty"])]
        if show_sheltered:
            cells.append(_qfmt(r["sheltered_qty"])
                         if r["sheltered_qty"] else "-")
        _be = r.get("breakeven_exit_native")
        cells += [f"{M.shown(cps, 4):,.4f}",
                  _price_display(r["price_base"], r["price_source"]),
                  (f"{M.shown(_be, 4):,.4f}{r['breakeven_exit_currency']}"
                   if _be is not None else "-"),
                  fmt_money(r["unrealized"]),
                  f"{r['pct']:.1f}%", r["verdict"]]
        if show_options:
            d = r.get("dte")
            cells.append("-" if d is None
                         else ("EXP" if d <= 0 else f"{d}d"))
        if is_usa:
            d = r["days_to_long_term"]
            cells.append("ST" if r.get("short") else
                         "LT" if d == 0 else (f"{d}d" if d is not None
                                              else "-"))
        cells.append(_add_display(taxable_agg.get(r["symbol"])))
        if show_sheltered:
            cells.append(_add_display(sheltered.get(r["symbol"])))
        cells.append(("no-wash-rule(crypto)" if r.get("wash_exempt")
                      else _advisory_display(r["radar"]))
                     if r["verdict"] == "LOSS" else "-")
        body.append([str(c) for c in cells])
    total_cells = ["TOTAL", "-", "-", "-", "-", "-",
                   fmt_money(tot_value - tot_cost),
                   (f"{(tot_value - tot_cost) / tot_gross * 100:.1f}%"
                    if tot_gross > 1e-9 else "0.0%"), "-"]
    if show_sheltered:
        total_cells.insert(3, "-")
    if show_options:
        total_cells.append("-")                 # DTE
    if is_usa:
        total_cells.append("-")
    total_cells.append("-")                     # TX_ADD
    if show_sheltered:
        total_cells.append("-")                 # SH_ADD
    total_cells.append("-")                     # ADVISORY
    return show_options, _bc, header, aligns, body, total_cells


def _harvest_parser() -> argparse.ArgumentParser:
    """taxjson-harvest's arguments: the gains files, the radar and
    sheltered reports, the symbols, options, the country and base
    currency, the rates, the IBKR tier, the price cache, ticker.map,
    the crypto accounts and the output's form."""
    p = argparse.ArgumentParser(
        prog=PROG,
        description="Unrealized gain/(loss) per open position at current "
                    "prices (IBKR -> yfinance -> cache) — the "
                    "tax-loss-harvest view, losses first, with the wash "
                    "radar's advisory on each loss.")
    p.add_argument("files", nargs="+", metavar="FILE",
                   help="Canonical per-account gains JSONs (prefer the "
                        "_gains_wash.json files — the filing basis)")
    p.add_argument("--radar", action="append", default=[], metavar="FILE",
                   help="wash_radar_<account>.json sidecar(s) for the "
                        "ADVISORY column; repeatable")
    p.add_argument("--sheltered", action="append", default=[],
                   metavar="FILE",
                   help="SHELTERED accounts' gains JSONs; adds SH_QTY "
                        "(shares held sheltered) and SH_ADD (date the "
                        "sheltered side last acquired, as DATE(-Nd) — "
                        "the 30-day superficial-loss window measures "
                        "from there); repeatable. The taxable inputs' "
                        "own last adds always show as TX_ADD")
    p.add_argument("--symbol", action="append", default=[], metavar="NAME",
                   help="Only these symbols (case-insensitive; repeatable)")
    p.add_argument("--options", action="store_true",
                   help="Include OCC option positions (e.g. LEAPS). "
                        "Options price ONLY through the IBKR tier (+ "
                        "cache) — with no gateway running they are "
                        "listed as unpriced, never marked from a bad "
                        "source. Adds a DTE (days-to-expiry) column")
    add_country_argument(p, help="Project country (required; adds the LT "
                                 "IN column for usa)")
    p.add_argument("--base-currency", default=None, metavar="CURR",
                   type=norm_currency,
                   help="Base currency of the books (default: the "
                        "--country's home currency, CAD or USD). Quotes "
                        "in other currencies convert via --rates")
    p.add_argument("--rates", type=Path, default=None, metavar="FILE",
                   help="FX rates file (the pipeline's to_base.csv; "
                        "default: to_base.csv next to the first input). "
                        "Non-base quotes with no usable rate are omitted "
                        "with a warning — never mixed in unconverted")
    p.add_argument("--no-ibkr", action="store_true",
                   help="Skip the IBKR tier (no TWS/Gateway running)")
    p.add_argument("--ibkr-host", default=DEFAULT_IBKR_HOST)
    p.add_argument("--ibkr-port", type=int, default=DEFAULT_IBKR_PORT,
                   help="4001 Gateway live, 7496 TWS live (default: 4001)")
    p.add_argument("--price-cache", type=Path, default=None, metavar="FILE",
                   help="Price cache path (default: .price_cache.json next "
                        "to the first input)")
    p.add_argument("--price-cache-age", type=int,
                   default=DEFAULT_MAX_CACHE_AGE_DAYS, metavar="DAYS",
                   help="Days before a cache-served price warns "
                        "(default: %(default)s)")
    p.add_argument("--ticker-map", type=Path, default=None, metavar="FILE",
                   help="The project's ticker.map: its QUOTE and CRYPTO "
                        "lines pick what each holding is quoted as. "
                        "With --options, a "
                        "contract the pipeline renamed onto another "
                        "listing's code (TOBASE SAMPLK.US SAMPLJ.TO turns "
                        "SAMPLK...US calls into SAMPLJ...TO) is quoted as the "
                        "contract actually held — found in the "
                        "account's <acct>_raw_gains.json — in its own "
                        "currency. Default: ticker.map next to the "
                        "inputs or in the folder above them (the "
                        "project root for work/ files)")
    p.add_argument("--crypto-account", action="append", default=[],
                   metavar="ACCOUNT",
                   help="An input account marked `crypto = true` "
                        "(repeatable). In a usa project its losses are "
                        "outside the wash-sale rule (US-WASH-13) and "
                        "count as claimable now; in a canada project "
                        "the superficial-loss rule applies to crypto as "
                        "to shares, so this changes nothing")
    p.add_argument("--json", action="store_true",
                   help="Emit the report as JSON instead of text")
    p.add_argument("--basis-label", default=None, metavar="LABEL",
                   help="The gains files' basis label to print (`tjs harvest` "
                        "gives the one the run's record says is checked; "
                        "default: from the file names)")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Show per-tier price-chain diagnostics")
    p.add_argument("--brief", action="store_true",
                   help="The essentials (docs/output-style.md): a legend, "
                        "the tables, the harvestable losses and one line "
                        "per action; no COLUMNS / NOTES / scope "
                        "paragraph (`tjs harvest` passes it unless "
                        "--details)")
    return p


if __name__ == "__main__":
    sys.exit(main())
