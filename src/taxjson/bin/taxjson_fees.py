#!/usr/bin/env python3
"""
taxjson_fees.py

Trading-fee report, broken down by brokerage, with comparison statistics.

"Trading fees" here means `commission + fee` on BUYSELL / ASSIGN rows only —
the same rows taxjson-gains counts for `summary.total_fees_by_currency`
(dividends, transfers, and other non-trade rows are excluded). Rebates
(negative net fees) ARE included, so a brokerage's true net cost shows.
The YEAR is the TRADE date's and each fee is converted at its trade
date's rate (the per-trade `tjs fees` view's window); `tjs sum`
FEES and the .sum use the project's tax_date (settle in Canada) and the
book's converted amounts, so the two differ by the fees of trades that
straddle Dec 31 and by a few cents of FX (audit R1-290).

Brokerage attribution is read from each input file's
`metadata.source_brokerage` (set by taxjson-brokerage at parse time);
transactions themselves carry no broker tag. So this tool consumes the
PARSED per-broker JSONs in the cache — `<account>_<broker>.json` — NOT the
merged/base/gains files (which have already blended brokers together).

Because the parsed files predate the merge's dedup, rows are de-duplicated
with the books' own rule (taxjson_sort.plan_dedup: one id in two overlapping
exports is one row; identical rows in separate .tt files or in statements of
different broker accounts are separate trades), so a re-downloaded,
overlapping statement isn't double-counted and the report agrees with the
books.

Usage:
    taxjson-fees-sum --cache work --year 2026
    taxjson-fees-sum --cache work --year 2026 --to CAD --rates work/to_base.csv
    taxjson-fees-sum --cache work --year 2026 --to CAD --rates work/to_base.csv --json
"""

from taxjson.lib.stage_msg import emit_line
import argparse
import glob
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

from taxjson.lib.report_fmt import fmt_money
from taxjson.lib import cli_diag
from taxjson.lib import out as _out
from taxjson.lib.cli_diag import guard_main, tax_year
from taxjson.bin.taxjson_convert_currency import (MissingRateError,
                                                  default_rate_for,
                                                  missing_rate_message,
                                                  positive_rate)
from decimal import Decimal
from typing import Any, Dict, List, Optional

from taxjson.engine.rows import convert_currency
from taxjson.lib.exchange_rates import load_exchange_rates, norm_currency
from taxjson.bin.taxjson_convert_currency import (get_rate_for_date, reset_fallback_tally,
                                                  emit_fallback_summary)
from taxjson.lib.ticker_map import is_option_ticker
from taxjson.lib.json_input import load_json_doc_or_exit
from taxjson.lib.json_contract import Said
from taxjson.lib.json_out import ORDERED, json_out
from taxjson.model import money as M
from taxjson.lib.exit_codes import EXIT_INPUT, EXIT_OK
import io

PROG = "taxjson-fees-sum"

TRADE_ACTIONS = ("BUYSELL", "ASSIGN")

# convert-tt's source label for hand-entered .tt files (no broker named).
MANUAL_TT = "manual (.tt)"
# A generic-mapping import with no [broker] name (a named one is
# 'generic:<name>').
GENERIC = "generic"


def _iso_date(text: str) -> str:
    """argparse type for --since / --until: a real YYYY-MM-DD date.
    The filter compares date strings, so '2025-6-1' or '2025/06/01'
    silently dropped every fee at exit 0 (S031-06)."""
    from datetime import date
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a YYYY-MM-DD date")


def _is_option(symbol: str) -> bool:
    try:
        return bool(is_option_ticker(symbol))
    except Exception:
        return False


