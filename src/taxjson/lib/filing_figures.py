"""The filing figures: what a return's capital-gains entry asks for, from
the year-scoped gains files (TJ-5646).

`load_dispositions` reads a gains file's in-year dispositions; `filing_lines`
and `filing_totals` are Schedule 3's line and column totals (Canada), and
`schedule3_return` its lines with the RETURN row that adds them, TOTAL COST
and DENIED (INFO) in each (what `tjs gains-cra` totals too, TJ-5911);
`filing_parts_8949` Form 8949's part totals and `filing_6781` the §1256
contracts kept off it (US). `return_figures` is the one computation of `tjs
sum`'s FOR THE RETURN block and its RETURN row, which `tjs estimate` taxes,
`tjs gains-base` shows and close-year's lock records (`lock_return_row`):
taxable accounts only, on taxjson-form-export's convention (it renders the
same rows), so the two can never disagree.
A taxable account's dispositions it cannot leave out raise
`DispositionsRefused`; the command says why and stops.
"""
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from taxjson.lib.futures import section_1256_kind
from taxjson.lib.json_input import gains_row_kind
from taxjson.lib.tax_forms import build_8949, build_schedule3, load_json, mark_crypto
from taxjson.model import money as M
from taxjson.model.result import GainRow
from taxjson.project.accounts import account_of


class DispositionsRefused(Exception):
    """A taxable account's dispositions the FOR THE RETURN figures cannot
    leave out: its gains file cannot be read (`unreadable`: the reader's
    OSError or ValueError; the command exits 2), or Form 8949 refuses one of
    its rows (the form's SystemExit; exit 1). `account`, `path` and `error`
    say which."""

    def __init__(self, account: str, path: Path, error: BaseException, *,
                 unreadable: bool) -> None:
        super().__init__(f"{account}: {error}")
        self.account = account
        self.path = path
        self.error = error
        self.unreadable = unreadable


def load_dispositions(paths: List[Path], year: Optional[int],
                      date_key: str) -> Tuple[List[Dict[str, Any]], int]:
    """Disposition entries (sells) from gains files; income rows and
    tainted rows are excluded. Returns (entries, tainted_skipped) —
    tainted_skipped counts the in-year manual_reporting_required rows
    too (taxjson-form-export `load_manual_rows` gives the rows themselves)."""
    entries: List[Dict[str, Any]] = []
    tainted_skipped = 0
    ystr = str(year) if year else None
    for p in paths:
        # load_json holds every row to the gains-row contract (lib/
        # json_input.check_gains_rows): a disposition missing its gain
        # or units is refused there, never skipped here (issue #17).
        data = load_json(p)
        for e in data.get("transactions", []):
            kind = gains_row_kind(e)
            if kind == "income":
                continue
            date = e.get(date_key) or e.get("date") or ""
            if ystr and not date.startswith(ystr):
                continue
            if kind == "manual":
                tainted_skipped += 1
                continue
            entries.append(e)
        for e in data.get("manual_reporting_required") or []:
            date = e.get(date_key) or e.get("date") or ""
            if ystr and not str(date).startswith(ystr):
                continue
            tainted_skipped += 1
    return entries, tainted_skipped


def filing_lines(entries: List[Dict[str, Any]],
                 year: Optional[int] = None,
                 date_key: str = "date_settle") -> List[Dict[str, Any]]:
    """One dict per Schedule 3 line that has dispositions: the line
    number / codes / label plus PROCEEDS, ACB, OUTLAYS, GAIN, DENIED and
    the disposition count — the rows of `tjs sum`'s FOR THE RETURN
    block, identical to form-export's line totals by construction."""
    return build_schedule3(entries, year, date_key)["lines"]


