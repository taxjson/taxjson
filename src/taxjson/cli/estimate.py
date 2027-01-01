"""`tjs sum` and `tjs estimate`."""
import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from taxjson.project.accounts import account_of, accounts_of
from taxjson.project.settings import Settings, settings_of
from taxjson.lib import project_layout as _PL
from taxjson.model import money as M
from taxjson.lib.filing_figures import DispositionsRefused, return_figures
from taxjson.lib.in_kind import in_kind_unbooked
from taxjson.lib.out import Doc
from taxjson.lib.report_fmt import fmt_money, fmt_qty

from taxjson.cli.books_checks import (
    _refuse_books_older_than_inputs, _refuse_cash_older_than_inputs,
    _refuse_other_country_books, _brief, _warn_artifact_year, _warn_run_state,
    note_books,
)
from taxjson.cli.carry_ledger import (
    _carry_back, CarryBack, _claims_back, _lock_gap, _stale_opening, _typed_opening,
    LedgerUnavailable,
)
from taxjson.cli.common import (
    ChildMessage, _basis_label, _box18_split, _rerun_hint, _accounts, _base_currency,
    _gains_files_of, _unanswered_covers, _uncovered_sales, _work_read_why,
    _OTHER_LOSSES_HELP, _add_deduction_flags, _view_income_rules,
)
from taxjson.cli.estimate_amt import _ca_amt_lines
from taxjson.cli.other_readings import (
    _assignment_reading_check, _call_series_check, _other_reading_check, _split_check,
)
from taxjson.cli.estimate_inputs import (
    _own_filed_lock,
    _box18_into_estimate, _carry_inputs, _estimate_deductions,
    _estimate_inputs, _estimate_lt_losses, _section_1256_of_docs,
)
from taxjson.cli.summaries import (
    _fold_estimate_income, _instalment_config, _instalments_doc, _issuer_facts,
    _tax_estimate_result, _withholding_of_year,
)
from taxjson.pipeline import run_state
from taxjson.pipeline.config import _country, _no_project_message, load_config, load_settings
from taxjson.pipeline.diagnostics import _count_noun
from taxjson.pipeline.dispatch import Captured
from taxjson.pipeline.messages import (
    _cmd_prog, _current_cmd, _details, _die, _die_input,
)
from taxjson.pipeline.run import (
    _fx_cash_doc, _fx_cash_ledger_choice, _fx_cash_v2_doc,
)
from taxjson.pipeline.sanity import _print_report_table
from taxjson.lib.json_contract import said_by
from taxjson.lib.json_out import json_out
from taxjson.pipeline.stages import (
    _read_work_doc, _tax_date_basis,
)


def in_kind_fix_line(m: Dict[str, Any], currency: str,
                     inputs: str = "inputs") -> str:
    """What values an unbooked move (a work/in_kind.json move dict), as
    the run's offline refusal says it: the .tt INKIND line, its quantity
    signed as the taxable account's leg (`inputs`: the exports folder
    as shown)."""
    leg = m.get("taxable_leg") or []
    try:
        q = float(leg[3]) if len(leg) == 4 else float(m.get("quantity"))
    except (TypeError, ValueError):
        q = 0.0
    a, b = m.get("taxable") or "?", m.get("registered") or "?"
    kind = str(m.get("kind") or "move")
    pair = f"{a} → {b}" if kind == "contribution" else f"{b} → {a}"
    return (f"{kind} {pair}: {abs(q):g} {m.get('symbol', '?')} on "
            f"{m.get('date', '?')} — add to a .tt file in {inputs}/{a}/: "
            f"INKIND {m.get('date', '?')} {m.get('symbol', '?')} {q:g} "
            f"{m.get('currency') or currency} <price per share>")


def _section_1256_gain(files: Dict[str, Path], accounts, year,
                       settings: Settings) -> Tuple[float, float]:
    """US only: (the year's realized P/L of §1256 contracts — futures,
    futures options, broad-based index options, lib/futures.
    section_1256_kind — in the taxable accounts' gains files, the part
    of it the engine termed long-term). The estimate takes the P/L out
    of the term the engine gave it (a long-term part out of the
    long-term gains, the rest out of the short-term ones, where a gain
    with no term goes) and splits it as Form 6781 does, 40% short-term
    and 60% long-term (US-FUT-03; backlog TJ-0466, A2-1124)."""
    docs = []
    for acct in sorted(accounts):
        p = files.get(acct)
        if p is None:
            continue
        try:
            docs.append(_read_work_doc(p))
        except (OSError, ValueError):
            continue                # the account loop already refused it
    return _section_1256_of_docs(docs, year, settings)


def _report_aggregate_usable(gains: Any) -> bool:
    """Is a work/<acct>_report.json `gains` object the complete
    summarize_gains aggregate `sum` reads (its ticker_stats and
    total_fees objects)? A truncated or hand-edited one (`{}`) passed
    the fast path as "no gains" and put REALIZED 0.00 beside a nonzero
    FOR THE RETURN total in the same `sum --json` (2026-10-24 audit
    D07); `sum` recomputes from the gains file instead."""
    return (isinstance(gains, dict)
            and isinstance(gains.get("ticker_stats"), dict)
            and isinstance(gains.get("total_fees"), dict))


def _refuse_sum_books(root: Path, *, relayed: bool = False) -> None:
    """Exit 1 before `tjs sum` (and `tjs estimate`) prints anything from
    books a full `tjs run` did not build from the inputs as they are now,
    as close-year refuses them (cli/books_checks `_refuse_books_older_than_inputs`),
    and, where the FOR THE RETURN block's line 15300 reads the ledger v2,
    from its cash events missing or not the run's. Owner decision
    2026-11-18: refuse, as the filing commands do (backlog TJ-4347; before,
    a banner and the figures, the line-15300 estimate omitted). Without
    taxjson.toml the command says what it needs. A row dated after the last
    rate its source has published (kind `rates-not-published`) refuses
    nothing while the project's year still runs (lib/rates_window
    `year_running`): the banner says it, `books_state` keeps its kind, and
    the figures follow, exit 0 (the owner's decision of 2026-12-23,
    TJ-6213); once the year has ended it refuses, as the filing commands
    always do, and so does an estimate another command builds on
    (`relayed`: `tjs amt`, `tjs instalments`, `tjs close-year`'s
    carry-forwards, `_estimate_run`)."""
    if not _PL.has_config(root):
        return
    cfg = load_config(root)
    _refuse_other_country_books(root, cfg)     # (the more telling reason)
    st = settings_of(cfg)
    try:
        year: Optional[int] = int(st.year)
    except (TypeError, ValueError):
        year = None
    from taxjson.lib.rates_window import year_running
    _refuse_books_older_than_inputs(
        root, cfg, read_upto=year,
        advisory=() if relayed or not year_running(year) else ("rates-not-published",))
    try:
        v2 = _fx_cash_ledger_choice(st) == "v2"
    except SystemExit:
        v2 = False          # (the line says what is wrong with the choice)
    if v2 and _country(st) not in ("us", "usa"):
        _refuse_cash_older_than_inputs(root, cfg)


def _sum_inputs(args: argparse.Namespace, *, federal_only: bool = False) -> Tuple[Any, ...]:
    """`tjs sum`'s inputs, before any output: the accounts named (cli/
    common `_accounts`: None for every account, or the names of an
    ACCOUNT list, in order), their gains files (exit 2 when there are
    none, or none for the one name given; a listed account with none,
    exit 1; 1 with no taxjson.toml either: not a project), the
    estimate's inputs and the config, the province checked (not for
    `federal_only`, close-year's estimate: `_estimate_run`), the books
    refused when a full `tjs run` did not build them (TJ-4347), then
    the warnings about the flags, the artifacts' year and the run state,
    in that order (stderr)."""
    from taxjson.lib import out as _out
    root = Path(args.dir).resolve()
    cache = root / "work"
    names = _accounts(args, root)
    # Canonical per-account gains, wash-adjusted where the pipeline built
    # the cross-account pass — the same basis carryover/t1135/form-export
    # report, so this summary can't disagree with the filing commands.
    files = _gains_files_of(cache, names)
    if not files:
        if names:
            _die_input(f"no gains for account {names[0]!r} in work/",
                       "Run `tjs run` first, or check the account "
                       "name.")
        if not _PL.has_config(root):
            _die(*_no_project_message(root, _current_cmd()))
        _die_input("no gains files in work/", "Run `tjs run` first.")
    basis = _basis_label(root, files)

    # --other-income/--other-losses turn on the marginal tax estimate,
    # which needs the config (country/account types) and only counts
    # TAXABLE accounts' income.
    want_estimate = (getattr(args, "other_income", None) is not None
                     or getattr(args, "other_losses", None) is not None
                     or getattr(args, "deductions", None) is not None
                     or getattr(args, "carrying_charges", None) is not None
                     or getattr(args, "long_term_losses", None) is not None
                     or getattr(args, "estimate", False))
    _oi, _ol = _estimate_inputs(root, args)
    _ded, _cc = _estimate_deductions(root, args)
    _ltl = _estimate_lt_losses(root, args)
    _foreign_by_acct: Dict[str, float] = {}
    # Each security's foreign dividends too: the 15% limit on its
    # withholding is its own (backlog TJ-0638).
    _foreign_by_sec: Dict[str, Dict[str, float]] = {}
    cfg = load_config(root) if _PL.has_config(root) else {}
    _accts = accounts_of(cfg)
    _st = settings_of(cfg)
    _amt_in: Optional[Dict[int, float]] = None
    _carry_src: Dict[str, Any] = {}
    if want_estimate and cfg:
        _ol, _ltl, _amt_in, _carry_src = _carry_inputs(root, args, cfg,
                                                       _ol, _ltl)
        _carry_src["other_income_value"] = _oi
    taxable_accounts = {n for n, c in _accts.items()
                        if c.taxable}
    est = dict(realized=0.0, st=0.0, lt=0.0, div_ca=0.0,
               div_foreign=0.0, pil=0.0, staking=0.0)
    if want_estimate and not cfg:
        _die("the tax estimate needs taxjson.toml",
             "It reads the country and the account types from it.")
    _prog = f"tjs {_current_cmd() or 'sum'}"
    if want_estimate:
        # --other-income/--other-losses were checked by _estimate_inputs
        # above (one guard, A2-1123).
        if _country(_st) == "canada" and not federal_only:
            # Validate the province BEFORE printing anything: a missing
            # or unsupported one used to fail only after the whole sum
            # table had scrolled past (2026-09 CLI audit B20).
            from taxjson.lib import tax_estimate as _te
            _prov = (getattr(args, "province", None)
                     or str(_st.province or "")).strip()
            _te.apply_vintage(_st.year)
            if not _prov:
                _die("the canada estimate needs a province",
                     "Pass --province ON|BC|AB or set `province` under "
                     "[settings] in taxjson.toml.")
            if _prov.upper() not in _te.CA_PROVINCES:
                _die(f"unsupported province {_prov!r} for the estimate",
                     f"Supported: "
                     f"{', '.join(sorted(_te.CA_PROVINCES))}.")
    # The flags checked; before any output (TJ-4347).
    _refuse_sum_books(root, relayed=getattr(args, "relayed", False))
    if getattr(args, "province", None) and not want_estimate:
        _out.warn("--province is ignored without the tax estimate",
                  prog=_prog,
                  details=["Add --other-income or --other-losses, or use "
                           "`tjs estimate`."])
    _run_state: List[Any] = []
    if cfg:
        _warn_artifact_year(files, _st.year)
        _run_state = note_books(args, _warn_run_state(root, cfg))
    return (root, cache, names, files, basis, want_estimate, _oi, _ol, _ded, _cc, _ltl,
            _foreign_by_acct, _foreign_by_sec, cfg, _accts, _st, _amt_in, _carry_src,
            taxable_accounts, est, _prog, _run_state)


def _account_aggregate(acct: str, p: Path, root: Path, taxable_accounts: Any,
                       acct_types: Dict[str, str], year: Any,
                       _prog: str) -> Optional[Tuple[Dict[str, Any], Any, Any]]:
    """One account's gains aggregate for `tjs sum`: (the summarize_gains
    aggregate, the gains file's document when it was read, the year so
    far). The report twin (work/<acct>_report.json) when it is usable,
    on the gains file's basis and the file the last run wrote, else the
    gains file; None when that cannot be read and the account is neither
    taxable nor configured (warned; a taxable or configured one exits 2)."""
    from taxjson.lib.gain_summary import summarize_gains
    from taxjson.lib import out as _out
    from taxjson.lib.report_model import written_replaced
    res = None
    data = None
    report_p = p.with_name(f"{acct}_report.json")
    # A report that is not the file the last run wrote (copied over it,
    # restored) is no twin of the gains file: that is read (backlog TJ-6051).
    if (report_p.exists() and report_p.stat().st_mtime >= p.stat().st_mtime
            and not written_replaced(report_p)):
        # Freshness alone is not enough: after `run --account X` the
        # report is freshly rebuilt from PRE-wash gains (the wash
        # pass is skipped under --account) while resolve_gains_files
        # still returns the older _gains_wash.json — serving it
        # would print pre-wash aggregates under a "wash-adjusted"
        # banner. Require the recorded basis to match the resolved
        # file; reports without one (older projects) fall through to
        # reading the gains file itself.
        p_basis = ("wash-adjusted" if p.name.endswith("_gains_wash.json")
                   else "pre-wash")
        try:
            rep = _read_work_doc(report_p)
            if (rep.get("schema_version") == 1 and "gains" in rep
                    and rep.get("basis") == p_basis
                    and _report_aggregate_usable(rep.get("gains"))):
                res = rep["gains"]
                year = year or rep.get("year")
            elif (rep.get("schema_version") == 1 and "gains" in rep
                    and rep.get("basis") == p_basis):
                # The twin is there but its aggregate is not the
                # one the run writes (damaged, truncated, edited):
                # served, it put REALIZED 0.00 beside the FOR THE
                # RETURN total computed from the gains file (D07).
                # The gains file is read instead, and said.
                _out.warn(f"{_out.relpath(report_p, root)} holds no "
                          f"usable gains aggregate — {acct}'s row is "
                          f"recomputed from {p.name}", prog=_prog,
                          details=["A full `tjs run` rewrites "
                                   "the report file."])
            elif (rep.get("basis") and rep.get("basis") != p_basis):
                # The account was rebuilt on a DIFFERENT basis than
                # the resolved gains file (run --account skips the
                # wash pass). We fall back to the older wash file
                # for label consistency — but say so, or the
                # staleness is invisible.
                _brief1 = _brief(sys.stderr)
                _out.note(f"{acct}: serving the previous {p_basis} "
                          f"numbers"
                          + (" — run a full `tjs run`" if _brief1
                             else ""),
                          prog=_prog,
                          details=[] if _brief1 else [
                              f"The latest per-account rebuild is "
                              f"{rep.get('basis')} only. Run a full "
                              f"`tjs run` to refresh the "
                              f"wash-adjusted aggregates."])
        except (OSError, ValueError):
            res = None
    if res is None:
        try:
            data = _read_work_doc(p)
        except (OSError, ValueError) as e:
            # The file named once, work/<file> (its absolute path
            # came second, in the reader's message), and exit 2: an
            # input that cannot be read, not the 1 of a finding
            # (docs/commands.md, Exit codes; backlog TJ-0641).
            _why = _work_read_why(p, e, root)
            if acct in taxable_accounts:
                # A taxable account's books left out of the filing
                # block, the estimate and instalments with rc 0
                # (R1-277, S004-09): refuse instead.
                _die_input(f"could not read {_why}", _rerun_hint(
                    _why, "A taxable account's gains cannot be left out of the totals."))
            if acct in acct_types:
                # A configured sheltered account dropped out of the
                # SHELTERED / ALL ACCOUNTS tables with rc 0 and a
                # stderr line, changing their totals (A2-1119).
                _die_input(f"could not read {_why}", _rerun_hint(
                    _why, f"Account {acct!r} ({acct_types[acct] or 'untyped'}) would be left "
                    f"out of the account tables and the ALL ACCOUNTS total."))
            _out.warn(f"could not read {_why}", prog=_prog)
            return None
        year = year or (data.get("summary") or {}).get("year")
        res = summarize_gains(data)
    return res, data, year