def collect_files(positional: List[str], cache: Optional[str]) -> List[Path]:
    """Resolve the input file list. A --cache dir contributes every *.json
    in it (the non-broker ones are filtered out later, by metadata)."""
    paths: List[Path] = [Path(p) for p in positional]
    if cache:
        paths += [Path(p) for p in sorted(glob.glob(str(Path(cache) / "*.json")))]
    seen, out = set(), []
    for p in paths:
        rp = str(p.resolve())
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def new_stats() -> Dict[str, Any]:
    """A single comparable bucket of fee statistics. Used both for a
    brokerage's base-currency roll-up and for its per-currency native splits;
    the math (mean, median, %notional, per-unit) is identical, only the
    amounts differ (converted vs native)."""
    return {
        "trades": 0,
        "fee": 0.0,
        "fees": [],             # per-trade fee, for median
        "shares": 0.0,          # abs qty, stocks only
        "contracts": 0.0,       # abs qty, options only
        "notional": 0.0,        # abs gross_amount, rows with notional > 0 only
        "notional_fee": 0.0,    # fees on those same rows (so %notional is honest)
        "fee_stocks": 0.0,
        "fee_options": 0.0,
        "fee_futures": 0.0,     # plain futures: not shares (S076-12)
        # The same fees added exactly, for --json (json_metrics): the
        # float sums above printed their binary error there (TJ-4930).
        # The text keeps the floats.
        "exact": {"fee": Decimal(0), "fees": [], "fee_stocks": Decimal(0),
                  "fee_options": Decimal(0), "fee_futures": Decimal(0)},
    }


def add_stat(s: Dict[str, Any], fee: float, qty: float,
             is_opt: bool, notional: float, is_fut: bool = False,
             exact: Optional[Decimal] = None) -> None:
    """`exact`: the fee as taxjson holds it (Decimal); `fee`'s own
    when not given."""
    x = s["exact"]
    fee_x = M.of(fee) if exact is None else exact
    s["trades"] += 1
    s["fee"] += fee
    s["fees"].append(fee)
    x["fee"] += fee_x
    x["fees"].append(fee_x)
    if notional > 0:
        s["notional"] += notional
        s["notional_fee"] += fee
    if is_opt:
        s["contracts"] += qty
        s["fee_options"] += fee
        x["fee_options"] += fee_x
    elif is_fut:
        s["fee_futures"] = s.get("fee_futures", 0.0) + fee
        x["fee_futures"] += fee_x
    else:
        s["shares"] += qty
        s["fee_stocks"] += fee
        x["fee_stocks"] += fee_x


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _option_map_size(tx: Dict[str, Any]) -> float:
    """The contract size a ticker.map `MULT` line gives the equity option
    of row `tx` (lib/markets.option_contract_size, as convert-tt's total
    check and the engine read it), 0.0 when none does."""
    from taxjson.lib import markets
    from taxjson.lib.option_symbols import parse_option_underlying
    from taxjson.lib.futures_prefixes import FUTURES_PREFIXES
    sym = str(tx.get("symbol") or "")
    if sym.startswith(FUTURES_PREFIXES):
        return 0.0
    return float(markets.option_contract_size(
        sym, parse_option_underlying(sym) or "") or 0.0)


def trade_value(tx: Dict[str, Any], is_opt: bool, is_fut: bool) -> float:
    """The row's gross trade value, fees left out: its gross_amount;
    else, where the row gives a price, price x quantity (x the contract
    size: an equity option's ticker.map `MULT` line, as the engine sizes
    it (backlog TJ-1079); a declared `multiplier`; else 100 for an
    option; a future's size unknown, 0); else its net cash. 0 = no
    notional: the row is
    out of %NOTNL on both sides. `abs(gross or net)` read a commission-
    only assignment's fee as its trade value and the fee-inclusive net
    of a hand-entered (.tt) trade as its gross (backlog TJ-0776)."""
    gross = _num(tx.get("gross_amount"))
    if gross:
        return abs(gross)
    if tx.get("price") is not None:
        mult = _option_map_size(tx) if is_opt else 0.0
        if mult <= 0:
            mult = _num(tx.get("multiplier"))
        if mult <= 0:
            if is_fut:
                return 0.0
            mult = 100.0 if is_opt else 1.0
        return abs(_num(tx.get("price")) * _num(tx.get("quantity")) * mult)
    return abs(_num(tx.get("net_amount")))


