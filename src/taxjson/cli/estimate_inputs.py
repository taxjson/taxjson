"""What the tax estimate reads beside the gains (`tjs estimate`, `tjs plot-tax`,
`tjs instalments`; moved whole from cli/summaries.py, backlog TJ-5721):

- the [estimate] figures and their checks: `_estimate_inputs` (other income and
  losses), `_estimate_deductions`, `_estimate_lt_losses`, `_nonneg_money` (a
  money figure of taxjson.toml), `_warn_config_tables` (its table warnings,
  once);
- the carry-forwards: `_carry_inputs` (an entered figure, else the latest lock
  before the year), and the year's own lock as filed with another tool,
  `_own_filed_lock`;
- what the gains give beside the rows: `_section_1256_of_docs` (the §1256
  contracts' gain and its long-term part) and `_box18_into_estimate` (the run's
  T5 box 18 split taken out of the dividends)."""
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from taxjson.project.accounts import estimate_of
from taxjson.project.settings import Settings, settings_of
from taxjson.model.result import GainRow
from taxjson.lib.stage_msg import emit_line

from taxjson.pipeline import run_state
from taxjson.pipeline.config import _config_table_warnings, _country, load_config
from taxjson.pipeline.messages import _current_cmd, _die
from taxjson.pipeline.stages import _tax_date_basis


def _warn_config_tables(root: Path) -> None:
    """Print _config_table_warnings once for a project (estimate reads
    [estimate] twice; instalments reads both tables)."""
    for msg in _config_table_warnings(load_config(root, missing_ok=True)):
        if msg in run_state.current.config_warned:
            continue
        run_state.current.config_warned.add(msg)
        _cmd = _current_cmd()
        _pfx = f"tjs {_cmd}" if _cmd else "tjs"
        emit_line(f"{_pfx}: warning: taxjson.toml: {msg}", file=sys.stderr)


def _nonneg_money(value: Any, what: str) -> float:
    """A config money figure: a finite, non-negative number (a TOML
    boolean is refused — float(True) is 1.0). Dies naming `what`."""
    import math as _math
    # A TOML number only: float() also read the string "5_000" as 5000
    # and "nan" as nan (S043-05).
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _die(f"{what} must be a number, got {value!r}")
    try:
        f = float(value)
    except (TypeError, ValueError):
        _die(f"{what} must be a number, got {value!r}")
    if not _math.isfinite(f) or f < 0:
        _die(f"{what} must be a non-negative finite number (enter it as "
             f"a positive amount), got {value!r}")
    return f


def _estimate_deductions(root: Path, args) -> Tuple[float, float]:
    """(deductions, carrying_charges) for the Canada estimate: CLI
    flags win, else the [estimate] table, else zero. `deductions` are
    lines 20700-23500 the AMT allows in full (RRSP 20800, FHSA, RPP);
    `carrying_charges` is line 22100 (50% under the post-2024 AMT).
    other_income stays >= 0: deductions are their own input, not a
    negative income (R1-213)."""
    import math as _math
    _warn_config_tables(root)
    est = estimate_of(load_config(root, missing_ok=True))
    out = []
    for key in ("deductions", "carrying_charges"):
        v = getattr(args, key, None)
        src = f"--{key.replace('_', '-')}"
        if v is None:
            v, src = getattr(est, key), f"[estimate] {key}"
        if isinstance(v, bool):
            _die(f"{src} must be a number, got {v!r}")
        try:
            f = float(v or 0.0)
        except (TypeError, ValueError):
            _die(f"{src} must be a number, got {v!r}")
        if not _math.isfinite(f) or f < 0:
            _die(f"{src} must be a non-negative finite number (the "
                 f"amount you deduct, as a positive figure), got {v!r}")
        out.append(f)
    return out[0], out[1]


def _estimate_lt_losses(root: Path, args) -> float:
    """The US long-term capital loss carryover (Schedule D line 14):
    --long-term-losses, else [estimate] long_term_losses, else 0
    (`--other-losses` is then the short-term carryover; tax-logic
    US-EST-CARRY-TERM, re-audit A2-0481 / A2-0809). Both are refused in
    a Canada project (lib/country FLAG_COUNTRY / CONFIG_COUNTRY)."""
    import math as _math
    v = getattr(args, "long_term_losses", None)
    src = "--long-term-losses"
    if v is None:
        est = estimate_of(load_config(root, missing_ok=True))
        v, src = est.long_term_losses, "[estimate] long_term_losses"
    if isinstance(v, bool):
        _die(f"{src} must be a number, got {v!r}")
    try:
        f = float(v or 0.0)
    except (TypeError, ValueError):
        _die(f"{src} must be a number, got {v!r}")
    if not _math.isfinite(f) or f < 0:
        _die(f"{src} must be a non-negative finite number (enter loss "
             f"carryovers as positive amounts), got {v!r}")
    return f