def _account_rows(files: Dict[str, Path], root: Path, cache: Path, cfg: Dict[str, Any],
                  _accts: Any, _st: Settings, taxable_accounts: Any, est: Dict[str, float],
                  _foreign_by_acct: Dict[str, float],
                  _foreign_by_sec: Dict[str, Dict[str, float]], want_estimate: bool,
                  _prog: str) -> Tuple[List[Dict[str, Any]], int, int, Any]:
    """`tjs sum`'s account rows, one per gains file (shown figures, each
    rounded once), the counts of sales with an unknown cost (in the
    totals, routed out of them) and the year; the estimate's income
    folded into `est` and the foreign-income maps as it goes, then the
    T5 box 18 gains and (US) the section 1256 gain."""
    acct_types = {n: str(c.type or "")
                  for n, c in _accts.items()}
    from taxjson.lib.gain_summary import add_box18
    acct_rows: List[Dict[str, Any]] = []
    tainted_included = 0
    tainted_routed = 0
    year = None
    got_all = []
    for acct, p in files.items():
        # Prefer the machine twin the pipeline wrote (work/<acct>_report.json)
        # when it is at least as fresh as the gains file — same aggregates,
        # no recompute. Falls back to summarize_gains for older projects.
        got = _account_aggregate(acct, p, root, taxable_accounts,
                                 acct_types, year, _prog)
        if got is not None:
            got_all.append((acct, p, got[0], got[1]))
            year = got[2]
    # T5 box 18 capital-gains dividends ([[capital_gains_dividends]],
    # tax-logic CA-INC-06): out of the dividends, into the gains — the
    # run's split for the CG-DIV column and the estimate (TJ-5651, TJ-5674).
    # (sum and estimate, build_sum's two commands, refuse stale books:
    # their BOOKS_STATE entries)
    _split = _box18_split(root, refuse=True)
    for acct, p, res, data in got_all:
        if data is not None and _split is not None:
            # A gains file read in place of the report: a row box 18 whole
            # counts at its part, as the report counts it (TJ-6106).
            res = add_box18(res, data, _split.of_account(acct))
        # The tickers' figures added exactly, each sum cut from its Decimal:
        # two tickers' 0.8 and 0.005 are 0.805, REALIZED 0.81 (floats made
        # 0.80: TJ-5056).
        _stats = [s for cur_map in res.get("ticker_stats", {}).values()
                  for s in cur_map.values()]
        cap, opt, div, pil = (M.exact_sum(s.get(k) or 0 for s in _stats)
                              for k in ("cap", "opt", "div", "pil"))
        if acct in taxable_accounts:
            _issuer = (_issuer_facts(cache, acct) if want_estimate
                       else {})
            _rows = None
            if _issuer.get("by_symbol"):
                # Each dividend by its own issuer's country (backlog
                # TJ-0726): the gains rows the aggregate summarizes.
                if data is None:
                    try:
                        data = _read_work_doc(p)
                    except (OSError, ValueError):
                        data = None
                _rows = ((data or {}).get("transactions") or []
                         if data is not None else None)
            _fold_estimate_income(
                res, acct, est, _foreign_by_acct,
                crypto=bool(account_of(_accts, acct).crypto),
                issuer=_issuer, rows=_rows,
                foreign_by_security=_foreign_by_sec)
        fees = sum(float(v) for v in (res.get("total_fees") or {}).values())
        tainted_included += int(res.get("tainted_count") or 0)
        tainted_routed += int(res.get("tainted_routed") or 0)
        # Every row foots as printed (S042-21): REALIZED is the engine's
        # gain rounded once (what the .sum and the checklist compare),
        # NON-OPT is rounded on its own, and OPTION is the cent
        # difference — rounding the three separately left rows whose
        # NON-OPT + OPTION missed REALIZED by a cent. TOTAL adds the
        # displayed REALIZED, DIVIDEND and PIL: a payment in lieu is
        # income like the .sum's GRAND TOTAL counts it (S042-22).
        _stock_r = M.json_money(cap, 2)
        _real_r = M.json_money(cap + opt, 2)
        _div_r, _pil_r = M.json_money(div, 2), M.json_money(pil, 2)
        acct_rows.append({"account": acct, "stock": _stock_r,
                          "option": M.shown(_real_r - _stock_r, 2) + 0.0,
                          "realized": _real_r,
                          "dividend": _div_r,
                          "pil": _pil_r, "fees": M.shown(fees, 2),
                          "total": M.shown(_real_r + _div_r + _pil_r, 2),
                          "type": acct_types.get(acct, "")})
        if account_of(_accts, acct).crypto:
            # Its DIVIDEND column is staking rewards (S023-11).
            acct_rows[-1]["dividend_is_staking"] = True
    if _split is not None:
        _cg_div_column(acct_rows, _split, year or _st.year)
    if want_estimate and cfg:
        _box18_into_estimate(root, est, set(files) & taxable_accounts,
                             year or _st.year,
                             _foreign_by_acct, _foreign_by_sec, split=_split)
        if _country(_st) in ("us", "usa"):
            est["s1256"], est["s1256_lt"] = _section_1256_gain(
                files, set(files) & taxable_accounts,
                year or _st.year,
                _st)
    return acct_rows, tainted_included, tainted_routed, year


def _cg_div_column(acct_rows: List[Dict[str, Any]], split: Any, year: Any) -> None:
    """Each account row's T5 box 18 capital-gains dividends of the year
    (`split`, lib/cg_dividends box18_split in the base currency) as its
    `capital_gains_dividends` (line 17400), out of its `dividend`: the two
    add to the broker's gross to the cent, and TOTAL is unchanged
    (tax-logic CA-INC-06, TJ-5651; a row box 18 whole is in that gross at
    its part, lib/gain_summary `add_box18`: TJ-6106). Every row gets it, 0
    for none."""
    by_acct: Dict[str, float] = {}
    for r in split.of_year(year):
        by_acct[r.account] = by_acct.get(r.account, 0.0) + r.box18
    for row in acct_rows:
        cg = M.shown(by_acct.get(row["account"], 0.0), 2) + 0.0
        row["dividend"] = M.shown(row["dividend"] - cg, 2) + 0.0
        row["capital_gains_dividends"] = cg


def _sum_keys(acct_rows: List[Dict[str, Any]]) -> Tuple[str, ...]:
    """The money keys of `tjs sum`'s account rows, in column order:
    `capital_gains_dividends` (CG-DIV) after DIVIDEND where the rows carry
    it (taxjson.toml names T5 box 18 capital-gains dividends)."""
    cg = any("capital_gains_dividends" in r for r in acct_rows)
    return (("stock", "option", "realized", "dividend")
            + (("capital_gains_dividends",) if cg else ()) + ("pil", "fees", "total"))


def _cg_div_shown(acct_rows: List[Dict[str, Any]]) -> bool:
    """`tjs sum`'s text shows the CG-DIV column: a row's T5 box 18
    capital-gains dividends are not 0 (--json carries the key whenever
    taxjson.toml names entries)."""
    return any(abs(r.get("capital_gains_dividends") or 0.0) >= 0.005 for r in acct_rows)


def _cg_div_taxable(acct_rows: List[Dict[str, Any]], taxable_accounts: Any) -> Optional[float]:
    """The taxable accounts' CG-DIV (T5 box 18, line 17400) as the account
    rows show it, None when the tables show no CG-DIV column."""
    if not _cg_div_shown(acct_rows):
        return None
    return M.shown(sum(r["capital_gains_dividends"] for r in acct_rows
                       if r["account"] in taxable_accounts), 2) + 0.0


def _sum_legend(cg: bool) -> str:
    """The legend over `tjs sum`'s account tables: what the columns add
    up to; with the CG-DIV column, what it is."""
    if not cg:
        return ("REALIZED = NON-OPT (shares, units, futures, crypto) + OPTION; "
                "TOTAL = REALIZED + DIVIDEND + PIL.")
    return ("REALIZED = NON-OPT (shares, units, futures, crypto) + OPTION; "
            "TOTAL = REALIZED + DIVIDEND + CG-DIV + PIL. CG-DIV: the T5 box 18 "
            "capital-gains dividends [[capital_gains_dividends]] names (line 17400, "
            "a capital gain), out of DIVIDEND: the two add to the broker's gross.")


def _refuse_unfiled(e: DispositionsRefused, root: Path) -> None:
    """Stop where the FOR THE RETURN figures (lib/filing_figures
    `return_figures`, `schedule3_return`) cannot leave a taxable account
    out: its gains file cannot be read (exit 2, the file named once from
    the project) or Form 8949 refuses one of its rows (exit 1). The fix is
    said once: a refusal of the row checks says to re-run `tjs run`
    already (`_rerun_hint`; the TJ-2967 / TJ-2968 rule, TJ-5912)."""
    why = (f"could not read dispositions from {_work_read_why(e.path, e.error, root)}"
           if e.unreadable else str(e.error))
    fix = _rerun_hint(why, "The FOR THE RETURN block cannot leave a taxable account out.")
    if e.unreadable:
        _die_input(f"{e.account}: {why}", fix)
    _die(f"{e.account}: {why}", fix)


def _fx_for_sum(root: Path, cache: Path, filing_rows: List[Dict[str, Any]], _is_us: bool,
                _full_msgs: bool, _acts: List[str], _prog: str) -> Optional[Dict[str, Any]]:
    """Canada: the FX-on-cash status `sum` shows beside line 15300
    (`_fx_cash_status`, its stderr held), None when the ledger refused;
    a refusal or a warning is an `! ` line in `_acts`, or with
    `_full_msgs` a warning on stderr."""
    from taxjson.lib import out as _out
    from taxjson.lib import assumed_withholding as _AW
    # FX on foreign cash (s.39(1.1)) is reported on line 15300 too
    # (T4037) but lives outside the engine's dispositions. The default
    # ledger (v1) is NOT RELIABLE and its figure is never shown as
    # reportable (CA-FX-07); the opt-in v2 says what it computed or why
    # it refused (_fx_cash_status).
    _fx_note: Optional[Dict[str, Any]] = None
    _fx_err = ""
    if filing_rows and not _is_us:
        import contextlib as _ctx
        import io as _io
        _fx_buf = _io.StringIO()
        try:
            with _ctx.redirect_stderr(_fx_buf):
                _fx_note = _fx_cash_status(root, cache)
            _fx_note = dict(_fx_note, line="15300")
        except SystemExit as e:
            # The ledger refused (an unreadable or missing native tx
            # file): say so instead of a silent pointer (S005-04).
            _fx_note, _fx_err = None, str(e.code or "")
        except _AW.WithholdingBasisError:
            raise           # another mark: the sum stops, exit 2 (TJ-5548)
        except Exception as e:                      # noqa: BLE001
            _fx_note, _fx_err = None, f"{type(e).__name__}: {e}"
        _fx_warn = [ln for ln in _fx_buf.getvalue().splitlines()
                    if "warning" in ln.lower()]
        if (_fx_err or _fx_warn) and not _full_msgs:
            _acts.append(_out.act(
                "FX-on-cash (line 15300) estimate "
                + ("omitted" if _fx_err else "built with warnings"),
                "tjs fx-cash"))
        elif _fx_err or _fx_warn:
            _out.warn("FX-on-cash (line 15300) estimate "
                      + ("omitted" if _fx_err else
                         "built with warnings"), prog=_prog,
                      details=([_fx_err] if _fx_err else
                               [ln.strip() for ln in _fx_warn]))
    return _fx_note


def _book_checks(files: Dict[str, Path], taxable_accounts: Any, tainted_included: int,
                 tainted_routed: int, _full_msgs: bool, _acts: List[str], _prog: str,
                 year: Any) -> Tuple[List[str], List[str], List[str], List[str], List[str],
                                     List[str]]:
    """`tjs sum`'s checks of the books: the engine's conservation lines,
    an assignment's premium in no gain, dividend compensation still
    inside its 45 days, and the sales with an unknown cost; each an `! `
    line in `_acts`, or with `_full_msgs` a warning on stderr. Returns
    the first three's lines and the three kinds of advisories (the JSON's
    readiness)."""
    from taxjson.lib import out as _out
    # The engine's conservation check (a cost or quantity the books lost
    # track of) reached only each account's .sum DIAGNOSTICS: said here
    # too, and carried in --json's readiness (2026-10 critique).
    from taxjson.lib import readiness as _RD
    _conservation = _RD.conservation_lines(files.values(), taxable_accounts, year)
    # A US row the engine did not apply that moves no filing figure (TJ-6125).
    _unapplied = _RD.unapplied_advisories(files.values(), taxable_accounts)
    _una = _count_noun(len(_unapplied), "basis adjustment") + " not applied, in no filed figure"
    if _unapplied and not _full_msgs:
        _acts.append(_out.act(_una, "tjs sum --details"))
    elif _unapplied:
        _out.warn(_una, prog=_prog, details=_unapplied)
    # A Canadian sheltered account's basis left on an empty pool: in no
    # filed figure, as the US's row above (TJ-6239).
    _stranded = _RD.stranded_advisories(files.values(), taxable_accounts)
    _str = (_count_noun(len(_stranded), "basis", "bases")
            + " left on an EMPTY pool in a sheltered account, in no filed figure")
    if _stranded and not _full_msgs:
        _acts.append(_out.act(_str, "tjs sum --details"))
    elif _stranded:
        _out.warn(_str, prog=_prog, details=_stranded)
    # A Canadian cost row whose purchase is missing, in no filed figure of
    # the year (TJ-6541).
    _cost_rows = _RD.cost_row_advisories(files.values(), taxable_accounts, year)
    _may = [ln for ln in _cost_rows if _RD.COST_ROW_MAY_MOVE in ln]
    for _rows, _end in ((_may, f" may move {year} figures"),
                        ([ln for ln in _cost_rows if ln not in _may],
                         f", in no filed {year} figure")):
        _cst = (_count_noun(len(_rows), "return of capital or cost change",
                            "returns of capital or cost changes")
                + f" with no holding{_end}")
        if _rows and not _full_msgs:
            _acts.append(_out.act(_cst, "tjs sum --details"))
        elif _rows:
            _out.warn(_cst, prog=_prog, details=_rows)
    if _conservation and not _full_msgs:
        _acts.append(_out.act(
            f"{_count_noun(len(_conservation), 'conservation problem')} in "
            f"the books: a cost or quantity the totals do not account for",
            _RD.conservation_command(_conservation)))
    elif _conservation:
        _out.warn(f"{_count_noun(len(_conservation), 'conservation problem')}"
                  f" in the books: a cost or quantity the totals do not "
                  f"account for", prog=_prog, details=_conservation)
    # An assignment's premium no stock leg took is in no gain of a
    # taxable account: the filing totals leave it out (backlog TJ-0824).
    _unconsumed = _RD.unconsumed_premium_lines(
        p for a, p in files.items() if a in taxable_accounts)
    _unc_head = ("option-assignment premium in no gain: an assignment's "
                 "stock leg is not in the books")
    if _unconsumed and not _full_msgs:
        _acts.append(_out.act(_unc_head, "tjs audit"))
    elif _unconsumed:
        _out.warn(_unc_head, prog=_prog, details=_unconsumed)
    # Dividend compensation on a short still inside its 45 days: the
    # year's income moves if it is covered in time (backlog TJ-1065).
    _unsettled_comp = _RD.unsettled_compensation_lines(
        p for a, p in files.items() if a in taxable_accounts)
    _usc_head = (f"{_count_noun(len(_unsettled_comp), 'dividend compensation payment')}"
                 f" on a short still inside its 45 days: not settled")
    if _unsettled_comp and not _full_msgs:
        _acts.append(_out.act(_usc_head, "tjs sum --details"))
    elif _unsettled_comp:
        _out.warn(_usc_head, prog=_prog, details=_unsettled_comp)
    if tainted_included and not _full_msgs:
        _acts.append(_out.act(
            f"totals include {_count_noun(tainted_included, 'sale')} with an "
            f"unknown cost; the filing totals leave them out",
            "tjs form-export"))
    elif tainted_included:
        # In-line tainted rows (raw engine output): counted in totals.
        _out.warn(f"totals include {tainted_included} disposition(s) "
                  f"with an unknown cost (no purchase in your files)",
                  prog=_prog,
                  details=["form-export and carryover exclude them, so "
                           "the filing totals will differ."])
    if tainted_routed and not _full_msgs:
        _acts.append(_out.act(
            f"{_count_noun(tainted_routed, 'sale')} with an unknown cost NOT "
            f"in these totals: report them by hand", "tjs form-export"))
    elif tainted_routed:
        # Pipeline files: tainted rows were STRIPPED to the
        # manual_reporting_required section — totals exclude them, and
        # without this line `sum` gave no signal at all (round-five
        # audit finding: the warning was dead code for pipeline
        # files).
        _out.warn(f"{tainted_routed} disposition(s) with an unknown cost "
                  f"(no purchase in your files) were routed to manual "
                  f"reporting — these totals EXCLUDE them", prog=_prog,
                  details=["`tjs form-export` lists them in its MANUAL "
                           "REPORTING section; report them by hand."])
    return _conservation, _unconsumed, _unsettled_comp, _unapplied, _stranded, _cost_rows


def _assumed_check(files: Dict[str, Path], taxable_accounts: Any, _full_msgs: bool,
                   _acts: List[str], _prog: str, sheltered: Iterable[str] = ()
                   ) -> Tuple[List[str], List[Dict[str, Any]]]:
    """`tjs sum`'s word on the income of the year whose gross and tax the
    books hold at an assumed withholding rate: the marked income entries
    of the taxable gains files the sum reads (lib/assumed_withholding
    `gains_entries`, year-scoped as the files are), never the run's log;
    then those of the `sheltered` accounts the totals add, said apart and
    kept out of the readiness (TJ-6181). Each one `! ` line, or with
    `_full_msgs` a warning listing each account's. Returns the taxable
    lines (the JSON's readiness advisories; backlog TJ-5548) and the
    sheltered entries (the JSON's `assumed_withholding_sheltered`)."""
    from taxjson.lib import out as _out
    from taxjson.lib import assumed_withholding as _AW
    sheltered = set(sheltered)

    def _entries(keep: Any) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        for a, p in sorted(files.items()):
            if not keep(a):
                continue
            try:
                found += _AW.gains_entries(_read_work_doc(p), a)
            except _AW.WithholdingBasisError as e:
                _die_input(str(e))
            except (OSError, ValueError):
                continue                # the account loop refuses it
        return found
    entries = _entries(lambda a: a in taxable_accounts)
    shel = _entries(lambda a: a in sheltered and a not in taxable_accounts)
    lines = _AW.advisories(entries)
    for es, cmd, sh in ((entries, "tjs run --details", False), (shel, "tjs sum --details", True)):
        if not es:
            continue
        head = _AW.fact(len(es), _AW.noun(es), sheltered=sh and len({e["account"] for e in es}))
        if not _full_msgs:
            _acts.append(_out.act(head, cmd))
        else:
            _out.warn(head, prog=_prog, details=_AW.advisories(es) + (
                ["in the totals of all accounts, not the taxable ones"] if sh else []))
    return lines, shel