def aggregate(files, *, year, since, to_curr, history, default_rate, by_account,
              deleted=frozenset(), until=None, quiet=frozenset()):
    """Walk the parsed files, dedup by id, accumulate per-key buckets.
    Each bucket = {'base': stats, 'cur': {CUR: stats}}. `since` /
    `until`: the first and last trade date counted (inclusive; None:
    no bound). `quiet`: the files (resolved paths) a --cache folder
    added: one with no brokerage tag is no broker's book, left out
    without being listed as skipped — work/ holds every other file a
    run or command writes (checklist_results.json, the bases), so the
    count moved the report whenever one of them came or went (backlog
    TJ-0434)."""
    buckets: Dict[str, Dict[str, Any]] = {}
    grand = {"base": new_stats(), "cur": {}}
    brokers_seen: set = set()
    skipped_no_broker: List[str] = []
    n_dups = 0
    n_no_id = 0
    n_rows = 0
    files_read = 0
    converting = bool(to_curr)

    def to_base(amount, curr, date, exact=None):
        """`amount` in the base currency; with `exact` (its Decimal),
        the pair (float, exact Decimal), one rate looked up for both."""
        if not converting or norm_currency(curr) == norm_currency(to_curr) \
                or not amount:
            return amount if exact is None else (amount, exact)
        # The fallback of this direction (audit A2-0148).
        _fb = default_rate_for(curr, to_curr, default_rate)
        rate = get_rate_for_date(curr, date, history, _fb)
        if rate is None:
            # No rate and no explicit --default-rate: never a built-in
            # placeholder (owner, 2026-10-04).
            raise MissingRateError(missing_rate_message([{
                "currency": norm_currency(curr), "target": to_curr,
                "date": date, "action": "fee", "symbol": "",
                "reason": "no rate in the rates file"}]))
        conv = convert_currency(amount, curr, to_curr,
                                {(curr, to_curr): rate}, float(rate))
        return conv if exact is None else (conv, exact * rate)

    # Every parsed row first, then ONE dedup over all of them with the
    # books' own rule (taxjson_sort.plan_dedup): an id-only pass here
    # dropped a real commission when two separate exports held identical
    # rows (audit S031-02), and the report has to agree with the books.
    all_rows: List[Dict[str, Any]] = []
    row_broker: List[str] = []
    metas: List[Dict[str, Any]] = []
    for fp in files:
        # A named (or --cache) book that cannot be read stops the
        # report: skipping it dropped a whole broker's fees from the
        # TOTAL at exit 0 (audit S028-09, S035-13).
        data = load_json_doc_or_exit(PROG, fp)
        broker = (data.get("metadata") or {}).get("source_brokerage")
        if not broker:
            if str(Path(fp).resolve()) not in quiet:
                skipped_no_broker.append(fp.name)
            continue
        files_read += 1
        brokers_seen.add(broker)
        metas.append(data.get("metadata") or {})
        for tx in data.get("transactions", []):
            if isinstance(tx, dict):
                all_rows.append(tx)
                row_broker.append(broker)

    from taxjson.bin.taxjson_sort import (plan_dedup, source_accounts_of,
                                          source_brokers_of)
    plan = plan_dedup(all_rows, source_accounts_of(metas),
                      source_brokers_of(metas))
    dropped = set(plan.drop)

    for i, tx in enumerate(all_rows):
        broker = row_broker[i]
        if tx.get("action") not in TRADE_ACTIONS:
            continue
        # ticker.map DELETE rows never reach the books (merge2 drops
        # them, by the broker's raw symbol): their fees are not fees
        # the books paid either (S038-11).
        if str(tx.get("symbol") or "").upper() in deleted:
            continue
        fee = float(tx.get("commission") or 0) + float(tx.get("fee") or 0)
        fee_x = M.exact_sum((tx.get("commission") or 0, tx.get("fee") or 0))
        if fee == 0:
            continue
        # TRADE-date basis, matching the per-trade `tjs fees`
        # view — the two windows disagreed at year boundaries
        # (Dec-30 trade settling Jan-2 landed in different years
        # per tool; 2026-09 audit). Fees are incurred at trade.
        date = tx.get("date") or tx.get("date_settle") or ""
        if year and not date.startswith(year):
            continue
        if since and (not date or date < since):
            continue
        # A window ends: `fees-sum 30d` / `mtd` / `ytd` pass today, so a
        # trade dated after it is not in them (backlog TJ-0329).
        if until and (not date or date[:10] > until):
            continue
        if i in dropped:
            n_dups += 1
            continue
        if tx.get("id") is None:
            n_no_id += 1
        n_rows += 1

        curr = tx.get("currency") or "?"
        # A row without an account stamp (hand-run on unstamped
        # JSON) is '<broker>/?', like a missing currency — not the
        # literal 'None' (S031-03).
        key = (f"{broker}/{tx.get('account') or '?'}" if by_account
               else broker)
        is_opt = _is_option(tx.get("symbol") or "")
        from taxjson.lib.futures import is_plain_future
        is_fut = is_plain_future(tx.get("symbol") or "")
        qty = abs(float(tx.get("quantity") or 0))
        notional = trade_value(tx, is_opt, is_fut)
        fee_base, fee_base_x = to_base(fee, curr, date, fee_x)
        notional_base = to_base(notional, curr, date)

        bucket = buckets.setdefault(key, {"base": new_stats(), "cur": {}})
        for B in (bucket, grand):
            add_stat(B["base"], fee_base, qty, is_opt, notional_base,
                     is_fut, fee_base_x)
            add_stat(B["cur"].setdefault(curr, new_stats()),
                     fee, qty, is_opt, notional, is_fut, fee_x)

    # A generic-imported file whose mapping names its broker is booked
    # as generic:<name>: that broker's fees ARE in the report, so it is
    # not 'fee-free' just because its own-parser exports had none
    # (audit S027-05).
    from taxjson.parsers.registry import recorded_id
    _fee_brokers = {k.split("/")[0] for k in buckets}
    _covered = {recorded_id(b.split(":", 1)[1])
                for b in _fee_brokers if b.startswith("generic:")}
    zero_fee = sorted(b for b in brokers_seen - _fee_brokers
                      - {MANUAL_TT, GENERIC}
                      if recorded_id(b) not in _covered)
    # A hand-entered .tt file names no broker, so its fees cannot be
    # attributed: a broker whose period trades live only in a .tt is
    # not 'fee-free' (R1-101). Neither is one whose fees sit in a
    # generic import with no [broker] name (A2-0646).
    _unnamed = {k.split("/")[0] for k in buckets} & {MANUAL_TT, GENERIC}
    manual_fees = bool(_unnamed)
    info = {
        "files_read": files_read, "rows": n_rows, "dups": n_dups,
        "no_id": n_no_id, "skipped": skipped_no_broker, "zero_fee": zero_fee,
        "manual_fees": manual_fees, "unnamed": sorted(_unnamed),
        "attention": list(plan.attention),
    }
    return buckets, grand, info


