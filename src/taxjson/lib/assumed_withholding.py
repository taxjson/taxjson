"""Dividends whose gross and foreign tax the books inferred from the net
at an assumed withholding rate (backlog TJ-5548).

An RBC Direct dividend row marked NON-RES TAX WITHHELD gives only the
net: the parser books the gross as net / (1 - WITHHOLDING_ASSUMED_RATE)
and the difference as foreign tax, and marks both rows
`withholding_basis = WITHHOLDING_ASSUMED`. The figures are right only
where the payer withheld that rate, so every place that shows the figure
says it, from here. A ticker.map `WITHHOLD SYMBOL PERCENT` line gives
the payer's rate instead: the parse stage re-grosses the payment at it
(parsers/toolbox/withholding `restate_withholding`) and marks both rows
WITHHOLDING_STATED with the rate in `withholding_rate` and the line in
`withholding_line` (TJ-6176); such a payment is not assumed, and only
the details name it (`line_findings`). Both rows of every such payment
record the symbol a line is read under (`withholding_symbol`), the one
every message here names, and a reversal that took its payment's rate
that payment's date (`withholding_reverses`): every list of payments
leaves the two out together, by one matcher (`reversal_pairs`:
`payments`' `net_reversals`, `gains_entries`).

- `is_assumed`: whether a row carries the mark, the one reader of the
  field (a value but the two is refused, `WithholdingBasisError`, exit 2,
  whichever command reads the row: lib/json_input `check_row_types`,
  the books' and the gains files' common read); `stated_rate`, a stated
  row's rate, checked;
- `gross_up`: the gross and the tax of a net at a rate, as the parser
  cuts them (the parser's, and the .tt mark's check: TJ-6177);
- `payments`: the marked payments of a window, each with the net, gross
  and tax the parser booked for it (its dividend leg joined to its own
  TAX leg, never a day's TAX rows shared out), by the dates the books
  count its income and its tax in;
- `attention`: the run's message, one per account (lib/pipeline
  `walk_engine`, beside the income-dating warnings: the same rules);
- `stamp_gains`: the mark on the engine's income entries (the gains
  files: the T1135's INCOME; `gains_entries`, the lock and the
  readiness, `advisories`);
- `fact` (`head`): the one short line a report adds where it shows the
  figure;
- `event_mark`, `tax_entry`, `payment_problem`, `payment_names`,
  `close_words`: the FX-on-cash ledgers' (lib/fx_cash_v2,
  bin/taxjson_fx_cash): a payment's inferred tax is spent from the
  foreign cash it came in, so the FX gain on that spend and the cost the
  pool carries into the next year rest on the rate too (backlog
  TJ-6178). They read each marked TAX leg as the row gives it, never
  joined to its dividend: the income views above keep their own pairing.
"""
import datetime as _dt
import math
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Tuple

from taxjson.lib.cli_diag import InputContentError
from taxjson.model import money as M
from taxjson.model.transaction import (WITHHOLDING_ASSUMED,
                                       WITHHOLDING_ASSUMED_RATE,
                                       WITHHOLDING_STATED)

INCOME_ACTIONS = ("DIVIDEND", "DIVIDEND_IN_LIEU")


def percent_text(rate: float) -> str:
    """A rate as its percent's number, as a ticker.map WITHHOLD line
    writes it: `15` for 0.15, `12.5` for 0.125."""
    return f"{M.units(rate * 100, 6):g}"


RATE_PCT = percent_text(WITHHOLDING_ASSUMED_RATE)
RATE_TEXT = f"{RATE_PCT}%"
# The run's message (`tjs run` echoes it; lib/stage_msg shortens it).
ATTENTION_ASSUMED = f"ATTENTION: assumed {RATE_TEXT} withholding: "
_LINE_PREFIX = f"warning: {ATTENTION_ASSUMED}"
# What checks the figures, by country. Only a statement that gives each
# payment's gross and tax confirms the rate; a slip holds the year's
# totals, in the boxes of the category the books book the payment in
# (`tjs slip-audit --details` names them: a payment on a Canadian
# issuer is no foreign income), so agreement cannot confirm a rate.
# No comparison is promised that a command refuses (an NR4).
COMPARE = {
    "canada": ("Only a statement that gives each payment's gross and tax "
               "confirms the rate; `tjs slip-audit` checks the year's totals "
               "against the T5 or T3, in the boxes the books use "
               "(`--details` names them)."),
    "usa": ("Only a statement that gives each payment's gross and tax "
            "confirms the rate; compare the year's totals with Form 1099-DIV "
            "(boxes 1a and 7; a payment in lieu, Form 1099-MISC box 8) or "
            "Form 1042-S."),
}
# What books the payer's rate instead (TJ-6176): `give_rate` names the
# symbols' lines; this, a report that names none.
GIVE_RATE = (f"A ticker.map `WITHHOLD <SYMBOL> <rate>` line gives a payer's "
             f"rate ({RATE_PCT} confirms it).")
# What alone confirms a payment's rate (the FX-on-cash ledger's report).
CONFIRMS = "Only a statement that gives each payment's gross and tax confirms the rate."
# The readiness advisory's `fix`, by country ("": a caller that names
# none): only Canada has `tjs slip-audit` (TJ-5548).
READINESS_FIX = {
    "": ("only a statement that gives each payment's gross and tax confirms "
         "the rate (tjs run --details lists them); a ticker.map `WITHHOLD "
         "<SYMBOL> <rate>` line gives the payer's rate"),
    "canada": ("only a statement that gives each payment's gross and tax "
               "confirms the rate (tjs run --details lists them; tjs "
               "slip-audit checks the year's totals); a ticker.map `WITHHOLD "
               "<SYMBOL> <rate>` line gives the payer's rate"),
    "usa": ("only a statement that gives each payment's gross and tax "
            "confirms the rate (tjs run --details lists them; compare the "
            "year's totals with Form 1099-DIV or Form 1042-S); a ticker.map "
            "`WITHHOLD <SYMBOL> <rate>` line gives the payer's rate"),
}


