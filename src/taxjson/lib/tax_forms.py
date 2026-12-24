"""The form rows a gains document's dispositions land on: Schedule 3's lines
and periods (schedule3_line, schedule3_period, build_schedule3), Form
8949's parts and boxes (build_8949), each disposition's property class
(property_class, mark_crypto), and the counts the forms and the slip check
share (grant_buyback_units, short_carried_loss). bin/taxjson_form_export.py
writes the forms; close-year's lock, the carryover and the slip check read
them from here.
"""
from taxjson.lib.out import exit_text
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from taxjson.lib.option_symbols import is_option_symbol
from taxjson.model.result import GainRow
from taxjson.model import money as M
from taxjson.lib.futures import is_plain_future, section_1256_kind
from taxjson.lib.numeric import round_half_up
from typing import Any, Dict, List, Optional, Tuple
from taxjson.lib.futures_prefixes import FUTURES_PREFIXES
from taxjson.lib.report_fmt import fmt_qty as _qty_str


_EPS = 0.005


# Thin alias so existing importers (tests, taxjson_reconcile_slips)
# keep working; the implementation is the shared report-layer loader.
def load_json(path: Path) -> Any:
    # The shared input contract (lib/json_input): the message names the
    # file (R1-277), a bare array is a transaction list and any other
    # non-object is refused instead of an AttributeError traceback
    # (audit S079-11). InputFileError is a ValueError.
    from taxjson.lib.json_input import read_json_doc, require_gains_doc
    # A document with no 'transactions' list, or a pre-gains stage file
    # (work/<acct>_base.json), rendered a $0 Schedule 3 at exit 0
    # (S033-01).
    return require_gains_doc(read_json_doc(path), path)


def _acquired_date(e: Dict[str, Any]) -> str:
    """The lot's ACTUAL purchase date when the engine emitted one
    (matches the broker's 1099-B date-acquired; the derived fallback
    below backdates wash-replacement lots by the §1223(3) tacking and
    won't reconcile). Fallback: sale date minus days_held; sale date
    when days_held is missing/zero (same-day round trip)."""
    if e.get("acquired_date"):
        return str(e["acquired_date"])
    date = e.get("date") or ""
    days = int(e.get("days_held") or 0)
    if not date or days <= 0:
        return date
    try:
        dt = datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        return date
    return (dt - timedelta(days=days)).strftime("%Y-%m-%d")


def _column_b(e: Dict[str, Any], direction: str, sold: str) -> str:
    """Form 8949's date acquired: a short sale shows the cover date (as
    its date sold), but one closed by delivering a lot held (a move
    between your accounts: the engine's `closed_by_delivery`) the date
    that lot was acquired, as the form's instructions for short sales
    say (backlog TJ-3451)."""
    if direction == "SHORT" and not e.get("closed_by_delivery"):
        return sold
    return _acquired_date(e)


# ---------------------------------------------------------------- 8949

def _cents(x: Any) -> float:
    """One money cell: half-up to the cent on the stored value (model/
    money round_half_up — the project's presentation rounding). The
    binary round() put a half-cent denial on (g) as 530.42 while the
    allowed gain elsewhere read -530.42 (A2-1105). A Decimal, an exact
    sum of figures (Schedule 3's: TJ-5334, TJ-5056), is cut as it is,
    never through a float. `+ 0.0` kills -0.00."""
    return round_half_up(x if isinstance(x, Decimal) else float(x or 0.0), 2) + 0.0


# Form 8949 checkboxes by part: securities on A/B/C (short-term) and
# D/E/F (long-term); from tax year 2025 digital assets on their own
# G/H/I and J/K/L (2025 Instructions for Form 8949: "Use box G, H, or I
# to report short-term digital asset transactions. Do not use box C";
# A2-0482, A2-0829). Digital assets are the dispositions of `crypto =
# true` accounts (flagged `_crypto` by mark_crypto).
DIGITAL_ASSET_BOXES_FROM = 2025
_BOXES = {("I", False): "A/B/C", ("II", False): "D/E/F",
          ("I", True): "G/H/I", ("II", True): "J/K/L"}


def _filing_position(e: Dict[str, Any], country: str, exact: bool = False
                     ) -> Optional[Dict[str, Any]]:
    """The row's `loss_override` (a .tt ALLOWLOSS filing position,
    lib/loss_overrides: CA-SL-18 / US-WASH-25) with its sentence, or
    None. The gain on the row is the claimed (allowed) loss; the note
    says what the rule would have denied. `exact`: the would-be denials
    as the gains file holds them (Decimal), the row's and its sale's
    (`sale`: None in a file written before the sale's), for
    _merge_positions; else the row's at the cent."""
    n = e.get("loss_override")
    if not isinstance(n, dict) or not n.get("where"):
        return None
    from taxjson.lib.loss_override_note import note_text
    amount = M.of if exact else _cents
    out = {"where": n.get("where"), "reason": n.get("reason") or "",
           "would_disallow": amount(n.get("would_disallow") or 0),
           "would_permanent": amount(n.get("would_permanent") or 0),
           "note": note_text(n, country)}
    if exact:
        out["sale"] = (None if n.get("sale_would_disallow") is None else
                       (M.of(n["sale_would_disallow"]), M.of(n.get("sale_would_permanent") or 0)))
    return out


def _merge_positions(rows_fp: List[Dict[str, Any]], country: str
                     ) -> List[Dict[str, Any]]:
    """Several rows' positions per ALLOWLOSS line (a Schedule 3 row
    aggregates a symbol's sales), each with its sentence, cut once: the
    sale's figure as the gains file holds it when the rows are its whole
    sale (_whole_sale), the figure `tjs sum`'s filing positions cut (fills
    of 0.0125 each, the sale's 0.0249, are 0.02); else the rows' own added
    exactly (two fills of 0.015 are 0.03, where each cut first made 0.04:
    TJ-5056)."""
    from taxjson.lib.loss_override_note import note_text
    by: Dict[str, List[Dict[str, Any]]] = {}
    for fp in rows_fp:
        by.setdefault(fp["where"], []).append(fp)
    out = []
    for where, fps in by.items():
        dis, perm = _whole_sale(fps) or (
            M.exact_sum(fp["would_disallow"] for fp in fps),
            M.exact_sum(fp["would_permanent"] for fp in fps))
        cur = {"where": where, "reason": fps[0]["reason"],
               "would_disallow": _cents(dis), "would_permanent": _cents(perm)}
        cur["note"] = note_text(cur, country)
        out.append(cur)
    return out