# ---------------------------------------------------------------- metrics

def metrics(s: Dict[str, Any]) -> Dict[str, float]:
    n = s["trades"]
    return {
        "total": s["fee"],
        "trades": n,
        "mean": s["fee"] / n if n else 0.0,
        "median": statistics.median(s["fees"]) if s["fees"] else 0.0,
        "pct_notional": (s["notional_fee"] / s["notional"] * 100)
        if s["notional"] else 0.0,
        "per_share": s["fee_stocks"] / s["shares"] if s["shares"] else 0.0,
        "per_contract": s["fee_options"] / s["contracts"] if s["contracts"] else 0.0,
        "stock_fee": s["fee_stocks"],
        "option_fee": s["fee_options"],
        "futures_fee": s.get("fee_futures", 0.0),
    }


def json_metrics(s: Dict[str, Any]) -> Dict[str, Any]:
    """metrics(s) as --json prints them (TJ-4930): the fees added
    exactly (the stats' `exact` part; a bucket without one, its floats),
    and the mean, the median and the fee per unit and per contract from
    them, and the percent of notional, at model/money's DERIVED_PLACES:
    a float sum or quotient printed its binary error (80.72999999999999
    for 80.73). A figure not a number stays one (the writer's null)."""
    x, n, p = s.get("exact") or {}, s["trades"], M.DERIVED_PLACES
    fee, fees = x.get("fee", s["fee"]), x.get("fees", s["fees"])

    def part(key: str) -> Decimal:
        return M.of(x.get(key, s.get(key, 0.0)))

    def cut(v: Any) -> Any:
        return M.json_money(v, p)

    def median(v: List[Any]) -> Any:
        # A NaN Decimal cannot be sorted: the median of such fees is NaN.
        if not all(M.of(f).is_finite() for f in v):
            return float("nan")
        return cut(statistics.median(v)) if v else 0.0
    return {
        "total": cut(fee),
        "trades": n,
        "mean": cut(M.of(fee) / n) if n else 0.0,
        "median": median(fees),
        "pct_notional": (M.units(s["notional_fee"] / s["notional"] * 100, p)
                         if s["notional"] else 0.0),
        "per_share": (cut(part("fee_stocks") / M.of(s["shares"]))
                      if s["shares"] else 0.0),
        "per_contract": (cut(part("fee_options") / M.of(s["contracts"]))
                         if s["contracts"] else 0.0),
        "stock_fee": cut(part("fee_stocks")),
        "option_fee": cut(part("fee_options")),
        "futures_fee": cut(part("fee_futures")),
    }