def _get(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


class WithholdingBasisError(InputContentError):
    """A row's `withholding_basis` holds a value other than
    WITHHOLDING_ASSUMED or WITHHOLDING_STATED, or a stated row's rate is
    missing or out of range: an input error (a ValueError, exit 2 in every
    command and stand-alone tool), never read as no mark (TJ-5548,
    TJ-6176)."""


def _damaged(ctx: str, what: str) -> WithholdingBasisError:
    where = f"{ctx}: " if ctx else ""
    return WithholdingBasisError(
        f"{where}{what} — the file is damaged or hand-edited: fix it or "
        f"re-run `tjs run`")


def is_assumed(row: Any, ctx: str = "") -> bool:
    """Whether `row` (a books dict or a TaxTransaction) carries the mark:
    missing, None or "" is no mark, WITHHOLDING_STATED (the payer's rate a
    ticker.map line gave: TJ-6176) is not this mark; any other value is
    refused (WithholdingBasisError, naming `ctx`): read as none, it would
    drop the word that the row's gross and tax are inferred."""
    v = _get(row, "withholding_basis")
    if v in (None, "", WITHHOLDING_STATED):
        return False
    if v == WITHHOLDING_ASSUMED:
        return True
    raise _damaged(ctx, f"withholding_basis={v!r} is not {WITHHOLDING_ASSUMED!r} "
                        f"or {WITHHOLDING_STATED!r}")


def stated_rate(row: Any, ctx: str = "") -> Optional[float]:
    """The rate a WITHHOLDING_STATED row's gross and tax were got at, None
    for any other row, its mark checked (`is_assumed`). A stated row
    without a rate from 0 up to (not including) 1, or a rate on a row
    that is not stated, is refused (WithholdingBasisError, naming `ctx`):
    read as no rate, the row's figures would have no source."""
    rate = _get(row, "withholding_rate")
    stated = _get(row, "withholding_basis") == WITHHOLDING_STATED
    for k in ("withholding_symbol", "withholding_line", "withholding_reverses",
              "withholding_pair"):
        if not isinstance(_get(row, k) or "", str):
            raise _damaged(ctx, f"{k}={_get(row, k)!r} is not text")
    if not stated:
        is_assumed(row, ctx)
        if rate is not None or _get(row, "withholding_line"):
            raise _damaged(ctx, f"withholding_rate={rate!r} on a row whose "
                                f"withholding_basis is not {WITHHOLDING_STATED!r}")
        return None
    if (isinstance(rate, bool) or not isinstance(rate, (int, float))
            or not math.isfinite(rate) or not 0 <= rate < 1):
        raise _damaged(ctx, f"withholding_rate={rate!r} on a "
                            f"{WITHHOLDING_STATED!r} row is not a rate from 0 "
                            f"up to 1")
    return float(rate)


def gross_up(net: Any, rate: float) -> Tuple[float, float]:
    """(gross, tax) of a payment whose export gives only its `net`, at
    `rate`: the gross net / (1 - rate) and the tax the difference, each
    cut to cents (model/money `units`), as the parser books them and a
    `.tt` line's mark is checked (TJ-6176, TJ-6177). A negative net (a
    reversal) gives a negative gross and tax."""
    gross = M.units(net / (1 - rate), 2)
    return gross, M.units(gross - net, 2)


# How far a marked line's gross may be from its net grossed up at the
# assumed rate (`fits_assumed`): the half cent the parser's cut moves it
# and the cent the owner holds no figure to (2026-12-22).
MARK_TOLERANCE = Decimal("0.015")


def fits_assumed(net: Any, gross: Any) -> bool:
    """Whether `gross` is `net` grossed up at the assumed rate, as taxjson
    writes such a payment: within MARK_TOLERANCE of net / (1 - rate)
    before the cut, so a base-currency book's figures (the native ones
    times a rate, uncut) fit too (a `.tt` line's mark, TJ-6177)."""
    want = M.of(net or 0) / (1 - M.of(WITHHOLDING_ASSUMED_RATE))
    return abs(M.of(gross or 0) - want) <= MARK_TOLERANCE


def _dec(v: Any) -> Decimal:
    """A books figure as the decimal its float spells, at the books' eight
    places (model/money `D`: the shortest repr; merge's `units(.., 8)`)."""
    return M.D(v or 0).quantize(Decimal("1e-8"), rounding=ROUND_HALF_EVEN)


def _is_tax(r: Any) -> bool:
    return (str(_get(r, "action") or "").upper() == "TAX"
            or str(_get(r, "type") or "").lower() == "tax")


def _legs(rows: Iterable[Any], ctx: str, basis: str = WITHHOLDING_ASSUMED
          ) -> Dict[Tuple[str, str, str, str, str], Tuple[List[Any], List[Any]]]:
    """The rows marked `basis` by payment day ({(account, symbol, pay date,
    currency, the currency it was paid in): (income legs, TAX legs)}),
    every row's mark (and a stated row's rate) checked. The paid-in
    currency keeps a converted book's payments of two currencies apart:
    converted at two rates, their amounts are in no one order (TJ-5548)."""
    out: Dict[Tuple[str, str, str, str, str], Tuple[List[Any], List[Any]]] = {}
    for i, r in enumerate(rows):
        stated_rate(r, f"{ctx} row {i}" if ctx else "")
        if _get(r, "withholding_basis") != basis:
            continue
        legs = out.setdefault(_day_key(r), ([], []))
        if _get(r, "action") in INCOME_ACTIONS:
            legs[0].append(r)
        elif _is_tax(r):
            legs[1].append(r)
    return out


def _paired(ds: List[Any], ts: List[Any]) -> List[Tuple[Any, Optional[Any]]]:
    """The income legs of one payment day each with its own TAX leg, the
    legs paired in the order of their amounts (`payments`); no leg has a
    twin where the counts differ."""
    ds = sorted(ds, key=lambda r: _dec(_get(r, "gross_amount")))
    ts = sorted(ts, key=lambda r: _dec(_get(r, "net_amount")))
    twins: List[Any] = ts if len(ts) == len(ds) else [None] * len(ds)
    return list(zip(ds, twins))


def _day_key(r: Any) -> Tuple[str, str, str, str, str]:
    cur = str(_get(r, "currency") or "")
    return (str(_get(r, "account") or ""), str(_get(r, "symbol") or ""),
            str(_get(r, "date") or "")[:10], cur,
            str(_get(r, "trade_currency") or "") or cur)


def day_legs(rows: Iterable[Any], ctx: str = ""
             ) -> Dict[Tuple[str, str, str, str, str], Tuple[List[Any], ...]]:
    """Every income and TAX leg of `rows` by payment day, as `payments`
    groups the marked ones: (marked income legs, marked TAX legs, the
    other income legs, the other TAX legs), each row's mark checked. A
    `.tt` file's marked lines are checked by it (lib/tt_format
    `withholding_mark_problems`, TJ-6177)."""
    out: Dict[Tuple[str, str, str, str, str], Tuple[List[Any], ...]] = {}
    for i, r in enumerate(rows):
        tax = _is_tax(r)
        if not tax and _get(r, "action") not in INCOME_ACTIONS:
            continue
        legs = out.setdefault(_day_key(r), ([], [], [], []))
        marked = is_assumed(r, f"{ctx} row {i}" if ctx else "")
        legs[(0 if marked else 2) + (1 if tax else 0)].append(r)
    return out


def payments(rows: Iterable[Any], *, year: Optional[int] = None,
             keep: Optional[Callable[[str], bool]] = None,
             income_date: Optional[Callable[[Any], str]] = None,
             tax_date: Optional[Callable[[Any], str]] = None,
             ctx: str = "", basis: str = WITHHOLDING_ASSUMED,
             net_reversals: bool = False) -> List[Dict[str, Any]]:
    """The marked dividends and payments in lieu of `rows` (an account's
    whole books: both legs of each payment) whose income or tax falls in
    the window: the tax year `year`, or the dates `keep` is true of, by
    `income_date(row)` (the books' income date: a Canadian trust's
    record date, a listed January RIC dividend's Dec 31; else the pay
    date) and `tax_date(TAX row)` (the date the books count a TAX row in,
    IncomeRules `withholding_dates`; else its own). Each payment's figures
    are the parser's: its income leg joined to its own TAX leg, the legs
    of a day and payment currency paired in the order of their amounts
    (the parser's tax rises with its gross for a net in whole cents: a
    net in fractional cents can pair wrong, TJ-6183), so merge's sharing
    of a day's TAX rows out over the day's dividends (taxjson_merge2
    `reconcile_dividend_tax`) never moves them; `tax` is the TAX leg's,
    `net` the gross less it, each cut once (a leg without its twin: the
    row's own net). Each: `account`,
    `symbol`, `date` (paid), `income_date`, `tax_date`, `currency`,
    `net`, `gross`, `tax`, `rate` (WITHHOLDING_ASSUMED_RATE, the rule's,
    as booked), `source` (the export), `paid_in` (the payment's currency
    where the books converted it), `action` and `id` (the income leg's)
    and `tax_id` (its TAX leg's, "" without one), `read_as` (the symbol a
    WITHHOLD line is read under, `withholding_symbol`; the row's own where
    it records none), `line` (the line a stated row was booked at, as it
    read then) and `reverses` (a reversal's: the date of the payment whose
    rate it took).
    Every row's mark is checked (`is_assumed`). `basis`
    WITHHOLDING_STATED: the payments booked at the payer's rate a
    ticker.map WITHHOLD line gave instead, `rate` the row's (TJ-6176).
    `pair` is the id of the other income leg of a reversal and the
    payment it reverses (`reversal_pairs`), "" for none.
    `net_reversals`: a reversal and the payment it reverses, both in the
    window, are left out together (`unreversed`: the income views' lists;
    the FX-on-cash ledgers read every leg)."""
    def _in(d: str) -> bool:
        if keep is not None:
            return bool(keep(d))
        return year is None or d.startswith(str(year))

    rows = list(rows)
    pairs = reversal_pairs(rows)
    out: List[Dict[str, Any]] = []
    for (acct, sym, pay, cur, _paid), (ds, ts) in sorted(_legs(rows, ctx, basis).items()):
        for d, t in _paired(ds, ts):
            gross = _dec(_get(d, "gross_amount"))
            tax = (_dec(_get(t, "net_amount")) if t is not None
                   else gross - _dec(_get(d, "net_amount")))
            idate = str((income_date(d) if income_date else "") or pay)[:10]
            tdate = (str((tax_date(t) if tax_date else "") or _get(t, "date") or "")[:10]
                     if t is not None else idate)
            if not (_in(idate) or _in(tdate)):
                continue
            out.append({"account": acct, "symbol": sym, "date": pay,
                        "income_date": idate, "tax_date": tdate, "currency": cur,
                        "net": M.shown(gross - tax, 2) + 0.0,
                        "gross": M.shown(gross, 2) + 0.0,
                        "tax": M.shown(tax, 2) + 0.0,
                        "rate": (WITHHOLDING_ASSUMED_RATE if basis == WITHHOLDING_ASSUMED
                                 else stated_rate(d)),
                        "source": str(_get(d, "source") or ""),
                        "paid_in": str(_get(d, "trade_currency") or "") or cur,
                        "action": str(_get(d, "action") or ""),
                        "id": str(_get(d, "id") or ""),
                        "tax_id": str(_get(t, "id") or "") if t is not None else "",
                        "read_as": str(_get(d, "withholding_symbol") or "") or sym,
                        "line": str(_get(d, "withholding_line") or ""),
                        "reverses": str(_get(d, "withholding_reverses") or ""),
                        "pair": pairs.get(str(_get(d, "id") or ""), "")})
    out.sort(key=lambda e: (e["account"], e["date"], e["symbol"], e["gross"]))
    return unreversed(out) if net_reversals else out


def reversal_pairs(rows: Iterable[Any]) -> Dict[str, str]:
    """{id: the other's id} of each reversal of the books `rows` that took
    its payment's rate and that payment, both ways: the one matcher of
    every list that leaves the two out (`payments`' `pair`, `unreversed`;
    `stamp_gains`, `gains_entries`; TJ-6176). The parse records the date
    of the payment a reversal reverses, matched across the account's
    exports (parsers/toolbox/withholding `restate_withholding`); the
    payment is the income row of the reversal's account, symbol read
    (`withholding_symbol`), currency, paid-in currency, action and basis
    paid on that date, positive and itself no reversal, closest in size
    (a converted book's two legs are at two days' rates), in whichever
    export each came."""
    def key(r: Any) -> Tuple[str, ...]:
        cur = str(_get(r, "currency") or "")
        return (str(_get(r, "account") or ""),
                str(_get(r, "withholding_symbol") or "") or str(_get(r, "symbol") or ""),
                cur, str(_get(r, "trade_currency") or "") or cur,
                str(_get(r, "action") or ""), str(_get(r, "withholding_basis") or ""))
    income = [r for r in rows if _get(r, "action") in INCOME_ACTIONS and _get(r, "id")]
    out: Dict[str, str] = {}
    for r in income:
        rev = str(_get(r, "withholding_reverses") or "")
        if not rev or _dec(_get(r, "gross_amount")) >= 0:
            continue
        twins = [p for p in income
                 if str(_get(p, "id")) not in out and not _get(p, "withholding_reverses")
                 and str(_get(p, "date") or "")[:10] == rev and key(p) == key(r)
                 and _dec(_get(p, "gross_amount")) > 0]
        if twins:
            p = min(twins, key=lambda p: abs(_dec(_get(p, "gross_amount"))
                                             + _dec(_get(r, "gross_amount"))))
            out[str(_get(r, "id"))], out[str(_get(p, "id"))] = str(_get(p, "id")), str(_get(r, "id"))
    return out


def unreversed(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`entries` (`payments`') less each reversal that took its payment's
    rate and that payment, where both are among them (`pair`,
    `reversal_pairs`): nothing of the two is in the window's figures
    (TJ-6176)."""
    ids = {e["id"] for e in entries}
    return [e for e in entries if not (e["pair"] and e["pair"] in ids)]


# A payment's keys in a `--json` document (`tjs slip-audit`, `tjs
# divs-sum`, the lock): one shape wherever the fact is.
JSON_KEYS = ("account", "symbol", "date", "income_date", "tax_date",
             "currency", "net", "gross", "tax", "rate", "source")


def json_entries(entries: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`payments`' entries in their `--json` shape (JSON_KEYS)."""
    return [{k: e[k] for k in JSON_KEYS} for e in entries]


def _listed(entries: List[Dict[str, Any]], n: int = 2) -> str:
    first = ", ".join(f"{e['symbol']} {e['date']}" for e in entries[:n])
    more = len(entries) - n
    return first + (f", +{more} more" if more > 0 else "")


def plural(n: int, what: str) -> str:
    """`what` for `n` of it: "2 payments in lieu", "2 dividend rows"."""
    if n == 1:
        return what
    words = what.split(" ")
    at = 0 if " in lieu" in what else len(words) - 1
    words[at] += "s"
    return " ".join(words)


def noun(entries: Iterable[Dict[str, Any]]) -> str:
    """What `entries` are: "dividend", "payment in lieu" or, mixed,
    "payment"."""
    kinds = {str(e.get("action") or "DIVIDEND") for e in entries}
    return ("dividend" if kinds <= {"DIVIDEND"} else
            "payment in lieu" if kinds == {"DIVIDEND_IN_LIEU"} else "payment")


def attention(rows: Iterable[Any], *, year: Optional[int],
              income_date: Optional[Callable[[Any], str]],
              country: str,
              tax_date: Optional[Callable[[Any], str]] = None) -> List[str]:
    """The run's message, one per account whose income or tax of `year`
    holds a marked payment (`payments`: a TAX leg the books count in
    another year than its income is said in both): a headline that
    starts with the fact (the rate, the account, the count, the first
    payments), each payment with its figures and, where they differ from
    the pay date's, the years its income and its tax are counted in,
    then what checks them and what books the payer's rate (`give_rate`).
    Indented lines continue the headline. Each payment is named by the
    symbol a WITHHOLD line is read under (`read_as`: the base-currency
    books' listing or a later rename is not it, TJ-6176), and a reversal
    is said with its payment only where one is in the year without the
    other (`net_reversals`)."""
    by_account: Dict[str, List[Dict[str, Any]]] = {}
    for e in payments(rows, year=year, income_date=income_date, tax_date=tax_date,
                      net_reversals=True):
        by_account.setdefault(e["account"], []).append(dict(e, symbol=e["read_as"]))
    out: List[str] = []
    for acct, es in sorted(by_account.items()):
        n = len(es)
        lines = [
            f"{_LINE_PREFIX}{acct}: {n} {plural(n, noun(es))} "
            f"({_listed(es)}): the export gives only the net, so "
            f"{'their' if n > 1 else 'its'} gross and foreign tax are "
            f"inferred at {RATE_TEXT}, right only where the payer withheld "
            f"{RATE_TEXT}."]
        lines += [f"  {figures(e)}" for e in es]
        lines.append(f"  {COMPARE.get(country, COMPARE['canada'])} "
                     f"{give_rate(es)}")
        out.append("\n".join(lines))
    return out


def figures(e: Dict[str, Any]) -> str:
    """One payment of `payments` in words: its day, symbol, export (the
    currency it was paid in and the years its income and its tax are
    counted in, where they differ from the pay date's) and its net,
    gross and foreign tax."""
    iy, ty = e["income_date"][:4], e["tax_date"][:4]
    when = (f", income of {iy}" if iy != e["date"][:4] else "") + (
        f", tax of {ty}" if ty != iy else "")
    paid = (f", paid in {e['paid_in']}"
            if e.get("paid_in", e["currency"]) != e["currency"] else "")
    src = f" ({e['source']}{paid}{when})" if (
        e["source"] or paid or when) else ""
    return (f"{e['date']} {e['symbol']}{src}: net {e['net']:,.2f}, "
            f"gross {e['gross']:,.2f}, foreign tax {e['tax']:,.2f} "
            f"{e['currency']}")


# The `.tt` mark of a line whose gross and tax were inferred at the
# assumed rate (lib/tt_trade_evidence; TJ-6177): `withholding=assumed_15%`.
TT_MARK = f"{WITHHOLDING_ASSUMED}_{RATE_TEXT}"


def from_tt(e: Dict[str, Any]) -> bool:
    """Whether a payment's legs came from a `.tt` file's lines (marked
    `withholding=assumed_15%`), not an export's row."""
    return str(e.get("source") or "").lower().endswith(".tt")


def give_rate(entries: Iterable[Dict[str, Any]]) -> str:
    """What books the payer's rate for `entries` (`payments`' entries):
    for an export's payments, the ticker.map line to add for each symbol
    (TJ-6176); for those a `.tt` file's lines mark (TJ-6177), the payer's
    own figures on those lines with no mark. A payment is named by the
    symbol a line is read under (`read_as`, its own where none is given)."""
    es = list(entries)
    syms = sorted({e.get("read_as") or e["symbol"] for e in es if not from_tt(e)})
    tts = sorted({str(e["source"]) for e in es if from_tt(e)})
    out = []
    if len(syms) == 1:
        out.append(f"`WITHHOLD {syms[0]} <rate>` in ticker.map gives the payer's "
                   f"rate ({RATE_PCT} confirms it).")
    elif syms:
        out.append(f"A `WITHHOLD <SYMBOL> <rate>` line in ticker.map for each of "
                   f"{', '.join(syms)} gives its payer's rate ({RATE_PCT} confirms it).")
    if tts:
        out.append(f"The lines of {', '.join(tts)} carry withholding={TT_MARK}: "
                   f"the payer's own gross and tax there, with no mark, replace it.")
    return " ".join(out)


class LineFindings(NamedTuple):
    """`line_findings`: the problems that stop the run, each stated
    payment of the year in words, and the WITHHOLD lines that matched no
    payment (`where: line`)."""
    problems: List[str]
    stated: List[str]
    unmatched: List[str]


def line_findings(books: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]],
                  lines: Dict[str, List[Any]], *, year: Optional[int] = None,
                  income_date: Optional[Callable[[Any], str]] = None,
                  in_force: Callable[[Any, str], Any]) -> LineFindings:
    """The ticker.map WITHHOLD lines (`lines`: {SYMBOL: [lib/markets
    WithholdLine]}) against the books this run built ({account: (native
    rows, base rows)}; TJ-6176). The parse reads a line under the symbol
    each payment records (`read_as`: the export's, through the listing fix
    and the map's GLOBAL renames). A line that names the payment otherwise
    (the symbol a dated rename gives it later, the listing the
    base-currency books convert it into) would miss it silently: a
    problem naming the symbol to write, as is an assumed `.tt` line
    (marked `withholding=assumed_15%`) under a line, and a stated
    payment another such line gives another rate. A reversal that took
    its payment's rate is no miss. `stated` names each stated payment of
    `year` with the line it records; `unmatched` each line no stated
    payment of the books records."""
    problems: List[str] = []
    stated: List[str] = []
    used = set()
    for acct, (native, base) in sorted(books.items()):
        base_sym = {str(r.get("id") or ""): str(r.get("symbol") or "").upper()
                    for r in base}
        for basis in (WITHHOLDING_ASSUMED, WITHHOLDING_STATED):
            for e in payments(native, basis=basis, ctx=f"{acct}:"):
                used.add(e["line"])
                if e["reverses"]:
                    continue
                read, day = e["read_as"].upper(), e["date"]
                pay = f"{acct}: {day} {e['read_as']} ({e['source'] or 'no export named'})"
                other = [(s, ln) for s in dict.fromkeys(
                    (read, e["symbol"].upper(), base_sym.get(e["id"], read)))
                    for ln in [in_force(lines.get(s), day)] if ln is not None]
                if basis == WITHHOLDING_ASSUMED:
                    if other:
                        problems.append(_line_missed(pay, e, *other[0]))
                    continue
                for s, ln in other:
                    if abs(ln.rate - e["rate"]) > 1e-9:
                        problems.append(
                            f"{pay}: booked at {percent_text(e['rate'])}% "
                            f"({e['line'] or 'a WITHHOLD line'}), but {ln.where} "
                            f"({ln.line!r}) names it as {s} at "
                            f"{percent_text(ln.rate)}%: keep one rate for the payment")
        for e in payments(native, basis=WITHHOLDING_STATED, year=year,
                          income_date=income_date, ctx=f"{acct}:", net_reversals=True):
            rule = f" ({e['line']})" if e["line"] else ""
            stated.append(f"{acct}: {figures(dict(e, symbol=e['read_as']))} at your "
                          f"rate of {percent_text(e['rate'])}%{rule}")
    unmatched = [f"{ln.where}: {ln.line}" for sym in sorted(lines)
                 for ln in lines[sym] if f"{ln.where}: {ln.line}" not in used]
    return LineFindings(problems, stated, unmatched)


def _line_missed(pay: str, e: Dict[str, Any], sym: str, ln: Any) -> str:
    """The problem of an assumed payment a WITHHOLD line names (`sym`, as
    the books show it or convert it), which the parse did not read
    (`line_findings`)."""
    gross, tax = gross_up(e["net"], ln.rate)
    if from_tt(e):
        return (f"{pay}: the line carries withholding={TT_MARK}, but {ln.where} "
                f"({ln.line!r}) gives the payer's rate: write the payer's figures "
                f"(at {percent_text(ln.rate)}%: gross {gross:,.2f}, tax {tax:,.2f} "
                f"{e['currency']}) on its DIVIDEND and TAX lines with no mark, or "
                f"delete the WITHHOLD line")
    if sym == e["read_as"].upper():
        why = "the parse could not re-gross it (no implied TAX row of its own)"
    elif sym == e["symbol"].upper():
        why = f"{sym} is the symbol a dated rename gives it after it was read"
    else:
        why = f"{sym} is the listing the base-currency books convert it into"
    return (f"{pay}: {ln.where} ({ln.line!r}) names it as {sym}, but a WITHHOLD "
            f"line is read under {e['read_as']}, the symbol the export gives it "
            f"(through the listing fix and the GLOBAL lines): {why}, so its gross "
            f"is at the assumed {RATE_TEXT}. Write the line for {e['read_as']}")


def stamp_gains(results: Dict[str, Any], transactions: Iterable[Any]) -> None:
    """Each income entry of the engine's `results` whose books row
    carries the mark gets it, by id (lib/pipeline `walk_engine`), with
    the symbol a WITHHOLD line is read under and a reversal's date of the
    payment whose rate it took, where the row records them, and the id of
    the other of a reversal and its payment (`withholding_pair`,
    `reversal_pairs`: `gains_entries` leaves the two out; TJ-6176)."""
    rows = list(transactions)
    marked = {_get(t, "id"): t for t in rows if is_assumed(t)}
    pairs = reversal_pairs(rows) if marked else {}
    for e in results.get("transactions") or () if marked else ():
        if (isinstance(e, dict) and e.get("action") in INCOME_ACTIONS
                and e.get("id") in marked):
            e["withholding_basis"] = WITHHOLDING_ASSUMED
            for k in ("withholding_symbol", "withholding_reverses"):
                if _get(marked[e["id"]], k):
                    e[k] = str(_get(marked[e["id"]], k))
            if pairs.get(str(e["id"])):
                e["withholding_pair"] = pairs[str(e["id"])]


def marked_income(entries: Iterable[Any], ctx: str = "") -> List[Dict[str, Any]]:
    """The income entries of a gains file's `entries` whose gross was
    inferred at an assumed rate (each income entry's mark checked:
    `is_assumed`, naming `ctx`), less each reversal that took its
    payment's rate and that payment where both are among them (the pair
    `stamp_gains` records from the books, `reversal_pairs`: TJ-6176): the
    one reading of a gains file's marked income (`gains_entries`, the
    T1135's INCOME: TJ-6228)."""
    found = [e for e in entries if isinstance(e, dict)
             and e.get("action") in INCOME_ACTIONS and is_assumed(e, ctx)]
    ids = {str(e.get("id") or "") for e in found}
    return [e for e in found
            if not (e.get("withholding_pair") and str(e["withholding_pair"]) in ids)]


# A lock's record of the year's marked income (`tjs close-year`, always
# written: [] for none; `record_problem`).
RECORD_KEYS = ("account", "symbol", "date", "income", "action")


def record_problem(entries: Any) -> Optional[str]:
    """Why a lock's `assumed_withholding` record (`gains_entries`' entries,
    RECORD_KEYS) is damaged, else None: a list of objects, each one's
    account, symbol, date and action text, its income a number. The one
    check every reader of a lock applies (filed_locks `lock_damage`;
    backlog TJ-6180)."""
    if not isinstance(entries, list):
        return f"its assumed_withholding record is {type(entries).__name__}, not a list"
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            return f"its assumed_withholding record's entry {i} is not an object"
        bad = [k for k in ("account", "symbol", "date", "action") if not isinstance(e.get(k), str)]
        inc = e.get("income")
        if not isinstance(inc, (int, float)) or isinstance(inc, bool):
            bad.append("income")
        if bad:
            return (f"its assumed_withholding record's entry {i} ({e.get('symbol') or '?'}) has "
                    f"no {' or '.join(bad)} of its kind (text; income a number)")
    return None


def gains_entries(doc: Dict[str, Any], account: str) -> List[Dict[str, Any]]:
    """The income entries of a gains file (the run's, year-scoped) whose
    gross was inferred at an assumed rate: {account, symbol (the one a
    WITHHOLD line is read under, as the run's message names it), date (the
    income date the books count it in), income, action}, in the file's
    currency (the lock records them; `advisories`). A reversal that took
    its payment's rate and that payment, both in the file, are left out
    together, as every list leaves them (`marked_income`)."""
    return [{"account": account,
             "symbol": str(e.get("withholding_symbol") or e.get("symbol") or ""),
             "date": str(e.get("income_date") or e.get("date") or "")[:10],
             "income": M.shown((e.get("dividend") or 0.0) + (e.get("pil") or 0.0), 2),
             "action": str(e.get("action") or "")}
            for e in marked_income(doc.get("transactions") or [], account)]


def advisories(entries: Iterable[Dict[str, Any]]) -> List[str]:
    """One line per account of `gains_entries`' entries (the readiness'
    `advisories`, `tjs sum`'s detail): `margin: 1 dividend (ZZQX.US
    2024-03-14) at an assumed 15% withholding: gross and tax inferred`."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for e in entries:
        by.setdefault(e["account"], []).append(e)
    return [f"{a}: {listed_fact(es)}" for a, es in sorted(by.items())]


def listed_fact(entries: List[Dict[str, Any]]) -> str:
    """`entries` (`payments`' or `gains_entries`') in one line, the first
    two named: `1 dividend (ZZQX.US 2024-03-14) at an assumed 15%
    withholding: gross and tax inferred` (an account's advisory; the
    stage summaries' qualification of their totals, which leaves each
    payment's figures to the run's message: TJ-6180)."""
    return f"{len(entries)} {plural(len(entries), noun(entries))} ({_listed(entries)}) {FACT_WORDS}"


def summary_note(entries: List[Dict[str, Any]]) -> List[str]:
    """The lines a stage summary (taxjson-sum-gains, taxjson-sum-income)
    adds under its totals when they hold `entries`: [] for none (TJ-6180).
    Each named by the date the income rules count it on (a `payments`
    entry's `income_date`, a `gains_entries` entry's `date`), so the two
    notes of one .sum name a payment alike."""
    if not entries:
        return []
    es = [dict(e, date=e.get("income_date") or e["date"]) for e in entries]
    return ["", f"Of these totals, {listed_fact(es)} (`tjs run --details` gives "
                f"each one's figures)."]


# The fact's words after the count (`fact`); a caller that says it
# beside the figure leaves out a nested command's line that holds them
# (`tjs close-year`: the estimate's).
FACT_WORDS = f"at an assumed {RATE_TEXT} withholding: gross and tax inferred"


def head(n: int, what: str = "dividend") -> str:
    """The fact in its fewest words: `N dividends at an assumed 15%
    withholding` (a line that names the payments after it)."""
    return f"{n} {plural(n, what)} at an assumed {RATE_TEXT} withholding"


def fact(n: int, what: str = "dividend", sheltered: int = 0) -> str:
    """The one short line a report adds where it shows the figure (an
    act-on line with its command fits 100 columns); `sheltered`: the number
    of sheltered accounts that hold them, which a total of all accounts
    adds, said apart from the taxable ones (TJ-6181) in fewer words."""
    if sheltered:
        return (f"{head(n, what)} in "
                + ("a sheltered account" if sheltered == 1 else f"{sheltered} sheltered accounts"))
    return f"{n} {plural(n, what)} {FACT_WORDS}"


# ------------------------------------------------- the FX-on-cash ledgers
# A marked payment's legs are cash the ledgers walk: its inferred gross is
# acquired at the day's rate, its inferred tax spent (a disposition of the
# currency, s.39(1.1)). The FX gain on that spend and the pool's cost
# carried into the next year follow from the rate; the ledgers compute
# them as before and say it (backlog TJ-6178). Each payment there is one
# marked TAX leg, as its row gives it: its tax, never a gross or a net
# joined from a dividend row.
EVENT_WORDS = f"assumed {RATE_TEXT} withholding"


def event_mark(row: Any) -> Dict[str, str]:
    """The key a ledger's event of `row`'s cash carries, as the row does:
    {"withholding_basis": "assumed"} when it carries the mark, else {}."""
    return {"withholding_basis": WITHHOLDING_ASSUMED} if is_assumed(row) else {}


def event_label(what: str, event: Dict[str, Any]) -> str:
    """An events table's cell for `event`: `TAX ZZQX.US (assumed 15%
    withholding)` when the event carries the mark (`event_mark`)."""
    return f"{what} ({EVENT_WORDS})" if is_assumed(event) else what


def is_tax_leg(row: Any) -> bool:
    """A TAX row whose tax was inferred at the assumed rate (its mark
    checked: `is_assumed`)."""
    return is_assumed(row) and _is_tax(row)


def tax_action(row: Any) -> str:
    """The income a marked TAX leg's tax was withheld on, from the row
    alone: DIVIDEND_IN_LIEU where its description (the parser's: its
    income row's words) names a payment in lieu, else DIVIDEND."""
    from taxjson.characterize.income_dating import PIL_DESC_RE
    return ("DIVIDEND_IN_LIEU" if PIL_DESC_RE.search(str(_get(row, "description") or ""))
            else "DIVIDEND")


# A ledger's payment (lib/fx_cash_v2 `assumed_withholding`), one marked
# TAX leg the walk took: TAX_KEYS, the row's own (`tax_entry`: its
# account, the `book` whose cash it moved, its symbol, `date` (the day
# its cash moved), `income_date` and `tax_date` (as the income views date
# it), its currency, `action` (`tax_action`), `tax` (its units; negative:
# tax that came back; 0.00: a tax that rounds to zero, its payment's
# gross alone moving the cash), the `rate` it was inferred at, the export
# (`source`) and `id` (the row's; where the books give none, or two legs
# share one, its export and its place among that export's marked TAX
# legs: `rbc.csv #2`)); `fx_gain` (the FX gain on its own spend in the
# year, in the base currency; None where it spent none: a tax that came
# back, a zero tax, a payment the opening carried); `in_gain` (the year's
# FX gain rests on it: a disposal in the year, its own or a later one, of
# units whose cost it moved, or a debt it moved repaid; a kept
# withdrawal only takes cost out);
# `opening` (the prior year's close carried it); `closing` (the close
# carries it on: only a computed ledger's close is recorded); `pool`,
# `debt`, `transit` (what holds its cost: for one the opening carried,
# what the opening took from the close, the currency's units, its book's
# debt, units in transit; for the year's, what the close carries on).
TAX_KEYS = ("account", "book", "symbol", "date", "income_date", "tax_date", "currency",
            "action", "tax", "rate", "source", "id")