def filing_totals(entries: List[Dict[str, Any]],
                  year: Optional[int] = None,
                  date_key: str = "date_settle") -> Dict[str, float]:
    """The amounts a return's capital-gains entry asks for, summed over
    `entries` (all Schedule 3 lines) on the Schedule 3 convention (a
    short sale's proceeds as PROCEEDS and its cover as ACB, sell-side
    commissions split out as outlays, a rebate kept netted), with
    the ACB chosen so that PROCEEDS − ACB − OUTLAYS equals the ALLOWED
    gain: a denied superficial loss REDUCES the ACB shown here (the
    denied amount is added to the replacement property's ACB instead).
    `denied` reports how much that is."""
    rep = build_schedule3(entries, year, date_key)
    # Each column is the sum of its row cells, as the line totals are:
    # re-deriving ACB as a residual of the sums was a second residual
    # site that showed ACB -0.01 for a zero-ACB sale (A2-1107). Added
    # exactly, as Schedule 3 adds (TJ-5056).
    agg = {k: money_cell(M.exact_sum(r[k] for r in rep["rows"]))
           for k in ("proceeds", "acb", "outlays", "gain", "denied",
                     "denied_contribution")}
    return {"proceeds": agg["proceeds"],
            "acb": agg["acb"],
            "outlays": agg["outlays"], "gain": agg["gain"],
            "denied": agg["denied"],
            # An in-kind contribution's loss, nil by s.40(2)(g)(iv) — not
            # in `denied` (CA-INKIND-03).
            "denied_contribution": agg["denied_contribution"],
            "dispositions": len(entries)}


# Schedule 3's columns the RETURN row adds line by line (Canada).
_SCHEDULE3_CELLS = ("proceeds", "acb", "outlays", "gain", "denied")
# Form 8949's columns an account's row and the RETURN row add (US).
_FORM_8949_CELLS = ("proceeds", "cost", "adjustment", "gain")


def money_cell(total: Any) -> float:
    """A money cell of the FOR THE RETURN rows (an account's, the RETURN
    row's) added from its parts: `total`, their sum, cut once to the cent, as
    a float, never a negative zero, the one form of every cell of the rows
    (Form 8949's part totals too: lib/tax_forms `build_8949`). The cells
    summed where they are added gave the int `0` for a sum of nothing (no
    sale) and `-0.0` for a float sum a hair below zero, beside the other
    cells' `0.0`; the value is the same (TJ-5932). A Decimal (an exact
    sum) is cut as it is (`json_money`), never a float of it (TJ-5056)."""
    if isinstance(total, Decimal):
        return M.json_money(total, 2)
    return M.shown(total, 2) + 0.0