# ---------------------------------------------------------------- text render

_money = fmt_money                  # shared report-layer formatter


_HEADERS = ["BROKERAGE", "CUR", "TRADES", "TOTAL", "MEAN", "MEDIAN",
            "%NOTNL", "$/UNIT", "$/CONTR"]
# Too wide for the width: the currency column goes first (a converted
# report names its one currency in the title), then the per-unit and
# per-contract rates, then the median.
_DROP = (1, 8, 7, 5)


def _cells(name: str, s: Dict[str, Any], cur: str = "") -> List[str]:
    m = metrics(s)
    return [name, cur, str(m["trades"]), _money(m["total"]),
            _money(m["mean"]), _money(m["median"]),
            f"{m['pct_notional']:.3f}%",
            f"{M.shown(m['per_share'], 4):.4f}" if s["shares"] else "-",
            f"{M.shown(m['per_contract'], 4):.4f}" if s["contracts"] else "-"]


# The column legend, one item per column (docs/output-style.md lists).
_DEFINITIONS = (
    "TRADES: BUYSELL/ASSIGN rows with a non-zero fee (rebates included).",
    "MEAN / MEDIAN: the fee per trade.",
    "%NOTNL: fees as a percent of gross trade value (rows with notional "
    "> 0).",
    "$/UNIT: the non-option fee per share or coin (a future's fee is in "
    "TOTAL and NON-OPTION, not per unit); $/CONTR: the option fee per "
    "contract.",
)