def _carry_inputs(root: Path, args, cfg: Dict[str, Any], ol: float,
                  ltl: float):
    """The carry-forwards the estimate uses (lib/carryforward):
    explicit input wins (--other-losses / --long-term-losses, their
    [estimate] keys; [estimate] amt_carryover),
    else the latest close-year lock before the project year. Returns
    (other_losses, lt_losses, amt_carryover_by_year | None, sources) —
    `sources` says where each figure came from (printed and in --json;
    tax-logic CA-CARRY-03, CA-AMT-08, US-CARRY-02)."""
    from taxjson.lib import carryforward as CF
    settings = settings_of(cfg)
    country = _country(settings)
    est_cfg = estimate_of(cfg)

    def _given(flag_attr: str, key: str) -> Optional[str]:
        if getattr(args, flag_attr, None) is not None:
            return "--" + flag_attr.replace("_", "-")
        if est_cfg.has(key):
            return f"[estimate] {key}"
        return None
    src: Dict[str, Any] = {
        "other_losses": _given("other_losses", "other_losses"),
        "long_term_losses": (_given("long_term_losses", "long_term_losses")
                             if country == "usa" else None),
        "amt_carryover": None, "notes": [],
        "other_income_entered": _given("other_income", "other_income")
        is not None,
        "other_income_value": None}
    explicit = bool(src["other_losses"] or src["long_term_losses"])
    try:
        lr = CF.resolve_losses(root, settings, country, explicit)
    except CF.CarryInputError as e:
        _die(str(e))
    if "other_losses" in lr:
        ol = float(lr["other_losses"])
        src["other_losses"] = lr["source"]
        if country == "usa":
            ltl = float(lr.get("lt_losses") or 0.0)
            src["long_term_losses"] = lr["source"]
        src["notes"] += lr["notes"]
        if lr.get("partial_lock"):
            src["partial_lock"] = lr["partial_lock"]
    amt = None
    if country == "canada":
        try:
            a = CF.resolve_amt(root, settings, est_cfg)
        except CF.CarryInputError as e:
            _die(str(e))
        amt = a["by_year"]
        src["amt_carryover"] = a["source"]
        if a.get("partial_lock"):
            src["partial_lock"] = a["partial_lock"]
        for n in a["notes"]:
            if n not in src["notes"]:
                src["notes"].append(n)
    return ol, ltl, amt, src


def _estimate_inputs(root: Path, args) -> Tuple[float, float]:
    """(other_income, other_losses) for the tax estimate: CLI flags
    win, else the [estimate] table, else zero. Shared by cmd_summary
    and cmd_instalments — `tjs instalments` runs the estimate
    (cli/estimate `_estimate_doc`), and without a common resolution the two commands
    reported different net tax owing for anyone with employment
    income (5.5x on the auditor's fixture)."""
    _warn_config_tables(root)
    est = estimate_of(load_config(root, missing_ok=True))
    import math as _math
    out = []
    for key in ("other_income", "other_losses"):
        v = getattr(args, key, None)
        src = f"--{key.replace('_', '-')}"
        if v is None:
            v, src = getattr(est, key), f"[estimate] {key}"
        # float(True) is 1.0: `other_income = true` was read as $1
        # (R1-217).
        if isinstance(v, bool):
            _die(f"{src} must be a number, got {v!r}")
        try:
            f = float(v or 0.0)
        except (TypeError, ValueError):
            _die(f"{src} must be a number, got {v!r}")
        # The ONE guard for flags and config alike (A2-1123: cmd_summary
        # kept a second copy this one masked): a NEGATIVE other_losses
        # (the "-10,000 carryover" sign trap) fabricates taxable gains,
        # and nan/inf poisons every downstream figure (REVIEW #25/#42).
        if not _math.isfinite(f) or f < 0:
            _die(f"{src} must be a non-negative finite number (enter "
                 f"loss carryovers as positive amounts), got {v!r}")
        out.append(f)
    oi_f, ol_f = out
    return oi_f, ol_f