def _no_purchase_checks(names: Optional[Tuple[str, ...]], root: Path, cfg: Dict[str, Any],
                        cache: Path, files: Dict[str, Path], _st: Settings, _fyear: Any,
                        base: str, _full_msgs: bool, _acts: List[str],
                        _prog: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]],
                                             List[Dict[str, Any]]]:
    """`tjs sum`'s sales with no purchase in the files (those booked as
    shorts covered later, those not in the totals) and the in-kind moves
    with a registered account not booked, of the accounts `names`
    (`_accounts`'s: None for every account); each an `! ` line in
    `_acts`, or with `_full_msgs` a warning on stderr. Returns (the
    sales not in the totals, those in them, the unbooked moves)."""
    from taxjson.lib import out as _out
    # Sales with no purchase in the files that no .tt OPENING
    # cost=unknown line covers: the engine books them as an open short, so their gain is
    # simply not in these totals — and nothing above said so for a
    # Questrade / RBC / Webull sale (new-user study).
    # Only the sales the gains files lack are out of the totals
    # (first_run.engine_booking): one the engine closed as a short sale
    # within the year, or sold from a purchase it reads first, is in
    # them.
    # The names as `_accounts` gave them (None: every account), never
    # the ACCOUNT text (a comma text is refused, cli/common `_listed_names`).
    _no_purchase = _uncovered_sales(root, cfg, names)
    _uncovered = [{k: v for k, v in r.items() if k != "booked"}
                  for r in _no_purchase if r.get("booked") == "open"]
    _in_totals = [r for r in _no_purchase if r.get("booked") != "open"]
    _covers = [r for r in _in_totals if r.get("booked") == "short_cover"]
    if _covers and not _full_msgs:
        # (Short enough to name a symbol within 100 columns: "with no
        # purchase in your files ... a later purchase closed" passed
        # them with one name, backlog TJ-0229.)
        _acts.append(_out.act_list(
            f"{_count_noun(len(_covers), 'sale')} with no purchase booked "
            f"as shorts covered later",
            [r["symbol"] for r in _covers], "tjs find-missing-history"))
    elif _covers:
        _shown_c = ", ".join(f"{r['symbol']} ({r['account']})"
                             for r in _covers[:4]) \
            + (f" +{len(_covers) - 4} more" if len(_covers) > 4 else "")
        _out.warn(f"{len(_covers)} position(s) sold in "
                  f"{_st.year} with no "
                  f"purchase in your files were booked as short sales closed "
                  f"by a later purchase (or shares moved in from another of "
                  f"your accounts): their gain is here at its cost", prog=_prog,
                  details=[f"No .tt OPENING cost=unknown line: {_shown_c}.",
                           "If you held the shares before your files "
                           "start, `tjs find-missing-history` lists "
                           "them and the fixes (docs/getting-started.md, "
                           "step 5).",
                           "A short sale still open reads the same: it is "
                           "in no total until it is covered."])
    if _uncovered and not _full_msgs:
        _acts.append(_out.act_list(
            f"{_count_noun(len(_uncovered), 'sale')} with no purchase NOT in "
            f"these totals, or a short",
            [r["symbol"] for r in _uncovered],
            "tjs find-missing-history"))
    elif _uncovered:
        _shown = ", ".join(f"{r['symbol']} ({r['account']})"
                           for r in _uncovered[:4]) \
            + (f" +{len(_uncovered) - 4} more" if len(_uncovered) > 4
               else "")
        _out.warn(f"{len(_uncovered)} position(s) sold in "
                  f"{_st.year} with no "
                  f"purchase in your files: their gain is NOT in these "
                  f"totals", prog=_prog,
                  details=[f"No .tt OPENING cost=unknown line: {_shown}.",
                           "`tjs find-missing-history` lists them and "
                           "the fixes (docs/getting-started.md, step 5)."])
    # An in-kind move to or from a registered account the run could not
    # value is NOT booked: a contribution's deemed sale (or a
    # withdrawal's purchase) is missing from the books, and only the
    # run's own warning said so (backlog TJ-0095).
    _ik_unbooked = [m for m in in_kind_unbooked(cache, _fyear)
                    if m.get("taxable") in files]
    _ik_head = (f"{_count_noun(len(_ik_unbooked), 'in-kind move')} with a "
                f"registered account NOT booked: NOT in these totals")
    if _ik_unbooked and not _full_msgs:
        _acts.append(_out.act_list(
            _ik_head, sorted({str(m.get("symbol")) for m in _ik_unbooked}),
            "tjs transfers"))
    elif _ik_unbooked:
        _ik_in = _PL.shown(_PL.inputs_dir(root), root)
        _out.warn(_ik_head, prog=_prog,
                  details=[in_kind_fix_line(m, base, _ik_in)
                           for m in _ik_unbooked]
                  + ["Then re-run `tjs run`; `tjs transfers` "
                     "lists every move (docs/tax-rules.md, In-kind "
                     "contributions and withdrawals)."])
    return _uncovered, _in_totals, _ik_unbooked