def render_text(buckets, grand, info, *, to_curr, by_account, year,
                default_rate, scope=None, brief=False) -> List[str]:
    """The report in the house layout (docs/output-style.md): a title,
    the fee table fitted to the width, the non-option / option split and
    the native currencies under their headings, the provenance footer
    and the column definitions as a list."""
    from taxjson.lib.out import Doc, fit_table, kv_lines
    converting = bool(to_curr)
    title = ("TRADING FEES BY "
             + ("ACCOUNT / BROKERAGE" if by_account else "BROKERAGE"))
    ctx = []
    if scope:
        ctx.append(scope)
    elif year:
        # The window is the TRADE date (fees are incurred at the trade),
        # not the project's tax_date — say so where the year is named
        # (A2-1102: the .sum and trades-sum place a Dec 30 trade that
        # settles in January in the next year).
        ctx.append(f"tax year {year}, by TRADE date")
    if converting:
        ctx.append(f"all amounts in {to_curr}")
    doc = Doc(title + (" — " + "; ".join(ctx) if ctx else ""))
    if brief:
        # The legend, before the table (docs/output-style.md).
        doc.para("%NOTNL: fees / trade value; $/UNIT: per unit; "
                 "$/CONTR: per option contract.")
    else:
        doc.blank()

    body: List[List[str]] = []
    foot: List[List[str]] = []
    if converting:
        rows = sorted(buckets.items(),
                      key=lambda kv: kv[1]["base"]["fee"], reverse=True)
        body = [_cells(name, b["base"], to_curr) for name, b in rows]
        foot = [_cells("TOTAL", grand["base"], to_curr)]
    else:
        # Native: one row per (brokerage, currency) so every average is
        # within a single currency. Sort brokers by total native fee.
        rows = sorted(buckets.items(),
                      key=lambda kv: sum(c["fee"] for c in kv[1]["cur"].values()),
                      reverse=True)
        for name, b in rows:
            for cur in sorted(b["cur"]):
                body.append(_cells(name, b["cur"][cur], cur))
        foot = [_cells("TOTAL", grand["cur"][cur], cur)
                for cur in sorted(grand["cur"])]
    doc.table(_HEADERS, body, foot=foot,
              drop=_DROP if converting else (8, 7, 5))
    if converting:
        # Stock vs option split (absolute), and native composition.
        # Non-option = shares, units, futures and crypto (a coin
        # exchange's fees were labelled 'stocks', audit S031-04): the
        # futures' fees too, which the split left out (backlog
        # TJ-0897).
        doc.section("Non-option vs option fees")
        split = []
        for name, b in rows:
            m = metrics(b["base"])
            split.append([name, _money(m["stock_fee"] + m["futures_fee"]),
                          _money(m["option_fee"])])
        doc.line("\n".join(fit_table(["BROKERAGE", "NON-OPTION", "OPTIONS"],
                                     split, width_=doc.w)))
        mixed = [(n, b) for n, b in rows
                 if any(c != to_curr for c in b["cur"])]
        if mixed:
            doc.section(f"Native fees folded into the {to_curr} totals")
            doc.line("\n".join(kv_lines(
                [(name, ", ".join(f"{_money(c['fee'])} {cur}"
                                  for cur, c in sorted(b["cur"].items())))
                 for name, b in mixed], width_=doc.w)))
    else:
        doc.blank()
        doc.message("note", "amounts are in each fee's native currency; "
                    "pass `--to CAD --rates <file>` for one combined "
                    "total.")

    # Provenance + data-quality footer (in stdout so it survives even when
    # the pipeline runs this stage with stderr discarded).
    doc.blank()
    gen = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not brief:
        doc.kv([("Generated", gen),
                ("Read", f"{info['files_read']} file(s), {info['rows']} fee "
                         f"row(s), {info['dups']} duplicate(s) collapsed"
                         + (f", {info['no_id']} row(s) without an id"
                            if info['no_id'] else ""))])
    if info["zero_fee"]:
        if info.get("manual_fees"):
            _un = info.get("unnamed") or [MANUAL_TT]
            doc.para(f"Brokers with no fees in their own exports this "
                     f"period: {', '.join(info['zero_fee'])} — the "
                     f"{' / '.join(_un)} fees above are not attributed "
                     f"to a broker and may belong to one of them"
                     + (" (give the generic mapping a [broker] name to "
                        "attribute them)" if GENERIC in _un else "")
                     + ".")
        else:
            doc.para(f"Brokers with NO fees in this period: "
                     f"{', '.join(info['zero_fee'])}")
    if info["skipped"] and not brief:
        # Files named on the command line with no brokerage tag (a
        # --cache folder's are left out unlisted: aggregate's `quiet`);
        # name them only when the list is short.
        if len(info["skipped"]) <= 6:
            doc.para(f"Skipped {len(info['skipped'])} non-broker file(s): "
                     f"{', '.join(info['skipped'])}")
        else:
            doc.para(f"{len(info['skipped'])} file(s) not from a broker "
                     f"export (no source_brokerage tag) left out.")
    # FX fallback warning, surfaced into the report body.
    import taxjson.bin.taxjson_convert_currency as _cc
    if _cc._DEFAULT_RATE_FALLBACKS:
        _fb: List[str] = []
        emit_fallback_summary(default_rate, stream=_StdoutList(_fb))
        for ln in _fb:
            doc.para(ln)
    if brief:
        from taxjson.lib.out import details_hint
        doc.para(details_hint("tjs fees-sum --details",
                              "definitions, the files read"))
        return doc.lines()
    doc.section("Definitions")
    doc.items(_DEFINITIONS)
    return doc.lines()


class _StdoutList:
    """Adapt emit_fallback_summary(stream=...) to append into our line list."""
    def __init__(self, lines):
        self.lines = lines

    def write(self, text):
        text = text.rstrip("\n")
        if text:
            self.lines.append(text)


# ---------------------------------------------------------------- json render

