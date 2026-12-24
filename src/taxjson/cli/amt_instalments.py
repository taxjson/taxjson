"""The Summaries commands built on the estimate: amt and instalments. Each
reads `tjs estimate --json` through a function call (cli/estimate
`_estimate_doc`) and relays its messages under its name, so the two agree
with it to the cent (TJ-5915)."""
import argparse
from pathlib import Path

from taxjson.lib.exit_codes import EXIT_INPUT
from taxjson.project.accounts import estimate_of
from taxjson.lib import out as _out
from taxjson.lib.cli_diag import tax_year as _tax_year_arg
from taxjson.lib.json_contract import said_by
from taxjson.lib.json_out import json_out
from taxjson.cli.books_checks import relay_books
from taxjson.cli.common import _OTHER_LOSSES_HELP, _add_deduction_flags, relay_messages
from taxjson.cli.estimate import EstimateFailed, _estimate_doc
from taxjson.cli.estimate_inputs import _estimate_deductions, _estimate_inputs
from taxjson.cli.summaries import _instalment_config, _instalments_doc
from taxjson.pipeline.config import _country, load_config, load_settings
from taxjson.pipeline.inputs import _base
from taxjson.pipeline.messages import _details, _die, _die_input


def cmd_instalments(args: argparse.Namespace) -> None:
    """`tjs instalments`: the year's instalment schedule, what each
    date calls for, what has been paid, and the offset interest /
    s.163.1 penalty that follows from the gap. The current-year basis
    is driven by `tjs estimate` itself (AMT included), so the two
    commands can never disagree."""
    from taxjson.bin import taxjson_instalments as INST
    root = Path(args.dir).resolve()
    icfg = _instalment_config(root, load_settings(root, missing_ok=True).year)
    if not icfg:
        _die("no [instalments] section in taxjson.toml",
             "Add one with basis, withheld and paid (docs/settings.md, "
             "[instalments]).")
    settings = load_settings(root, missing_ok=True)
    year = settings.year
    base = str(_base(settings))
    if _country(settings) \
            not in ("canada", "ca"):
        _die("instalments are modeled for canada only",
             "US estimated taxes use a different regime — see "
             "docs/limits.md.")
    _oi, _ol = _estimate_inputs(root, args)
    _ded, _cc = _estimate_deductions(root, args)
    try:
        # (a 0 is the estimate's own default, as when it was a flag not given)
        _run = _estimate_doc(root, other_income=_oi or None, other_losses=_ol or None,
                             deductions=_ded or None, carrying_charges=_cc or None)
    except EstimateFailed as e:
        # The estimate's exit 2 (a work/ file it cannot read, a usage
        # error) stays 2: 1 is a command's finding (backlog TJ-0641).
        (_die_input if e.code == EXIT_INPUT else _die)(
            "could not compute the estimate it builds on", e.why)
    # The estimate's own warnings (an unreadable or stale-year gains
    # file, tainted sales EXCLUDED, a run that failed) are caveats on
    # every figure below: relay them, never swallow them (S005-05,
    # S007-04, S043-17, S047-22).
    if _run.messages:
        relay_messages(_run.messages, said=_run.said)
    _est = _run.doc
    # The estimate's check of the books is this command's: its document
    # says what the relayed warning says (`books_state`, TJ-5801).
    relay_books(args, _est)
    r = _est.get("estimate") or {}
    if not r:
        _die("the estimate produced no result",
             "Run `tjs run` first, and set [settings] province.")
    doc = _instalments_doc(root, r, year, icfg)
    if doc is None:
        _die("no `year` under [settings] in taxjson.toml",
             "The instalment schedule is per tax year.")
    # A year the built-in tables do not cover (a 2023 project on the
    # 2024 tables and the post-2024 AMT) must say so here too (S043-16).
    from taxjson.lib.tax_estimate import vintage_notes
    doc["vintage"] = r.get("vintage")
    doc["vintage_notes"] = (vintage_notes(year, str(r.get("vintage")))
                            if r.get("vintage") else [])
    # The verdict rests on TOTAL net tax owing. Unset other income and
    # withholding were read as 0 without a word, so an employee was
    # told "no instalments required" on the investment tax alone
    # (S041-00): name what was assumed.
    _est_cfg = estimate_of(load_config(root, missing_ok=True))
    _assumed = []
    # `instalments` has no --other-income: the advice named one, and the
    # parser refused it (backlog TJ-0407). The toml key is the input.
    if (getattr(args, "other_income", None) is None
            and not _est_cfg.has("other_income")):
        _assumed.append("other income (employment, pension, business) "
                        "is not set — assumed 0: set [estimate] "
                        "other_income in taxjson.toml")
    if "withheld" not in icfg:
        _assumed.append("tax withheld at source is not set — assumed 0: "
                        "set [instalments] withheld")
    doc["assumed_zero"] = _assumed
    # Not modelled at all (S043-15, S048-12): CPP/EI payable on
    # self-employment earnings is part of the instalment amount CRA
    # asks for (not of net tax owing or the $3,000 test), and the FX
    # result on foreign cash (line 15300) is outside the estimate.
    doc["not_modelled"] = [
        "CPP/EI payable on self-employment earnings (T1 lines 42100 / "
        "42120) — CRA adds it to the instalments due; add it yourself",
        "FX gains/losses on foreign cash (s.39(1.1), line 15300 — "
        "`tjs fx-cash`) and capital gains on T3/T5 slips are not in "
        "the estimate this schedule is built on"]
    if getattr(args, "json", False):
        json_out(doc, schema="instalments", said=said_by(args))
        return
    from taxjson.lib import out as _out
    # The report: a live exact Doc prints each line as the raw print()
    # did, when it is added (the notes' items print through their own:
    # a Doc is never read by a nested function).
    d = _out.Doc(exact=True, width_=0, live=True)
    if not _details(args):
        # Essentials first (docs/output-style.md): the explanations,
        # the assumptions and what is not modelled with --details.
        d.line(INST.render_brief(doc, base))
        if _assumed:
            d.line(_out.act("Assumed 0: " + ", ".join(
                 a.split(" (")[0].split(" is ")[0] for a in _assumed),
                 "tjs instalments --details"))
        if doc["vintage_notes"]:
            d.line(_out.act("Rate tables of another year used",
                            "tjs instalments --details"))
        d.line("Not modelled: self-employed CPP/EI, FX on cash, slip "
               "gains — tjs instalments --details")
        return
    d.line(INST.render(doc, base))

    def _items(texts) -> None:
        di = _out.Doc(exact=True, width_=0, live=True)
        for _t in texts:
            for _ln in _out.wrap(_t, None, "  - ", "    "):
                di.line(_ln)

    if _assumed:
        d.blank()
        d.line("  Assumed zero — the figures above cover the investment "
               "income only")
        _items(_n[:1].upper() + _n[1:] + "." for _n in _assumed)
    d.blank()
    d.line("  Not modelled")
    _items(_n + "." for _n in doc["not_modelled"])
    if doc["vintage_notes"]:
        d.blank()
        d.line("  Rate tables")
        _items(doc["vintage_notes"])