def schedule3_return(entries: List[Dict[str, Any]], year: Optional[int] = None,
                     date_key: str = "date_settle"
                     ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Canada's FOR THE RETURN lines and RETURN row, the one computation `tjs
    sum`'s block (`return_figures`) and `tjs gains-cra`'s Schedule 3 totals
    (lib/gains_cra `report`) read (TJ-5911): Schedule 3's lines
    (`filing_lines`) and the row, each column the lines' cells added and cut
    once to the cent (a float, never a negative zero). Each line and the row
    has TOTAL COST, `total_cost`: COST(ACB) + OUTLAYS added from the cells as
    shown (each already at the cent), so PROCEEDS − TOTAL COST = GAIN, never
    recomputed from the unrounded figures; and DENIED (INFO), `denied_all`,
    every kind of denied loss (TJ-5341): a line's `denied` and
    `denied_contribution` added, the row's the lines' figures added, as its
    other columns are (so it can be a cent from the row's `denied` + the
    gains files' contributions total)."""
    lines = filing_lines(entries, year, date_key)
    total: Dict[str, Any] = {k: money_cell(M.exact_sum(r[k] for r in lines))
                             for k in _SCHEDULE3_CELLS}
    for r in lines + [total]:
        r["total_cost"] = M.json_money(M.of(r["acb"]) + M.of(r["outlays"]), 2)
    for r in lines:
        r["denied_all"] = denied_all(r)
    total["denied_all"] = M.json_money(M.exact_sum(r["denied_all"] for r in lines), 2)
    return lines, total


def denied_all(r: Dict[str, Any]) -> float:
    """DENIED (INFO), `denied_all`, of a Schedule 3 line or an account's
    filing totals: its superficial losses denied (`denied`) and its in-kind
    contributions' (`denied_contribution`) added (TJ-5341)."""
    return M.json_money(M.of(r["denied"]) + M.of(r.get("denied_contribution") or 0), 2)


def filing_parts_8949(entries: List[Dict[str, Any]],
                      year: Optional[int] = None) -> List[Dict[str, Any]]:
    """Form 8949's own totals per part and checkbox group — (d)
    proceeds, (e) cost, (g) adjustment, (h) gain — for `tjs sum`'s
    US FOR THE RETURN block, so it shows exactly what the 8949 export
    carries to Schedule D. From 2025 the digital-asset boxes (G/H/I,
    J/K/L) are rows of their own (A2-0482)."""
    rep = build_8949(entries, year)
    has_da = any(g["digital_asset"] for g in rep["groups"])
    names = {"I": ("Part I — short-term", "Schedule D Part I"),
             "II": ("Part II — long-term", "Schedule D Part II")}
    out = []
    for g in rep["groups"]:
        label, sched_d = names[g["part"]]
        if has_da:
            label += (" digital assets" if g["digital_asset"] else "") \
                + f" (box {g['boxes']})"
        t = g["totals"]
        out.append({"part": g["part"], "boxes": g["boxes"],
                    "digital_asset": g["digital_asset"],
                    "label": label, "schedule_d": sched_d,
                    "proceeds": t["proceeds"], "cost": t["cost"],
                    "adjustment": t["adjustment"], "gain": t["gain"],
                    "dispositions": g["rows"]})
    return out


def filing_6781(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The §1256 contracts `build_8949` keeps off Form 8949 (tax-logic
    US-FUT-02 / US-OPT-04): {"dispositions": n, "gain": net P/L} for
    `tjs sum`'s US FOR THE RETURN note (A2-0324)."""
    return dict(build_8949(entries)["section_1256_totals"])


def denied_info(filing_rows: List[Dict[str, Any]], line_rows: List[Dict[str, Any]],
                total: Dict[str, Any], views: List[Any]) -> float:
    """Canada's DENIED (INFO), `denied_all` (TJ-5341): each account adds its
    `denied` and `denied_contribution` cents (`denied_all`), as each
    Schedule 3 line does; the RETURN row (`total`) is the lines' figures
    added (`schedule3_return`), as its other columns are, so it can be a cent
    from `denied` + `denied_contribution` (the gains files' contributions
    total cut to the cent). Returns the RETURN row's gap from the gains
    files' unrounded total of every kind (each sale's `disallowed_amount` and
    `denied_contribution`), the rounding note's figure (TJ-5450); 0.0 with
    no line."""
    for r in filing_rows:
        r["denied_all"] = denied_all(r)
    unrounded = M.json_money(M.exact_sum(x for v in views
                                         for x in (v.disallowed_amount, v.denied_contribution)), 2)
    return M.shown(total["denied_all"] - unrounded, 2) if line_rows else 0.0


def return_figures(files: Dict[str, Path], accts: Any, taxable_accounts: Any,
                   est: Dict[str, float], want_estimate: bool, *, year: Any,
                   country: str, tax_date: str) -> Tuple[Any, ...]:
    """`tjs sum`'s FOR THE RETURN figures: the filing year, the country,
    the date basis, each taxable account's filing totals, the form
    lines (Canada: Schedule 3; US: Form 8949's parts, the section 1256
    contracts apart), the RETURN totals with the permanent denials,
    and the rounding gaps against the engine's unrounded totals.
    `year` is the filing year, `country` the project's canonical one and
    `tax_date` its date basis (`trade` or `settle`), as the command
    resolved them. Canada with the estimate: `est["realized"]` is the
    RETURN row's gain. A taxable account's dispositions that cannot be
    read, or that Form 8949 refuses, raise `DispositionsRefused`."""
    # What the return's capital-gains entry asks for: taxable accounts
    # only, on form-export's convention, so these can never disagree with
    # the export. Canada: one row per Schedule 3 line (shares 13199/13200,
    # options & other properties 15199/15300, crypto-assets 15200/15301).
    # USA: Form 8949's own part totals — (d) proceeds, (e) cost, (g)
    # adjustment, (h) gain.
    _fyear = year
    _is_us = country in ("us", "usa")
    # The date the gains files were scoped on — an explicit tax_date
    # that differs from the country default dropped a year-end sale
    # from FOR THE RETURN (R1-200).
    _date_key = ("date" if tax_date == "trade"
                 else "date_settle")
    filing_rows: List[Dict[str, Any]] = []
    _filing_ents: List[Dict[str, Any]] = []
    for acct, p in files.items():
        if acct not in taxable_accounts:
            continue
        try:
            _ents, _ = load_dispositions([p], _fyear, _date_key)
        except (OSError, ValueError) as e:
            # Named once, exit 2 (backlog TJ-0641).
            raise DispositionsRefused(acct, p, e, unreadable=True) from e
        if account_of(accts, acct).crypto:
            _ents = mark_crypto(_ents)
        _filing_ents += _ents
        if _is_us:
            try:
                _parts = filing_parts_8949(_ents, _fyear)
            except SystemExit as e:
                # Dropping the account (and, below, every account's
                # Part I/II lines) printed RETURN 0.00 next to a nonzero
                # realized total with rc 0, where form-export fails and
                # the Canada branch dies (A2-1120).
                raise DispositionsRefused(acct, p, e, unreadable=False) from e
            filing_rows.append({"account": acct, **{
                k: money_cell(sum(x[k] for x in _parts)) for k in _FORM_8949_CELLS},
                "dispositions": len(_ents)})
        else:
            filing_rows.append({"account": acct,
                                **filing_totals(_ents, _fyear,
                                                _date_key)})
    filing_line_rows: List[Dict[str, Any]] = []
    _filing_6781: Optional[Dict[str, Any]] = None
    if _is_us:
        # The rows each account's build above took (a row Form 8949 refuses
        # raised DispositionsRefused there): a stop here is no RETURN row,
        # never one of 0.00, so it is not caught. The lock reads this
        # total, and records None for a row it cannot make
        # (cli/carry_ledger `_return_row_totals`; the review of TJ-5910).
        filing_line_rows = filing_parts_8949(_filing_ents, _fyear)
        # §1256 contracts stay off Form 8949 (Form 6781 by hand,
        # US-FUT-02 / US-OPT-04; A2-0324): shown beside the block.
        _filing_6781 = filing_6781(_filing_ents)
        filing_total = {k: money_cell(sum(r[k] for r in filing_line_rows))
                        for k in _FORM_8949_CELLS}
    else:
        # Schedule 3's lines and the RETURN row, TOTAL COST and DENIED (INFO)
        # in each: the one computation gains-cra's totals are too (TJ-5911).
        filing_line_rows, filing_total = schedule3_return(_filing_ents, _fyear, _date_key)
    # The part of the denial that no replacement's basis/ACB ever
    # recovers: Canada, a registered-account (or affiliated)
    # acquisition (s.40(2)(g)(i)); USA, a repurchase in an IRA (US-
    # WASH-11). The footer said every denied amount moves to the
    # replacement (S043-02, S048-04; the US twin A2-0647).
    _views_8949 = [GainRow(e) for e in _filing_ents
                   if not (_is_us and section_1256_kind(str(e.get("symbol") or "")))]
    # Each total of the gains files' figures added exactly and cut from
    # that Decimal, never a float of it, as Schedule 3's are (TJ-5056).
    filing_total["permanently_denied"] = money_cell(M.exact_sum(
        v.permanently_disallowed for v in _views_8949))
    if not _is_us:
        # An in-kind contribution's loss, nil by s.40(2)(g)(iv) — its own
        # figure, never in `denied` (CA-INKIND-03); DENIED (INFO),
        # `denied_all` below, adds it.
        filing_total["denied_contribution"] = money_cell(M.exact_sum(
            v.denied_contribution for v in _views_8949))
    if _filing_6781 is not None:
        filing_total["section_1256_gain"] = _filing_6781["gain"]
    if not _is_us:
        # Each account's TOTAL COST, as `schedule3_return` gives each line's
        # and the RETURN row's (COST(ACB) + OUTLAYS from the cells as shown),
        # and its DENIED (INFO), `denied_all`, every kind of denied loss, as
        # gains-cra and gains-base show it; `denied` keeps the superficial
        # losses.
        for _r in filing_rows:
            _r["total_cost"] = M.json_money(M.of(_r["acb"]) + M.of(_r["outlays"]), 2)
        _gap_all = denied_info(filing_rows, filing_line_rows, filing_total, _views_8949)
    # The RETURN row sums the per-row cents, as filed; the gains files,
    # wash-sales and audit total the unrounded engine values — a few
    # cents apart on a large year (R1-166). Shown, not hidden. (US: the
    # §1256 contracts are not on the RETURN row, so not in this either.)
    _engine_gain = M.json_money(M.exact_sum(v.gain for v in _views_8949), 2)
    _round_gap = (M.shown(filing_total.get("gain", 0.0) - _engine_gain, 2)
                  if filing_line_rows else 0.0)
    if want_estimate and not _is_us and filing_line_rows:
        # Canada: the estimate taxes the gain the user files — the
        # RETURN row's per-row cents — not the unrounded engine total
        # summed from the account tables, a cent or so off the RETURN
        # row it printed under.
        est["realized"] = filing_total["gain"]
    # The DENIED column (US: the code-W adjustment) has the same per-row
    # rounding gap; R1-166's headline mismatch was a denied total, and
    # form-export already names it (A2-0912).
    _denied_key = "adjustment" if _is_us else "denied"
    _engine_denied = M.json_money(M.exact_sum(
        d for d in (M.of(v.disallowed_amount or 0) for v in _views_8949)
        # Form 8949 adds back only a positive disallowance (code W).
        if not _is_us or d > 0),
        2)
    # Canada's note compares DENIED (INFO), every kind (`denied_info`,
    # TJ-5450); `engine_denied_unrounded` stays the superficial losses'.
    _denied_gap = (0.0 if not filing_line_rows else _gap_all if not _is_us
                   else M.shown(filing_total.get(_denied_key, 0.0) - _engine_denied, 2))
    _denied_label = "adjustment (g)" if _is_us else "denied"
    return (_fyear, _is_us, _date_key, filing_rows, filing_line_rows, _filing_6781,
            filing_total, _engine_gain, _round_gap, _engine_denied, _denied_gap, _denied_label)


def lock_return_row(filing_total: Dict[str, Any], is_us: bool) -> Dict[str, float]:
    """The RETURN row as close-year's lock records it (`return_row`), read
    off `return_figures`' totals (`filing_total`), never summed again from
    the lines (TJ-5910): `realized`, the gain the return files (Canada:
    Schedule 3's GAIN; US: Form 8949's (h) plus the §1256 contracts'
    Form 6781 net, `section_1256_gain`, the two figures `tjs sum` shows),
    and `disallowed`, its denied column (Canada: DENIED; US: (g))."""
    gain = M.of(filing_total.get("gain", 0.0)) + M.of(filing_total.get("section_1256_gain", 0.0))
    denied = M.of(filing_total.get("adjustment" if is_us else "denied", 0.0))
    return {"realized": M.shown(gain, 2) + 0.0, "disallowed": M.shown(denied, 2) + 0.0}