FX_KEYS = TAX_KEYS + ("fx_gain", "in_gain", "opening", "closing", "pool", "debt", "transit")
# A close's payment (the lock's `fx_cash_v2.assumed_withholding`): the
# row's own figures, `book` (for a debt, the book that owes it) and what
# of the close its cost is in: `pool` (the currency's units, a book's or
# in transit) and `debt` (the book's debt in it).
CLOSE_KEYS = TAX_KEYS + ("pool", "debt")


def tax_entry(row: Any, *, book: str, income_date: str = "",
              tax_date: str = "") -> Dict[str, Any]:
    """A marked TAX leg's TAX_KEYS, from the row itself: its income date
    and its tax date as the income views date it (the caller's IncomeRules
    `withholding_dates`; the day its cash moved without one)."""
    day = str(_get(row, "date") or "")[:10]
    return {"account": str(_get(row, "account") or ""), "book": book,
            "symbol": str(_get(row, "symbol") or ""), "date": day,
            "income_date": str(income_date or day)[:10], "tax_date": str(tax_date or day)[:10],
            "currency": str(_get(row, "currency") or "").upper(), "action": tax_action(row),
            "tax": M.shown(_dec(_get(row, "net_amount")), 2) + 0.0,
            "rate": WITHHOLDING_ASSUMED_RATE, "source": str(_get(row, "source") or ""),
            "id": str(_get(row, "id") or "")}