def cmd_amt(args: argparse.Namespace) -> None:
    """`tjs amt [YEAR]`: the year's Canadian minimum tax line by
    line — regular tax, adjusted taxable income, exemption, rate,
    credits, whether it binds, the provincial AMT, the carryover
    created, the carryovers available by year of origin with their
    7-year limit, what is recovered and what carries forward. Every
    figure is the estimate's own (`tjs estimate --json`), so the
    two agree to the cent (tax-logic CA-AMT-01). A closed earlier
    year prints what its close-year lock recorded."""
    from taxjson.lib import amt_report as AR
    from taxjson.lib import carryforward as CF
    root = Path(args.dir).resolve()
    settings = load_settings(root, missing_ok=True)
    if settings.empty:
        _die("no taxjson.toml here", "Run it in a project.")
    py = settings.year
    year = args.year if args.year is not None else py
    if year is None:
        _die("no `year` under [settings] in taxjson.toml",
             "Pass YEAR.")
    if py is None or int(year) != int(py):
        from taxjson.bin import taxjson_filed
        from taxjson.lib import filed_locks
        try:
            lk = taxjson_filed.lock_for_year(root, settings, int(year))
        except filed_locks.PriorRecordError as e:
            _die(str(e))
        if lk is None:
            _die(f"this project's books are for {py}; {year} has no "
                 f"close-year lock here",
                 f"Neither filed/{year}.json nor [settings] "
                 f"prior_year_record. Run `tjs amt` in the {year} "
                 f"project.")
        try:
            # The one lock check, under this project's country: a US
            # lock is refused by name, not "records no minimum tax"
            # (2026-10-25 audit year-end#1).
            block = CF.lock_block(lk[0], _country(settings))
        except CF.CarryInputError as e:
            _die(str(e))
        mt = (block or {}).get("minimum_tax")
        label = filed_locks.lock_label(root, lk[0])
        if not isinstance(mt, dict):
            _die(f"{label} records no minimum tax",
                 f"It was closed before taxjson recorded carry-forwards, "
                 f"or with no province set. Run `tjs amt` in the "
                 f"{year} project, or re-close {year} there.")
        if getattr(args, "json", False):
            json_out({"year": int(year), "recorded": True,
                       "lock": label, "minimum_tax": mt, "law": AR.LAW},
                      schema="amt YEAR", said=said_by(args))
            return
        d = _out.Doc(exact=True, width_=0, live=True)
        for ln in AR.render_recorded(int(year), label, mt):
            d.line(ln)
        return
    try:
        _run = _estimate_doc(
            root, other_income=getattr(args, "other_income", None),
            other_losses=getattr(args, "other_losses", None),
            deductions=getattr(args, "deductions", None),
            carrying_charges=getattr(args, "carrying_charges", None),
            province=getattr(args, "province", None))
    except EstimateFailed as e:
        # The estimate's exit 2 (a work/ file it cannot read, a usage
        # error) stays 2: 1 is a command's finding (backlog TJ-0641).
        (_die_input if e.code == EXIT_INPUT else _die)(
            "could not compute the estimate it builds on", e.why)
    if _run.messages:
        relay_messages(_run.messages, said=_run.said)
    _est = _run.doc
    # The estimate's check of the books is this command's: its document
    # says what the relayed warning says (`books_state`, TJ-5801).
    relay_books(args, _est)
    r = _est.get("estimate") or {}
    if not r or not r.get("amt"):
        _die("the estimate produced no minimum tax result",
             "Run `tjs run` first, and set [settings] province.")
    # The income its foreign figures hold at an assumed withholding rate,
    # as the estimate's readiness names it (TJ-6179).
    _adv = [a.get("detail") for a in ((_est.get("readiness") or {}).get("advisories") or [])
            if isinstance(a, dict) and a.get("kind") == "assumed-withholding"]
    doc = AR.build(r, int(year), str(_base(settings)), assumed_withholding=_adv)
    if getattr(args, "json", False):
        json_out(doc, schema="amt", said=said_by(args))
        return
    # The report: live exact Docs print each line as the raw print()
    # did, when it is added.
    d = _out.Doc(exact=True, width_=0, live=True)
    for ln in AR.render(doc, details=_details(args)):
        d.line(ln)