def render_json(buckets, grand, info, *, to_curr, by_account, year,
                since=None, until=None, said: Optional[Said] = None) -> str:
    """The --json document (`fees-sum` in lib/json_contract: its
    schema_version first, the keys not sorted), through the one writer
    (lib/json_out `json_out`, ORDERED): a non-finite figure (a NaN) refused,
    `books_state` when `said` (the command's check that runs it) is
    `fees-sum`'s."""
    def serialize(bucket):
        # The no-data path hands us a bare {"total": 0.0} placeholder —
        # indexing bucket["base"] raised KeyError and broke the FUZZ #H
        # no-data-is-success rule for --json only (REVIEW #14).
        if "base" not in bucket:
            zero = {"trades": 0, "fee": 0.0, "fees": [],
                    "notional_fee": 0.0, "notional": 0.0,
                    "fee_stocks": 0.0, "shares": 0.0,
                    "fee_options": 0.0, "contracts": 0.0}
            return {**json_metrics(zero), "by_currency": {}}
        base_m = json_metrics(bucket["base"])
        if to_curr is None and len(bucket["cur"]) > 1:
            # Not converted: the "base" bucket adds USD to CAD. The text
            # report refuses that total; the JSON summed the units into
            # total/mean/%notional (S031-05). by_currency only.
            base_m = {k: None for k in base_m}
        d = {**base_m,
             "by_currency": {cur: json_metrics(s)
                             for cur, s in bucket["cur"].items()}}
        return d
    doc = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
            "year": year, "since": since, "until": until,
            "base_currency": to_curr,
            "date_basis": "trade",
            "group_by": "account_brokerage" if by_account else "brokerage",
            "files_read": info["files_read"], "fee_rows": info["rows"],
            "dups_collapsed": info["dups"], "rows_without_id": info["no_id"],
            "skipped_files": info["skipped"],
            "zero_fee_brokers": info["zero_fee"],
            "manual_tt_fees_unattributed": bool(info.get("manual_fees")),
        },
        "brokerages": {name: serialize(b) for name, b in buckets.items()},
        "total": serialize(grand),
    }
    buf = io.StringIO()
    json_out(doc, schema="fees-sum", said=said, form=ORDERED, file=buf)
    return buf.getvalue()[:-1]