def _iso(v: Any) -> bool:
    try:
        return isinstance(v, str) and _dt.date.fromisoformat(v).isoformat() == v
    except ValueError:
        return False


def payment_problem(e: Any) -> Optional[str]:
    """What is wrong with one payment of a close (CLOSE_KEYS), else None:
    text where text (a symbol, a currency, a book, an income action),
    dates as YYYY-MM-DD, finite numbers, `pool` and `debt` booleans, one
    of them true. Read as written, a damaged record would drop the word
    that the cost it carries rests on an assumed rate (backlog TJ-6178)."""
    if not isinstance(e, dict):
        return "is not a payment"
    for k in CLOSE_KEYS:
        if k not in e:
            return f"has no {k}"
    for k in ("symbol", "currency", "book"):
        if not isinstance(e[k], str) or not e[k].strip():
            return f"has no {k}: {e[k]!r}"
    for k in ("account", "source", "id"):
        if not isinstance(e[k], str):
            return f"has a {k} that is not text: {e[k]!r}"
    if e["action"] not in INCOME_ACTIONS:
        return f"has the action {e['action']!r}, not an income's"
    for k in ("date", "income_date", "tax_date"):
        if not _iso(e[k]):
            return f"has the {k} {e[k]!r}, not a date (YYYY-MM-DD)"
    for k in ("tax", "rate"):
        v = e[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return f"has the {k} {v!r}, not a finite number"
    for k in ("pool", "debt"):
        if not isinstance(e[k], bool):
            return f"has the {k} {e[k]!r}, not true or false"
    if not (e["pool"] or e["debt"]):
        return "rests on neither the units nor a debt"
    return None


# What a payment was withheld on, in words (`payment_names`, the ledger
# report's KIND).
KIND_WORDS = {"DIVIDEND": "dividend", "DIVIDEND_IN_LIEU": "payment in lieu"}


def _words(e: Dict[str, Any], kind: bool, ref: bool) -> str:
    t = _dec(e["tax"])
    did = (", none spent" if not t else "" if e.get("opening") else
           " spent" if t > 0 else " came back")
    return (f"{e['symbol']} {e['date']} ("
            + (f"{KIND_WORDS.get(str(e.get('action')), 'payment')}, " if kind else "")
            + f"{e.get('book') or e.get('account') or '-'}, {e['currency']} {abs(t):,.2f} tax"
            + did
            + (f", row {e.get('id') or '-'}" if ref else "") + ")")


def payment_names(entries: List[Dict[str, Any]]) -> List[str]:
    """Each payment (FX_KEYS) in words, told from every other:
    `ZZQX.US 2024-03-14 (margin/rbc, USD 14.12 tax spent)` — the year's
    tax as its leg moved it (spent; came back: a reversal's), one the
    opening carried as recorded, a tax that rounds to zero as none spent
    (`USD 0.00 tax, none spent`); what it was withheld on where the list
    holds both kinds (`payment in lieu, `); the row's reference where two
    would otherwise read alike (`, row 5aeac1c18625d7ac`; `, row rbc.csv
    #2`)."""
    kind = len({str(e.get("action")) for e in entries}) > 1
    plain = [_words(e, kind, False) for e in entries]
    return [_words(e, kind, plain.count(w) > 1) for e, w in zip(entries, plain)]


def close_words(entries: List[Dict[str, Any]], n: int = 2) -> str:
    """A close's payments (CLOSE_KEYS) in a short notice (`tjs
    close-year`): `the cost of the USD units rests on 1 dividend at an
    assumed 15% withholding (ZZQX.US 2024-03-14)`. A preview: past `n`
    payments, or where two share a symbol and a date, it says so and
    where the full list is."""
    what = sorted({f"the {e['currency']} units" for e in entries if e.get("pool")}
                  | {f"{e['book']}'s {e['currency']} debt" for e in entries if e.get("debt")})
    alike = len({(e["symbol"], e["date"]) for e in entries}) < len(entries)
    more = " — a preview: `tjs fx-cash` lists each" if len(entries) > n or alike else ""
    return (f"the cost of {' and '.join(what)} rests on "
            f"{head(len(entries), noun(entries))} ({_listed(entries, n)}{more})")


def sum_words(st: Dict[str, Any]) -> str:
    """`tjs sum`'s and `tjs estimate`'s sentences (cli/estimate
    `_fx_sum_item`) on the payments at an assumed
    withholding rate the v2 figures rest on (`assumed_withholding`;
    backlog TJ-6178), "" without one, each payment named whole and told
    from the others (`payment_names`: its tax as
    its cash moved, spent or come back): the gain only where a spend of
    the year rests on them (`in_gain`), the opening's cost where the
    prior close carried them, the next year's cost only where the close
    carries them on (each named, unless the sentences before named them
    all)."""
    es = st.get("assumed_withholding") or []
    if not es:
        return ""
    y = int(st.get("year") or 0)
    names = dict(zip(map(id, es), payment_names(es)))

    def each(xs: List[Dict[str, Any]]) -> str:
        return "; ".join(names[id(e)] for e in xs)
    gain = [e for e in es if e.get("in_gain")]
    old = [e for e in es if e.get("opening")]
    nxt = [e for e in es if e.get("closing")]
    words = ""
    if gain:
        words += f" Its gain rests on {head(len(gain), noun(gain))}: {each(gain)}."
    if old:
        words += (f" Its opening cost rests on {head(len(old), noun(old))} that "
                  f"the close of {y - 1} carried: {each(old)}.")
    if nxt:
        named = {id(e) for e in gain + old}
        words += (f" The cost it carries into {y + 1} rests on "
                  + ("each of them." if len(nxt) == len(es) and all(id(e) in named for e in nxt)
                     else f"{each(nxt)}."))
    return words + (f" The tax of each was inferred from its net, right only where the payer "
                    f"withheld {RATE_TEXT}." if words else "")