def _register_amt(sub: argparse._SubParsersAction) -> None:
    p_amt = sub.add_parser(
        "amt",
        help="The year's minimum tax (AMT), line by line",
        description="Canada: the year's minimum tax (AMT) line by line — "
             "adjusted taxable income, exemption, rate, credits, whether "
             "it binds, the provincial AMT, and the carryover (ITA "
             "s.120.2): available by year of origin with its 7-year "
             "limit, recovered this year, carried forward. The "
             "estimate's own figures; YEAR = a closed year prints what "
             "its lock recorded.")
    p_amt.add_argument("year", nargs="?", type=_tax_year_arg, default=None,
                       help="Tax year (default: [settings] year)")
    p_amt.add_argument("--other-income", type=float, default=None,
                       metavar="AMT",
                       help="Employment/other income (default: [estimate] "
                            "other_income, else 0)")
    p_amt.add_argument("--other-losses", type=float, default=None,
                       metavar="AMT", help=_OTHER_LOSSES_HELP)
    _add_deduction_flags(p_amt)
    p_amt.add_argument("--province", default=None,
                       help="ON|BC|AB (default: `province` under "
                            "[settings])")
    p_amt.add_argument("--json", action="store_true",
                       help="Emit the breakdown as JSON")
    p_amt.set_defaults(func=cmd_amt)


def _register_instalments(sub: argparse._SubParsersAction) -> None:
    p_inst = sub.add_parser(
        "instalments",
        help="Instalments due, paid, and interest owed",
        description="Canadian tax instalments: what each of the four "
             "dates (Mar/Jun/Sep/Dec 15) calls for under your chosen "
             "basis, what you have paid, and the offset interest plus "
             "s.163.1 penalty that follow from any gap. The "
             "current-year basis is driven by `tjs estimate` "
             "itself (AMT included). Configure [instalments] in "
             "taxjson.toml.")
    p_inst.add_argument("--json", action="store_true",
                        help="Emit the schedule and interest as JSON")
    p_inst.set_defaults(func=cmd_instalments)


def register(sub: argparse._SubParsersAction) -> None:
    """This group's commands, for the `tjs` parser."""
    _register_amt(sub)
    _register_instalments(sub)