@guard_main("taxjson-fees-sum")
def main(*, said: Optional[Said] = None) -> int:
    p = argparse.ArgumentParser(
        description="Report trading fees by brokerage, with comparison stats.")
    p.add_argument("files", nargs="*",
                   help="Parsed per-broker JSONs (e.g. work/margin_ib.json). "
                        "Files without metadata.source_brokerage are skipped.")
    p.add_argument("--cache", metavar="DIR",
                   help="Add every *.json in DIR (non-broker files are "
                        "left out, unlisted).")
    p.add_argument("--year", type=tax_year, metavar="YYYY",
                   help="Only count fees whose TRADE date is in this year "
                        "(the settlement date only when a row has no trade "
                        "date). Default: all years.")
    p.add_argument("--since", metavar="YYYY-MM-DD", type=_iso_date,
                   help="Only count fees on/after this date — the cutoff "
                        "channel `tjs fees-sum PERIOD` drives.")
    p.add_argument("--until", metavar="YYYY-MM-DD", type=_iso_date,
                   help="Only count fees on/before this date (`tjs "
                        "fees-sum PERIOD` passes today with --since).")
    p.add_argument("--to", dest="to_curr", metavar="CURR",
                   # 'cad' / ' CAD' converted every CAD fee at the
                   # --default-rate fallback (A2-0645).
                   type=lambda v: norm_currency(v) or None,
                   help="Convert every fee to CURR for one comparable total. "
                        "Requires --rates.")
    p.add_argument("--rates", metavar="FILE",
                   help="Historical FX rates file (e.g. work/to_base.csv).")
    p.add_argument("--default-rate", type=positive_rate, default=None,
                   help="Your own FX fallback rate when a date/currency is "
                        "missing (no default: such a fee stops the "
                        "report, naming its date and currency pair); "
                        "usage is reported, not silent.")
    p.add_argument("--ticker-map", metavar="FILE",
                   help="The project's ticker.map: rows of a DELETE'd "
                        "symbol are left out, as the books leave them out.")
    p.add_argument("--by-account", action="store_true",
                   help="Break down by account/brokerage instead of brokerage.")
    p.add_argument("--json", action="store_true",
                   help="Emit machine-readable JSON instead of a text table.")
    p.add_argument("--brief", action="store_true",
                   help="The essentials (docs/output-style.md): no "
                        "provenance line or definitions (`tjs "
                        "fees-sum` passes it unless --details)")
    args = p.parse_args()

    if args.to_curr and not args.rates:
        p.error("--to requires --rates")

    files = collect_files(args.files, args.cache)
    if not files and not args.cache:
        p.error("no input files (pass parsed per-broker JSONs or --cache DIR)")
    # A --cache dir with zero parsed per-broker JSONs is a real state
    # (brand-new project, nothing imported yet) and the pipeline calls
    # us unconditionally — exit 2 here crashed the whole first
    # `tjs run` of a wizard-created project with a raw traceback
    # (REVIEW #13; same no-data-is-success rule as FUZZ #H). Fall
    # through: aggregate([]) yields the honest empty report.

    history = {}
    if args.to_curr:
        try:
            history = load_exchange_rates(Path(args.rates),
                                          target_curr=args.to_curr)
        except ValueError as e:
            # A NaN/0/negative rate: one line, exit 2, as `tjs
            # audit` says it (re-audit A2-1423).
            cli_diag.error(PROG, str(e))
            sys.exit(EXIT_INPUT)

    reset_fallback_tally()
    # aggregate() and the renderers match dates by string prefix; --year is
    # int-typed at the CLI (A1 convention) but flows through as a string.
    year = str(args.year) if args.year is not None else None
    deleted = frozenset()
    # The map's MULT lines size an option's trade value (backlog TJ-1079);
    # without one, TAXJSON_TICKER_MAP (`tjs run` sets it).
    from taxjson.lib.markets import use_ticker_map
    use_ticker_map(args.ticker_map)
    if args.ticker_map:
        from taxjson.lib.map_file import load_map_file
        deleted = frozenset(str(x).upper() for x in
                            load_map_file(Path(args.ticker_map)).delete)
    named = {str(Path(p).resolve()) for p in args.files}
    buckets, grand, info = aggregate(
        files, year=year, since=args.since, to_curr=args.to_curr,
        history=history, default_rate=args.default_rate,
        by_account=args.by_account, deleted=deleted, until=args.until,
        quiet=frozenset(str(p.resolve()) for p in files
                        if str(p.resolve()) not in named))
    scope = (f"since {args.since}" if args.since else None)
    if args.until:
        scope = (f"{scope} through {args.until}" if scope
                 else f"through {args.until}")

    # The report: a live exact Doc, each line written the moment it is
    # added, as the print() it replaces wrote it; the notes on stderr
    # through out.put, at their points.
    d = _out.Doc(exact=True, width_=0, live=True)
    if not buckets:
        # No-data is SUCCESS (exit-code convention: 0 = success incl.
        # no-data). Returning 1 here crashed the whole `tjs run`
        # pipeline for anyone whose broker charges no commissions —
        # found independently by four fuzz agents (FUZZ-2026-07 #H).
        if args.json:
            d.line(render_json({}, {"total": 0.0}, info,
                               to_curr=args.to_curr,
                               by_account=args.by_account, year=year,
                               since=args.since, until=args.until, said=said))
        else:
            scope_s = scope or (f"tax year {year}" if year else "all")
            d.line(f"No trading fees found ({scope_s}).")
        if info["skipped"]:
            _out.put(f"({len(info['skipped'])} file(s) had no source_brokerage and "
                     f"were skipped: {', '.join(info['skipped'])})", sys.stderr)
        return EXIT_OK

    if args.json:
        d.line(render_json(buckets, grand, info, to_curr=args.to_curr,
                           by_account=args.by_account, year=year,
                           since=args.since, until=args.until, said=said))
    else:
        for line in render_text(buckets, grand, info, to_curr=args.to_curr,
                                by_account=args.by_account, year=year,
                                default_rate=args.default_rate, scope=scope,
                                brief=args.brief):
            d.line(line)

    # Also emit the fallback summary to stderr (the .diag path) so it's caught
    # whether or not the body was read.
    emit_fallback_summary(args.default_rate)
    if info["dups"]:
        _out.put(f"\n({info['dups']} duplicate row(s) collapsed: the same "
                 f"row in overlapping exports.)", sys.stderr)
    for line in info.get("attention") or ():
        emit_line(f"warning: ATTENTION: {line}", file=sys.stderr)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