def _section_1256_of_docs(docs, year, settings: Settings
                          ) -> Tuple[float, float]:
    """`_section_1256_gain` over gains documents already read (plot-tax
    passes each month's slice, so its months split the §1256 P/L as the
    year's estimate does)."""
    from taxjson.lib.futures import section_1256_kind
    key = ("date" if _tax_date_basis(settings) == "trade"
           else "date_settle")
    ystr = str(year or "")
    total = long_term = 0.0
    for data in docs:
        for t in data.get("transactions", []) or []:
            if not isinstance(t, dict) or t.get("action", "BUYSELL") in (
                    "DIVIDEND", "DIVIDEND_IN_LIEU"):
                continue
            d = str(t.get(key) or t.get("date") or "")
            if ystr and not d.startswith(ystr):
                continue
            if section_1256_kind(str(t.get("symbol") or "")):
                gain = float(GainRow(t).gain or 0.0)
                total += gain
                if t.get("term") == "LONG_TERM":
                    long_term += gain
    return total, long_term


def _box18_into_estimate(root: Path, est: Dict[str, float], accounts,
                         year, foreign_by_acct: Dict[str, float],
                         foreign_by_security: Optional[
                             Dict[str, Dict[str, float]]] = None, *,
                         split: Any) -> None:
    """Move the tax year's T5 box 18 capital-gains dividends named in
    [[capital_gains_dividends]] out of the estimate's dividends and into
    `est["cg_div"]` (taxed as capital gains by estimate_canada). Base-
    currency amounts, as the run split them (cli/common `_box18_split`,
    the one figure carryover and close-year take too: TJ-5674); a foreign
    one out of its security's dividends in `foreign_by_security` too. No
    map: nothing changes. `split`: the one `_box18_split` the caller read,
    with its command's own refusal (None: no entries), so `tjs sum`'s CG-DIV
    column and the estimate take one answer (TJ-5651); only `accounts`'
    rows count."""
    est.setdefault("cg_div", 0.0)
    if not split or not split.rows:
        return
    accounts = set(accounts)
    # Each bucket's mapped amounts are netted first and taken out once:
    # floored row by row, a 100 dividend and its -60 reversal took
    # max(0, 40 - 100) = 0, then 0 + 60 = 60 of phantom dividends
    # (backlog TJ-1020).
    ca_cg = foreign_cg = 0.0
    acct_cg: Dict[str, float] = {}
    sec_cg: Dict[Tuple[str, str], float] = {}
    for r in split.of_year(year):
        if r.account not in accounts:
            continue
        cg = r.box18
        # The issuer test the dividend split uses (A2-0319).
        if r.canadian:
            ca_cg += cg
        else:
            foreign_cg += cg
            acct_cg[r.account] = acct_cg.get(r.account, 0.0) + cg
            sec_cg[(r.account, r.symbol)] = sec_cg.get(
                (r.account, r.symbol), 0.0) + cg
        est["cg_div"] += cg
    if ca_cg:
        est["div_ca"] = max(0.0, est["div_ca"] - ca_cg)
    if foreign_cg:
        est["div_foreign"] = max(0.0, est["div_foreign"] - foreign_cg)
    for acct, cg in acct_cg.items():
        foreign_by_acct[acct] = max(0.0, foreign_by_acct.get(acct, 0.0)
                                    - cg)
    for (acct, sym), cg in sec_cg.items():
        by = (foreign_by_security or {}).get(acct)
        if by is not None and sym in by:
            by[sym] = max(0.0, by[sym] - cg)


def _own_filed_lock(root: Optional[Path], cfg: Dict[str, Any], year: Any
                    ) -> Optional[Dict[str, Any]]:
    """The net capital loss block of the year's own lock, when that lock records
    a return filed with another tool, and None for no such lock, a damaged one
    or a partial-year snapshot (backlog TJ-1489). The estimate is the books';
    this is what it says beside them."""
    from taxjson.bin import taxjson_filed
    from taxjson.lib import filed_locks
    if root is None or not year:
        return None
    path = taxjson_filed.snapshot_path(root, year)
    if not path.exists():
        return None
    try:
        doc = filed_locks.read_lock(path, settings_of(cfg),
                                      prior=True, carried=True)
    except filed_locks.LockProblem:
        return None
    ncl = (doc.get("carryforwards") or {}).get("net_capital_loss")
    if (not isinstance(doc.get("filed_totals"), dict) or not isinstance(ncl, dict)
            or filed_locks.partial_year_note(doc, doc.get("year"))):
        return None
    return ncl