def _whole_sale(fps: List[Dict[str, Any]]) -> Optional[Tuple[Decimal, Decimal]]:
    """The sale's would-be denials (denied, for good) when the rows `fps`
    of one ALLOWLOSS line are its whole sale: each carries them (a line
    applied names one sale), the same, and the rows' own add to them
    within each figure's cut to the gains file's four places. None for a
    file written before the sale's figure, or a part of the sale."""
    sales = {fp.get("sale") for fp in fps}
    if len(sales) != 1 or None in sales:
        return None
    sale = sales.pop()
    slack = Decimal("0.0001") * (len(fps) + 1)
    if any(abs(M.exact_sum(fp[k] for fp in fps) - s) > slack
           for k, s in zip(("would_disallow", "would_permanent"), sale)):
        return None
    return sale


def short_carried_loss(e: Dict[str, Any]) -> float:
    """The earlier washed losses a US short sale's row carries off its
    opening proceeds (the engine's `deferred_loss_recovered` on a SHORT
    row with a term): Form 8949 and the 1099-B have them in (e) cost,
    never out of (d) proceeds. 0.0 for a long row or a Canadian one."""
    if (e.get("direction") or "LONG") != "SHORT" \
            or e.get("term") not in ("SHORT_TERM", "LONG_TERM"):
        return 0.0
    try:
        v = float(GainRow(e).deferred_loss_recovered or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return v if v > 0.0 else 0.0


def form8949_row(e: Dict[str, Any], da_boxes: bool) -> Dict[str, Any]:
    """One disposition's Form 8949 row, as build_8949 files it: (d)
    proceeds, (e) cost, (g) adjustment and (h) gain at the cent, footing
    (h) = (d) - (e) + (g), with its part ("I" / "II"; None for a section
    1256 contract, Form 6781's: `row` is then its Form 6781 line, the
    P/L as `gain`), `drift` (the row's (h) is more than $0.02 from the
    engine's allowed gain) and `negative_adjustment` (a negative
    disallowance, rendered without one). `da_boxes`: the 2025+
    digital-asset boxes. build_8949 adds the rows up; `tjs gains-base`
    shows each sale's own (US)."""
    g = GainRow(e)
    term = e.get("term")
    if term not in ("SHORT_TERM", "LONG_TERM"):
        raise SystemExit(
            exit_text("taxjson-form-export: entry for "
                      f"{e.get('symbol')!r} on {e.get('date')!r} has no ST/LT "
                      "term — Form 8949 needs a country=usa gains file "
                      "(Canada has no term concept; use --form schedule3)."))
    _kind = section_1256_kind(str(e.get("symbol") or ""))
    if _kind:
        # A §1256 contract (a future, an option on one, a broad-
        # based index option) is reported on Form 6781 — 60/40,
        # marked to market at year end — never on Form 8949; Form
        # 6781 is by hand (tax-logic US-FUT-02 / US-OPT-04; the
        # estimate and carryover split its net, US-FUT-03). It
        # went on Part I as a covered short-term sale, a futures
        # loss as NEGATIVE proceeds (A2-0118, A2-0322, A2-0323): a
        # user following tax-logic reported it twice. Kept off the
        # parts and their totals, listed for Form 6781 by hand.
        return {"part": None, "row": {
            "description": str(e.get("symbol") or ""),
            "kind": _kind,
            "date_acquired": (_acquired_date(e)
                              if (e.get("direction") or "LONG")
                              != "SHORT" else e.get("date") or ""),
            "date_sold": e.get("date") or "",
            "gain": _cents(g.gain),
            "account": e.get("account") or "",
        }}
    part = "I" if term == "SHORT_TERM" else "II"
    proceeds = float(g.proceeds or 0.0)
    cost = float(g.cost or 0.0)
    direction = e.get("direction") or "LONG"
    if direction == "SHORT":
        # Engine signed short convention (FUZZ #E): `cost` holds the
        # NEGATED opening short-sale proceeds and `proceeds` the
        # NEGATED buy-to-cover cost, so gain = proceeds - cost is
        # direction-free inside the engine. The FILED row wants the
        # real-world figures — (d) what the short sale brought in,
        # (e) what covering cost — so the fields un-negate AND swap.
        # (h) = (d) - (e) + (g) is preserved: the swap+negation
        # leaves the difference unchanged (which is also why the
        # drift check below never caught the raw rendering).
        proceeds, cost = -cost + 0.0, -proceeds + 0.0   # +0.0 kills -0.00 rendering
        # A re-short that replaced an earlier short's washed loss
        # carries that loss off its opening proceeds in the engine
        # (`deferred_loss_recovered`). The 1099-B reports what the
        # short sale brought in, and a §1091(d) add is basis: (d)
        # gets the carried amount back and (e) takes it, (h)
        # unchanged (backlog TJ-0465: (d) was below the slip by it).
        _carried = short_carried_loss(e)
        proceeds, cost = proceeds + _carried, cost + _carried
    if (is_plain_future(str(e.get("symbol") or ""))
            and (proceeds < 0 or cost < 0)):
        # A security future off §1256 (ticker.map SECFUT, TJ-0730)
        # is booked on its settled P/L (lib/futures): a loss came
        # out as negative proceeds, a short's gain as negative cost.
        # The row shows the P/L as the T5008 shape does: a gain as
        # (d), a loss as (e); (h) unchanged.
        _pl = proceeds - cost
        proceeds, cost = max(_pl, 0.0) + 0.0, max(-_pl, 0.0) + 0.0
    adj = float(g.disallowed_amount or 0.0)
    gain = float(g.gain or 0.0)
    code = "W" if adj > _EPS else ""
    # (h) must equal (d) - (e) + (g) with the RENDERED adjustment;
    # the engine's allowed gain is the authority — surface drift
    # instead of silently printing either.
    rendered_adj = adj if code else 0.0
    drift = abs((proceeds - cost + rendered_adj) - gain) > 0.02
    sold = e.get("date") or ""
    acquired = _column_b(e, direction, sold)
    if direction == "SHORT":
        sold = e.get("date") or ""
    desc = f"{_qty_str(abs(float(g.quantity or 0)))} {e.get('symbol')}"
    if e.get("deemed"):
        # §301(c)(3): no shares were sold (US-ROC-02); a row says
        # its own kind when it is another (US-WASH-22).
        desc = e.get("deemed_desc") or (
            f"{e.get('symbol')} nondividend distribution in excess "
            f"of basis (§301(c)(3))")
    if e.get("is_option"):
        desc += " (option)"
    if direction == "SHORT":
        desc += " (short sale)"
    # Every row FOOTS: (h) = (d) - (e) + (g) on the rounded cells,
    # (d) and (e) as the 1099-B reports them. Rounding the four
    # independently left rows (and the part totals, and the TXF
    # that carries only d/e/g) off by cents (S032-16); the engine
    # drift check above still compares the unrounded gain.
    _d, _e = _cents(proceeds), _cents(cost)
    _g = _cents(adj) if code else 0.0
    _da = bool(da_boxes and e.get("_crypto"))
    _fp = _filing_position(e, "usa")
    return {
        "part": part, "drift": drift,
        # A negative disallowance is not a shape this renderer can
        # file (code W adjustments are positive): build_8949 warns.
        "negative_adjustment": adj if adj < -_EPS else None,
        "row": {
            "boxes": _BOXES[(part, _da)],
            "digital_asset": _da,
            "description": desc,
            "date_acquired": acquired,
            "date_sold": sold,
            "proceeds": _d,
            "cost": _e,
            "code": code,
            "adjustment": _g,
            "gain": M.shown(_d - _e + _g, 2) + 0.0,
            "account": e.get("account") or "",
            # The user's ALLOWLOSS position against §1091 (US-WASH-25):
            # no code W, no (g) — the row claims the loss; said here
            # and under the table (pre-release review M7).
            **({"filing_position": _fp} if _fp else {}),
        },
    }


def unrounded_totals(entries: List[Dict[str, Any]], form: str) -> Dict[str, Decimal]:
    """The rows' figures before the per-row cut, added exactly (the gains
    files' four places): Schedule 3's `gain` and `denied`, Form 8949's
    `gain` and `adjustment` (no section 1256 contract; a positive
    disallowance only). The export's `<key>_unrounded` fields are their
    floats; its rounding note cuts these, never a float of a sum a float
    cannot hold (1099511627776.0049 is the float 1099511627776.005, whose
    cut is a cent above: TJ-5056)."""
    if form == "schedule3":
        return {"gain": M.exact_sum(GainRow(e).gain for e in entries),
                "denied": M.exact_sum(GainRow(e).disallowed_amount for e in entries)}
    rows = [GainRow(e) for e in entries
            if not section_1256_kind(str(e.get("symbol") or ""))]
    return {"gain": M.exact_sum(v.gain for v in rows),
            "adjustment": M.exact_sum(d for d in (M.of(v.disallowed_amount or 0) for v in rows)
                                      if d > _EPS)}


def build_8949(entries: List[Dict[str, Any]],
               year: Optional[int] = None) -> Dict[str, Any]:
    """Form 8949 rows by part. `year` (default: the latest year among
    the rows) decides whether `_crypto` rows go on the digital-asset
    boxes (2025 and later) or with the securities."""
    if year is None:
        year = _infer_year(entries)
    da_boxes = year is not None and int(year) >= DIGITAL_ASSET_BOXES_FROM
    parts: Dict[str, List[Dict[str, Any]]] = {"I": [], "II": []}
    sec1256: List[Dict[str, Any]] = []
    drift_warned = 0
    for e in entries:
        r = form8949_row(e, da_boxes)
        if r["part"] is None:
            sec1256.append(r["row"])
            continue
        if r["negative_adjustment"] is not None:
            from taxjson.lib.out import warn as _warn
            _warn(f"{e.get('symbol')} {e.get('date')}: NEGATIVE "
                  f"disallowed_amount {M.shown(r['negative_adjustment'], 2):.2f} — row "
                  f"rendered without an adjustment", details=["Inspect it before filing."])
        drift_warned += r["drift"]
        parts[r["part"]].append(r["row"])
    if drift_warned:
        from taxjson.lib.out import warn as _warn
        _warn(f"{drift_warned} row(s) where (d)-(e)+(g) differs from the "
              f"engine's allowed gain by more than $0.02",
              details=["Inspect them before filing."])
    for rows in list(parts.values()):
        rows.sort(key=lambda r: (r["digital_asset"], r["date_sold"],
                                 r["description"]))
    sec1256.sort(key=lambda r: (r["date_sold"], r["description"]))

    def totals(rows: List[Dict[str, Any]]) -> Dict[str, float]:
        # Each a float, never -0.0 (`+ 0.0`): a part with no row, and one
        # whose rows add to a hair below zero, print 0.0 as the FOR THE
        # RETURN rows do (lib/filing_figures `money_cell`, TJ-5932).
        return {k: M.shown(sum(r[k] for r in rows), 2) + 0.0
                for k in ("proceeds", "cost", "adjustment", "gain")}
    groups = []
    for part in ("I", "II"):
        for _da in (False, True):
            g_rows = [r for r in parts[part] if r["digital_asset"] == _da]
            if g_rows:
                groups.append({"part": part, "boxes": _BOXES[(part, _da)],
                               "digital_asset": _da,
                               "rows": len(g_rows),
                               "totals": totals(g_rows)})
    return {
        "form": "8949", "year": year,
        # Per checkbox group (a 2025+ digital-asset group apart): each
        # group is its own Form 8949 page(s) with its own totals.
        "groups": groups,
        "part_I": parts["I"], "part_I_totals": totals(parts["I"]),
        "part_II": parts["II"], "part_II_totals": totals(parts["II"]),
        # The engine's unrounded sums over the same rows (the export
        # rounds per row, as filed — A2-1108's note compares them), added
        # exactly: the gains files' four places, as v0.41.0 printed them
        # (a float sum printed a binary tail, TJ-4930).
        **{f"{k}_unrounded": float(v)
           for k, v in unrounded_totals(entries, "8949").items()},
        "section_1256": sec1256,
        "section_1256_totals": {
            "gain": M.shown(sum(r["gain"] for r in sec1256), 2) + 0.0,
            "dispositions": len(sec1256)},
    }


# ---------------------------------------------------------------- schedule 3

# Schedule 3 routes each disposition by PROPERTY TYPE (2025 form, Part 3;
# T4037 "Capital Gains", Chapter 2 "Completing Schedule 3", lines 4/6/7):
#   line 4  publicly traded shares, mutual fund units, ...   13199 / 13200
#   line 6  bonds, debentures, promissory notes and other     15199 / 15300
#           similar properties — T4037: "Other properties
#           include bad debts, foreign currencies and options"
#   line 7  crypto-assets (new for 2025)                      15200 / 15301
# For 2024 and earlier returns crypto-assets were reported with the
# other properties on 15199 / 15300 (there was no separate line).
# The 2024 form (5000-S3 E (24)) splits Part 3 by the date of the
# disposition (A2-0166): Period 1, January 1 to June 24, 2024, on
# 10689 / 10690 (shares) and 10693 / 10694 (bonds, crypto-assets and
# other properties), slip lines 17399 / 17599; Period 2, June 25 to
# December 31, on 13199 / 13200 and 15199 / 15300, slips 17400 / 17600.
_LINE_ORDER = ("shares_p1", "other_p1", "shares", "other", "crypto")
PERIOD_YEAR = 2024
PERIOD_1_END = "2024-06-24"
_PERIOD_TEXT = {1: "Period 1 (January 1 to June 24, 2024)",
                2: "Period 2 (June 25 to December 31, 2024)"}


def schedule3_period(e: Dict[str, Any], year: Optional[int],
                     date_key: str = "date_settle") -> Optional[int]:
    """1 or 2 for a disposition on the 2024 form (its date on the
    gains files' tax-date basis: settle by default, CA-DATE-01); None
    for every other year (one period)."""
    if year is None or int(year) != PERIOD_YEAR:
        return None
    d = str(e.get(date_key) or e.get("date_settle") or e.get("date") or "")
    return 1 if d[:10] <= PERIOD_1_END else 2


def schedule3_line(key: str, year: Optional[int],
                   period: Optional[int] = None) -> Dict[str, str]:
    """The Schedule 3 line a property class lands on for `year`.
    `key` is shares | other | crypto (or a period-1 key, shares_p1 |
    other_p1); crypto folds into `other` before 2025 (the separate
    crypto-assets line starts with the 2025 form). `period` (2024 only,
    schedule3_period) picks the 2024 form's Period 1 or Period 2
    codes."""
    new_form = year is None or int(year) >= 2025
    if key.endswith("_p1"):
        key, period = key[:-3], 1
    if key == "crypto" and not new_form:
        key = "other"
    split = (not new_form and int(year) == PERIOD_YEAR
             and period in (1, 2))
    p1 = split and period == 1
    tag = f" — {_PERIOD_TEXT[period]}" if split else ""
    if key == "shares":
        return {"key": "shares_p1" if p1 else "shares",
                "line": "4" if new_form else "",
                "label": "Publicly traded shares, mutual fund units, "
                         "deferral of eligible small business "
                         "corporation shares, and other shares" + tag,
                "short": "shares & fund units"
                         + (f" (P{period})" if split else ""),
                "period": period if split else None,
                "proceeds_code": "10689" if p1 else "13199",
                "gain_code": "10690" if p1 else "13200"}
    if key == "crypto":
        return {"key": "crypto", "line": "7",
                "label": "Crypto-assets", "short": "crypto-assets",
                "period": None,
                "proceeds_code": "15200", "gain_code": "15301"}
    return {"key": "other_p1" if p1 else "other",
            "line": "6" if new_form else "",
            "label": ("Bonds, debentures, promissory notes, and other "
                      "similar properties (options, futures, foreign "
                      "currency)" if new_form else
                      "Bonds, debentures, promissory notes, crypto-"
                      "assets, and other similar properties (options, "
                      "futures, foreign currency)") + tag,
            "short": ("options & other properties" if new_form else
                      "options, crypto & other properties")
                     + (f" (P{period})" if split else ""),
            "period": period if split else None,
            "proceeds_code": "10693" if p1 else "15199",
            "gain_code": "10694" if p1 else "15300"}


def line_title(spec: Dict[str, str]) -> str:
    """'Part 3, line 4 (13199/13200)' — or, for pre-2025 forms whose
    line numbering this tool does not pin, just the line codes."""
    codes = f"lines {spec['proceeds_code']}/{spec['gain_code']}"
    if spec.get("period"):
        return f"{_PERIOD_TEXT[spec['period']]}, {codes}"
    return (f"Part 3, line {spec['line']} ({codes})" if spec["line"]
            else codes)


def property_class(e: Dict[str, Any]) -> str:
    """shares | option | futures | crypto for one disposition. Crypto
    comes from the account (`crypto = true` books, flagged `_crypto` by
    the loader); futures carry the F:/ prefix the parsers give them
    (options on futures too); options are OCC-style symbols."""
    if e.get("_crypto"):
        return "crypto"
    sym = str(e.get("symbol") or "")
    if sym.startswith(FUTURES_PREFIXES):
        return "futures"
    if e.get("is_option") or is_option_symbol(sym):
        return "option"
    return "shares"


def _line_key(pclass: str) -> str:
    return {"shares": "shares", "crypto": "crypto"}.get(pclass, "other")


def mark_crypto(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copies of `entries` flagged as crypto-asset dispositions (the
    gains rows themselves carry no asset class; the account does)."""
    return [{**e, "_crypto": True} for e in entries]


def _infer_year(entries: List[Dict[str, Any]],
                date_key: str = "date_settle") -> Optional[int]:
    """The latest year among the rows, each dated as the gains files
    were scoped (`date_key`: date_settle, or date on a trade-date
    basis): a December trade settling in January is the trade's year
    under the IRS's trade date (backlog TJ-0901)."""
    ys = [str(e.get(date_key) or e.get("date_settle") or e.get("date")
              or "")[:4]
          for e in entries]
    ys = [int(y) for y in ys if y.isdigit()]
    return max(ys) if ys else None


def _foot_cells(proceeds_u: Any, outlays_u: Any, gain_u: Any,
                floor_u: Any = 0) -> Tuple[float, float, float, float]:
    """(proceeds, acb, outlays, gain) cents for one Schedule 3 row (the
    disposition cells' rule of `tjs tax-logic`). PROCEEDS and GAIN, the
    figures the line codes carry,
    are each the held figure cut half up, always: the exact sum of the
    gains files' figures (TJ-5334, TJ-5056), whose four places are the
    figure as taxjson holds it (TJ-3408). OUTLAYS is its own cut and the
    ACB the residual, PROCEEDS − OUTLAYS − GAIN, so the row foots: a row
    whose ACB and OUTLAYS each sit a quarter cent below a cent (7.56 /
    4.9275 / 0.6075: gain 2.025) shows 7.56 / 4.92 / 0.61 / 2.03, the ACB
    a cent from its own cut (the .sum's half up — binary round() put a
    1,469.575 ACB at 1,469.57 here and 1,469.58 there, A2-1104). The ACB
    is never below `floor_u`'s cut: 0.00 for a sale, a deemed gain's
    nil-reset shown as its negative ACB (ITA s.40(3), CA-ACB-07; a row's
    deemed gains' residual added, schedule3_disposition `deemed_acb`).
    Below it, OUTLAYS gives what the ACB lacks: a premium-only write's
    27.672 / 13.836 / 13.836 is 27.67 / 0.00 / 13.83 / 13.84 (A2-0649),
    a fully denied sale whose commission is over its price 2.00 / 0.00 /
    2.00 / 0.00 for a commission of 2.005. Where OUTLAYS has nothing to
    give, it is 0.00 and the row does not foot (a pool left at -0.001,
    sold for 1.004 at a gain of 1.005: 1.00 / 0.00 / 0.00 / 1.01), said
    by _unfooted's note: GAIN never moves to make it foot."""
    proceeds, outlays, gain = (M.of(_cents(proceeds_u)), M.of(_cents(outlays_u)),
                               M.of(_cents(gain_u)))
    floor = min(M.of(_cents(floor_u)), Decimal(0))
    acb = proceeds - outlays - gain
    if acb < floor:
        acb = floor
        outlays = max(proceeds - gain - floor, Decimal(0))
    return (float(proceeds) + 0.0, float(acb) + 0.0, float(outlays) + 0.0,
            float(gain) + 0.0)


def _unfooted(proceeds: float, acb: float, outlays: float, gain: float) -> str:
    """The rounding note of a row whose cells do not foot (_foot_cells:
    GAIN above PROCEEDS by a cut, no ACB or OUTLAYS to give), or ''. Its
    ACB is then the floor: 0.00, or below it a deemed gain's ACB, which
    the note names (a row of a deemed gain and a sale: TJ-5334)."""
    rest = M.of(proceeds) - M.of(acb) - M.of(outlays)
    gap = rest - M.of(gain)
    if not gap:
        return ""
    floor = (f"the ACB is not shown below the deemed gain's {acb:,.2f} (a negative "
             f"ACB, ITA s.40(3)) nor OUTLAYS below 0.00" if acb < 0 else
             "neither the ACB nor OUTLAYS is shown below 0.00 on a sale")
    return (f"rounding: the cells do not foot by {float(gap):,.2f} (PROCEEDS − ACB − "
            f"OUTLAYS is {float(rest):,.2f}, GAIN {gain:,.2f}): PROCEEDS and GAIN are "
            f"each the figure cut half up to the cent, and {floor}")


def grant_buyback_units(e: Dict[str, Any], year: Optional[int]) -> float:
    """Units of a (non-grant) SHORT close row that buy back a grant-
    timing WRITE of the same year `year`: those contracts were disposed
    of once (the write), so Schedule 3 and reconcile-slips count them
    with the write, not again at the buy-back (R1-18, S003-04). A buy-
    back of an EARLIER year's write, or of a close-timing (pre-since)
    write, is a disposition of its own and counts (A2-0320, A2-0650,
    A2-0651). The engine names the write years a close consumed in
    `grant_closed`; a gains file written before that field nets every
    short close (the old count)."""
    gc = e.get("grant_closed")
    if isinstance(gc, dict):
        return sum(abs(float((v or {}).get("units") or 0.0))
                   for y, v in gc.items()
                   if year is None or str(y) == str(year))
    return abs(float(GainRow(e).quantity or 0.0))


def schedule3_disposition(e: Dict[str, Any], year: Optional[int],
                          date_key: str = "date_settle") -> Dict[str, Any]:
    """One disposition's part of its Schedule 3 row, before any rounding:
    the line it lands on (`line_key`, schedule3_line's key; `property`,
    property_class), the PROCEEDS and OUTLAYS it adds (a sale's commission
    split back out of its net proceeds, a rebate left netted in, a written
    option's premium gross with the write's commission and fee an outlay:
    the write's own row under grant timing, the row's `write_outlay` on a
    close-timing write's buy-back or expiry and in an assigned call's
    shares; a short sale's proceeds the short sale's, netted, and a call
    assigned into a short of the shares the same; a futures contract's
    settled P/L as proceeds when a gain), the allowed gain, the denials, a
    deemed gain's ACB (`deemed_acb`: its nil-reset, ITA s.40(3), the floor
    under its row's ACB in _foot_cells; 0 for a sale), and its units
    (`units`; a grant-timing write's in `grant_units`, a buy-back of a
    same-year write in `short_close_units`: grant_buyback_units). Each
    money figure (_S3_MONEY) is a Decimal, the exact sum of the gains
    file's figures (818.6139 + 1.4911 is 820.105, whose cent is 820.11: a
    float sum, 820.10499..., cut to 820.10, TJ-5334; a float of
    549755813888.0003 is 549755813888.0002), 0 where the disposition adds
    nothing; a reader converts at its output. build_schedule3 sums them per
    security; `tjs gains-cra` foots one disposition's alone (_foot_cells).
    The gain is the stored allowed gain, so PROCEEDS − OUTLAYS − GAIN is
    the ACB less any denied loss."""
    g = GainRow(e)
    symbol = e.get("symbol") or "?"
    pclass = property_class(e)
    lkey = schedule3_line(_line_key(pclass), year,
                          schedule3_period(e, year, date_key))["key"]
    d: Dict[str, Any] = {
        "symbol": symbol, "line_key": lkey, "property": pclass,
        "position": _filing_position(e, "canada", exact=True),
        "proceeds": Decimal(0), "outlays": Decimal(0), "short": False,
        "grant": bool(e.get("grant")),
        "units": 0.0, "grant_units": 0.0, "short_close_units": 0.0,
    }
    qty = abs(float(g.quantity or 0.0))
    gain = M.of(g.gain or 0)
    # The parts a cell adds, exact (TJ-5334).
    proceeds, cost = M.of(g.proceeds or 0), M.of(g.cost or 0)
    outlays = M.exact_sum((g.commission, g.fee))
    # A written option's commission and fee netted in the proceeds (an
    # assigned call's shares, a close-timing write's close: the engine's
    # `write_outlay`, never below 0): an outlay, its premium gross
    # (CA-OPT-06, CA-DISP-06; backlog TJ-5381, TJ-5460).
    _wo = M.of(g.write_outlay or 0)
    if outlays < 0:
        # A net REBATE (IB, Questrade: a negative commission/fee)
        # is not an outlay or expense: it stays netted in the
        # proceeds, so the OUTLAYS cell is never negative (A2-0653,
        # A2-1053; tax software can reject a negative outlay). The
        # gain is unchanged.
        outlays = Decimal(0)
    direction = e.get("direction") or "LONG"
    if pclass == "futures" and is_plain_future(symbol):
        # A futures contract is booked on its settled P/L
        # (lib/futures.py): nothing is paid to open one, so the
        # notional is neither proceeds nor ACB. Each closed contract
        # shows the T5008 shape — a gain as PROCEEDS, a loss as ACB
        # (the P/L before any superficial-loss denial; the footing
        # ACB below absorbs a denial the usual way). Commissions are
        # inside the P/L, so no separate outlays.
        pl = (M.of(GainRow(e).raw_gain) if e.get("raw_gain") is not None
              else gain)
        d["proceeds"] = max(pl, Decimal(0))
    elif direction == "SHORT":
        # Engine signed short convention (FUZZ #E): `cost` is the
        # NEGATED opening short-sale proceeds and `proceeds` the
        # NEGATED buy-to-cover cost. Filing wants the real-world
        # mapping — disposition PROCEEDS = what the short sale
        # brought in, ACB = what covering cost — so the fields swap
        # as they un-negate (the ACB itself is derived below).
        d["short"] = True
        _sold = -cost           # what the short sale brought in (net)
        if e.get("grant") and _sold + outlays >= 0:
            # A WRITE under grant timing (s.49(1)): the row's
            # commission/fee is the write's own, netted into the
            # premium. Show the premium GROSS with the commission
            # as an outlay, as for a sale (audit R1-40, CA-DISP-06;
            # gain unchanged). A buy-back row's fee is a cost of
            # acquiring the cover and stays in the ACB.
            d["proceeds"] = _sold + outlays
            d["outlays"] = outlays
        elif _wo > 0 and _sold + _wo >= 0:
            # A close-timing write's buy-back or expiry: its premium GROSS
            # and the write's commission an outlay, as for a grant-timing
            # write; the cover's own commission is a cost in the ACB (the
            # gain unchanged).
            d["proceeds"] = _sold + _wo
            d["outlays"] = _wo
        elif _sold >= 0:
            d["proceeds"] = _sold
        else:
            # A net DEBIT on a row with no `write_outlay` (the engine
            # writes one for every write it costs now): abs() turned the
            # debit into proceeds and invented an ACB of twice it
            # (S032-19). The debit is an outlay, the ACB (the cover) is
            # what it cost.
            d["outlays"] = -_sold
    else:
        # taxjson proceeds are net of sell-side costs; Schedule 3 wants
        # them split back out (an assigned call's write commission with
        # them). gain = (net + outlays) - acb - outlays stays identical.
        d["proceeds"] = proceeds + outlays + _wo
        d["outlays"] = outlays + _wo
    # Grant timing books a written option twice — the WRITE and its
    # buy-back — while the contracts were disposed of once: count
    # them once (S003-04, S033-02; as reconcile-slips, R1-18). A
    # write still open (or closed next year) counts at the write.
    if e.get("grant"):
        d["grant_units"] = qty
    else:
        if direction == "SHORT":
            d["short_close_units"] = grant_buyback_units(e, year)
        d["units"] = qty
    d["gain"] = gain
    d["denied"] = M.of(g.disallowed_amount or 0)
    d["perm_denied"] = M.of(g.permanently_disallowed or 0)
    # An in-kind contribution's loss (s.40(2)(g)(iv), CA-INKIND-03):
    # nil, like a denied superficial loss the footing ACB absorbs it
    # — but its own figure, never in DENIED.
    d["denied_contrib"] = M.of(g.denied_contribution or 0)
    # A return of capital's deemed gain (ITA s.40(3), the engine's qty-0
    # `deemed` row): its ACB, the nil-reset, is negative on purpose.
    d["deemed_acb"] = (d["proceeds"] - d["outlays"] - gain if e.get("deemed")
                       else Decimal(0))
    d["acquired"] = _acquired_date(e)
    return d


def disposition_cells(e: Dict[str, Any], year: Optional[int],
                      date_key: str = "date_settle") -> Dict[str, Any]:
    """One disposition's Schedule 3 cells at the cent, the one place a
    sale's cents come from in `tjs gains-cra` and `tjs gains-base`:
    schedule3_disposition (`d`) footed alone by _foot_cells (`proceeds`,
    `acb`, `outlays`, `gain`, the allowed gain: PROCEEDS − ACB − OUTLAYS =
    GAIN, the ACB reduced by a denied loss) and the denials at the cent
    (`denied`, `perm_denied`, `denied_contrib`), and the rounding note of
    cells that cannot foot (`unfooted`, _unfooted; '' when they do)."""
    d = schedule3_disposition(e, year, date_key)
    proceeds, acb, outlays, gain = _foot_cells(d["proceeds"], d["outlays"], d["gain"],
                                               d["deemed_acb"])
    return {"d": d, "proceeds": proceeds, "acb": acb, "outlays": outlays, "gain": gain,
            "denied": _cents(d["denied"]), "perm_denied": _cents(d["perm_denied"]),
            "denied_contrib": _cents(d["denied_contrib"]),
            "unfooted": _unfooted(proceeds, acb, outlays, gain)}


def denial_breakdown(denied: Any, perm: Any, contrib: Any) -> Dict[str, Decimal]:
    """A denied loss by kind, as every report states it (a Schedule 3 row's
    notes, `tjs gains-cra`'s notes and sentences; TJ-5056): `denied` (the
    deferred part: the denial less the part denied for good, subtracted
    before any cut), `denied_permanent`, `denied_contribution`, each kind
    above 0.00. Each is its unrounded amount (the gains files' figures)
    cut half up to the cent; where the superficial loss's two parts so cut
    would not add to its own cut (0.005 and 0.005 beside a denial of 0.01,
    0.003 and 0.003 beside 0.01), each part is its unrounded amount, which
    `denial_text` shows at its own places."""
    denied, perm, contrib = M.of(denied or 0), M.of(perm or 0), M.of(contrib or 0)
    split = {"denied": denied - perm, "denied_permanent": perm}
    cuts = {k: M.present(v, 2) for k, v in split.items()}
    shown = cuts if sum(cuts.values()) == M.present(denied, 2) else split
    out = {k: v for k, v in shown.items() if v > 0}
    if M.present(contrib, 2) > 0:
        out["denied_contribution"] = M.present(contrib, 2)
    return out


def denial_text(x: Any) -> str:
    """A figure of `denial_breakdown`: at two places, or more where it has
    them (0.005)."""
    d = M.of(x)
    places = max(2, -min(0, int(d.normalize().as_tuple().exponent)))
    return f"{d:,.{places}f}"


def _denial_notes(r: Dict[str, Any]) -> List[str]:
    """A Schedule 3 row's denial notes (build_schedule3's sums `r`), each
    kind `denial_breakdown` states (lib/gains_cra `_denial_notes` the
    same)."""
    notes = []
    parts = denial_breakdown(r["denied"], r["perm_denied"], r["denied_contrib"])
    if "denied" in parts:
        notes.append(f"superficial loss {denial_text(parts['denied'])} denied: ACB "
                     f"shown reduced by it; add it to the ACB of "
                     f"the replacement property")
    if "denied_permanent" in parts:
        # A registered-account acquisition denies for GOOD — there
        # is no ACB anywhere to bump; the old single note told
        # users to add it to a future rebuy's ACB (2026-09 audit).
        # An affiliated person's purchase is permanent for THIS
        # return too, but that person adds it to their own ACB
        # (s.53(1)(f)) — the note no longer says nobody does
        # (S033-03).
        notes.append(f"superficial loss {denial_text(parts['denied_permanent'])} PERMANENTLY "
                     f"denied (replacement in a registered account "
                     f"or bought by an affiliated person — no ACB "
                     f"addition on this return; an affiliated "
                     f"person adds it to their own ACB)")
    if "denied_contribution" in parts:
        notes.append(f"loss {denial_text(parts['denied_contribution'])} on an in-kind "
                     f"contribution to a registered plan DENIED for "
                     f"good (s.40(2)(g)(iv)): ACB shown reduced by "
                     f"it; no ACB addition anywhere")
    return notes


# The money figures build_schedule3 adds per row, each from
# schedule3_disposition's own (Decimals, added exactly: TJ-5056).
_S3_MONEY = ("proceeds", "outlays", "gain", "denied", "perm_denied", "denied_contrib",
             "deemed_acb")


def build_schedule3(entries: List[Dict[str, Any]],
                    year: Optional[int] = None,
                    date_key: str = "date_settle") -> Dict[str, Any]:
    """Per-property rows grouped by Schedule 3 line. Every row FOOTS:
    PROCEEDS − ACB − OUTLAYS = GAIN (the allowed gain), so a denied
    superficial loss shows as an ACB reduced by the denial — the denied
    amount is what gets added to the replacement property's ACB.
    `date_key`: the date the gains files were scoped on (date_settle,
    or date under tax_date = "trade"); on the 2024 form it also picks
    the Period 1 / Period 2 line codes (A2-0166), so a symbol sold in
    both periods is two rows. Every money figure is added exactly
    (Decimal) before its cent cut: a row's sales, a line's rows, the
    totals (TJ-5056: gains of 0.1, 0.7 and 0.005 added as floats made
    0.8049999..., a row of 0.80 where 0.805 is 0.81)."""
    if year is None:
        year = _infer_year(entries)
    recs: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for e in entries:
        d = schedule3_disposition(e, year, date_key)
        rec = recs.setdefault((d["line_key"], d["symbol"]), {
            "symbol": d["symbol"], "units": 0.0, "acq_year": None,
            **{k: Decimal(0) for k in _S3_MONEY},
            "short": False,
            "classes": set(), "n": 0, "grant_units": 0.0,
            "short_close_units": 0.0, "positions": [],
        })
        if d["position"]:
            rec["positions"].append(d["position"])
        rec["classes"].add(d["property"])
        rec["n"] += 1
        if d["short"]:
            rec["short"] = True
        # Each cell is the disposition's own contribution (0.0 where its
        # branch adds nothing: a sum that starts at 0.0 is never -0.0, so
        # adding 0.0 leaves it as it was); the money exactly (TJ-5056).
        for k in ("grant_units", "short_close_units", "units"):
            rec[k] += d[k]
        for k in _S3_MONEY:
            rec[k] += d[k]
        acq = d["acquired"]
        if acq:
            y = acq[:4]
            if rec["acq_year"] is None or y < rec["acq_year"]:
                rec["acq_year"] = y

    rows: List[Dict[str, Any]] = []
    for (lkey, symbol) in sorted(recs, key=lambda k: (
            _LINE_ORDER.index(k[0]), k[1])):
        r = recs[(lkey, symbol)]
        r["units"] += max(0.0, r["grant_units"] - r["short_close_units"])
        spec = schedule3_line(lkey, year, 2)
        notes = _denial_notes(r)
        if "futures" in r["classes"]:
            notes.append("futures / option on futures — reported with "
                         "the other properties (options, T4037)"
                         + ("; futures: settled P/L (gain as proceeds, "
                            "loss as ACB), not the notional"
                            if is_plain_future(symbol) else ""))
        if r["short"]:
            notes.append("includes short position(s) — PROCEEDS is the "
                         "short sale or write, ACB the cover")
        # The user's ALLOWLOSS position (CA-SL-18): the loss is claimed
        # although the rule would deny it — the row never showed it
        # (pre-release review M7).
        _positions = _merge_positions(r["positions"], "canada")
        notes += [fp["note"] for fp in _positions]
        proceeds, acb, outlays, gain = _foot_cells(
            r["proceeds"], r["outlays"], r["gain"], r["deemed_acb"])
        notes += [n for n in (_unfooted(proceeds, acb, outlays, gain),) if n]
        pclass = sorted(r["classes"])[0] if len(r["classes"]) == 1 \
            else "mixed"
        rows.append({
            "symbol": symbol,
            "line": spec["line"], "line_key": spec["key"],
            "proceeds_line": spec["proceeds_code"],
            "gain_line": spec["gain_code"],
            "property": pclass,
            # Full precision (a crypto unit count is not money): 4 dp
            # showed a 0.00003 BTC sale as 0 units (S032-21).
            "units": M.units(r["units"], 8),
            "acq_year": r["acq_year"] or "",
            "proceeds": proceeds,
            # The footing ACB: proceeds − outlays − allowed gain. For a
            # plain sale this IS the ACB; a superficial-loss row shows
            # it reduced by the denied amount.
            "acb": acb,
            "outlays": outlays,
            "gain": gain,
            "denied": _cents(r["denied"]),
            "denied_contribution": _cents(r["denied_contrib"]),
            "dispositions": r["n"],
            "notes": "; ".join(notes),
            **({"filing_positions": _positions} if _positions else {}),
        })

    lines: List[Dict[str, Any]] = []
    totals: Dict[str, float] = {}
    for lkey in _LINE_ORDER:
        lrows = [r for r in rows if r["line_key"] == lkey]
        if not lrows:
            continue
        spec = schedule3_line(lkey, year, 2)
        agg = {k: _cents(M.exact_sum(r[k] for r in lrows))
               for k in ("proceeds", "acb", "outlays", "gain", "denied",
                         "denied_contribution")}
        lines.append({**spec, "title": line_title(spec), **agg,
                      "dispositions": sum(r["dispositions"] for r in lrows),
                      "rows": len(lrows)})
        totals[f"proceeds_{spec['proceeds_code']}"] = agg["proceeds"]
        totals[f"gain_{spec['gain_code']}"] = agg["gain"]
    # Line 4's pair is always present (0.00 when nothing was sold), so a
    # consumer keyed on 13199/13200 never KeyErrors.
    totals.setdefault("proceeds_13199", 0.0)
    totals.setdefault("gain_13200", 0.0)
    totals["proceeds_all"] = _cents(M.exact_sum(r["proceeds"] for r in rows))
    totals["gain_all"] = _cents(M.exact_sum(r["gain"] for r in rows))
    # The same rows' gain summed BEFORE the per-row rounding, exactly (a
    # float sum's binary tail, TJ-4930): what the engine (and the .sum)
    # totals. The rows must add up to the line, so the form rounds per row;
    # a checker comparing with the engine uses this, not a growing tolerance
    # (R1-210: 100 rows of 100.004 export 10,000.00 against 10,000.40).  # pii-ok
    return {"form": "schedule3", "year": year, "rows": rows,
            "lines": lines, "totals": totals,
            **{f"{k}_unrounded": float(v)
               for k, v in unrounded_totals(entries, "schedule3").items()}}