def _sum_rows(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    # Summed from the DISPLAYED (2dp-rounded) per-account figures,
    # so every table's total row exactly equals the sum of the
    # rows above it.
    s = {k: M.shown(sum(r[k] for r in rows), 2) for k in _sum_keys(rows)}
    return s


@dataclass
class SumModel:
    """What `tjs sum` computed, before any output (build_sum): the
    inputs, the account rows and their groups, the FOR THE RETURN
    figures, the checks' findings (`acts`: the `! ` lines a person sees
    without --details) and the scope notes. `--json` prints it
    (_sum_json); the text and the estimate read it."""
    root: Path
    cache: Path
    account_names: Optional[Tuple[str, ...]]
    files: Dict[str, Path]
    basis: str
    want_estimate: bool
    other_income: Any
    other_losses: Any
    deductions: Any
    carrying_charges: Any
    lt_losses: Any
    foreign_by_account: Dict[str, float]
    foreign_by_security: Dict[str, Dict[str, float]]
    cfg: Dict[str, Any]
    settings: Settings
    amt_carryover: Optional[Dict[int, float]]
    carry_sources: Dict[str, Any]
    taxable_accounts: Any
    est: Dict[str, float]
    run_state: List[str]
    acct_rows: List[Dict[str, Any]]
    tainted_included: int
    tainted_routed: int
    year: Any
    group_defs: List[Tuple[str, List[Dict[str, Any]]]]
    grouped: bool
    filing_year: Any
    is_us: bool
    date_key: str
    filing_rows: List[Dict[str, Any]]
    filing_line_rows: List[Dict[str, Any]]
    filing_6781: Optional[Dict[str, Any]]
    filing_total: Dict[str, float]
    engine_gain: float
    round_gap: float
    engine_denied: float
    denied_gap: float
    denied_label: str
    fx_note: Optional[Dict[str, Any]]
    acts: List[str]
    base: str
    conservation: List[str]
    unconsumed_premium: List[str]
    unsettled_compensation: List[str]
    no_purchase_uncovered: List[Dict[str, Any]]
    no_purchase_in_totals: List[Dict[str, Any]]
    in_kind_unbooked_moves: List[Dict[str, Any]]
    sheltered_included: List[str]
    filing_positions: List[Dict[str, Any]]
    # The estimate federal-only (close-year's, for a province taxjson does
    # not model: `_estimate_run`), never a flag (TJ-5915).
    federal_only: bool = False
    # Each account's line on its income booked at an assumed withholding
    # rate (lib/assumed_withholding; TJ-5548): the readiness advisories.
    assumed_withholding: List[str] = field(default_factory=list)
    # The sheltered accounts' such income the totals add (gains_entries'
    # entries), said apart from the readiness (TJ-6181).
    assumed_withholding_sheltered: List[Dict[str, Any]] = field(default_factory=list)
    # The US rows the engine did not apply that move no filing figure (TJ-6125).
    unapplied_advisories: List[str] = field(default_factory=list)
    # A Canadian sheltered account's basis left on an empty pool (TJ-6239).
    stranded_advisories: List[str] = field(default_factory=list)
    # The Canadian cost rows whose purchase is missing, in no filed figure of
    # the year (TJ-6541).
    cost_row_advisories: List[str] = field(default_factory=list)
    # Where the other reading of an option assignment's delivery gives other
    # figures than the books (the pass across accounts' lines; TJ-3223).
    assignment_reading: List[str] = field(default_factory=list)
    # A superficial loss whose call series reads another way, with its fix (TJ-6246).
    call_series_advisories: List[Tuple[str, str]] = field(default_factory=list)
    # A Questrade split row the books read one way and its rows fit another
    # (TJ-5947).
    questrade_splits: List[str] = field(default_factory=list)
    # What the books read one way where the rows allow another (lib/readiness
    # `other_reading_advisories`; TJ-6145, TJ-6124).
    other_readings: List[Dict[str, Any]] = field(default_factory=list)


def build_sum(args: argparse.Namespace, *, federal_only: bool = False) -> SumModel:
    """`tjs sum`'s figures and findings: the inputs, the account rows,
    the FOR THE RETURN figures and the checks, the sum's refusals and
    stderr messages in the order the command always gave them, before
    any output (the estimate's warnings, the carry-back's and the
    withholding's, and `--json`'s unanswered covers come later, as
    before)."""
    from taxjson.lib import out as _out
    (root, cache, names, files, basis, want_estimate, _oi, _ol, _ded, _cc, _ltl,
     _foreign_by_acct, _foreign_by_sec, cfg, _accts, _st, _amt_in, _carry_src, taxable_accounts,
     est, _prog, _run_state) = _sum_inputs(args, federal_only=federal_only)
    acct_rows, tainted_included, tainted_routed, year = _account_rows(
        files, root, cache, cfg, _accts, _st, taxable_accounts, est,
        _foreign_by_acct, _foreign_by_sec, want_estimate, _prog)

    # Group by configured account type. Grouped tables only appear
    # when there is genuinely more than one group — a single-type
    # project (or one with no taxjson.toml types) keeps the plain
    # one-table layout.
    group_defs = [
        ("TAXABLE", [r for r in acct_rows if r["type"] == "taxable"]),
        ("SHELTERED", [r for r in acct_rows if r["type"] == "sheltered"]),
        ("UNTYPED", [r for r in acct_rows
                     if r["type"] not in ("taxable", "sheltered")]),
    ]
    group_defs = [(g, rows) for g, rows in group_defs if rows]
    grouped = len(acct_rows) > 1 and len(group_defs) > 1

    try:
        (_fyear, _is_us, _date_key, filing_rows, filing_line_rows, _filing_6781, filing_total,
         _engine_gain, _round_gap, _engine_denied, _denied_gap, _denied_label) = return_figures(
            files, _accts, taxable_accounts, est, want_estimate, year=year or _st.year,
            country=_country(_st), tax_date=_tax_date_basis(_st))
    except DispositionsRefused as e:
        _refuse_unfiled(e, root)
    # Essentials first (docs/output-style.md): shown to a person without
    # --details, each warning below is one `! ` line after the tables
    # (`_acts`); with --details, under --json, or captured (width 0) it
    # is the full stderr message it always was.
    _full_msgs = (_details(args) or bool(getattr(args, "json", False))
                  or _out.width(sys.stderr) == 0)
    _acts: List[str] = []
    _fx_note = _fx_for_sum(root, cache, filing_rows, _is_us, _full_msgs, _acts, _prog)
    # Base currency is just a label here — soft-read, no hard config
    # dependency (the command works from the work/ gains files).
    base = _base_currency(root)
    _conservation, _unconsumed, _unsettled_comp, _unapplied, _stranded, _cost_rows = _book_checks(
        files, taxable_accounts, tainted_included, tainted_routed, _full_msgs, _acts, _prog, _fyear)
    _assign_reading = _assignment_reading_check(files, _full_msgs, _acts, _prog)
    _splits = _split_check(files, taxable_accounts, _full_msgs, _acts, _prog)
    # Scope: unlike the filing commands (carryover/t1135/form-export,
    # taxable-only by law), this summary rolls up EVERY account — say so
    # when sheltered accounts contribute, or the totals look like filing
    # numbers they aren't.
    sheltered_included = []
    try:
        acct_cfg = (accounts_of(load_config(root))
                    if _PL.has_config(root) else {})
        sheltered_included = sorted(
            a for a in files if account_of(acct_cfg, a).sheltered)
    except SystemExit:
        pass
    _assumed, _assumed_sheltered = _assumed_check(files, taxable_accounts, _full_msgs, _acts,
                                                  _prog, sheltered_included)
    _call_series = _call_series_check(files, _full_msgs, _acts, _prog)      # (TJ-6246)
    _uncovered, _in_totals, _ik_unbooked = _no_purchase_checks(
        names, root, cfg, cache, files, _st, _fyear, base, _full_msgs, _acts, _prog)
    _other = _other_reading_check(cache, names, files, _full_msgs, _acts, _prog)
    from taxjson.lib import loss_overrides as _LO
    _positions = _LO.positions(
        _LO.gather(files), year,
        "trade" if _date_key == "date" else "settle")
    return SumModel(
        root=root, cache=cache, account_names=names, files=files, basis=basis,
        want_estimate=want_estimate,
        other_income=_oi, other_losses=_ol, deductions=_ded, carrying_charges=_cc,
        lt_losses=_ltl, foreign_by_account=_foreign_by_acct,
        foreign_by_security=_foreign_by_sec, cfg=cfg, settings=_st, amt_carryover=_amt_in,
        carry_sources=_carry_src, taxable_accounts=taxable_accounts, est=est,
        run_state=_run_state, acct_rows=acct_rows, tainted_included=tainted_included,
        tainted_routed=tainted_routed, year=year, group_defs=group_defs, grouped=grouped,
        filing_year=_fyear, is_us=_is_us, date_key=_date_key, filing_rows=filing_rows,
        filing_line_rows=filing_line_rows, filing_6781=_filing_6781, filing_total=filing_total,
        engine_gain=_engine_gain, round_gap=_round_gap, engine_denied=_engine_denied,
        denied_gap=_denied_gap, denied_label=_denied_label, fx_note=_fx_note, acts=_acts,
        base=base, conservation=_conservation, unconsumed_premium=_unconsumed,
        unsettled_compensation=_unsettled_comp, no_purchase_uncovered=_uncovered,
        no_purchase_in_totals=_in_totals, in_kind_unbooked_moves=_ik_unbooked,
        sheltered_included=sheltered_included, filing_positions=_positions,
        federal_only=federal_only, assumed_withholding=_assumed,
        assumed_withholding_sheltered=_assumed_sheltered, unapplied_advisories=_unapplied,
        stranded_advisories=_stranded, cost_row_advisories=_cost_rows, assignment_reading=_assign_reading,
        call_series_advisories=_call_series, questrade_splits=_splits, other_readings=_other)


def _sum_json(args: argparse.Namespace, m: SumModel) -> None:
    """`tjs sum --json` (and `tjs estimate --json`): the document from
    the model, with the estimate and the instalments when asked for."""
    from taxjson.lib import readiness as _RD
    root, cache, files, basis = m.root, m.cache, m.files, m.basis
    want_estimate, _oi, _ol = m.want_estimate, m.other_income, m.other_losses
    _ded, _cc, _ltl = m.deductions, m.carrying_charges, m.lt_losses
    _foreign_by_acct, _foreign_by_sec, cfg = m.foreign_by_account, m.foreign_by_security, m.cfg
    _st, _amt_in, _carry_src = m.settings, m.amt_carryover, m.carry_sources
    taxable_accounts, est, _run_state = m.taxable_accounts, m.est, m.run_state
    acct_rows, tainted_included = m.acct_rows, m.tainted_included
    tainted_routed, year, group_defs, _is_us = m.tainted_routed, m.year, m.group_defs, m.is_us
    _date_key, filing_rows, filing_line_rows = m.date_key, m.filing_rows, m.filing_line_rows
    filing_total, _engine_gain, _engine_denied = m.filing_total, m.engine_gain, m.engine_denied
    _fx_note, base, _conservation = m.fx_note, m.base, m.conservation
    _unconsumed, _unsettled_comp = m.unconsumed_premium, m.unsettled_compensation
    _uncovered, _in_totals = m.no_purchase_uncovered, m.no_purchase_in_totals
    _ik_unbooked, sheltered_included = m.in_kind_unbooked_moves, m.sheltered_included
    _positions = m.filing_positions
    doc: Dict[str, Any] = {
        "accounts": acct_rows,
        "tainted_included": tainted_included,
        "tainted_routed": tainted_routed,
        # The same counts under their plain name ("tainted" is the
        # engine's word for a disposition with an unknown cost; the
        # keys above stay for existing readers).
        "unknown_cost_included": tainted_included,
        "unknown_cost_routed": tainted_routed,
        # Sales with no purchase that no .tt OPENING cost=unknown
        # line covers and the gains files lack: not in the totals at all
        # (an open short).
        "no_purchase_uncovered": _uncovered,
        # Such sales the gains engine booked (a short sale a later
        # purchase of the year closed, or sold from a purchase it
        # reads first): in the totals.
        "no_purchase_in_totals": _in_totals,
        # Same row-sum path as the printed tables and subtotals, so
        # totals == Σ subtotals == Σ rows holds exactly for machine
        # consumers (the unrounded accumulation drifted by a cent).
        "totals": _sum_rows(acct_rows),
        "basis": basis, "year": year, "currency": base,
        "filing": {"accounts": filing_rows, "totals": filing_total,
                   ("parts_8949" if _is_us else "lines"):
                       filing_line_rows,
                   "fx_cash": _fx_note,
                   "engine_gain_unrounded": _engine_gain,
                   "engine_denied_unrounded": _engine_denied,
                   "date_basis": _date_key},
        "sheltered_included": sheltered_included,
        # The sheltered accounts' income at an assumed withholding rate
        # the totals add: not the readiness's, which is the filing's
        # (lib/assumed_withholding `gains_entries`; TJ-6181).
        "assumed_withholding_sheltered": m.assumed_withholding_sheltered,
        # (The run state's problems are the document's `books_state`, and
        # each a `run-state` issue of `readiness` below: `run_state_problems`
        # said them a third time until schema 2, TJ-5803.)
        # One record of whether the figures are complete (lib/
        # readiness): the keys above, and the engine's conservation
        # warnings, as `complete` and `issues`.
        "readiness": _RD.build(
            run_state=_run_state or (), unknown_cost=tainted_routed,
            no_purchase=len(_uncovered),
            unbacked_cover=len(_unanswered_covers(root, cfg, m.account_names)),
            covers_by_hand=True, conservation=_conservation,
            in_kind_unbooked=len(_ik_unbooked),
            unconsumed_premium=_unconsumed,
            unsettled_compensation=_unsettled_comp,
            assumed_withholding=m.assumed_withholding,
            assumed_fix="usa" if _is_us else "canada",
            unapplied=m.unapplied_advisories, stranded=m.stranded_advisories,
            cost_rows=m.cost_row_advisories,
            assignment_reading=m.assignment_reading,
            call_series=m.call_series_advisories,
            questrade_splits=m.questrade_splits,
            other=m.other_readings),
        "subtotals": {g.lower(): _sum_rows(rows)
                      for g, rows in group_defs}}
    if not getattr(args, "estimate", False):
        # The ACCOUNT's names in the order given (lib/account_list), null
        # for every account: what tells a script a partial report (`tjs
        # estimate` takes no ACCOUNT: not in its document).
        doc["account_names"] = (None if m.account_names is None
                                else [str(n) for n in m.account_names])
    if _positions:
        # The user's filing positions against the loss rule (.tt
        # ALLOWLOSS): in the totals above, listed so they are never
        # silent (CA-SL-18 / US-WASH-25).
        doc["filing_positions"] = _positions
    if want_estimate:
        doc["estimate"] = _tax_estimate_result(
            cfg, est,
            other_income=_oi, other_losses=_ol,
            deductions=_ded, carrying_charges=_cc, lt_losses=_ltl,
            amt_carryover=_amt_in, carry_sources=_carry_src,
            province=getattr(args, "province", None),
            federal_only=m.federal_only,
            **_withholding_of_year(
                cache, set(files) & taxable_accounts,
                year or _st.year,
                _foreign_by_acct, _foreign_by_sec, rules=_view_income_rules(m.root)))
        _iyear = year or _st.year
        _r = doc["estimate"]
        if not _is_us and "losses_unused" in _r:
            # The T1A carry-back the console prints (TJ-0084);
            # `losses_unused` stays the figure before it (backlog
            # TJ-0226).
            _add_carry_back_split(root, cfg, _iyear, _r)
        _idoc = _instalments_doc(
            root, doc["estimate"], _iyear,
            _instalment_config(root, _iyear))
        if _idoc:
            doc["instalments"] = _idoc
    if isinstance(doc.get("estimate"), dict):
        doc["estimate"] = _json_estimate(doc["estimate"])
    # `tjs estimate --json` (cmd_estimate sets `estimate`) is an output of
    # its own: the same document (lib/json_contract.SCHEMAS).
    if getattr(args, "estimate", False):
        json_out(doc, schema="estimate", said=said_by(args))
    else:
        json_out(doc, schema="sum", said=said_by(args))


def _json_cut(v: Any) -> Any:
    """`v` with every float in it at M.DERIVED_PLACES (dicts, lists and
    tuples at any depth; a tuple as a list, as JSON writes it)."""
    if isinstance(v, float):
        return M.json_money(v, M.DERIVED_PLACES)
    if isinstance(v, dict):
        return {k: _json_cut(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_cut(x) for x in v]
    return v


def _json_estimate(r: Dict[str, Any]) -> Dict[str, Any]:
    """The estimate as --json prints it (TJ-4930): its traces' steps (a
    bracket's tax, a credit, the foreign income's share and its limits:
    the rates' products and quotients, in float) at M.DERIVED_PLACES,
    where a float printed its binary error (58956.79750000001 for
    58956.7975). Its other figures are cut already; the text keeps the
    traces as they are."""
    return {k: (_json_cut(v) if k in ("trace_with", "trace_base") else v)
            for k, v in r.items()}


def _sum_tables(d: Doc,
                grouped: bool, group_defs: List[Tuple[str, List[Dict[str, Any]]]],
                _table_lines: Callable[[List[Dict[str, Any]], str], List[str]],
                sheltered_included: List[str], acct_rows: List[Dict[str, Any]],
                _stk: List[Dict[str, Any]], _det: bool, _para: Callable[..., None],
                money: Callable[[Any], str]) -> None:
    """`tjs sum`'s account tables: one per account type when there is more
    than one (each with its SUBTOTAL), then every account with the TOTAL;
    with --details, the crypto rows' staking note (cmd_summary). A
    column the width drops is said (a note under the tables with
    --details; the default view's `! ` line: `_sum_view_acts`)."""
    _left_out: List[str] = []
    if grouped:
        for gname, rows in group_defs:
            d.line(f"{gname} ACCOUNTS"
                   + (" — not taxable" if gname == "SHELTERED" else ""))
            _print_report_table(_table_lines(rows, "SUBTOTAL"),
                                rule_before_last=True, fit=True,
                                drop=_sum_drop(acct_rows), left_out=_left_out)
            d.blank()
        d.line("ALL ACCOUNTS"
               + (" — sheltered included" if sheltered_included else ""))
    _print_report_table(_table_lines(acct_rows, "TOTAL"),
                        rule_before_last=True, fit=True, drop=_sum_drop(acct_rows),
                        left_out=_left_out)
    _dropped = list(dict.fromkeys(_left_out))
    if _dropped and _det:
        _para(f"{_sum_left_out_text(_dropped)}: each account's is in tjs sum --json.")
    if _stk and _det:
        _para("DIVIDEND for crypto account(s) "
              + ", ".join(f"{r['account']} ({money(r['dividend'])})"
                          for r in _stk)
              + " is STAKING rewards — ordinary income, not dividends.")


def _sum_return_us(d: Doc,
                   _para: Callable[..., None], base: str, _heading: str, _fyear: Any,
                   _ynote: str, _det: bool, _rounding_legend: Callable[[], None],
                   money: Callable[[Any], str], filing_line_rows: List[Dict[str, Any]],
                   filing_total: Dict[str, float], _filing_6781: Optional[Dict[str, Any]],
                   _item: Callable[[str], None], _round_gap: float,
                   _engine_gain: float, _denied_gap: float, _denied_label: str,
                   _engine_denied: float, _tail: List[str]) -> None:
    """FOR THE RETURN in the US (cmd_summary), under `_heading`
    (`_sum_return_heading`): Form 8949's lines and the RETURN row, the
    notes with --details, and the pointer `_tail` ends with (its §1256
    act-on line: `_sum_return_acts`)."""
    from taxjson.lib import out as _out
    _para(_heading)
    if _ynote:
        _para(_ynote if _det else
              f"Tax year {_fyear} has not ended: these are "
              f"YEAR-TO-DATE figures.")
    _para("(h) = (d) − (e) + (g), the allowed gain; (g) = the "
          "code-W wash-sale loss disallowed, added back.")
    _rounding_legend()
    _body = [[f"{r['label']} → {r['schedule_d']}",
              money(r["proceeds"]), money(r["cost"]),
              money(r["adjustment"]), money(r["gain"])]
             for r in filing_line_rows]
    _foot = [["RETURN", money(filing_total["proceeds"]),
              money(filing_total["cost"]),
              money(filing_total["adjustment"]),
              money(filing_total["gain"])]]
    for _ln in _out.fit_table(
            ["FORM 8949", "(d) PROCEEDS", "(e) COST",
             "(g) ADJUSTMENT", "(h) GAIN"], _body,
            aligns=["<", ">", ">", ">", ">"], foot=_foot):
        print(_ln)
    _permd = filing_total.get("permanently_denied") or 0.0
    if _det:
        d.blank()     # the notes stand apart from the RETURN row
        _item("(d) − (e) + (g) = (h). Column (g) is the code-W "
              "wash-sale loss disallowed and added back, so (h) "
              "is the allowed gain; the disallowed loss moves to "
              "the replacement shares' basis"
              + (f", except {money(_permd)} from a repurchase in "
                 f"an IRA, which is lost for good — no basis "
                 f"addition (US-WASH-11)" if _permd > 0.005
                 else "") + ".")
        if _filing_6781 and _filing_6781.get("dispositions"):
            _item(f"Not on Form 8949: "
                  f"{_filing_6781['dispositions']} §1256 contract "
                  f"disposition(s), net "
                  f"{money(_filing_6781['gain'])} — Form 6781 by "
                  f"hand (60/40; year-end marking not modelled, "
                  f"US-FUT-02 / US-OPT-04). `tjs form-export` "
                  f"lists them.")
        if abs(_round_gap) >= 0.005:
            _item(f"Rows are rounded to the cent, as filed: the "
                  f"gains files' unrounded total gain is "
                  f"{money(_engine_gain)} ({M.shown(_round_gap, 2):+,.2f} on "
                  f"the RETURN row).")
        if abs(_denied_gap) >= 0.005:
            _item(f"Rows are rounded to the cent, as filed: the "
                  f"gains files' unrounded total {_denied_label} "
                  f"is {money(_engine_denied)} "
                  f"({M.shown(_denied_gap, 2):+,.2f} on the RETURN row).")
        _item("Per-sale rows: `tjs form-export`.")
    _tail.append("More: tjs sum --details (notes); per sale: "
                 "tjs form-export")


def _sum_return_ca(d: Doc,
                   _para: Callable[..., None], base: str, _heading: str, _fyear: Any,
                   _ynote: str, _det: bool, money: Callable[[Any], str],
                   filing_line_rows: List[Dict[str, Any]], filing_total: Dict[str, float],
                   _rounding_legend: Callable[[], None], _fx_note: Optional[Dict[str, Any]],
                   _item: Callable[[str], None], _round_gap: float,
                   _engine_gain: float, _denied_gap: float, _denied_label: str,
                   _engine_denied: float, _tail: List[str],
                   _cg: Optional[float] = None) -> None:
    """FOR THE RETURN in Canada (cmd_summary), under `_heading`
    (`_sum_return_heading`): Schedule 3's lines and the RETURN row, the
    notes with --details, and the pointer `_tail` ends with (its `! `
    lines, DENIED (INFO) left out at this width and line 15300's FX:
    `_sum_return_acts`). `_cg`: the taxable accounts' CG-DIV when the
    account tables show it (T5 box 18 [[capital_gains_dividends]] names)."""
    from taxjson.lib import out as _out
    _para(_heading)
    if _ynote:
        _para(_ynote if _det else
              f"Tax year {_fyear} has not ended: these are "
              f"YEAR-TO-DATE figures.")
    from taxjson.lib import gain_columns as _GCOL
    _w = _out.width()
    # The shared columns and layout (lib/gain_columns): gains-cra's and
    # gains-base's summary tables put each money column where this does.
    _s3, _layout = _GCOL.return_table(filing_line_rows, filing_total, width=_w,
                                      keep_denied=_det)
    for _text in _GCOL.sum_legend(_w, denied=_layout != "no-denied"):
        _para(_text)
    for _text in _GCOL.unfooted(filing_line_rows):
        _para(_text)
    _rounding_legend()
    for _ln in _s3:
        print(_ln)
    _permd = filing_total.get("permanently_denied") or 0.0
    if _det:
        d.blank()     # the notes stand apart from the RETURN row
        # A short sale's opening commission is not on its
        # closing row: it stays netted (backlog TJ-0119).
        _item("PROCEEDS − COST(ACB) − OUTLAYS = GAIN, the allowed "
              "gain. A short sale shows what it brought in, net "
              "of its opening commission, as PROCEEDS and the "
              "cover as ACB (a written option: its premium gross, the write's commission an outlay); the commissions of other sales are "
              "outlays, as on the form.")
        _item(f"DENIED (INFO) is information only: where a "
              f"superficial loss was denied "
              f"({money(filing_total['denied'])} in all) COST(ACB) "
              f"is already REDUCED by it, so the gain stays the "
              f"allowed one; a deferred denial is added to the ACB of the "
              f"replacement property, but one caused by a "
              f"registered-account acquisition is lost for good, "
              f"and one caused by an affiliated person's "
              f"acquisition is permanent for this return (that "
              f"person adds it to their own ACB, s.53(1)(f)) — no "
              f"ACB addition here"
              + (f" ({money(_permd)} of the DENIED (INFO) total)"
                 if _permd > 0.005 else "") + ".")
        # The lines' part, so this and the item above add to DENIED (INFO);
        # `denied_contribution`, the gains files' total cut to the cent, can
        # be a cent apart: the rounding note below says so (TJ-5450).
        _dcon = M.shown(filing_total["denied_all"] - filing_total["denied"], 2)
        if _dcon > 0.005:
            # In DENIED (INFO) with the superficial losses: one figure per
            # sale in every report and the gains-cra CSV (TJ-5341).
            _item(f"Denied: contribution to a registered plan — "
                  f"{money(_dcon)} of losses on in-kind "
                  f"contributions to an RRSP/TFSA/... are nil "
                  f"(s.40(2)(g)(iv)): COST(ACB) is already reduced by "
                  f"them, they are lost for good (no ACB addition "
                  f"anywhere) and DENIED (INFO) adds them to the "
                  f"superficial losses ({money(filing_total['denied_all'])} "
                  f"in all).")
        if abs(_round_gap) >= 0.005:
            _item(f"Rows are rounded to the cent, as filed: the "
                  f"gains files' unrounded total gain is "
                  f"{money(_engine_gain)} ({M.shown(_round_gap, 2):+,.2f} on "
                  f"the RETURN row).")
        if abs(_denied_gap) >= 0.005:
            # The gains files' total of every kind: the RETURN row's
            # DENIED (INFO) less its gap (lib/filing_figures
            # `denied_info`, TJ-5450).
            _item(f"Rows are rounded to the cent, as filed: DENIED (INFO)'s "
                  f"unrounded total in the gains files (every loss denied) is "
                  f"{money(M.shown(filing_total['denied_all'] - _denied_gap, 2))} "
                  f"({M.shown(_denied_gap, 2):+,.2f} on the RETURN row).")
        if _fx_note is not None:
            _item(_fx_sum_item(_fx_note, money))
        else:
            _item("FX on foreign cash (s.39(1.1)) is not in the "
                  "rows above — T4037 puts it on line 15300; see "
                  "`tjs fx-cash`.")
        # Slip capital gains are part of line 19700 too (R1-44).
        _item("Capital gains on T3 (box 21) and T5/T5013 (box 18) "
              "slips are not in the rows above — Schedule 3 lines "
              "17600 and 17400, entered from the slips (the books "
              "carry those distributions as dividends)." if _cg is None else
              f"Capital gains on T3 (box 21) and T5/T5013 (box 18) slips are not in "
              f"the rows above — Schedule 3 lines 17600 and 17400, entered from the "
              f"slips. The T5 box 18 capital-gains dividends [[capital_gains_dividends]] "
              f"names are the account tables' CG-DIV ({money(_cg)} in the taxable "
              f"accounts), out of DIVIDEND; the books carry the other ones as dividends.")
        _item("Per-security rows: `tjs form-export`; per "
              "account: `tjs sum --json`.")
    # Slip capital gains are part of line 19700 too (R1-44).
    _tail.append("Not in the rows: T3/T5 slip capital gains (lines "
                 "17600, 17400)" + ("" if _cg is None else ", the named T5 box 18 "
                                    "ones in CG-DIV") + ". More: tjs sum --details")


def _sum_filing_positions(d: Doc,
                          _positions: List[Dict[str, Any]], _is_us: bool,
                          _det: bool, _para: Callable[..., None],
                          _item: Callable[[str], None], money: Callable[[Any], str]) -> None:
    """The filing positions against the loss rule (.tt ALLOWLOSS), each one
    with --details (cmd_summary; their `! ` line: `_sum_view_acts`)."""
    _rule = ("wash-sale rule (§1091)" if _is_us
             else "superficial-loss rule (s.54)")
    if _positions and _det:
        d.blank()
        # "the totals above include them" only of this year's sales: a
        # position on another year's sale shapes this year's ACB, not
        # its totals (pre-release review).
        _n_in = sum(1 for _fp in _positions if _fp["in_year"])
        _n_out = len(_positions) - _n_in
        _para(f"FILING POSITIONS — {len(_positions)} loss(es) claimed "
              f"against the {_rule} (.tt ALLOWLOSS lines)"
              + ("; the totals above include them" if not _n_out else
                 "; sales of another year: not in the totals above, "
                 "their effect on the " + ("basis" if _is_us else "ACB")
                 + " carries" if not _n_in else
                 f"; the totals above include the {_n_in} of this year, "
                 f"not the {_n_out} of another year"))
        for _fp in _positions:
            _item(f"{_fp['account']} {_fp['date']} {_fp['symbol']} "
                  f"{fmt_qty(_fp['qty'])} units: loss {money(_fp['loss'])} "
                  f"claimed; the rule would "
                  f"{'disallow' if _is_us else 'deny'} "
                  f"{money(_fp['would_disallow'])}"
                  + (f" ({money(_fp['would_permanent'])} for good)"
                     if _fp['would_permanent'] > 0.005 else "")
                  + f" — {_fp['why']}. Your reason: \"{_fp['reason']}\" "
                  f"({_fp['where']})"
                  + ("" if _fp["in_year"] else
                     " [a sale of another year: its effect on the "
                     + ("basis" if _is_us else "ACB") + " carries]"))
        _item("A filing position is yours, not the rule's test: be ready "
              "to support it (" + ("IRS" if _is_us else "CRA")
              + " guidance, a tax professional). Delete the line to apply "
              "the rule.")


def cmd_summary(args: argparse.Namespace, *, federal_only: bool = False) -> None:
    """One-row-per-account realized-gains summary (base currency) on the
    filing basis: wash-adjusted gains where the pipeline built the
    cross-account pass (matching `reports/<account>_wash.sum`, carryover,
    t1135 and form-export; refused without them), plain gains otherwise.
    The banner names the basis. Reuses `summarize_gains`: matches
    `reports/<account>.sum`. `federal_only`: `cmd_estimate`'s."""
    from taxjson.lib import out as _out
    m = build_sum(args, federal_only=federal_only)
    if getattr(args, "json", False):
        _sum_json(args, m)
        return

    from taxjson.bin.taxjson_form_export import year_not_ended_text
    basis, want_estimate = m.basis, m.want_estimate
    taxable_accounts, acct_rows, year = m.taxable_accounts, m.acct_rows, m.year
    group_defs, grouped, _fyear, _is_us = m.group_defs, m.grouped, m.filing_year, m.is_us
    filing_rows, filing_line_rows = m.filing_rows, m.filing_line_rows
    _filing_6781, filing_total, _engine_gain = m.filing_6781, m.filing_total, m.engine_gain
    _round_gap, _engine_denied, _denied_gap = m.round_gap, m.engine_denied, m.denied_gap
    _denied_label, _fx_note, _acts, base = m.denied_label, m.fx_note, m.acts, m.base
    sheltered_included, _positions = m.sheltered_included, m.filing_positions
    money = fmt_money               # shared report-layer formatter

    _cg = _cg_div_shown(acct_rows)

    def _table_lines(rows: List[Dict[str, Any]],
                     total_label: str) -> List[str]:
        return _sum_table_lines(acct_rows, rows, total_label)

    def _para(text: str, indent: str = "") -> None:
        for _ln in _out.wrap(text, None, indent, indent):
            print(_ln)

    def _item(text: str) -> None:
        for _ln in _out.wrap(text, None, "- ", "  "):
            print(_ln)

    def _rounding_legend() -> None:
        # The taxable accounts' SUBTOTAL adds the account rows (each
        # rounded once), the RETURN row each sale's cents: the legend
        # says so when they differ, where the reader compares them
        # (backlog TJ-0209; the US §1256 net is off the RETURN row).
        _sub = M.shown(sum(r["realized"] for r in acct_rows
                         if r["account"] in taxable_accounts), 2)
        _ret = (float(filing_total.get("gain") or 0.0)
                + float((_filing_6781 or {}).get("gain") or 0.0))
        if filing_line_rows and abs(_sub - _ret) >= 0.005:
            # Not led by a row label: a line that starts "RETURN " or
            # "TOTAL" reads as that row to a script.
            _para(f"The {'SUBTOTAL' if grouped else 'TOTAL'} adds the "
                  f"account rows, RETURN each sale's cents: they can "
                  f"differ by a cent or two.")

    # The text: a live exact Doc, each op written to stdout as it is
    # added, as the print() it replaces wrote it.
    d = _out.Doc(exact=True, width_=0, live=True)
    _det = _details(args)
    d.line(f"REALIZED-GAINS SUMMARY — {base}, tax year {year}, "
           f"basis: {basis}")
    # The legend, before the tables (docs/output-style.md, Essentials
    # first): what the columns mean, and a crypto row's DIVIDEND.
    _para(_sum_legend(_cg))
    _stk = [r for r in acct_rows
            if r.get("dividend_is_staking") and abs(r["dividend"]) >= 0.005]
    if _stk:
        # The crypto rows' DIVIDEND is staking rewards: ordinary income
        # (no gross-up/credit, no withholding), as the estimate treats
        # it — not a figure for the dividend lines (S023-11).
        _para("DIVIDEND of " + ", ".join(r["account"] for r in _stk)
              + " is staking rewards: ordinary income, not dividends.")
    _filing = ("carryover and form-export" if _is_us
               else "carryover, t1135 and form-export")
    if sheltered_included and (_det or not grouped):
        _para(f"Totals include sheltered account(s) "
              f"{', '.join(sheltered_included)} — not taxable events; "
              f"{_filing} exclude them.")
    d.blank()
    _sum_tables(d, grouped, group_defs, _table_lines, sheltered_included, acct_rows, _stk, _det,
                _para, money)

    # After the data: the one-line act-on and must-not-miss lines
    # (`_acts`, `_tail`); --details adds the notes they leave out.
    _tail: List[str] = []
    if filing_rows:
        _heading = _sum_return_heading([str(r["account"]) for r in filing_rows],
                                       m.account_names, base, _fyear, _is_us)
        _ynote = year_not_ended_text(_fyear)
        d.blank()
        if _is_us:
            _sum_return_us(d, _para, base, _heading, _fyear, _ynote, _det, _rounding_legend,
                           money, filing_line_rows, filing_total, _filing_6781, _item,
                           _round_gap, _engine_gain, _denied_gap, _denied_label,
                           _engine_denied, _tail)
        else:
            _sum_return_ca(d, _para, base, _heading, _fyear, _ynote, _det, money,
                           filing_line_rows, filing_total, _rounding_legend, _fx_note,
                           _item, _round_gap, _engine_gain, _denied_gap, _denied_label,
                           _engine_denied, _tail, _cg_div_taxable(acct_rows, taxable_accounts))

    _sum_filing_positions(d, _positions, _is_us, _det, _para, _item, money)
    if not _det:
        _acts = _acts + _sum_view_acts(m)
        if _acts or _tail:
            d.blank()
            for _ln in _acts + _tail:
                print(_ln)

    if want_estimate:
        _sum_estimate(m, args)


def _sum_table_lines(acct_rows: List[Dict[str, Any]], rows: List[Dict[str, Any]],
                     total_label: str) -> List[str]:
    """An account table of `tjs sum` as the width has not fitted it yet: the
    header, a row per account of `rows` and the `total_label` row adding
    them. NON-OPT: every non-option disposition (shares, units, futures,
    crypto): it was headed STOCK and read as Schedule 3 line 4 (audit
    R1-211, S051-01). CG-DIV, T5 box 18, where `acct_rows` show it
    (TJ-5651)."""
    _cg = _cg_div_shown(acct_rows)
    header = ["ACCOUNT", "NON-OPT", "OPTION", "REALIZED", "DIVIDEND"] + (
        ["CG-DIV"] if _cg else []) + ["PIL", "FEES", "TOTAL"]
    keys = [k for k in _sum_keys(acct_rows) if _cg or k != "capital_gains_dividends"]
    return [" ".join(header)] + [
        " ".join([r["account"]] + [fmt_money(r[k]) for k in keys])
        for r in rows + [dict(_sum_rows(rows), account=total_label)]]


def _sum_drop(acct_rows: List[Dict[str, Any]]) -> Tuple[int, ...]:
    """The account tables' columns the width drops first: FEES, then PIL
    (after CG-DIV, when shown)."""
    return (7, 6) if _cg_div_shown(acct_rows) else (6, 5)


def _sum_left_out_text(dropped: Sequence[str]) -> str:
    return f"{' and '.join(dropped)} left out of the account tables at this width"


def _sum_left_out(m: SumModel) -> List[str]:
    """The columns the width leaves out of `tjs sum`'s account tables, each
    once, as `_sum_tables` prints them (lib/report_model
    format_report_table at this width)."""
    from taxjson.lib.report_model import format_report_table
    tables = ([(rows, "SUBTOTAL") for _g, rows in m.group_defs] if m.grouped
              else []) + [(m.acct_rows, "TOTAL")]
    left: List[str] = []
    for rows, label in tables:
        format_report_table(_sum_table_lines(m.acct_rows, rows, label), rule_before_last=True,
                            fit=True, drop=_sum_drop(m.acct_rows), left_out=left)
    return list(dict.fromkeys(left))


def _sum_return_acts(m: SumModel) -> List[str]:
    """FOR THE RETURN's `! ` lines on `tjs sum`'s default view: in the US a
    §1256 sale's (Form 6781 by hand); in Canada DENIED (INFO) left out at
    this width (lib/gain_columns `return_table`, as `_sum_return_ca` lays
    it out) and line 15300's FX on foreign cash, never in the rows."""
    from taxjson.lib import gain_columns as _GCOL
    from taxjson.lib import out as _out
    money, acts = fmt_money, []
    if m.is_us:
        if m.filing_6781 and m.filing_6781.get("dispositions"):
            acts.append(_out.act(
                f"{_count_noun(m.filing_6781['dispositions'], '§1256 sale')}"
                f", net {money(m.filing_6781['gain'])}, not on Form "
                f"8949: Form 6781 by hand", "tjs form-export"))
        return acts
    _layout = _GCOL.return_table(m.filing_line_rows, m.filing_total, width=_out.width(),
                                 keep_denied=False)[1]
    if _layout == "no-denied":
        acts.append(_out.act(f"DENIED (INFO) left out at this width (losses denied: "
                             f"{money(m.filing_total['denied_all'])})",
                             "tjs sum --details"))
    _fx, _warned = m.fx_note, ""
    if _fx is not None and _fx.get("warned"):
        _warned = f"; {_fx['warned']}"
    # (Its count alone: "; 2 warnings", where the line runs too long.)
    _few = _warned.split(" in ", 1)[0]

    def _fits(*forms: str) -> str:
        # An `! ` line is never wrapped: the first form within 100 columns,
        # the last the shortest (`tjs fx-cash` lists the warnings; TJ-6178).
        lines = [_out.act(f, "tjs fx-cash") for f in forms]
        return next((x for x in lines if len(x) <= 100), lines[-1])
    if _fx is None:
        acts.append(_out.act("FX on foreign cash (line 15300) is "
                             "not in the rows", "tjs fx-cash"))
    elif _fx.get("ledger") == "v2" and _fx.get("status") == "computed":
        # Its tax inferred at an assumed rate, in the fewest words (`tjs
        # fx-cash` names the payments; TJ-6178).
        _r = (f"reportable {money(_fx['reportable'])}"
              + ("; tax assumed" if _fx.get("assumed_withholding") else ""))
        acts.append(_fits(f"FX on foreign cash (line 15300), not in the rows: {_r}{_warned}",
                          f"FX on foreign cash (line 15300), not in the rows: {_r}{_few}",
                          f"FX on cash (line 15300), not in rows: {_r}{_few}",
                          f"FX (line 15300), not in rows: {_r[11:]}{_few}"))
    elif _fx.get("ledger") == "v2":
        acts.append(_fits("FX on foreign cash (line 15300): not computed, not in the rows"
                          + _warned, "FX on foreign cash (line 15300): not computed, not in "
                          "the rows" + _few))
    elif _fx.get("active"):
        acts.append(_out.act("FX on foreign cash (line 15300): "
                             "not in the rows; its estimate is "
                             "NOT RELIABLE", "tjs fx-cash"))
    return acts


def _sum_view_acts(m: SumModel) -> List[str]:
    """The `! ` lines `tjs sum`'s default view prints after its data beside
    the model's own (`m.acts`), in its order: a column the width leaves out
    of the account tables (`_sum_left_out`), FOR THE RETURN's
    (`_sum_return_acts`) and the filing positions'. From the model, so
    `tjs estimate` prints them after its block as they are, never cut from
    the summary's text (backlog TJ-5676)."""
    from taxjson.lib import out as _out
    acts: List[str] = []
    dropped = _sum_left_out(m)
    if dropped:
        acts.append(_out.act(_sum_left_out_text(dropped), "tjs sum --json"))
    if m.filing_rows:
        acts += _sum_return_acts(m)
    if m.filing_positions:
        _rule = "wash-sale rule" if m.is_us else "superficial-loss rule"
        acts.append(_out.act(
            f"{_count_noun(len(m.filing_positions), 'loss', 'losses')} claimed "
            f"against the {_rule} (.tt ALLOWLOSS)", "tjs sum --details"))
    return acts


def _sum_estimate(m: SumModel, args: argparse.Namespace,
                  more: Optional[List[str]] = None) -> None:
    """The tax estimate block `tjs sum` prints after its data, from the
    model (`_print_tax_estimate`). `more`: `tjs estimate`'s default view,
    which prints the block alone (cmd_estimate): no blank line before it,
    and its closing pointer to the long form put in `more`."""
    st, taxable = m.settings, m.taxable_accounts
    _print_tax_estimate(
        m.cfg, m.est, m.base,
        other_income=m.other_income, other_losses=m.other_losses,
        deductions=m.deductions, carrying_charges=m.carrying_charges,
        lt_losses=m.lt_losses,
        amt_carryover=m.amt_carryover, carry_sources=m.carry_sources,
        province=getattr(args, "province", None),
        verbose=getattr(args, "verbose", False),
        **_withholding_of_year(
            m.cache, set(m.files) & taxable,
            m.year or st.year,
            m.foreign_by_account, m.foreign_by_security, rules=_view_income_rules(m.root)),
        root=m.root,
        year=m.year or st.year,
        accounts=_estimate_accounts(m.account_names, taxable),
        more=more)


def _sum_return_heading(read: List[str], names: Optional[Tuple[str, ...]], base: str,
                        fyear: Any, is_us: bool) -> str:
    """FOR THE RETURN's heading over the taxable accounts `read`; with
    ACCOUNT (`names`, `_accounts`'s), never read as the whole return: the
    taxable ones named, in the order given, and "not the whole return"
    ("FOR ACCOUNTS margin, beta — CAD (Schedule 3, tax year 2025; not the
    whole return)"), as `tjs gains-cra` heads the same figures (lib/
    gains_cra `_totals_heading`)."""
    form = "Form 8949 → Schedule D" if is_us else "Schedule 3"
    if names is None:
        return (f"FOR THE RETURN — taxable accounts ({', '.join(read)}), {base} "
                f"({form}, tax year {fyear})")
    shown = [n for n in names if n in read] or read
    return (f"FOR {'ACCOUNT' if len(shown) == 1 else 'ACCOUNTS'} {', '.join(shown)} — {base} "
            f"({form}, tax year {fyear}; not the whole return)")


def _estimate_accounts(names: Optional[Tuple[str, ...]],
                       taxable: Any) -> Optional[List[str]]:
    """The accounts an ACCOUNT's estimate covers, for its lines to name
    (`_print_tax_estimate` `accounts`): the taxable ones given, in order
    (else the names given); None for every account."""
    if names is None:
        return None
    return [n for n in names if n in taxable] or list(names)


def _estimate_scope(accounts: Optional[Sequence[str]]) -> str:
    """What an ACCOUNT's estimate line computed on its accounts adds: " for
    this account" (one name), " for these accounts" (two or more); "" for
    every account."""
    if not accounts:
        return ""
    return " for this account" if len(accounts) == 1 else " for these accounts"


def _estimate_title(title: str, accounts: Optional[Sequence[str]]) -> List[str]:
    """The estimate's first line: `title`; with ACCOUNT, the accounts it
    covers alone after it ("..., for accounts margin, beta only"),
    wrapped to the width (a long list)."""
    from taxjson.lib import out as _out
    if not accounts:
        return [title]
    return _out.wrap(f"{title}, for {'account' if len(accounts) == 1 else 'accounts'} "
                     f"{', '.join(accounts)} only", None)


def cmd_estimate(args: argparse.Namespace, *, federal_only: bool = False) -> None:
    """`tjs estimate`: the realized-gains summary table followed by
    the tax ESTIMATE for the year's investment income — the same code
    path `sum` uses for its estimate block (the two can never
    disagree): tax(other income + investment income) minus
    tax(other income), on the filing (wash-adjusted) basis, FTC from
    the books' actual TAX rows. ESTIMATE ONLY — never filing
    numbers.

    Essentials first (docs/output-style.md): the default view is the
    estimate block alone (the gains table is `tjs sum`) with the
    summary's act-on `! ` lines; --details and --json keep the summary
    first. The block and the `! ` lines come from the summary's model
    (build_sum, `_sum_estimate`, `_sum_view_acts`), never cut from its
    captured text (backlog TJ-5676).

    `federal_only`: close-year's estimate of the federal carry-forwards in
    a province taxjson does not model (`_estimate_run`), an argument where
    it was a hidden flag (TJ-5915)."""
    args.estimate = True
    if getattr(args, "json", False) or _details(args):
        cmd_summary(args, federal_only=federal_only)
        return
    m = build_sum(args, federal_only=federal_only)
    more: List[str] = []
    _sum_estimate(m, args, more=more)
    # The act-on lines, then the pointers to the long form.
    for ln in m.acts + _sum_view_acts(m):
        print(ln)
    for ln in more:
        print(ln.rstrip() + "; the return's lines: tjs sum")


class EstimateRun(NamedTuple):
    """The estimate as `tjs estimate --json` gives it (`_estimate_doc`):
    its document, and the messages it said on its stderr (cli/common
    `ChildMessage`, in order), which a caller relays (cli/common
    `relay_messages`) under the estimate's name, with `said`, what it said
    once (pipeline/run_state `NestedMarks`), which count as said when they
    are relayed (TJ-5950)."""
    doc: Dict[str, Any]
    messages: Tuple[ChildMessage, ...]
    said: Any = None


class EstimateFailed(Exception):
    """The estimate stopped (`_estimate_doc`): its exit code (2 for an
    input it cannot read) and what its error said (cli/common
    `_child_error`), for the caller's one error line."""

    def __init__(self, code: int, why: str) -> None:
        super().__init__(why)
        self.code, self.why = code, why


def _estimate_run(root: Path, *, other_income: Optional[float] = None,
                  other_losses: Optional[float] = None,
                  deductions: Optional[float] = None,
                  carrying_charges: Optional[float] = None,
                  province: Optional[str] = None,
                  federal_only: bool = False) -> Captured:
    """`tjs estimate --json` for the project `root`, run in this process as
    cli/main's dispatcher runs the command, as cli/carry_ledger `_ledger_run`
    runs the ledger: the dispatcher's
    checks that are the command's own (cli/command_checks: a flag of the
    other country, the last run with no input), then `cmd_estimate` under
    the command's guard, its document handed over as an object (TJ-5921)
    and its stderr captured, never wrapped, its exit code (pipeline/
    dispatch `run_captured`); what the caller said
    is not said again, and what it says counts as said for no one
    (pipeline/run_state `nested_command`) until its caller shows it (the
    result's `said`, run_state `relayed`). The checks of the project are
    the caller's, made of the same one. Each input is the flag of `tjs
    estimate` of that name, None where not given; `federal_only` an
    argument where it was a hidden flag (TJ-5915)."""
    from taxjson.cli.command_checks import _enforce_command_country, _refuse_no_input_books
    from taxjson.lib import out as _out
    from taxjson.lib.cli_diag import error, guard_main
    from taxjson.lib.corp_actions import ManifestError
    from taxjson.lib.exit_codes import EXIT_INPUT
    from taxjson.lib.json_input import InputFileError
    from taxjson.pipeline.dispatch import run_captured
    args = argparse.Namespace(
        dir=str(root), cmd="estimate", json=True, details=False, verbose=False,
        other_income=other_income, other_losses=other_losses, deductions=deductions,
        carrying_charges=carrying_charges, long_term_losses=None, province=province,
        func=cmd_estimate, relayed=True)

    def _command() -> Any:
        # (cli/main `_before_command`'s, then `_guarded_func`, and `_main`'s
        # word for a manifest)
        _enforce_command_country(args)
        _refuse_no_input_books(args)
        try:
            return guard_main("tjs estimate")(cmd_estimate)(args, federal_only=federal_only)
        except InputFileError as e:
            error("tjs estimate", str(e))
            raise SystemExit(EXIT_INPUT)
        except ManifestError as e:
            _out.show([_out.exit_text(f"tjs estimate: error: {e}")], sys.stderr)
            raise SystemExit(EXIT_INPUT)

    outer = run_state.current_cmd, run_state.current_details
    try:
        with run_state.nested_command() as said:
            run_state.current_cmd, run_state.current_details = "estimate", False
            run_state.begin_command()
            res = run_captured(_command)
        return res._replace(said=said)
    finally:
        run_state.current_cmd, run_state.current_details = outer


def _estimate_doc(root: Path, *, other_income: Optional[float] = None,
                  other_losses: Optional[float] = None,
                  deductions: Optional[float] = None,
                  carrying_charges: Optional[float] = None,
                  province: Optional[str] = None,
                  federal_only: bool = False) -> EstimateRun:
    """The estimate (`tjs estimate --json`) amt, instalments and close-year
    build on, read once and whole (`_estimate_run`, which takes the same
    inputs): its document and its messages, or EstimateFailed when it
    stops or prints no document. A function call where each ran a nested
    `tjs estimate --json` and read its output and stderr text (TJ-5915);
    the document an object, never its text (TJ-5921)."""
    from taxjson.cli.common import _child_error, child_messages
    from taxjson.lib.exit_codes import EXIT_FAILURE
    res = _estimate_run(root, other_income=other_income, other_losses=other_losses,
                        deductions=deductions, carrying_charges=carrying_charges,
                        province=province, federal_only=federal_only)
    if res.returncode != 0:
        # Not its notes (a balance it said something of): none is why it failed.
        why = "\n".join("\n".join((m.headline, *m.details)) for m in child_messages(res.stderr)
                        if not m.headline.startswith("tjs estimate: note:"))
        raise EstimateFailed(res.returncode, _child_error(why or res.stderr))
    doc = ((res.documents[0] or {}) if len(res.documents) == 1 and not res.stdout.strip()
           else None)
    if not isinstance(doc, dict):
        raise EstimateFailed(EXIT_FAILURE, "`tjs estimate --json` printed no document")
    return EstimateRun(doc, child_messages(res.stderr), res.said)


def _wrap_note(text: str, indent: str = "  ") -> str:
    """Report prose wrapped to the house width (lib/out: 100, or the
    terminal's) — the AMT explanation and the assumptions footer ran off
    the edge on any terminal while every table beside them was capped."""
    from taxjson.lib.out import fill
    return fill(text, indent=indent)


def _trace_bracket_rows(brackets, ti_base: float, ti_with: float):
    """[(band label, base tax, with tax)] over every band either run
    reaches, band by band — the two-column body of the --verbose trace.
    A band's label ends where the higher of the two incomes stops in
    it: a band only the base run reaches (an investment loss moving the
    WITH run down a bracket) is listed with 0.00 in WITH, so each column
    adds up to its total (backlog TJ-0472)."""
    from taxjson.lib.tax_estimate import bracket_slices
    base = {lo: (hi, rate, tax) for lo, hi, rate, tax
            in bracket_slices(ti_base, brackets)}
    with_ = {lo: (hi, rate, tax) for lo, hi, rate, tax
             in bracket_slices(ti_with, brackets)}
    rows = []
    for lo in sorted(set(base) | set(with_)):
        hi = max(x[0] for x in (base.get(lo), with_.get(lo)) if x)
        rate = (with_.get(lo) or base[lo])[1]
        hi_s = "inf" if hi == float("inf") else f"{M.shown(hi, 0):,.0f}"
        rows.append((f"{M.shown(lo, 0):,.0f}-{hi_s} @ {rate * 100:.2f}%",
                     (base.get(lo) or (0, 0, 0.0))[2],
                     (with_.get(lo) or (0, 0, 0.0))[2]))
    return rows


def _trace_table_lines(rows, money) -> List[str]:
    """Rows of the --verbose trace: label, BASE and WITH in fixed columns."""
    return [f"    {label:<34}{money(b):>14}{money(w):>14}" for label, b, w in rows]


def _est_row_lines(details: bool, label: str, amt: float, note: str = "",
                   short: Optional[str] = None) -> List[str]:
    """One figure row of the estimate, as its lines."""
    from taxjson.lib import out as _out
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    # The default view takes the row's `short` note (one line).
    if not details and short is not None:
        note = short
    # `  label  amount  [note]`: a long note wraps under itself.
    head = f"  {label:<30}{money(amt):>14}"
    if not note:
        _push(head)
        return lines
    for _ln in _out.wrap(note, None, head + "  ", " " * (len(head) + 2)):
        _push(_ln)
    return lines


def _est_notes_lines(r: Dict[str, Any], indent: str) -> List[str]:
    """The estimate's notes, a `- ` item each (--details)."""
    from taxjson.lib import out as _out
    lines: List[str] = []
    _push = lines.append
    for _n in r.get("notes") or []:
        for _ln in _out.wrap(_n, None, indent + "- ", indent + "  "):
            _push(_ln)
    return lines


def _assumes_lines(text: str, indent: str = "  ") -> List[str]:
    """The assumptions as a list under "Assumes:" (--details)."""
    from taxjson.lib import out as _out
    lines: List[str] = []
    _push = lines.append
    # "Assumes: a; b; c." as a list — split on the top-level "; "
    # only (a parenthesis may hold its own).
    body = text[len("Assumes:"):].strip() if text.startswith(
        "Assumes:") else text
    parts, depth, cur = [], 0, ""
    for i, ch in enumerate(body):
        depth += (ch == "(") - (ch == ")")
        if ch == ";" and depth == 0 and body[i + 1:i + 2] == " ":
            parts.append(cur.strip())
            cur = ""
            continue
        cur += ch
    parts.append(cur.strip().rstrip("."))
    _push(indent + "Assumes:")
    for _p in parts:
        if _p:
            for _ln in _out.wrap(_p, None, indent + "- ",
                                 indent + "  "):
                _push(_ln)
    return lines


def _est_tail_lines(res: Dict[str, Any], yr: Any, assumes: str,
                    more: Optional[List[str]] = None) -> List[str]:
    """The default view's closing lines: a rate-table mismatch and
    provisional carryovers to act on, the one-line assumptions and
    the pointer to the notes behind --details (put in `more` instead,
    when given: `tjs estimate` prints it last, `_sum_estimate`)."""
    from taxjson.lib import out as _out
    lines: List[str] = []
    _push = lines.append
    if yr is not None and str(res.get("vintage")) != str(yr):
        _push(_out.act(f"Tax year {yr} uses the {res.get('vintage')} "
                       f"rate tables", "tjs estimate --details"))
    # Carryovers read from a lock taken before its year ended are
    # provisional: one line, the note behind --details (issue #55).
    _pl = (res.get("carry_sources") or {}).get("partial_lock")
    if _pl:
        _push(_out.act(f"Carryovers come from the {_pl} lock, taken "
                       f"before {_pl} ended: provisional",
                       "tjs estimate --details"))
    n = len(res.get("notes") or [])
    _push("")
    _push(assumes)
    (_push if more is None else more.append)(_out.details_hint(
        "tjs estimate --details", "assumptions" + (f", {n} note(s)" if n else "")))
    return lines


def _estimate_tail(r: Dict[str, Any], year: Any, details: bool, short: str,
                   assumes: Optional[str] = None,
                   more: Optional[List[str]] = None) -> List[str]:
    """The estimate's closing lines: with --details the notes and the
    assumptions (`assumes`, else the result's own) after a blank line;
    else the default view's tail, its assumptions the one line `short`
    (`more`: `_est_tail_lines`')."""
    if not details:
        return _est_tail_lines(r, year, short, more)
    return ([""] + _est_notes_lines(r, "  ")
            + _assumes_lines(r["assumptions"] if assumes is None else assumes))


def _ca_rows(r: Dict[str, Any], est: Dict[str, float], other_income: float, details: bool,
             RATE_VINTAGE: Any, accounts: Optional[Sequence[str]] = None
             ) -> Tuple[List[str], str, str]:
    """Canada: the title (with ACCOUNT, the `accounts` it covers alone)
    and the legend, then the figure rows (the income, the gains, the
    dividends and their foreign tax credit, the deductions). With them,
    the 15% and the credit's basis the --verbose trace names."""
    from taxjson.lib import tax_estimate as _TE
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    lines += _estimate_title(f"TAX ESTIMATE — canada/{r['province']}, rates vintage "
                             f"{RATE_VINTAGE}", accounts)
    if not details:
        # The legend, directly above the rows it explains.
        _push("ESTIMATE ONLY, not filing numbers: taxable accounts "
              "only; [ ] says how an amount was built.")
    else:
        _push("ESTIMATE ONLY, not filing numbers; taxable accounts "
              "only.")
        _push("")
    _ftc_src = str(r.get("ftc_source") or "")
    # The foreign tax counted and, when the T2209 / T2036 limits
    # leave some of it uncredited, what the credits take (backlog
    # TJ-0367).
    _ftc_tax = float(r.get("foreign_tax_creditable",
                           r.get("ftc_assumed")) or 0.0)
    _ftc_cr = float(r.get("ftc_federal", _ftc_tax) or 0.0) + float(
        r.get("ftc_provincial") or 0.0)
    _ftc_part = (f"FTC {money(_ftc_cr)} of {money(_ftc_tax)}"
                 if _ftc_tax - _ftc_cr > 0.005
                 else f"FTC {money(_ftc_tax)}")
    _ftc_split = (f"; credited: federal {money(r['ftc_federal'])} "
                  f"(T2209), {r['province']} "
                  f"{money(r.get('ftc_provincial') or 0.0)} (T2036)"
                  if _ftc_tax - _ftc_cr > 0.005
                  or float(r.get("ftc_provincial") or 0.0) > 0.005
                  else "")
    # Which part of the foreign tax the TAX rows hold and which is
    # the 15% assumption: "from the TAX rows" named an assumed
    # credit actual (backlog TJ-0422).
    _pct15 = _TE.fmt_pct(_TE.CA_FOREIGN_WITHHOLDING)
    _basis = r.get("ftc_basis") or ("tax_rows"
                                    if _ftc_src.startswith("actual")
                                    else "assumed")
    # Of the TAX rows counted, some inferred from a dividend's net at an
    # assumed rate: never named actual (TJ-5548).
    _inf_note = (f", some inferred at {_pct15}"
                 if r.get("foreign_tax_rows_inferred") else "")
    if _basis == "tax_rows_and_assumed":
        _ftc_short = (f"[{_ftc_part}: TAX rows "
                      f"{money(r.get('foreign_tax_from_rows') or 0.0)}"
                      f"{_inf_note} + assumed {_pct15} "
                      f"{money(r.get('foreign_tax_by_assumption') or 0.0)}]")
    elif _basis == "tax_rows":
        _ftc_short = f"[{_ftc_part}, from the TAX rows{_inf_note}]"
    else:
        _ftc_short = (f"[{_ftc_part}, assumed {_pct15}"
                      + ("; none on spin-off shares"
                         if float(r.get("foreign_div_noncash") or 0.0)
                         > 0.005 else "") + "]")
    # The eligible dividends taxed: compensation paid on a short
    # above the dividends received is not negative income (backlog
    # TJ-0727).
    _elig = float(r.get("eligible_dividends", est["div_ca"]))
    _elig_x = float(r.get("eligible_compensation_excess") or 0.0)
    _elig_floor = (f"; net {money(-_elig_x)}: compensation paid "
                   f"above the dividends is not deducted"
                   if _elig_x > 0.005 else "")
    rows = [
        ("Other income", other_income, ""),
        ("Capital gains (taxable)", r["taxable_gain"],
         f"[{money(est['realized'])} realized"
         + (f" + {money(r['capital_gains_dividends'])} box 18"
            if r.get("capital_gains_dividends") else "")
         + f" - {money(r['losses_applied'])} other losses, "
           f"x{_TE.fmt_pct(_TE.CA_INCLUSION)}]"),
    ] + ([("Capital-gains dividends", r["capital_gains_dividends"],
           "[T5 box 18, line 17400: in the gains above, not "
           "grossed up]", "[T5 box 18: in the gains above]")]
         if r.get("capital_gains_dividends") else []) + [
        ("Eligible dividends (grossed)", r["grossed_eligible"],
         f"[{money(_elig)} x{_TE.CA_ELIGIBLE_GROSSUP:g}, "
         f"Canadian issuers, "
         f"trust distributions included{_elig_floor}]",
         f"[{money(_elig)} x{_TE.CA_ELIGIBLE_GROSSUP:g}"
         f"{_elig_floor}]"),
        ("Foreign dividends", est["div_foreign"],
         f"[{_ftc_part} — "
         f"{r.get('ftc_source') or 'assumed ' + _pct15}"
         f"{_ftc_split}]",
         _ftc_short),
        ("Payments in lieu", est["pil"], ""),
    ] + ([("Crypto staking (ordinary)", r["staking"],
           "[no withholding, no FTC]")]
         if r.get("staking") else []) \
      + ([("Deductions", -r["deductions"],
           "[lines 20700-23500, e.g. RRSP 20800; in full under AMT]",
           "[lines 20700-23500]")]
         if r.get("deductions") else []) \
      + ([("Carrying charges", -r["carrying_charges"],
           f"[line 22100; "
           f"{_TE.fmt_pct(_TE.CA_AMT_CARRYING_CHARGE_ALLOWANCE)} under "
           f"AMT]")]
         if r.get("carrying_charges") else [])
    for label, amt, note, *short in rows:
        lines += _est_row_lines(details, label, amt, note, *short)
    return lines, _pct15, _basis


def _ca_tax_lines(r: Dict[str, Any], base_cur: str, details: bool) -> List[str]:
    """Canada: the tax with and without the investments, and the headline."""
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    _push("")
    lines += _est_row_lines(details, "Tax with investments", r['tax_with']['total'],
                            f"federal {money(r['tax_with']['federal'])} + "
                            f"{r['province']} {money(r['tax_with']['provincial'])}")
    lines += _est_row_lines(details, "Tax on other income alone", r['tax_base']['total'], "")
    _push(f"  => ESTIMATED TAX ON INVESTMENT INCOME: "
          f"{money(r['estimated_tax'])} {base_cur}"
          + (f"  ({r['avg_rate_pct']:.1f}% of "
             f"{money(r['investment_income'])})"
             if r["avg_rate_pct"] is not None else ""))
    if r["estimated_tax"] < -0.005 and not details:
        _push("  (negative: a saving — the dividend tax credit "
              "exceeds the tax on the grossed-up dividends)")
    elif r["estimated_tax"] < -0.005:
        # Signed (R1-47): eligible dividends at a low bracket earn
        # more credit than the tax on their grossed-up amount.
        _push(_wrap_note(
            f"Negative = a saving: the investment income lowers the "
            f"tax on the other income by "
            f"{money(-r['estimated_tax'])} (the dividend tax credit "
            f"exceeds the tax on the grossed-up dividends)."))
    return lines


def _ca_losses_lines(r: Dict[str, Any], root: Optional[Path], cfg: Dict[str, Any], year: Any,
                     other_losses: float, _g: str, scope: str = "") -> List[str]:
    """Canada: the unused losses (`scope`, `_estimate_scope`: " for this
    account" / " for these accounts" with ACCOUNT, computed on them) and
    the net capital losses carried in (a
    lock's or the one entered: the person's, never scoped) (the
    carry-back read first: it may warn)."""
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    # The part of the year's loss [carryover] claimed carries back
    # (T1A) does not carry forward: close-year's lock and
    # `tjs carryover` take it out (backlog TJ-0084).
    _line = _unused_losses_line(root, cfg, year, r, money, _g, scope)
    if _line:
        _push(_line)
    _ls = (r.get("carry_sources") or {}).get("other_losses")
    if _ls and other_losses:
        _push(f"  Net capital losses carried in:{_g}"
              f"{money(other_losses)} — from {_ls}")
        most = r.get("losses_applicable") or 0.0
        if most > 0.005:
            # Whose amount the gains above are net of (backlog TJ-6558).
            _push(f"  Net capital losses applied:   {_g}{money(r['losses_applied'])} — "
                  + (f"[carryover] claimed for {year}; up to {money(most)} could be"
                     if r.get("losses_applied_from") == "claimed" else
                     "the most the gain allows ([carryover] claimed sets less)"))
    elif not _ls and year:
        # No lock before the year carried one and none was entered:
        # the 0 is the default, said, and where the books' figure
        # is — as the US estimate says it (backlog TJ-0612).
        _push(f"  Net capital losses carried in:{_g}{money(0.0)} — no "
              f"close-year lock before {year} and none entered: see "
              f"`tjs carryover`")
    return lines


def _ca_trace(r: Dict[str, Any], est: Dict[str, float], other_income: float, _pct15: str,
              _basis: str) -> List[str]:
    """Canada, --verbose: the CALCULATION TRACE, BASE against WITH,
    federal then provincial."""
    from taxjson.lib import tax_estimate as _TE
    from taxjson.lib import out as _out
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    from taxjson.lib.tax_estimate import (CA_FED_BPA,
                                          CA_FED_BRACKETS,
                                          CA_PROVINCES)
    tw, tb = r["trace_with"], r["trace_base"]
    provt = CA_PROVINCES[r["province"]]
    _push(f"\n  CALCULATION TRACE — BASE (other income only) "
          f"vs WITH investments")
    _push(_out.fill(
          f"Taxable income: BASE {money(tb['ti'])} | WITH "
          f"{money(tw['ti'])} = "
          f"{money(other_income + est['pil'] + r.get('staking', 0.0) - r.get('deductions', 0.0) - r.get('carrying_charges', 0.0))}"
          f" ordinary (after deductions) + {money(r['taxable_gain'])} taxable gains"
          f" + {money(r['grossed_eligible'])} grossed dividends"
          f" + {money(est['div_foreign'])} foreign",
          None, "  ", "    "))
    _push(f"  {'FEDERAL':<36}{'BASE':>14}{'WITH':>14}")
    lines += _trace_table_lines(
        _trace_bracket_rows(CA_FED_BRACKETS, tb["ti"], tw["ti"]),
        money)
    lines += _trace_table_lines([
        (f"BPA credit ({M.shown(CA_FED_BPA, 0):,.0f} max @ "
         f"{CA_FED_BRACKETS[0][1] * 100:g}%)",
         -tb["fed_bpa"], -tw["fed_bpa"]),
        (f"DTC {_TE.fmt_pct(_TE.CA_FED_DTC_ELIGIBLE)} x "
         f"{money(r['grossed_eligible'])}",
         -tb["fed_dtc"], -tw["fed_dtc"]),
        # The credit's source, as the summary line says: the
        # actual TAX rows capped at 15%, or the 15% assumption
        # (a fixed "15% x" label contradicted it, R1-224).
        # The federal credit stops at the T2209 limit
        # (backlog TJ-0367): the row says so, with the tax.
        (f"FTC T2209 limit, tax {money(tw['foreign_tax'])}"
         if tw.get("foreign_tax", tw["fed_ftc"])
         - tw["fed_ftc"] > 0.005
         # Rows and the assumption both: the row says so
         # (backlog TJ-0422); the assumption alone is on the
         # dividends less a spin-off's deemed one.
         else (f"FTC TAX rows, max {_pct15} x "
               + money(est['div_foreign'])
               if _basis == "tax_rows"
               else f"FTC rows+assumed, max {_pct15} x "
               + money(est['div_foreign'])
               if _basis == "tax_rows_and_assumed"
               else f"FTC {_pct15} x "
               + money(est['div_foreign']
                       - float(r.get("foreign_div_noncash")
                               or 0.0))),
         -tb["fed_ftc"], -tw["fed_ftc"]),
        ("= FEDERAL", r["tax_base"]["federal"],
         r["tax_with"]["federal"]),
    ], money)
    _push(f"  {r['province']}")
    lines += _trace_table_lines(
        _trace_bracket_rows(provt["brackets"], tb["ti"],
                            tw["ti"]), money)
    lines += _trace_table_lines(
        [(f"BPA credit ({M.shown(provt['bpa'], 0):,.0f} @ "
          f"{provt['brackets'][0][1] * 100:.2f}%)",
          -tb["prov_bpa"], -tw["prov_bpa"]),
         ("= basic tax", tb["prov_basic"], tw["prov_basic"])]
        + [(f"surtax {rate * 100:.0f}% of basic over {M.shown(thr, 0):,.0f}",
            ab, aw)
           for (thr, rate, ab), (_t2, _r2, aw)
           in zip(tb["surtax_parts"], tw["surtax_parts"])]
        + [(f"DTC {provt['dtc_eligible'] * 100:.2f}% x "
            f"{money(r['grossed_eligible'])}",
            -tb["prov_dtc"], -tw["prov_dtc"])]
        + ([("FTC not used federally (T2036)",
             -tb.get("prov_ftc", 0.0), -tw.get("prov_ftc", 0.0))]
           if tw.get("prov_ftc", 0.0) > 0.005 else [])
        + ([("Ontario Health Premium", tb["prov_ohp"],
             tw["prov_ohp"])] if provt.get("health_premium")
           else [])
        + [(f"= {r['province']}", r["tax_base"]["provincial"],
            r["tax_with"]["provincial"])], money)
    lines += _trace_table_lines(
        [("TOTAL", r["tax_base"]["total"],
          r["tax_with"]["total"])], money)
    _push(f"    => WITH - BASE = {money(r['estimated_tax'])} "
          f"estimated tax on investment income"
          + (" (negative: a saving)"
             if r["estimated_tax"] < -0.005 else ""))
    return lines


def _instalment_lines(root: Path, r: Dict[str, Any], year: Any, _h: str) -> List[str]:
    """Canada: the instalments, when the year requires them (the
    [instalments] configuration read first: it may refuse)."""
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    _icfg = _instalment_config(root, year)
    _idoc = _instalments_doc(root, r, year, _icfg)
    if _idoc and _idoc["required_at_all"]:
        _push("")
        _push(f"{_h}INSTALMENTS — {_idoc['basis'].replace('_', '-')} "
              f"option (Mar/Jun/Sep/Dec 15)")
        _push(f"  {'Required this year':<30}"
              f"{money(_idoc['required_total']):>14}")
        _push(f"  {'Paid to date':<30}"
              f"{money(_idoc['paid_total']):>14}")
        _push(f"  {'Net instalment interest':<30}"
              f"{money(_idoc['net_interest']):>14}"
              + (f"  [+ penalty "
                 f"{money(_idoc['penalty'])}]"
                 if _idoc["penalty"] > 0.005 else ""))
        if _idoc["remaining_dates"]:
            _push(f"  {'=> next due ' + _idoc['remaining_dates'][0]:<30}"
                  f"{money(_idoc['per_remaining_date'] or 0.0):>14}"
                  f"  [tjs instalments]")
        else:
            from taxjson.lib.instalment_rates import balance_due_label
            # The instalments still behind, not the balance
            # owed at filing: the year's tax less what was paid
            # is more than this (backlog TJ-0146).
            _push(f"  {'=> instalments behind':<30}"
                  f"{money(_idoc['shortfall']):>14}"
                  f"  [due with the balance "
                  f"{balance_due_label()}; tjs instalments]")
    return lines


def _us_lines(r: Dict[str, Any], est: Dict[str, float], other_income: float,
              other_losses: float, lt_losses: float, year: Any, base_cur: str, details: bool,
              _g: str, RATE_VINTAGE: Any, accounts: Optional[Sequence[str]] = None
              ) -> List[str]:
    """US: the title (with ACCOUNT, the `accounts` it covers alone) and
    the legend, the figure rows, the tax lines and the capital loss
    carryovers (the unused losses "for this account" / "for these
    accounts" with ACCOUNT, `_estimate_scope`)."""
    from taxjson.lib import tax_estimate as _TE
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    st_in, lt_in = r["st_input"], r["lt_input"]
    lines += _estimate_title(f"TAX ESTIMATE — usa (single, standard deduction), rates "
                             f"vintage {RATE_VINTAGE}", accounts)
    if not details:
        _push("ESTIMATE ONLY, not filing numbers: taxable accounts "
              "only; [ ] says how an amount was built.")
    else:
        _push("ESTIMATE ONLY, not filing numbers; taxable accounts "
              "only.")
        _push("")
    rows = [
        ("Other income", other_income, ""),
        ("Short-term gains (net)", r["st_net"],
         f"[{money(st_in)} before carryovers; short-term "
         f"carryover {money(r.get('carryover_short_term', 0.0))}]",
         f"[{money(st_in)} less carryover "
         f"{money(r.get('carryover_short_term', 0.0))}]"),
        ("Long-term gains (net)", r["lt_net"],
         f"[{money(lt_in)} before carryovers; long-term "
         f"carryover {money(r.get('carryover_long_term', 0.0))}]",
         f"[{money(lt_in)} less carryover "
         f"{money(r.get('carryover_long_term', 0.0))}]"),
        ("Qualified dividends",
         est["div_ca"] + est["div_foreign"], ""),
        # What the computation counts: compensation paid on a short
        # is not subtracted (backlog TJ-1318).
        ("Payments in lieu",
         est["pil"] + float(r.get("pil_paid_not_deducted") or 0.0),
         "[ordinary]"),
    ] + ([("Paid on short sales", -float(r["pil_paid_not_deducted"]),
           "[not deducted: Schedule A only]")]
         if r.get("pil_paid_not_deducted") else []) + (
        [("Crypto staking", est["staking"], "[ordinary]")]
        if est.get("staking") else [])
    for label, amt, note, *short in rows:
        lines += _est_row_lines(details, label, amt, note, *short)
    _push("")
    _push(f"  Tax with investments:{_g}{money(r['tax_with']['total'])}"
          f" + NIIT {money(r['niit'])}")
    _push(f"  Tax on other income alone:{_g}"
          f"{money(r['tax_base']['total'])}")
    _push(f"  => ESTIMATED TAX ON INVESTMENT INCOME: "
          f"{money(r['estimated_tax'])} {base_cur}"
          + (f"  ({r['avg_rate_pct']:.1f}% of "
             f"{money(r['investment_income'])})"
             if r["avg_rate_pct"] is not None else ""))
    if r["ordinary_offset"]:
        _push(f"  Ordinary income offset by losses:{_g}"
              f"{money(r['ordinary_offset'])}{_g}(max "
              f"{M.shown(_TE.US_ORDINARY_LOSS_CAP, 0):,.0f})")
    if r["losses_unused"]:
        _push(f"  Unused capital losses{_estimate_scope(accounts)}:"
              f"{_g}{money(r['losses_unused'])}"
              f"{_g}(carry forward"
              + (f"; {money(r['offset_used_for_carryover'])} deducted: "
                 f"[carryover] claimed {year}"
                 if r.get("offset_used_from") == "claimed" else "")
              + ")")
    _ls = (r.get("carry_sources") or {}).get("other_losses")
    if _ls and (other_losses or lt_losses):
        _push(f"  Capital loss carryovers in:{_g}short-term "
              f"{money(other_losses)}, long-term {money(lt_losses)}"
              f" — from {_ls}")
    elif not _ls and year:
        # No lock before the year carried one and none was entered:
        # the 0 is the default, said, and where the books' figure is
        # (backlog TJ-0470).
        _push(f"  Capital loss carryovers in:{_g}{money(0.0)} — no "
              f"close-year lock before {year} and none entered: "
              f"see `tjs carryover`")
    return lines


def _us_trace(r: Dict[str, Any], other_income: float) -> List[str]:
    """US, --verbose: the CALCULATION TRACE, the ordinary and the
    stacked preferential brackets, the ceiling and the NIIT."""
    from taxjson.lib import tax_estimate as _TE
    from taxjson.lib import out as _out
    money = fmt_money
    lines: List[str] = []
    _push = lines.append
    from taxjson.lib.tax_estimate import (US_NIIT_MAGI_THRESHOLD,
                                          US_ORD_BRACKETS,
                                          US_STD_DEDUCTION,
                                          stacked_slices)
    tw, tb = r["trace_with"], r["trace_base"]
    _push(f"\n  CALCULATION TRACE — BASE (other income only) "
          f"vs WITH investments")
    _push(f"  Ordinary taxable: BASE {money(tb['ord_taxable'])} "
          f"({money(other_income)} - "
          f"{money(US_STD_DEDUCTION)} std deduction) | WITH "
          f"{money(tw['ord_taxable'])}")
    _push(f"  {'ORDINARY':<36}{'BASE':>14}{'WITH':>14}")
    lines += _trace_table_lines(
        _trace_bracket_rows(US_ORD_BRACKETS, tb["ord_taxable"],
                            tw["ord_taxable"]), money)
    lines += _trace_table_lines(
        [("= ORDINARY", r["tax_base"]["ordinary"],
          r["tax_with"]["ordinary"])], money)
    _push(f"  PREFERENTIAL — {money(tw['pref_taxable'])} "
          f"(LT + qualified) STACKED from "
          f"{money(tw['ord_taxable'])}:")
    from taxjson.lib.tax_estimate import US_LTCG_BRACKETS
    for lo, hi, rate, tax in stacked_slices(
            tw["ord_taxable"], tw["pref_taxable"],
            US_LTCG_BRACKETS):
        hi_s = ("inf" if hi == float("inf") else f"{M.shown(hi, 0):,.0f}")
        _push(f"    {f'{M.shown(lo, 0):,.0f}-{hi_s} @ {rate * 100:.0f}%':<34}"
              f"{'':>14}{money(tax):>14}")
    if tw.get("ceiling"):
        # The worksheet's last lines (backlog TJ-0509): all of
        # the taxable income at the ordinary rates is less.
        _push(_out.fill(
              f"Ceiling (Pub 505 Worksheet 2-7 lines 39-40): "
              f"{money(tw['ord_taxable'] + tw['pref_taxable'])} "
              f"all at the ordinary rates is "
              f"{money(tw['all_ordinary'])}, less than "
              f"{money(r['tax_with']['ordinary'])} + "
              f"{money(tw['pref_stacked'])} stacked: the tax is "
              f"the ceiling", None, "  ", "    "))
        lines += _trace_table_lines(
            [("= PREFERENTIAL", r["tax_base"]["preferential"],
              r["tax_with"]["preferential"])], money)
    _niit = _TE.fmt_pct(_TE.US_NIIT_RATE)
    _push(_out.fill(
          f"NIIT: {_niit} x min(investment income, MAGI "
          f"{money(r['magi'])} - "
          f"{money(US_NIIT_MAGI_THRESHOLD)}) = "
          f"{_niit} x {money(r['niit_base'])} = {money(r['niit'])}",
          None, "  ", "    "))
    lines += _trace_table_lines(
        [("TOTAL (before NIIT)", r["tax_base"]["total"],
          r["tax_with"]["total"])], money)
    _push(f"    => WITH - BASE + NIIT = "
          f"{money(r['estimated_tax'])} estimated tax on "
          f"investment income")
    return lines


def _print_tax_estimate(cfg: Dict[str, Any], est: Dict[str, float],
                        base_cur: str, *, other_income: float,
                        other_losses: float,
                        province: Optional[str],
                        deductions: float = 0.0,
                        carrying_charges: float = 0.0,
                        lt_losses: float = 0.0,
                        verbose: bool = False,
                        actual_withheld: Optional[float] = None,
                        root: Optional[Path] = None,
                        year: Optional[Any] = None,
                        amt_carryover: Optional[Dict[int, float]] = None,
                        carry_sources: Optional[Dict[str, Any]] = None,
                        withheld_assumed: float = 0.0,
                        foreign_div_noncash: float = 0.0,
                        withholding_by_security=None,
                        withheld_inferred: Optional[float] = None,
                        accounts: Optional[Sequence[str]] = None,
                        more: Optional[List[str]] = None
                        ) -> None:
    """Marginal tax-estimate block under `tjs sum` — TAXABLE
    accounts only, incremental on top of --other-income. Assumptions
    are printed with the numbers; these are never filing figures.
    `verbose` appends the CALCULATION TRACE: every bracket slice,
    credit and surtax tier for the base and with-investments runs.
    Every printed rate is read from lib/tax_estimate's constants (the
    ones tax-logic states), never a literal. Each part returns its
    lines and is printed as soon as it is built: the carry-back's
    warning and an [instalments] refusal follow the lines before them.
    `accounts` (an ACCOUNT's, `_estimate_accounts`): the title names
    them, and the lines computed on them (the unused losses, the AMT)
    say "for this account" / "for these accounts" (`_estimate_scope`);
    None for every account. `more`: the block alone, as `tjs estimate`'s
    default view prints it (`_sum_estimate`): no blank line before it, its
    closing pointer put in `more`.
    """
    r = _tax_estimate_result(cfg, est, other_income=other_income,
                             other_losses=other_losses, province=province,
                             actual_withheld=actual_withheld,
                             withheld_assumed=withheld_assumed,
                             withheld_inferred=withheld_inferred,
                             foreign_div_noncash=foreign_div_noncash,
                             withholding_by_security=withholding_by_security,
                             deductions=deductions,
                             carrying_charges=carrying_charges,
                             lt_losses=lt_losses,
                             amt_carryover=amt_carryover,
                             carry_sources=carry_sources)
    # The result carries the vintage apply_vintage() actually selected
    # for the project year — never the import-time module default.
    RATE_VINTAGE = r.get("vintage", "?")
    # Essentials first (docs/output-style.md): the figures and a legend;
    # the notes, the assumptions and the AMT explanation with --details
    # (the --verbose calculation trace is the most detailed view).
    details = run_state.current_details or verbose
    # The default view's figure lines keep a column gap after the label
    # and its sub-headings start the line, so they read as a block of
    # figures (lib/out.classify); --details keeps the long layout.
    _g = " " if details else "  "
    _h = "  " if details else ""

    def _put(part_lines: List[str]) -> None:
        for _ln in part_lines:
            print(_ln)

    if more is None:
        print()
    if r["country"] == "canada":
        lines, _pct15, _basis = _ca_rows(r, est, other_income, details, RATE_VINTAGE,
                                         accounts)
        _put(lines)
        _put(_ca_tax_lines(r, base_cur, details))
        _put(_ca_losses_lines(r, root, cfg, year, other_losses, _g,
                              _estimate_scope(accounts)))
        _put(_ca_amt_lines(r, base_cur, details, _h,
                           "," + _estimate_scope(accounts) if accounts else ""))
        if verbose:
            _put(_ca_trace(r, est, other_income, _pct15, _basis))
        if root is not None:
            _put(_instalment_lines(root, r, year, _h))
        # The trust gross-up is stated on the default view too
        # (owner decision A2-0828, CA-EST-TRUST).
        _put(_estimate_tail(r, year, details, "Assumes Canadian dividends (trusts' too) "
                            "eligible; no interest, FX on cash or slip gains", more=more))
        return
    _put(_us_lines(r, est, other_income, other_losses, lt_losses, year, base_cur, details, _g,
                   RATE_VINTAGE, accounts))
    if verbose:
        _put(_us_trace(r, other_income))
    _put(_estimate_tail(r, year, details, "Assumes single filer, standard deduction, "
                        "qualified dividends; no state tax, no §988 FX",
                        "Assumes: single filer, standard deduction, all "
                        "dividends QUALIFIED, no foreign tax credit, no state "
                        "tax; §1256 contracts (futures, index options) split "
                        "60/40 long-/short-term (Form 6781), with no year-end "
                        "marking or loss carryback; interest income and the "
                        "§988 result on foreign currency (`tjs fx-cash`) "
                        "not included.", more=more))


def _carry_back_or_warn(root: Optional[Path], cfg: Dict[str, Any], year: Any,
                        est: Dict[str, Any]) -> CarryBack:
    """Of the estimate's unused capital losses (Canada), the part
    [carryover] claimed carries back (T1A), as `tjs carryover` folds
    it: what the estimate prints and its --json carries
    (`losses_carried_back`; backlog TJ-0084, TJ-0226). 0.0 with no
    claim under an earlier year (the ledger is not built then); `unknown`,
    with a warning, when the ledger that decides it cannot be used
    (backlog TJ-1422). A warning too when it left sales out (TJ-1436). The
    headlines hold the command and the reason, in that order: the default
    view drops details and cuts a line at the width (TJ-1443). `losses_unused`
    and not `losses_created`: a carried-in balance can carry back in a year
    with no loss, when the lock before it recorded none (TJ-1454)."""
    from taxjson.lib import out as _out
    from taxjson.lib.carry_back import left_out_text
    unused = est["losses_unused"]
    stale = None if root is None else _stale_opening(
        root, (est.get("carry_sources") or {}).get("other_losses"))
    if stale:
        # The balance carried in is a stale lock's: no carry-forward to
        # print or lock, whatever the claims (backlog TJ-4883).
        _out.warn(f"the net capital loss carried in is a stale lock's: {stale}",
                  prog=_cmd_prog())
        return CarryBack(unknown=stale)
    gap, missed = (None, None) if root is None else _lock_gap(
        root, year, (est.get("carry_sources") or {}).get("other_losses"),
        asks=bool(unused) and _claims_back(cfg, year))
    if gap:
        _out.warn(gap, prog=_cmd_prog())
        return CarryBack(unknown=gap)
    if missed:
        _out.note(missed, prog=_cmd_prog())
    _later = _typed_later(cfg, year, est)
    if _later:
        _out.note(_later, prog=_cmd_prog())
    if not unused or root is None or not _claims_back(cfg, year):
        return CarryBack()
    try:
        cb = _carry_back(root, int(year),
                         float(est.get("losses_created") or 0.0),
                         balance=float(unused),
                         opening=est.get("losses_opening") or 0.0,
                         typed=_typed_opening(
                             (est.get("carry_sources") or {}).get("other_losses")))
    except LedgerUnavailable as e:
        _out.warn(f"carry-back of this year's loss unknown (`tjs carryover`): "
                  f"{e}", prog=_cmd_prog())
        return CarryBack(unknown=str(e))
    left_out = _left_out_shown(root, cfg, year, cb)
    if left_out:
        # "this year's loss" only where the year has one: a year with a
        # balance carried in and no loss of its own can carry back once a
        # left-out sale makes one (backlog TJ-1488).
        what = ("carry-back of this year's loss" if (est.get("losses_created") or 0.0)
                > 0.005 else "this year's carry-back")
        _out.warn(f"{what} may change (`tjs "
                  f"carryover`): sales with an unknown cost left out, "
                  f"{left_out_text(left_out)}", prog=_cmd_prog(),
                  details=["`tjs close-year` stops on this until they have a "
                           "cost, or locks the split with --force."])
    for _h in cb.not_in_nets or []:
        # Not "carry-back of this year's loss": `tjs close-year` relays this
        # one, where `tjs carryover` used to refuse the entries (TJ-4886).
        from taxjson.lib.carry_back import not_in_nets_text
        _out.warn(f"the balance carried in and [carryover] carried_back differ "
                  f"on these books' nets (`tjs carryover`): "
                  f"{not_in_nets_text(_h)}", prog=_cmd_prog())
    for _said in cb.grown or []:
        _out.warn(f"{_said} (`tjs carryover`)", prog=_cmd_prog())
    for _said in filter(None, (cb.whole, cb.empty, cb.from_lock)):
        _out.note(_said, prog=_cmd_prog())
    from taxjson.lib.carry_back import trim_to
    back = min(cb.amount, unused)
    return cb._replace(amount=back, to=trim_to(cb.to, back) or None)


def _typed_later(cfg: Dict[str, Any], year: Any, est: Dict[str, Any]) -> str:
    """lib/carry_back `typed_later_text` of the project; "" where [carryover]
    carried_back has the year's own entry."""
    from taxjson.lib.carry_back import typed_later_text
    from taxjson.lib.project_tables import carried_back_entries, claimed_losses
    if year is None:
        return ""
    return typed_later_text(
        claimed_losses(cfg)[0], int(year), (est.get("losses_applied") or 0.0) > 0.005,
        (est.get("losses_created") or 0.0) > 0.005
        and int(year) not in carried_back_entries(cfg)[0])


def _left_out_shown(root: Optional[Path], cfg: Dict[str, Any], year: Any,
                    cb: CarryBack) -> Any:
    """`cb.incomplete` as a person should read it: the return in the year's own
    lock holds the year's own sales, so finding a cost for one moves nothing
    (backlog TJ-1490). `--json` keeps all of it: a plain re-close folds on the
    books, and stops on it."""
    from taxjson.lib.carry_back import filed_left_out
    if cb.incomplete and _own_filed_lock(root, cfg, year):
        return filed_left_out(cb.incomplete, int(year))
    return cb.incomplete


def _filed_lock_line(root: Optional[Path], cfg: Dict[str, Any], year: Any,
                     money: Any, gap: str) -> str:
    """A line beside the books' split, which matches no return when the year's
    own lock records another (backlog TJ-1489)."""
    ncl = _own_filed_lock(root, cfg, year)
    if not ncl or "filed_gain" not in ncl:
        return ""
    return (f"  Locked for {year}:{gap}{money(float(ncl.get('closing') or 0.0))}"
            f"{gap}(carry forward; "
            f"{money(float(ncl.get('carried_back') or 0.0))} carried back: "
            f"the return filed with another tool)")


def _unused_losses_line(root: Optional[Path], cfg: Dict[str, Any], year: Any,
                        est: Dict[str, Any], money: Any,
                        gap: str, scope: str = "") -> Optional[str]:
    """The estimate's "Unused capital losses" line (its label ending
    `scope`: " for this account" / " for these accounts" with ACCOUNT),
    None with no loss.
    It never calls the whole loss carry-forward without knowing: a pipe
    keeps this and not the warning (backlog TJ-1423, TJ-1436). The reason
    goes on a line of its own, for the width (backlog TJ-1466)."""
    from taxjson.lib.carry_back import left_out_text
    unused = est["losses_unused"]
    cb = _carry_back_or_warn(root, cfg, year, est)
    if cb.unknown:
        return (f"  Unused capital losses{scope}:{gap}{money(unused)}{gap}(before "
                f"any carry-back; the carry-forward is unknown)\n"
                + ("    The lock the loss carried in came from is stale: "
                   "`tjs carryover`" if "was not closed again" in cb.unknown
                   else "    A year since the lock the loss carried in came from has "
                        "none: `tjs carryover`" if "has no close-year lock" in cb.unknown
                   else "    The carryover ledger could not be used: `tjs "
                        "carryover`"))
    shown = _left_out_shown(root, cfg, year, cb)
    left_out = (f"\n    may change: sales with an unknown cost left out, "
                f"{left_out_text(shown)}" if shown else "")
    filed = _filed_lock_line(root, cfg, year, money, gap)
    if filed:
        left_out += f"\n{filed}"
    if cb.amount > 0.005:
        return (f"  Unused capital losses{scope}:{gap}{money(unused - cb.amount)}"
                f"{gap}(carry forward; {money(cb.amount)} carried back: "
                f"[carryover] claimed, T1A){_by_year_line(cb)}{left_out}")
    if unused:
        return (f"  Unused capital losses{scope}:{gap}{money(unused)}{gap}"
                f"(carry forward){left_out}")
    return filed or None    # no loss in the books, one in the return (TJ-1496)


def _by_year_line(cb: CarryBack) -> str:
    """The years the carry-back goes to, on a line of its own, when the T1A
    has a choice to make or the person made it: the ledger's proposal (the
    oldest [carryover] claimed year first, another split open) or their
    by-target [carryover] carried_back entry; "" otherwise (backlog TJ-4882)."""
    from taxjson.lib.carry_back import split_text
    if not cb.to or not (cb.to_split or len(cb.to) > 1):
        return ""
    return (f"\n    T1A carry-back by year: {split_text(cb.to)}"
            + (" ([carryover] carried_back)" if cb.to_split == "entry" else
               " (proposed, the oldest claimed year first: `tjs carryover "
               "--details`)" if cb.to_split else ""))


def _add_carry_back_split(root: Optional[Path], cfg: Dict[str, Any],
                          year: Any, est: Dict[str, Any]) -> None:
    """The two figures `estimate --json` carries beside `losses_unused`.
    When the ledger could not be used they are left out, not 0, and
    `carry_back_unknown` says why: close-year's lock reads them (backlog
    TJ-1422, TJ-1472). `carry_back_incomplete`: the ledger left sales out, and
    close-year stops on it (backlog TJ-1436). `losses_carried_back_to`: the
    carry-back by the year it goes to, with `carry_back_split` ("oldest_first":
    the ledger's proposal, another split open; "entry": [carryover]
    carried_back says it) and `carry_back_stated_to` (the earlier years'
    carry-backs whose years the person gave), which the lock records (backlog
    TJ-4882); `claims_met` too (how much of each [carryover] claimed amount is
    met, by a loss from before the books or of one of these years; TJ-6557)."""
    cb = _carry_back_or_warn(root, cfg, year, est)
    if cb.unknown:
        est["carry_back_unknown"] = cb.unknown
        return
    est["losses_carried_back"] = M.shown(cb.amount, 2) + 0.0
    est["losses_carried_forward"] = M.shown(
        est["losses_unused"] - cb.amount, 2) + 0.0
    if cb.incomplete:
        est["carry_back_incomplete"] = cb.incomplete
    if cb.stated:
        est["carry_back_stated"] = cb.stated
    if cb.to:
        est["losses_carried_back_to"] = cb.to
    if cb.to_split:
        est["carry_back_split"] = cb.to_split
    if cb.stated_to:
        est["carry_back_stated_to"] = cb.stated_to
    if cb.claims_met:
        est["claims_met"] = cb.claims_met
    if cb.not_in_nets:
        est["carried_in_not_in_nets"] = cb.not_in_nets
    ncl = _own_filed_lock(root, cfg, year)
    if ncl and "filed_gain" in ncl:
        # These figures are the books'. What the lock holds, beside them.
        est["locked_split"] = {
            "carried_back": float(ncl.get("carried_back") or 0.0),
            "carried_forward": float(ncl.get("closing") or 0.0)}


def _fx_cash_status(root: Path, cache: Path,
                    ledger: Optional[str] = None) -> Dict[str, Any]:
    """The FX-on-cash result every output shares (sum, fx-cash --json,
    checklist, the end-of-run note): `reliable`, `headline` (the one
    line shown in place of a reportable figure), `reasons`, and the
    figures only where they may be quoted. v1 (default): NOT RELIABLE,
    the raw numbers under `unreliable_raw`. v2 (opt-in): `computed`
    (labelled under audit) or `not_computed` with its problems."""
    from taxjson.bin import taxjson_fx_cash as FX
    settings = load_settings(root, missing_ok=True)
    which = _fx_cash_ledger_choice(settings, ledger)
    if which == "v2":
        return _fx_cash_v2_status(root, cache)
    doc, verdict, base, year, country = _fx_cash_doc(root, cache)
    st = FX.unreliable_status(doc, year, verdict)
    st.update(year=year, currency=base, rule=verdict.get("rule"))
    return st


def _fx_sum_item(st: Dict[str, Any], money) -> str:
    """`tjs sum` FOR THE RETURN's FX-on-cash line."""
    from taxjson.lib import assumed_withholding as _AW
    if st.get("ledger") == "v2" and st.get("status") == "computed":
        return (f"FX on foreign cash, ledger {st.get('label')}, "
                f"s.39(1.1): net {money(st['net_gain'])}, reportable "
                f"{money(st['reportable'])} after the $200 exemption — not "
                f"in the rows above; T4037 puts it on line 15300."
                + _AW.sum_words(st) + " Review `tjs fx-cash` and mark the "
                "checklist's fx-cash step reviewed before using it.")
    if st.get("ledger") == "v2":
        return (st["headline"] + " (`tjs fx-cash` lists each "
                "problem).")
    return (st["headline"] + " (line 15300; `tjs fx-cash` shows the "
            "raw ledger, and the opt-in ledger v2 reads the missing "
            "cash events).")


def _fx_cash_v2_status(root: Path, cache: Path) -> Dict[str, Any]:
    """The ledger v2's status (`_fx_cash_status`); its refusal (SystemExit)
    when the books are older than the inputs, as the ledger's own."""
    from taxjson.lib import fx_cash_v2 as V2
    _refuse_cash_older_than_inputs(root, load_config(root, missing_ok=True))
    doc, verdict, _cash, base, year, _country = _fx_cash_v2_doc(root, cache)
    st = {"ledger": "v2", "label": V2.LABEL, "status": doc["status"],
          "reliable": doc["status"] == "computed", "under_audit": True,
          "headline": V2.headline(doc, verdict),
          "reasons": [p["text"] for p in doc["problems"]],
          "problems": doc["problems"], "year": year, "currency": base,
          # The payments at an assumed withholding rate its figures rest
          # on, as `tjs fx-cash --json` lists them (TJ-6178).
          "assumed_withholding": doc.get("assumed_withholding") or []}
    # (How many warnings, for the `tjs sum` line: said where the report
    # of the last run holds them, else `tjs fx-cash` shows them.)
    warned = V2.warned(
        doc, "reports/fx_cash.rpt" if (Path(root) / "reports" / "fx_cash.rpt").is_file() else "")
    if warned:      # (the key only with warnings: the status's shape as it was)
        st["warned"] = warned
    if verdict is not None:
        st.update(net_gain=doc["net_gain"],
                  reportable=verdict["reportable"], rule=verdict["rule"],
                  review_key=f"v2|{year}|{M.units(verdict['reportable'], 2):.2f}")
    return st


def _register_sum(sub: argparse._SubParsersAction) -> None:
    p_sum = sub.add_parser(
        "sum",
        help="The year's realized gains, by account and form line",
        description="Cross-account realized-gains summary for the tax "
                    "year (base currency, one row per account): "
                    "TAXABLE / SHELTERED / ALL tables when both types "
                    "exist, one table otherwise, and the FOR THE RETURN "
                    "block by form line; --other-income/--other-losses "
                    "add a marginal tax ESTIMATE.")
    p_sum.add_argument("--other-income", type=float, default=None,
                       metavar="AMT",
                       help="Non-investment income (employment etc.) the "
                            "investment income stacks on top of — turns "
                            "on the tax-estimate block")
    p_sum.add_argument("--other-losses", type=float, default=None,
                       metavar="AMT", help=_OTHER_LOSSES_HELP
                       + " — turns on the tax-estimate block")
    for _p in (p_sum,):
        _add_deduction_flags(_p)
    p_sum.add_argument("account", nargs="?",
                       help="Account, or accounts separated by commas: "
                            "ACCOUNT[,ACCOUNT...] (default: all "
                            "accounts). No "
                            "PERIOD here by design: sum reports the "
                            "tax year's filing basis from the built "
                            "artifacts — windowed views are "
                            "winners/ccd-sum/leaps-sum.")
    p_sum.add_argument("--province", default=None, metavar="PROV",
                       help="Province for the canada estimate (ON/BC/AB; "
                            "default: `province` under [settings])")
    p_sum.add_argument("--verbose", "-v", action="store_true",
                       help="With the estimate: print the CALCULATION "
                            "TRACE — every bracket slice, credit and "
                            "surtax tier, base vs with-investments")
    p_sum.add_argument("--json", action="store_true",
                      help="Emit JSON instead of text")
    # ACCOUNT takes a comma list (lib/account_list; cli/common `_accounts`).
    p_sum.set_defaults(func=cmd_summary, account_list=True)


def _register_estimate(sub: argparse._SubParsersAction) -> None:
    p_est = sub.add_parser(
        "estimate",
        help="Estimate the tax on the year's investment income",
        description="ESTIMATE the tax on the year's investment income — "
             "tax(other income + investment income) minus tax(other "
             "income), bracketed on top of what you already earn "
             "(Canada: 50% inclusion, eligible gross-up/DTC, FTC "
             "from the books' actual TAX rows, the minimum tax check "
             "and any carryover; taxable accounts only). Planning "
             "numbers, never filing numbers.")
    p_est.add_argument("--other-income", type=float, default=None,
                       metavar="AMT",
                       help="Employment/other income the investment "
                            "income stacks on top of (default: "
                            "[estimate] other_income, else 0)")
    p_est.add_argument("--other-losses", type=float, default=None,
                       metavar="AMT", help=_OTHER_LOSSES_HELP
                       + " (default: [estimate] other_losses, else the "
                         "carry-forward of the latest close-year lock "
                         "before the year, else 0)")
    _add_deduction_flags(p_est)
    p_est.add_argument("--province", default=None,
                       help="Canada: ON|BC|AB (default: `province` "
                            "under [settings])")
    p_est.add_argument("--verbose", "-v", action="store_true",
                       help="Full CALCULATION TRACE: every bracket "
                            "slice, credit and surtax tier for the "
                            "base and with-investments runs")
    p_est.add_argument("--json", action="store_true",
                       help="Emit the full document as JSON (accounts, "
                            "totals, estimate, and instalments when "
                            "configured)")
    p_est.set_defaults(func=cmd_estimate)


def register(sub: argparse._SubParsersAction) -> None:
    """This group's commands, for the `tjs` parser."""
    _register_sum(sub)
    _register_estimate(sub)
