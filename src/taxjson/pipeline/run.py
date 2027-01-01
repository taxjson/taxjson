"""`tjs run` itself: _cmd_run walks the stages, then the checks and the closing summary."""
import argparse
import atexit
import contextlib
import hashlib
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import (Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional,
                    Sequence, Set, Tuple)

from taxjson.lib.exit_codes import EXIT_ELECTIONS_REQUIRED, EXIT_FAILURE, EXIT_INPUT
from taxjson.project.accounts import AccountSettings, account_of, accounts_of, typed_accounts
from taxjson.project.toml_io import read_toml
from taxjson.lib.pipeline import premium_timing
from taxjson.project.settings import Settings, settings_of
from taxjson.lib import project_layout as _PL
from taxjson.lib.cli_diag import write_text_atomic
from taxjson.lib.out import exit_text
from taxjson.lib.records import remove_written

from taxjson.pipeline import run_state
from taxjson.pipeline import stage_table as ST
from taxjson.pipeline.config import (
    load_settings,
    _config_shown, _country, _fetch_plugin_note, _income_rules,
    _refuse_unreadable_project_inputs, input_files, load_config,
    validate_config,
)
from taxjson.pipeline.diagnostics import (
    _count_noun, _diag_lines, _split_msg, echo_own_cost_rows,
)
from taxjson.pipeline.freshness import package_fingerprint, timeline_beside
from taxjson.pipeline.inputs import (
    _base,
    _read_dated_events, _read_loss_overrides,
    _say_loss_overrides, _tax_date, _US_EXPERIMENTAL_NOTE,
)
from taxjson.pipeline.messages import (
    _cmd_prog, _die, _die_input, _out_relpath, _out_wrap,
    _PROG, _run_concise, _say, _say_once, _step,
)
from taxjson.pipeline.sanity import _has_inputs
from taxjson.lib.cg_dividends import NATIVE_SUFFIXES as CGD_NATIVE_SUFFIXES, native_book, native_file
from taxjson.lib.assumed_withholding import WithholdingBasisError
from taxjson.pipeline.stages import (
    _accounts_with_symbol_codes, _duplicate_crypto_exports,
    _duplicate_input_files, _listing_suffix_stale,
    _migrate_edit, _missing_history_arg,
    _rates_inputs, _read_work_doc, _record_skipped_accounts,
    _resolve_manifest, _say_export_coverage, _say_in_kind, flag_undated_account,
    _say_listing_spellings, _say_option_transition, _say_similar_losses,
    _say_tobase_map, _say_tobase_until, _say_transfer_windows,
    _say_xlist_losses,
    stage_sweep, _tax_date_basis, _warn_cross_taxable_overlap,
    _warn_shared_broker_accounts, _wash_flags, _wash_preferred_gains,
    us_crypto_carried,
    MISSING_HISTORY_STATE, PendingElectionsError, _config_has_distributions, stage_account,
    stage_blended_wash_pass,
    stage_cross_reports, stage_currency_rates, stage_fees,
    stage_in_kind_context, stage_own_account_moves, stage_moved_holdings,
    stage_reports, stage_sums, stage_wash_pass,
    transfer_arrivals,
)
from taxjson.pipeline.tools import (
    _cmd, _drop_work_file, _echo_captured,
    _echo_stage_stderr, _SHORT_KEY_RE, _write_work_stamp, run_to_file,
)
from taxjson.model import money as M


def _refuse_unusable_missing_history(project: Path) -> None:
    """Stop (exit 2) on a .tt OPENING cost=unknown line that cannot be
    used (malformed, a symbol opened twice in one account), naming it,
    before any stage reads the lines."""
    from taxjson.lib.missing_history import (TtOpeningError,
                                              load_missing_history)
    try:
        load_missing_history(project)
    except TtOpeningError as e:
        _die_input("an OPENING cost=unknown line cannot be used — fix it; "
                   "nothing was run:", *str(e).splitlines())
    except (OSError, ValueError) as e:
        _die_input(str(e))


def _sheltered_build(i: ST.Inst, _r: ST.Ready) -> None:
    # The row's books (BOOK) in the run's order (ST.member_books), not
    # as its inputs list them: the equity books first, then a sheltered
    # crypto account's. `own`: the run's `--account`, said by the caller.
    if not i.ctx.own:
        _step("Combining sheltered accounts")
    run_to_file(_cmd("taxjson-merge") + [str(p) for p in ST.member_books(i)], ST.output(i))


class _Box18Run(NamedTuple):
    """What the box18 row's build reads beyond its StageCtx."""
    cfg: Dict[str, Any]         # taxjson.toml, parsed
    # an account deferred on corp-action elections: no entry is applied
    pending: bool
    # under --account, the entries reaching an account without books
    # (cg_dividends `entries_without_books`): left out, each said
    left_out: Sequence[Tuple[Any, List[str]]]
    # the run is a `tjs run --account`: its split is no full run's, whether
    # or not it left an entry out (the other accounts' reports are older)
    account_run: bool


def _box18_build(i: ST.Inst, _r: ST.Ready) -> None:
    """The box18 row (_run_box18): lib/cg_dividends `box18_split` over the
    members' native books, as the views read them, each row's part from
    its base book in the base currency, written as `split_doc`. A book
    that cannot be read stops the run (exit 2), and so does an entry that
    cannot be applied (exit 1), naming it: the summaries would leave its
    box 18 out. With an account deferred on corp-action elections, the
    split is empty (`_run_box18` says why); under --account, each entry
    `left_out` is said and left out. Either split records what it left
    out, and every --account run's that it is one (cg_dividends
    LEFT_OUT_KEY, PENDING_KEY, ACCOUNT_RUN_KEY): its readers take it for
    no full run's split, never for the whole of it (TJ-5722's reviews)."""
    from taxjson.lib import cg_dividends as CGD
    c = i.ctx
    root = c.root
    import json as _json
    if c.own.pending:
        write_text_atomic(ST.output(i), _json.dumps(CGD.split_doc(CGD.Box18Split(
            left_out=_box18_every_entry(c.own.cfg), pending=True,
            account_run=c.own.account_run)), indent=2, sort_keys=True) + "\n")
        return
    _step("Applying [[capital_gains_dividends]] from taxjson.toml")
    for e, missing in c.own.left_out:
        one = len(missing) == 1
        _say("note", f"{e.where()} left out: {', '.join(missing)} not built in this run",
             f"{e.symbol} {e.when} is not in this run's T5 box 18 split: "
             f"{'that account has' if one else 'those accounts have'} no books "
             f"in {_PL.shown(c.work, root)}/ and --account does not build "
             f"{'it' if one else 'them'}, so this run's .sum files show no box 18 "
             f"part of the entry. `tjs run` without --account applies it.",
             prog=_PROG, cmd="tjs run")
    natives: Dict[str, List[dict]] = {}
    for m in c.members:
        p = _native_book(c, m)
        try:
            natives[m] = (_read_work_doc(p).get("transactions") or []
                          if p.is_file() else [])
        except (OSError, ValueError) as e:
            _die_input(f"could not read {_PL.shown(p, root)}: {e}",
                       "It holds the dividends [[capital_gains_dividends]] "
                       "is matched against. Re-run `tjs run`.")
    try:
        split = CGD.box18_split(c.own.cfg, natives, base_books=c.work,
                                date_of=_income_rules(c.settings).income_date,
                                omit=[e.line for e, _m in c.own.left_out])
    except CGD.Box18BookError as e:
        _die_input(f"could not read {_PL.shown(e.path, root)}: {e.cause}",
                   f"It holds the T5 box 18 capital-gains dividends "
                   f"[[capital_gains_dividends]] names in {e.account}.")
    except CGD.CgDividendMapError as e:
        _die(str(e))
    split = split or CGD.Box18Split()
    split.left_out = [(e.line, list(missing)) for e, missing in c.own.left_out]
    split.account_run = c.own.account_run
    write_text_atomic(ST.output(i), _json.dumps(
        CGD.split_doc(split), indent=2, sort_keys=True) + "\n")


def _box18_every_entry(cfg: Dict[str, Any]) -> List[Tuple[int, List[str]]]:
    """Every [[capital_gains_dividends]] entry, as the split of a run
    stopped at corp-action elections records what it left out (it applies
    none, whatever accounts an entry reaches: no account is named).
    Entries that cannot be read are not listed: the split says the
    elections were pending, and the run after them names the entry."""
    from taxjson.lib import cg_dividends as CGD
    try:
        return [(e.line, []) for e in CGD.entries_from_config(cfg) or []]
    except CGD.CgDividendMapError:
        return []


def _native_book(ctx: ST.StageCtx, account: str) -> Path:
    """`account`'s native book for the kind `ctx` gives it (its
    `crypto_members`): lib/cg_dividends `native_book`, the stage table's
    raw or crypto_filled row, as every box 18 reader takes it."""
    return native_book(ctx.work, account, account in ctx.crypto_members)


def _elections_pending(settings: Settings, cache: Path, inputs_dir: Path,
                       items: Sequence[Tuple[str, AccountSettings]], args: argparse.Namespace,
                       reports_dir: Path, rates: Path, maps: Tuple[Optional[Path], ...]) -> bool:
    """Whether this run stops at corp-action elections (exit 3): asked by
    _refuse_unnamed_box18 before it refuses an entry, as such a run applies
    no entry and the next one judges it. Only a run nobody can answer the
    elections in (--no-input, or no terminal) stops there: the corporate
    actions of each equity account in `items` (in the run's order) are read
    now by its own stage (stage_account `corp_only`, no book built), up to
    the first election left pending (backlog TJ-5662's review)."""
    no_input = getattr(args, "no_input", False)
    if not (no_input or not sys.stdin.isatty()):
        return False
    ticker_map_arg, sec_overrides_arg, mh_arg = maps
    for name, acfg in items:
        try:
            stage_account(name, acfg, settings, inputs_dir, cache, reports_dir, rates,
                          ticker_map_arg, sec_overrides_arg, incomplete_history=mh_arg,
                          no_input=no_input, strict=getattr(args, "strict", False),
                          corp_only=True)
        except PendingElectionsError:
            return True
    return False


def _parsed_symbols(paths: Iterable[Path]) -> List[str]:
    """Every symbol the parse outputs `paths` name, a rename's new one
    (`symbol_new`) too; an output that cannot be read adds none (its words
    are in the export it was parsed from)."""
    out: List[str] = []
    for p in paths:
        try:
            rows = _read_work_doc(p).get("transactions") or []
        except (OSError, ValueError):
            continue
        out += [str(t.get(k) or "") for t in rows if isinstance(t, dict)
                for k in ("symbol", "symbol_new")]
    return out


def _input_texts(root: Path, cfg: Dict[str, Any]) -> Iterable[str]:
    """The text of every file the books are built from (lib/checklist
    input_files) but taxjson.toml, decoded as the parsers decode an export
    (UTF-16 with a BOM, else UTF-8: lib/brokerages/base decode_broker_text;
    UTF-8 with replacement where that refuses), one at a time."""
    from taxjson.lib.brokerages.base import BrokerageParseError, decode_broker_text
    from taxjson.lib.checklist import input_files
    config = (root / "taxjson.toml").resolve()
    for f in input_files(root, cfg):
        try:
            if f.resolve() == config:
                continue
            raw = f.read_bytes()
        except OSError:
            continue            # the stage that reads it says why
        try:
            yield decode_broker_text(raw, f.name)
        except BrokerageParseError:
            yield raw.decode("utf-8", "replace")


def _refuse_unnamed_box18(root: Path, cfg: Dict[str, Any], accounts: Dict[str, AccountSettings],
                          pending: Callable[[], bool]) -> None:
    """A full run's [[capital_gains_dividends]] entries, right after the
    parse stages (_run_first_pass): one whose symbol no export names
    (cg_dividends `unnamed_entries`: no row this run parsed, a rename's new
    symbol included, no file the books are built from) stops the run
    before any account's books are built, with the message and exit (1)
    the box18 row refuses it with at the end of the run (_box18_build),
    which still judges every other entry. Not when the run stops at
    corp-action elections (`pending`, _elections_pending: asked only then):
    it applies no entry and ends with exit 3 as before. An entry that
    cannot be read is left to the box18 row too, and a project with no
    input at all builds nothing to refuse: the run says so (backlog
    TJ-5662)."""
    if not (run_state.current.box18 and any(_has_inputs(root, n) for n in accounts)):
        return
    from taxjson.lib import cg_dividends as CGD
    parsed = {p: ident[1] for p, ident in run_state.current.stage_outputs.items()
              if ident[0] == "parse"}
    try:
        unnamed = CGD.unnamed_entries(
            cfg, _parsed_symbols(parsed), lambda: _input_texts(root, cfg),
            unparsed_crypto=[n for n, a in accounts.items()
                             if a.crypto and n not in parsed.values()])
    except CGD.CgDividendMapError:
        return
    if unnamed and not pending():
        _die(CGD.no_dividend_message(unnamed[0]))


# The stage table with the sheltered row's and the box18 row's builds bound.
_RUN_STAGES = ST.bound({"sheltered": ST.Steps(_sheltered_build),
                        "box18": ST.Steps(_box18_build)})


def _run_box18(cache: Path, cfg: Dict[str, Any], settings: Settings, args: argparse.Namespace,
               accounts: Dict[str, AccountSettings], outputs: Tuple[List[Any], List[Any]],
               pending: List[PendingElectionsError]) -> None:
    """With [[capital_gains_dividends]] entries (run_state `box18`): the T5
    box 18 split once every account's books are built (the stage table's
    box18 row: an amount is shared over the matching dividends of every
    taxable account), then what the accounts' stages left for it to read:
    each account's .sum (stages.stage_sums). Its members:
    the accounts this run built; under --account also the other
    configured accounts' books, as the views read them. With no account
    built, nothing (_run_all says so). TJ-5651.

    An account deferred on corp-action elections (`pending`): no entry is
    applied (an empty split, said once here), as an amount is shared over
    every account's dividends and an entry may name the deferred one; the
    run then ends at its elections (exit 3). Under --account an entry
    reaching an account without books is left out, each said
    (cg_dividends `entries_without_books`); a full run applies every
    entry or stops. Neither run records a full run, so the filing
    commands refuse its books, and neither's split is a full run's
    (cg_dividends SPLIT_PARTIAL, or stale by its record): the views that
    warn show no box 18 part, and say why (TJ-5674, TJ-5722's reviews)."""
    if not run_state.current.box18:
        return
    if pending:
        _say("note", "the [[capital_gains_dividends]] entries are applied after the "
             "elections",
             "This run's .sum files show no T5 box 18 part of the dividends: an "
             "account waits on corp-action elections (below), so not every "
             "account's books are built, and an amount is shared over every "
             "account's dividends. Make the elections, then run again.", prog=_PROG)
    sheltered_outputs, taxable_outputs = outputs
    built = ([n for n, _o in sheltered_outputs] + [n for n, _o, _c in taxable_outputs])
    if not built:
        return
    kinds = ST.StageCtx(work=cache, crypto_members=frozenset(n for n in accounts
                                                              if accounts[n].crypto))
    names = built + ([n for n in accounts if n not in built
                      and _native_book(kinds, n).is_file()] if args.account else [])
    from taxjson.lib.cg_dividends import entries_without_books
    ST.execute(_RUN_STAGES, ST.StageCtx(
        work=cache, settings=settings, members=names,
        crypto_members=frozenset(n for n in names if accounts[n].crypto),
        own=_Box18Run(cfg, bool(pending),
                      entries_without_books(cfg, names)
                      if args.account and not pending else (),
                      bool(args.account))), "box18")
    stage_sums([o for _n, o in sheltered_outputs] + [o for _n, o, _c in taxable_outputs])


def _run_crypto_pass(taxable_outputs: List[Tuple[str, Dict[str, Any], bool]],
                     settings: Settings, cache: Path, reports_dir: Path,
                     sheltered_base: Optional[Path], mh_arg: Optional[Path]) -> None:
    """The own wash pass of a Canadian project's one crypto account
    (`wash_deferred`, _run_taxable) with the registered accounts' book: once
    the in-kind contributions are marked in it (stages.
    stage_in_kind_context), as the blended passes, so it reads the book the
    other passes read and its file is no older than it (TJ-5442); and after
    the box 18 split its wash twin reads (_run_box18)."""
    for name, o, _c in taxable_outputs:
        if o.get("wash_deferred") and sheltered_base is not None:
            stage_wash_pass(name, settings, cache, reports_dir, sheltered_base,
                            incomplete_history=mh_arg)


def _merge_sheltered(cache: Path, args: argparse.Namespace, names: List[str],
                     accounts: Dict[str, Any]) -> Path:
    """work/sheltered_base.json, the books of the sheltered accounts
    `names` (in the run's order) merged: gated like a stage (the stage
    table's sheltered row over `names`, its books its inputs). Merged
    on every run, it carried a fresh time stamp each time (merged_at,
    dropped since: TJ-4267), so an incremental run (retired since) ran
    the blend's engine, which declares it, again (backlog TJ-4130)."""
    ctx = ST.StageCtx(work=cache, members=names, crypto_members=frozenset(
        n for n in names if accounts[n].crypto),
        own=args.account)
    ST.execute(_RUN_STAGES, ctx, "sheltered")
    return ST.output(ST.Inst("sheltered", ctx))


def _warn_year_without_activity(year: Any, bases: List[Path]) -> None:
    """Warn when no row of this run's books is dated in [settings]
    year. A typo'd in-range year (2015 for 2025) built all-zero filing
    totals with exit 0 and no word (R1-256)."""
    import json as _json
    if not year or not bases:
        return
    ys = str(year)
    lo = hi = None
    for b in bases:
        try:
            txs = _json.loads(Path(b).read_text(encoding="utf-8")).get(
                "transactions", [])
        except (OSError, ValueError, AttributeError):
            return                   # unreadable: other checks say so
        for t in txs:
            for d in (str(t.get("date") or "")[:10],
                      str(t.get("date_settle") or "")[:10]):
                if d.startswith(ys):
                    return
                if len(d) == 10:
                    lo = d if lo is None or d < lo else lo
                    hi = d if hi is None or d > hi else hi
    if lo is None:
        return                       # empty books: said elsewhere
    _say("warning", f"no transaction in any account's books is dated {ys} "
         f"(the books run {lo} to {hi})",
         f"Every {ys} filing total will be 0. Is [settings] year in "
         f"taxjson.toml right?", prog=_PROG)


def _loose_project_dirs(root: Path) -> List[str]:
    """The project folder, inputs/ and reports/ when another user may
    read or write them (group / other bits): taxjson creates them 0700,
    an older release or a copy did not (2026-10 security review LOW f).
    A folder under one of the project's own folders that no other user
    can pass through (yours, with no group or other search bit: the
    0700 `init` makes) is not: `mkdir inputs/slips` under it made
    inputs/ 0755 and the warning was false (backlog TJ-0426). Folders
    above the project are not counted (a home folder's mode is not the
    project's). Empty on Windows."""
    import os
    if os.name == "nt":
        return []
    try:
        top = (_PL.multi_root(root) or root).resolve()
        uid = os.getuid()
    except (OSError, AttributeError):
        top, uid = None, None

    def shut(d: Path) -> bool:
        # Nobody but its owner (and root) passes through `d`.
        try:
            st = d.stat()
        except OSError:
            return False
        return st.st_uid == uid and not st.st_mode & 0o011

    def reachable(p: Path) -> bool:
        if top is None:
            return True
        try:
            rp = p.resolve()
            rp.relative_to(top)
        except (OSError, ValueError):
            return True
        return not any(shut(d) for d in rp.parents
                       if d == top or top in d.parents)

    out = []
    for p, shown in ((root, "the project folder"), (root / "inputs",
                                                    "inputs/"),
                     (root / "reports", "reports/")):
        try:
            if p.is_dir() and p.stat().st_mode & 0o066 and reachable(p):
                out.append(shown)
        except OSError:
            continue
    return out


def _shell_quote(p: Path) -> str:
    import shlex
    return shlex.quote(str(p))


def _acquire_run_lock(cache: Path, *, closing: bool = False) -> None:
    """Hold an exclusive lock on work/.run.lock for the life of this
    process: released at exit by an atexit handler (one registered before
    this runs after the release, without the lock), by the OS when the process
    ends without running them (a signal, os._exit). A second `tjs run` in the
    same project refuses in one line.
    `closing`: close-year takes it too, so a run started while the year
    is closed refuses, and close-year refuses while a run is building
    the books it locks (backlog TJ-0924: the lock's totals came from
    one run and its frozen inputs and RETURN row from another).
    Where advisory locks are unavailable (no fcntl) runs are not
    serialized, as before."""
    if run_state.run_lock is not None:
        return                          # `tjs run run` chains
    # safe_write.file_lock: created owner-only and never through a
    # symlink (a planted work/.run.lock link was opened "a+", creating
    # or appending to its target; 2026-10 security review LOW b).
    import contextlib
    from taxjson.lib.safe_write import LockLinkError, file_lock
    _nothing = "Nothing was written." if closing else "Nothing was run."

    def busy() -> None:
        _die("another `tjs run` (or `tjs close-year`) is in "
             "progress in this project",
             f"Wait for it to finish (or stop it), then re-run. "
             f"{_nothing}")
    stack = contextlib.ExitStack()
    try:
        stack.enter_context(file_lock(cache / ".run.lock", on_wait=busy))
    except LockLinkError as e:
        _die(str(e), _nothing)
    run_state.run_lock = stack
    # Held to the end of the process, and let go before the interpreter
    # takes the modules apart: left to teardown, safe_write's names can be
    # gone by the time the lock's `finally` needs them.
    atexit.register(stack.close)


def _filing_reminder(cfg, settings, inputs_dir, cache, root) -> None:
    """A rollover elected in March is forgotten by filing season, and the
    deferral is INVALID without the paperwork. The option text said so at
    choose time; say it again where it matters: at the end of every run."""
    from taxjson.lib.corp_actions import (FILING_REQUIRED_ELECTIONS,
                                          Manifest)
    _year = str(settings.year or "")
    _obligations = []
    for _name, _acfg in accounts_of(cfg).items():
        if not _acfg.taxable:
            continue          # no gain to defer inside a registered
                              # plan, so there is nothing to file —
                              # the election only kept the books
                              # consistent
        _mp = _manifest_path_for(inputs_dir / _name, cache, _name)
        if not _mp.exists() and not _mp.is_symlink():
            continue
        try:
            _recs = list(Manifest.load(_mp).records.values())
        except (OSError, ValueError, AttributeError) as _e:
            # One unreadable manifest used to discard every
            # account's reminder in silence (S038-23): name it and
            # keep going.
            _say("warning", f"could not read {_out_relpath(_mp, root)} "
                 f"({_e})",
                 "Its elections are not checked for a FILING REQUIRED "
                 f"reminder; fix the file (`tjs elections {_name}` "
                 "reads it too).", prog=_PROG)
            continue
        for _rec in _recs:
            _todo = FILING_REQUIRED_ELECTIONS.get(_rec.election)
            if not _todo:
                continue
            _sum = _rec.summary or ""
            if _year and _sum[:4].isdigit() and _sum[:4] != _year:
                continue          # election from another tax year
            _obligations.append((f"{_name}: {_sum or _rec.event_id}",
                                 _todo))
    if _obligations:
        # Only s.86.1 needs one, and only for a foreign parent
        # (backlog TJ-0441): the headline says so.
        _head = (f"FILING REQUIRED for {len(_obligations)} "
                 f"election(s) when the parent is a foreign "
                 f"corporation — the s. 86.1 deferral is only valid "
                 f"with the paperwork")
        from taxjson.lib.out import show as _show, width as _ow
        if _ow(sys.stderr) > 0:
            # Shown to a person: one message, its lines flush-left.
            _say("warning", _head, *[x for _pair in _obligations
                                     for x in _pair], prog=_PROG, whole=True)
        else:
            # Captured (width 0): these bytes, which owe nothing.
            _say("warning", _head, prog=_PROG)
            for _what, _todo in _obligations:
                _show([*_out_wrap(_what, indent="  - ", hang="    ",
                                  file=sys.stderr),
                       *_out_wrap(_todo, indent="    ",
                                  file=sys.stderr)], sys.stderr)


def _say_filing_reminder(cfg, settings, inputs_dir, cache, root) -> None:
    """The reminder never breaks a run, and a bug in it doesn't lose a filing
    obligation in silence (backlog TJ-1525)."""
    try:
        _filing_reminder(cfg, settings, inputs_dir, cache, root)
    except Exception as _e:              # advisory guard, never a crash
        with contextlib.suppress(OSError):   # stderr itself may be what failed
            _say("warning", "could not check the elections for a FILING "
                 f"REQUIRED reminder: {type(_e).__name__}: {_e}",
                 "A s. 86.1 election needs its paperwork when the parent is a "
                 "foreign corporation: `tjs elections` lists yours.", prog=_PROG,
                 whole=True)


def _drop_run_records(cache: Path) -> bool:
    """Drop the last full run's record of what the books were built from
    (work/.inputs_fingerprint.json) before any stage writes into work/: only
    the run's lock, and `tjs compare`'s copy of the reports it replaces (which
    reads the record), come first. Only a full run that finishes writes it
    back (lib/checklist `record_input_fingerprint`). A run scoped by
    --account, stopped by --strict or at pending elections (--no-input), or
    failed, leaves none, so every command that reads the books or the parse's
    cash events refuses them until a full run finishes: the inputs put back
    as the record named them no longer vouch for books such a run rewrote
    (backlog TJ-4356; the owner's rule of 2026-11-17). It is set aside in one
    step (SET_ASIDE_FILE: run-clean names what changed since that run, and
    says the last run did not finish one); a record that cannot be moved
    stops the run.

    The run's mark (RUN_STARTED_FILE) is written here too, before any stage:
    a first run, or the first after `tjs clean`, has no record to set aside,
    and with no reports yet nothing else told the books it leaves when it
    stops (the parse, the crypto chain: what the views read) from a project
    no run has touched; the full run that finishes removes it, as it removes
    the record set aside. One that cannot be written stops the run too.
    True when an earlier run's mark was there (one that stopped, no full run
    finishing since): a run with no input keeps it, since the rows that run
    left stay in work/ (`_run_all`).

    The records of each stage say what it was built from (pipeline/freshness;
    a run that stops half-way records nothing); the code stamp of older
    releases (work/.code_fingerprint) is read by nothing now: the first run
    that lists moves it to work/kept/ with an older taxjson's other files
    (stage_table `commit_run`, TJ-6194)."""
    from taxjson.lib.fingerprint_record import (FINGERPRINT_FILE, RUN_STARTED_FILE,
                                                SET_ASIDE_FILE)
    from taxjson.lib.safe_write import keep_yours, noted, write_atomic
    # (from here a file of yours at a name the run writes is moved: TJ-6240)
    rec = cache / FINGERPRINT_FILE
    try:
        ST.begin_keeping(cache)
        for p in (rec, cache / SET_ASIDE_FILE):
            keep_yours(p)
    except OSError as e:
        _die(str(e.strerror or e), "Nothing was run.")
    if rec.is_file() and not rec.is_symlink():
        from taxjson.lib import records as _R
        # (taxjson's bytes, `keep_yours`, noted as its own under the new name
        # before they are there: TJ-6186)
        noted(cache / SET_ASIDE_FILE, _R.read_regular(rec).digest or "")
        try:
            rec.replace(cache / SET_ASIDE_FILE)
        except OSError as e:
            _die(f"cannot set aside work/{FINGERPRINT_FILE}: {e.strerror or e}",
                 "It would vouch for books this run rewrites. Nothing was run.")
    _drop_work_file(rec)
    mark = cache / RUN_STARTED_FILE
    earlier = mark.is_file() and not mark.is_symlink()
    _drop_work_file(mark)       # (a link in its place is removed, never followed)
    try:
        write_atomic(mark, ST.MARK_TEXT)
    except OSError as e:
        _die(f"cannot write work/{RUN_STARTED_FILE}: {e.strerror or e}",
             "Without it the books a run that stops leaves would read as a full "
             "run's. Nothing was run.")
    return earlier


def _run_config(args: argparse.Namespace) -> Tuple[Path, Dict[str, Any],
                                                   Dict[str, AccountSettings], Settings,
                                                   Optional[bytes]]:
    """`tjs run`'s project, taxjson.toml, accounts and settings, the bytes
    its settings were parsed from (None: the file changed while it was read;
    lib/checklist `started_fingerprint`), and what is
    said before anything is read (_cmd_run): the US engine's note, folders
    others can read, orphaned work/ files (an exit with --strict),
    taxjson.toml's warnings; an exit with no account, year or country, or
    with an --account taxjson.toml does not name, before anything is
    written (TJ-4374)."""
    # Every stage is built every run: stale cached artifacts must never
    # feed a filing decision (`--fast` is gone, 2026-11-17).
    run_state.begin_run(full=not args.account)
    root = Path(args.dir).resolve()
    _read = _config_bytes(root)
    cfg = load_config(root)
    config_read = _read if _read is not None and _read == _config_bytes(root) else None
    accounts = accounts_of(cfg)
    # Register the config path globally so every `needs_rebuild` call
    # picks it up as an implicit dependency. Touching taxjson.toml
    # (e.g. bumping `year` for a new tax season, switching country,
    # adding a source_currency) now invalidates cached outputs.
    run_state.config_path = root / "taxjson.toml"
    # T5 box 18 capital-gains dividends named: split once every account's
    # books are built, before the summaries that read the split (_run_box18).
    from taxjson.lib.cg_dividends import has_entries
    run_state.current.box18 = has_entries(cfg)     # (the readers' test too)
    settings = settings_of(cfg)
    if _country(settings) == "usa":
        _say("note", *_US_EXPERIMENTAL_NOTE,
             short="the US engine is EXPERIMENTAL: treat the output as a "
                   "draft")
    _loose = _loose_project_dirs(root)
    if _loose:
        _say_once("loose-permissions", "warning",
                  f"{', '.join(_loose)} can be read by other users of "
                  f"this computer (made by an older taxjson or another "
                  f"program; new files are owner-only)",
                  f"Tighten it once: chmod -R go-rwx {_shell_quote(root)}",
                  prog=_PROG,
                  short=f"{', '.join(_loose)} can be read by other users: "
                        f"`chmod -R go-rwx` it")
    _late_since = _grant_since_after_year(settings)
    if _late_since:
        _say("warning", _late_since, prog=_PROG)

    # Orphaned artifacts from RENAMED/REMOVED accounts: work/ files
    # keep matching the discovery globs (resolve_gains_files, fees
    # --cache, the audit's --source scan), so a renamed account was
    # counted TWICE in every aggregate (2026-09 audit). Loud, with the
    # exact fix. What the last run's row instances built, or a run that
    # stopped or failed built, a full run sweeps before any report reads it
    # (stage_sweep, TJ-4265, TJ-6038): only an older taxjson's leftovers, or
    # a partial run's, are warned about.
    from taxjson.lib.checklist import orphan_work_accounts
    _orphans = [a for a in orphan_work_accounts(root, accounts) if args.account
                or not (ST.swept_accounts(root / "work", [a])
                        or ST.unfinished(root / "work", [a]))]   # TJ-4265, TJ-6038
    if _orphans:
        # Books no run lists: the filing commands refuse them, and this says
        # what their refusal says (lib/report_model `unlisted_books_do`,
        # TJ-6185); a partial run's, which the next full run sweeps, as before.
        from taxjson.lib.report_model import unlisted_books, unlisted_books_do
        _unl = {a: b for a, b in unlisted_books(root / "work", accounts).items()
                if a in _orphans}
        _say("warning", f"work/ carries artifacts for account(s) not in "
             f"taxjson.toml: {', '.join(_orphans)}",
             *([f"No run lists their books: the views still count them and the filing "
                f"commands refuse them until you "
                f"{unlisted_books_do(root, _unl, accounts)}."] if _unl else []),
             *(["These are STILL COUNTED by sum/fees/wash tools (a renamed "
                "account is counted twice). Delete work/<name>_* and "
                "reports/<name>* for each, or restore the account in the "
                "config."] if any(a not in _unl for a in _orphans) else []),
             prog=_PROG)
        if getattr(args, "strict", False):
            # Every aggregate would count them twice (A2-1165).
            _die("--strict: work/ carries artifacts for account(s) not in "
                 f"taxjson.toml: {', '.join(_orphans)} — aborting")
    if not accounts:
        _die("no [accounts.*] sections in taxjson.toml")
    # Warnings FIRST: a typo'd `yeer = 2025` must show its did-you-mean
    # before the "missing year" death it causes.
    _shared = _PL.shared_inputs(root)
    _inputs_at = _PL.inputs_dir(root)
    for msg in validate_config(
            cfg, _inputs_at, shared=_shared,
            inputs_shown=(_PL.shown(_inputs_at, root) if _shared
                          else "inputs")):
        _say("warning", *_split_msg(f"taxjson.toml: {msg}"), prog=_PROG)
    if _shared:
        # The exports every year shares: a folder of an account this
        # year does not have (one split later, one closed earlier) is
        # another year's, not a mistake (lib/project_layout).
        _local = _PL.local_input_folders(root)
        if _local:
            _say("warning", f"inputs/{', inputs/'.join(_local)} in this "
                 f"year's folder: not read — this project reads its "
                 f"exports from {_PL.shown(_PL.inputs_dir(root), root)}/ "
                 f"(its own inputs/ holds only slips/)", prog=_PROG)
        _other = _PL.unconfigured_inputs(root, accounts)
        if _other:
            _say("note", f"{_PL.shown(_PL.inputs_dir(root), root)}/: "
                 f"{', '.join(_other)} — not an account of {settings.year} "
                 f"(no [accounts.NAME] here): not read")
    _fnote = _fetch_plugin_note(cfg)
    if _fnote:
        _say("note", *_split_msg(f"taxjson.toml: {_fnote}"), prog=_PROG)
    for required in ("year", "country"):
        if not settings.has(required):
            _die(f"missing [settings] {required} in taxjson.toml")
    if args.account and args.account not in accounts:
        # Before the run's lock, before it sets the last full run's record
        # aside and before anything is written into work/ or reports/: a
        # run that stops here rewrote nothing, so the record still vouches
        # for the books (TJ-4374, TJ-5070).
        _die(f"no [accounts.{args.account}] in taxjson.toml")
    if not settings.base_currency:
        # Unset means the country's currency, as every other command
        # reads it (INPUTS-07; re-audit A2-0712: only `run` refused it).
        cfg["settings"] = settings = settings.replace(base_currency=_base(settings))
    return root, cfg, accounts, settings, config_read


def _config_bytes(root: Path) -> Optional[bytes]:
    """taxjson.toml's bytes, None when it cannot be read (load_config says
    why)."""
    try:
        return (root / _PL.CONFIG).read_bytes()
    except OSError:
        return None


def _run_folders(root: Path, args: argparse.Namespace, cfg: Dict[str, Any],
                 config_read: Optional[bytes] = None
                 ) -> Tuple[Path, Path, Path, Optional[Tuple[Dict[str, str], Any, Optional[str]]],
                            bool]:
    """`tjs run`'s inputs/, work/ and reports/ (an exit when work/ or
    reports/ cannot be used), the run's lock, the inputs' fingerprint as
    the run starts (with taxjson.toml's run-read part and its bytes' digest:
    lib/checklist `started_fingerprint`; None on an --account run or when it
    could not be taken), the reports kept for `tjs compare`, the last full run's
    record set aside (and whether an earlier run's mark was there:
    `_drop_run_records`), the project's files that cannot be read refused, and
    the note naming a retired file (tv_exchange.map) (_cmd_run)."""
    inputs_dir = _PL.inputs_dir(root)
    cache = root / "work"
    reports_dir = root / "reports"
    # work/ or reports/ that is a FILE, or a project directory that
    # cannot be written, tracebacked — reports/ only after every stage
    # had rewritten work/, leaving the two out of step (S038-17).
    for _d in (cache, reports_dir):
        try:
            _d.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as e:
            _die(f"cannot use {_d.name}/: "
                 + ("it exists and is not a directory"
                    if isinstance(e, FileExistsError) or _d.is_file()
                    else (e.strerror or str(e))),
                 "Nothing was run.")
        import os as _os_mod
        if not _os_mod.access(_d, _os_mod.W_OK | _os_mod.X_OK):
            # The reason and the fix, the folder named from where the
            # command was run (backlog TJ-0056).
            _ds = _config_shown(_d)
            _die(f"cannot write to {_ds}/: Permission denied",
                 f"`chmod u+w {_ds}` makes it writable. Nothing was run.")
    # One run per project at a time: the stages write fixed work/ names,
    # so a cron `watch` racing an interactive run crashed one of them
    # with a FileNotFoundError on a shared .part file (A2-0778).
    _acquire_run_lock(cache)
    # What a full run is about to read, before any stage reads it, its
    # settings as parsed (`config_read`): an input edited while the run
    # reads is told apart from what the books were built from, but what
    # the run's own stages write (RUN_WRITES; record_input_fingerprint,
    # backlog TJ-0929, TJ-5994).
    _started: Optional[Tuple[Dict[str, str], Any, Optional[str]]] = None
    from taxjson.lib.checklist import RUN_WRITES
    RUN_WRITES.begin(cache)
    if not args.account:
        try:
            from taxjson.lib.checklist import started_fingerprint
            _started = started_fingerprint(root, cfg, config_read)
        except Exception as _e:          # advisory, never a crash, but said
            _started = None
            _say("warning", f"could not fingerprint the inputs as this run starts: {_e}",
                 "This run cannot tell an input edited while it reads them from what the "
                 "books are built from: run `tjs run` again if you saved a file meanwhile.",
                 prog=_PROG, cmd="tjs run")
    # The reports a full run replaces become `tjs compare`'s
    # `prev` snapshot (lib/compare.rotate_previous); a single-
    # account run keeps the full run's there before it replaces part
    # of them, and records that reports/ are partial (backlog
    # TJ-0254).
    try:
        from taxjson.lib import compare as _cmp
        _cmp.rotate_previous(root, cfg, account=args.account or None)
    except Exception as _e:          # advisory, never a crash
        from taxjson.lib.cli_diag import is_no_space, no_space_text
        _say("warning", f"the previous reports were not kept for "
             f"`tjs compare`: "
             + (no_space_text(_e, "work/compare/")
                if is_no_space(_e) else str(_e)), prog=_PROG)
    # The last full run's record goes before any stage writes into work/
    # (TJ-4356): _drop_run_records. A last run's list rejected now is no
    # first run's (TJ-6185).
    run_state.current.list_rejected = ST.list_rejected(cache)
    _stopped_before = _drop_run_records(cache)
    if not args.account:
        # The other reading of the split rows: this full run's, or none
        # where it does not run the pass across accounts (TJ-6145).
        from taxjson.lib.split_readings import drop_state
        drop_state(cache)
    # A project map that exists as a NAME but cannot be opened (a
    # dangling or looping symlink) read as "absent": the run exited 0
    # with other gains (audit A2-0313). Absent and unreadable differ.
    _refuse_unreadable_project_inputs(root)
    # A leftover tv_exchange.map (the removed TradingView export) stops
    # nothing — nothing reads it — but is named once per run.
    from taxjson.lib.migrate import retired_file_note, retired_files
    _retired = retired_files(root)
    if _retired:
        _say("note", *_split_msg(retired_file_note(_retired)),
             prog=_PROG)
    return inputs_dir, cache, reports_dir, _started, _stopped_before


def _run_maps(root: Path, accounts: Dict[str, AccountSettings],
              cache: Path) -> Tuple[Optional[Path], Any, Optional[Path], Optional[Path]]:
    """ticker.map (refused with a line it cannot read), the dated events and
    loss overrides, the EXTRACT lines, and the missing-history lines, each
    read before any stage (_cmd_run)."""
    # ticker.map — one keyword-prefixed symbol-rule file. GLOBAL renames
    # apply everywhere; TOBASE consolidations apply only in the main
    # (to-base) merge; JOURNAL pairs also net in the holdings export;
    # DELETE nukes a ticker. Each merge/export stage requests its subset.
    ticker_map = _PL.ticker_map_path(root)
    ticker_map_arg = ticker_map if ticker_map.exists() else None
    if ticker_map_arg:
        # A line the loader cannot parse DROPS its rule, and a dropped
        # TOBASE/GLOBAL/JOURNAL rule moves ACB pools and the Schedule 3
        # gain; its warning used to reach only reports/*.sum while the
        # run (even --strict) exited 0 (S009-03). Refuse up front.
        from taxjson.lib.map_file import map_file_problems
        try:
            _tm_problems = map_file_problems(ticker_map)
        except OSError as e:        # not UTF-8 (S053-06)
            # An input that cannot be read: exit 2, one line naming it
            # (A2-0163, A2-1438 — the EXTRACT lines live here now).
            from taxjson.lib.cli_diag import describe_input_error
            _die_input(describe_input_error(e))
        if _tm_problems:
            _refuse_map_problems(
                ticker_map, _tm_problems,
                "either changes ACB pools and gains")
        # Its no-op lines (a symbol renamed to itself): said here, under
        # the project's checks, once for the run — each pass that reads
        # the map said them again (backlog TJ-0126).
        from taxjson.lib.map_file import load_map_file
        load_map_file(ticker_map)
    _say_tobase_map(root, ticker_map)
    # Dated events: the .tt JOURNAL / RENAME lines of every account
    # (lib/dated_events), checked up front; ticker.map's legacy JOURNAL
    # and dated RENAME lines still work, said once.
    _tmap_parsed = None
    if ticker_map_arg:
        from taxjson.lib.map_file import parse_map_file
        try:
            _tmap_parsed = parse_map_file(ticker_map)[0]
        except (OSError, ValueError):
            _tmap_parsed = None
        from taxjson.lib.dated_events import legacy_note
        _legacy = legacy_note(_tmap_parsed)
        if _legacy:
            _say("warning", _legacy[0], *_legacy[1], prog=_PROG)
    _read_dated_events(root, accounts, _tmap_parsed)
    _read_loss_overrides(root, accounts)
    # ticker.map EXTRACT lines — description-keyed ticker corrections
    # for securities the currency->exchange suffix mislabels. The parse
    # stage gets the map as taxjson-brokerage --security-overrides when
    # it has any (a malformed one was refused above with the rest of
    # the map's problems).
    sec_overrides_arg = None
    if ticker_map_arg:
        from taxjson.lib.ticker_map import read_side_rules
        _side = read_side_rules(ticker_map)
        if _side.extract:
            sec_overrides_arg = ticker_map
        if _side.retired:
            # TRADINGVIEW lines: the export they fed was removed. Ignored
            # (never an error — an older project may still carry them);
            # said once per run.
            _say("note", f"{ticker_map.name} has {len(_side.retired)} "
                 f"TRADINGVIEW line(s) ({', '.join(_side.retired)})",
                 "TradingView export removed; delete these lines (they "
                 "are ignored).", prog=_PROG)
    # Missing history: the accounts' .tt `OPENING <date> <SYMBOL> <qty>
    # cost=unknown` lines (units bought before the data; from
    # `find-missing-history --write-missing-history`). When any exists the
    # project folder feeds every account's gains run via
    # --incomplete-history, and the stages read the lines through it.
    mh_arg = _missing_history_arg(root)
    if mh_arg:
        _refuse_unusable_missing_history(mh_arg)
    # The lines withdrawn: each stage given them declared their stamp
    # (stages.MISSING_HISTORY_STATE), so the books built with them rebuild
    # (TJ-1807); the stamp, or an older taxjson's marker, says so.
    if mh_arg:
        from taxjson.lib.missing_history import read_tt_openings as _rtt
        try:
            _n_tt = len(_rtt(root, accounts))
        except ValueError:
            _n_tt = 0
        _step(f"Reading {_n_tt} .tt OPENING cost=unknown line"
              f"{'' if _n_tt == 1 else 's'} (openings for sales with no "
              f"purchase in the files)")
    elif any((cache / _n).exists() for _n in (
            MISSING_HISTORY_STATE, ".missing_history_applied", ".phantoms_applied")):
        _step("missing-history lines removed: rebuilding the gains built "
              "with them")
        remove_written(cache / MISSING_HISTORY_STATE)

    # The map removed: each stage given it declared it (`@ticker_map`), so
    # the books built with it rebuild (TJ-1807); a report's record that
    # names it says it was applied.
    if not ticker_map.exists() and ST.recorded_input(cache, ticker_map):
        _step(f"{ticker_map.name} removed: rebuilding the books built with it")
    return ticker_map_arg, _tmap_parsed, sec_overrides_arg, mh_arg


def _run_duplicate_inputs(inputs_dir: Path, accounts: Dict[str, AccountSettings],
                          args: argparse.Namespace) -> List[str]:
    """One export file in two accounts' folders: said (an exit with
    --strict), and what it books twice, for the run's input record
    (_cmd_run)."""
    _dup_inputs = _duplicate_input_files(inputs_dir, accounts)
    # What books one export in two accounts: recorded with the run's
    # input fingerprint, so the checklist's run-clean step, every report
    # banner and the closing list say it (backlog TJ-0478).
    _booked_twice: List[str] = [
        f"one file in "
        f"{' and '.join(sorted({x.split('/', 1)[0] for x in _paths}))}: "
        f"{', '.join(_paths)}"
        for _paths in _dup_inputs]
    for _paths in _dup_inputs:
        _say("attention", f"the same export file sits in two accounts: "
             f"{', '.join(_paths)} (identical content)",
             "Every row of it is booked twice, once in each account. Keep "
             "each broker export under ONE inputs/<account>/ folder.",
             indent="  ")
    if _dup_inputs and getattr(args, "strict", False):
        _die("--strict: the same export file is in two accounts "
             "(warning above)", "Its rows would be booked twice — "
             "nothing was built.")
    return _booked_twice


def _run_first_pass(settings: Settings, cache: Path, root: Path, inputs_dir: Path,
                    accounts: Dict[str, AccountSettings], args: argparse.Namespace,
                    reports_dir: Path, ticker_map_arg: Optional[Path],
                    sec_overrides_arg: Optional[Path], mh_arg: Optional[Path],
                    cfg: Dict[str, Any]) -> Tuple[Path, List[Tuple[str, AccountSettings]],
                                                  List[Tuple[str, AccountSettings]], Any,
                                                  List[PendingElectionsError]]:
    """`tjs run`'s currency rates, the accounts it builds (--account's
    alone), and the parse before any book: every crypto
    account's exports (an exit with --strict when the same exchange rows
    are in two of them), then every equity account's transfer evidence
    (an account whose listing evidence moved read again), then the moves
    between your own accounts (_cmd_run)."""
    _step("Loading currency rates")
    rates = stage_currency_rates(settings, cache,
                                 _rates_inputs(root, inputs_dir, accounts))

    sheltered_items = [(n, c) for n, c in accounts.items()
                       if not c.taxable]
    taxable_items = [(n, c) for n, c in accounts.items()
                     if c.taxable]

    if args.account:
        # (an account taxjson.toml names: `_run_config` stopped on any other)
        sheltered_items = [(n, c) for n, c in sheltered_items if n == args.account]
        taxable_items = [(n, c) for n, c in taxable_items if n == args.account]

    no_input = getattr(args, "no_input", False)
    pending_accounts: List[PendingElectionsError] = []

    # Crypto sends pair a send in one crypto account with its arrival
    # in another: parse EVERY crypto account's exports before any
    # account's sends stage reads the transfer evidence, so the first
    # run after a new export pairs against it (re-audit A2-0077) and a
    # removed export's evidence is gone (A2-1026). The parse is cached,
    # so the account's own stage below does not parse again.
    _crypto_first = [(n, c) for n, c in accounts.items()
                     if c.crypto and not c.transfers]
    if len(_crypto_first) >= 2:
        for name, acfg in _crypto_first:
            stage_account(name, acfg, settings, inputs_dir, cache,
                          reports_dir, rates, ticker_map_arg,
                          sec_overrides_arg,
                          incomplete_history=mh_arg,
                          no_input=no_input,
                          strict=getattr(args, "strict", False),
                          parse_only=True)
        _dups = _duplicate_crypto_exports(
            cache, [n for n, _c in _crypto_first])
        for _d in _dups:
            _say("warning", *_split_msg(_d), prog=_PROG)
        if _dups and getattr(args, "strict", False):
            _die("--strict: the same exchange rows are in two crypto "
                 "accounts (above)", "Every one would be booked twice. "
                 "Remove the copy.")

    # US: a move between two of your own taxable accounts carries its
    # lots (US-BASIS-05). Every taxable equity account's transfer
    # evidence is parsed first (cached), so the moves are known before
    # any account's books are merged; each account's legs file is then
    # one of its sources.
    # Both countries: a transfer-in that pairs with a transfer-out of
    # another of your taxable accounts is not an arrival from outside
    # the books (lib/transfer_in) — every account's evidence must be
    # current before any account's books are merged.
    # Every equity account, sheltered ones too: two listings joined by
    # a transfer journal (lib/cross_listings) are one security in EVERY
    # account's books, so all transfer evidence is read before any
    # account is merged.
    _equity_first = [(n, c) for n, c in accounts.items()
                     if not c.crypto]
    if len(_equity_first) < 2:
        _equity_first = []
    # Questrade internal symbol codes are resolved from the OTHER
    # accounts' transfers and names (stage_symbol_codes): those accounts
    # are parsed first, the accounts holding codes last.
    _code_accts = (_accounts_with_symbol_codes(inputs_dir, accounts)
                   if len(accounts) >= 2 else [])
    if _code_accts:
        _equity_first += [(n, c) for n, c in accounts.items()
                          if not c.crypto
                          and n not in {x for x, _c in _equity_first}]
        _equity_first.sort(key=lambda nc: nc[0] in _code_accts)
    if _equity_first:
        for name, acfg in _equity_first:
            try:
                stage_account(name, acfg, settings, inputs_dir, cache,
                              reports_dir, rates, ticker_map_arg,
                              sec_overrides_arg,
                              incomplete_history=mh_arg,
                              no_input=no_input,
                              strict=getattr(args, "strict", False),
                              parse_only=True)
            except PendingElectionsError:
                pass
        # A listing read from another account's books (lib/
        # listing_suffix) whose evidence that account parsed only after
        # this one: read the account again, so every account's books
        # are final before any is merged (the order never matters).
        _stale = set(_listing_suffix_stale(root, cache))
        for name, acfg in _equity_first:
            if name not in _stale:
                continue
            try:
                stage_account(name, acfg, settings, inputs_dir, cache,
                              reports_dir, rates, ticker_map_arg,
                              sec_overrides_arg,
                              incomplete_history=mh_arg,
                              no_input=no_input,
                              strict=getattr(args, "strict", False),
                              parse_only=True)
            except PendingElectionsError:
                pass
    stage_own_account_moves(root, cfg, settings, cache,
                            strict=getattr(args, "strict", False))
    return rates, sheltered_items, taxable_items, no_input, pending_accounts


def _run_sheltered(sheltered_items: List[Tuple[str, AccountSettings]], settings: Settings,
                   inputs_dir: Path, cache: Path, reports_dir: Path, rates: Path,
                   ticker_map_arg: Optional[Path], sec_overrides_arg: Optional[Path],
                   mh_arg: Optional[Path], no_input: Any, args: argparse.Namespace,
                   pending_accounts: List[PendingElectionsError],
                   accounts: Dict[str, AccountSettings]
                   ) -> Tuple[List[Tuple[str, Dict[str, Path]]], List[str],
                              Optional[Path], List[Path]]:
    """`tjs run`'s sheltered accounts: each one's books (deferred on
    elections, skipped with no inputs), then their combined book, merged
    and validated (an exit when it fails, or when --account would leave
    out a sibling's book) or removed when no account has books
    (_cmd_run)."""
    sheltered_outputs: List[Tuple[str, Dict[str, Path]]] = []
    _skipped_no_input: List[str] = []       # no CSV/.tt — see B7 helper
    for name, acfg in sheltered_items:
        try:
            out = stage_account(name, acfg, settings, inputs_dir, cache,
                                reports_dir, rates, ticker_map_arg,
                                sec_overrides_arg,
                                incomplete_history=mh_arg,
                                no_input=no_input,
                                strict=getattr(args, "strict", False))
        except PendingElectionsError as pe:
            _say("warning", f"{name}: corp-action elections required — "
                 f"account deferred", indent="  ")
            pending_accounts.append(pe)
            continue
        if out is None:                     # unpopulated account — skipped
            _skipped_no_input.append(name)
            continue
        sheltered_outputs.append((name, out))

    sheltered_base: Optional[Path] = None
    _sheltered_merge_inputs: List[Path] = []
    _sheltered_merge_names = [n for n, _o in sheltered_outputs]
    if sheltered_outputs and not args.account:
        _sheltered_merge_inputs = [o["base"] for _, o in sheltered_outputs]
    elif sheltered_outputs and args.account:
        # `--account <sheltered>`: the named book is fresh, the other
        # sheltered books are whatever the last run left in work/. Fold
        # them together anyway — leaving sheltered_base.json untouched
        # meant a later `wash-radar --account margin` read a sheltered
        # book that predated this run's buys,
        # exactly the rows a 30-day radar exists to see (2026-09 audit).
        _other_names = [n for n, c in accounts.items()
                        if not c.taxable
                        and n != args.account]
        _others = [cache / f"{n}_base.json" for n in _other_names]
        # A sibling WITH inputs but no book (deleted, or its last stage
        # failed) would silently drop its registered buys from the
        # combined book — the radar and the what-if then said "safe to
        # sell at a loss" (audit A2-0128). Refuse and keep the old
        # combined book; an account with no inputs never has a book.
        _lost = [f"{n}_base.json" for n in _other_names
                 if not (cache / f"{n}_base.json").exists()
                 and not (cache / f"{n}_pending_elections.json").exists()
                 and (input_files(inputs_dir / n, ".csv")
                      or input_files(inputs_dir / n, ".tt"))]
        if _lost:
            _die(f"--account {args.account}: the sheltered book(s) "
                 f"{', '.join(_lost)} are missing from work/ although "
                 f"their accounts have inputs",
                 "sheltered_base.json was left unchanged (rebuilding it "
                 "without them would hide their purchases from the "
                 "superficial-loss checks). Run `tjs run` without "
                 "--account to rebuild every book.")
        _missing = [p.name for p in _others if not p.is_file()]
        _sheltered_merge_inputs = (
            [o["base"] for _, o in sheltered_outputs]
            + [p for p in _others if p.is_file()])
        _sheltered_merge_names += [n for n, p in zip(_other_names, _others) if p.is_file()]
        _step("Combining sheltered accounts")
        _say("note", f"from this run's {args.account} book plus the other "
             f"sheltered accounts' last-built books"
             + (f" (no book for {', '.join(_missing)}: no inputs, or "
                f"deferred on elections)" if _missing else ""),
             indent="  ", file=sys.stdout)
    _pending_sheltered = {pe.account for pe in pending_accounts}
    if (not _sheltered_merge_inputs and not args.account
            and not _pending_sheltered):
        # No sheltered account produced books in this FULL run (the last
        # one was removed, or its inputs emptied): the previous run's
        # combined book must go, or the filed-year lock, check-filed and
        # the radar keep reading registered holdings that no longer
        # exist — a false OK on a moved filed number (S004-05).
        for _ghost in (cache / "sheltered_base.json",
                       cache / "sheltered_base.json.diag"):
            if remove_written(_ghost):
                _say("note", f"removed stale work/{_ghost.name} (no "
                     f"sheltered account has books)", indent="  ",
                     file=sys.stdout)
    if _sheltered_merge_inputs:
        sheltered_base = _merge_sheltered(cache, args, _sheltered_merge_names, accounts)
    if sheltered_base is not None:
        # Sanity-check the combined sheltered file before the wash-radar
        # pass consumes it. Quiet on success; surface and halt on failure.
        from taxjson.pipeline.dispatch import run_cmd as _run_cmd
        vres = _run_cmd(_cmd("taxjson-validate") + [str(sheltered_base)],
                        capture_output=True)
        if vres.returncode != 0:
            _echo_stage_stderr((vres.stdout or "") + (vres.stderr or ""))
            # A clean exit, not a raw CalledProcessError traceback —
            # the validator's output above already names the offending
            # transaction(s); tell the user where to look next.
            _die("the combined sheltered book failed validation (details "
                 "above) — the wash pass cannot trust it",
                 "The usual cause is a malformed row from a corp-action "
                 "election; check the named account's DIAGNOSTICS in its "
                 ".sum, fix the election (`tjs elections <account> "
                 "--redo`) or the input row, and re-run.")
    return sheltered_outputs, _skipped_no_input, sheltered_base, _sheltered_merge_inputs


def _run_taxable(settings: Settings, accounts: Dict[str, AccountSettings], cache: Path,
                 args: argparse.Namespace, taxable_items: List[Tuple[str, AccountSettings]],
                 inputs_dir: Path, reports_dir: Path, rates: Path,
                 ticker_map_arg: Optional[Path], sec_overrides_arg: Optional[Path],
                 mh_arg: Optional[Path], no_input: Any,
                 pending_accounts: List[PendingElectionsError], _skipped_no_input: List[str],
                 sheltered_base: Optional[Path]
                 ) -> Tuple[List[Tuple[str, Dict[str, Path], bool]], List[str], List[str],
                            bool]:
    """`tjs run`'s taxable accounts: which blend (crypto with crypto,
    decided on the config; a stale blend mirror removed), then each one's
    books (deferred on elections, skipped with no inputs) and its wash
    pass (after the in-kind marking: _run_crypto_pass), or its place in a
    blended pass, both after the loop; a crypto
    account a full run gives no wash pass has its stale wash files
    removed (_cmd_run)."""
    taxable_outputs: List[Tuple[str, Dict[str, Path], bool]] = []
    _blend_names: List[str] = []
    # Canada: crypto accounts blend with each other when the project
    # CONFIGURES two or more (decided on the config, not on this run's
    # --account subset, so a single-account rerun never rewrites a
    # blended wash file with a one-exchange one).
    _crypto_blend_names: List[str] = []
    _crypto_blend = (
        _country(settings)
        not in ("us", "usa")
        and sum(1 for _c in accounts.values()
                if _c.taxable and _c.crypto) >= 2)
    # USA: taxable crypto accounts with a move of coins between them
    # (stage_own_account_moves wrote their legs) run one blended crypto
    # pass — FIFO stays per account and no wash-sale rule applies, but
    # the move carries its lots (US-CRYPTO-05). Without a move they stay
    # per account.
    _us_crypto_blend = (
        _country(settings) in ("us", "usa") and us_crypto_carried(accounts, cache))
    if not args.account:
        # A per-account blend mirror is rewritten only for accounts IN
        # this run's blend: one that left it (re-typed, the other
        # crypto account removed) kept its old mirror, and its fixed
        # problem was re-reported in every later banner (S038-08).
        for _n, _c in accounts.items():
            _taxable = _c.taxable
            for _tag, _in_blend in (
                    ("blend", _taxable and not _c.crypto),
                    ("cryptoblend", _taxable and bool(_c.crypto)
                     and (_crypto_blend or (_us_crypto_blend
                                            and not _c.transfers)))):
                _m = cache / f"{_n}_{_tag}.diag"
                if not _in_blend:
                    remove_written(_m)
    # [[distributions]] are sized on every taxable equity account's merged books
    # (stage_account `merge_first`): each such account is merged first, and
    # its books built, in the accounts' order, once all are (backlog TJ-6029).
    merge_first = _config_has_distributions()
    staged: List[Tuple[str, AccountSettings, Dict[str, Any]]] = []

    def _done(name: str, acfg: AccountSettings, out: Dict[str, Any]) -> None:
        is_crypto = bool(acfg.crypto)
        taxable_outputs.append((name, out, is_crypto))
        # Wash second pass: crypto is skipped only for US projects
        # (§1091 does not reach digital assets — matching _wash_flags).
        # Canada's superficial-loss rule covers ANY identical property,
        # crypto included: the engine already wash-checks Canadian
        # crypto in the main pass, so the advisory tooling must not go
        # silent on exactly the account type where 30-day rebuys are
        # most common.
        _crypto_wash_covered = _country(settings) not in ("us", "usa")
        if not is_crypto:
            # Equity taxable accounts are handled by ONE blended pass
            # after this loop (Canada ACB blending / US cross-account
            # §1091 — the multi-account fix). Collected here.
            _blend_names.append(name)
        elif _crypto_wash_covered and _crypto_blend:
            # Two or more Canadian crypto accounts: ONE blended crypto
            # pass after this loop (s.47 averaging and superficial loss
            # across exchanges — each exchange's book alone missed both).
            _crypto_blend_names.append(name)
        elif _crypto_wash_covered and sheltered_base is not None:
            # Its own pass, once the in-kind contributions are marked in the
            # registered book (_run_crypto_pass): run here, it read the
            # book as it was before the marking, and its file was older than
            # the book, so every view and filing command refused the books
            # of a clean run as stale (TJ-5442).
            out["wash_deferred"] = True
        elif _us_crypto_blend and not acfg.transfers:
            # USA, two or more crypto accounts: ONE blended crypto pass
            # (no wash-sale rule) so own moves carry their lots.
            _crypto_blend_names.append(name)
        elif not args.account and not pending_accounts:
            # A FULL run decided this crypto account gets no wash pass
            # (US policy excludes it, or the sheltered context vanished
            # by data). A stale _gains_wash.json would otherwise keep
            # winning resolve_gains_files forever. (Kept under
            # --account and pending-election deferrals — transient.)
            # Only one taxjson wrote: a wash file it cannot tie to a run
            # stays, with the files beside it, and the filing commands
            # refuse it as one no run lists (TJ-6185).
            _wash = cache / f"{name}_gains_wash.json"
            if not os.path.lexists(_wash) or ST.vouched_for(_wash):
                for _stale in (_wash,
                               cache / f"{name}_gains_wash.traces",
                               cache / f"{name}_gains_wash.json.diag",
                               timeline_beside(_wash),
                               reports_dir / f"{name}_wash.sum"):
                    remove_written(_stale)

    for name, acfg in taxable_items:
        try:
            out = stage_account(name, acfg, settings, inputs_dir, cache,
                                reports_dir, rates, ticker_map_arg,
                                sec_overrides_arg,
                                incomplete_history=mh_arg,
                                no_input=no_input,
                                strict=getattr(args, "strict", False),
                                merge_first=merge_first)
        except PendingElectionsError as pe:
            _say("warning", f"{name}: corp-action elections required — "
                 f"account deferred", indent="  ")
            pending_accounts.append(pe)
            continue
        if out is None:                     # unpopulated account — skipped
            _skipped_no_input.append(name)
        elif merge_first:
            staged.append((name, acfg, out))
        else:
            _done(name, acfg, out)
    peers = _distribution_peers(accounts, args, [n for n, _a, o in staged if "books" in o])
    shelt = _distribution_sheltered(accounts, args, cache, sheltered_base)
    for name, acfg, out in staged:
        _done(name, acfg, out["books"](peers, shelt) if "books" in out else out)
    return taxable_outputs, _blend_names, _crypto_blend_names, _crypto_blend


def _distribution_peers(accounts: Dict[str, AccountSettings], args: argparse.Namespace,
                          merged: List[str]) -> Tuple[str, ...]:
    """The taxable accounts whose merged books an account's [[distributions]]
    are sized with (stages `_distributions_build`): the ones this run merged
    (`merged`); with `--account`, every configured taxable equity account,
    whose books are the last run's where this run did not merge them (said
    there, never silent)."""
    if not args.account:
        return tuple(merged)
    return tuple(merged) + tuple(n for n, c in accounts.items()
                                 if c.taxable and not c.crypto and n not in merged)


def _distribution_sheltered(accounts: Dict[str, AccountSettings], args: argparse.Namespace,
                            cache: Path, sheltered_base: Optional[Path]) -> Optional[Path]:
    """The registered accounts' book an account's [[distributions]] are
    sized with (stages `_distributions_build`): this run's; with `--account`
    naming a taxable account, which builds none, work/sheltered_base.json as
    the last run left it, or none yet where registered accounts are
    configured (said there, never silent: a registered account's copy of a
    split dates the count as the gains run dates it). None where no
    registered account is configured, as a full run reads none: a file left
    there is an earlier configuration's, or the in-kind contributions'
    context (`stage_in_kind_context`), written after the count."""
    if sheltered_base is not None or not args.account:
        return sheltered_base
    if not any(not c.taxable for c in accounts.values()):
        return None
    return cache / "sheltered_base.json"


def _record_loss_checks(root: Path, settings: Settings, accounts: Dict[str, AccountSettings],
                        args: argparse.Namespace, inputs_dir: Path, built: List[str],
                        crypto_blend: bool) -> None:
    """What checked each account this run built for the superficial-loss /
    wash-sale rule, recorded as the run decided it once its passes are done,
    or once it stopped after them (_cmd_run: a `--strict` exit or a report
    that fails leaves the passes' files in work/, so their check is
    recorded whatever ends `_run_reports`; a full run again once its sweep
    moved what it does not build, so no check names a file the sweep took:
    TJ-6221, TJ-6222; a pass that did not run decided
    nothing: `wash_current` holds only the files written)
    (lib/report_model `record_loss_checks`; the basis labels read it): no
    rule where the account's gains run carries none (_wash_flags: a
    registered account's own sales, a US crypto account's); the pass across
    accounts where this run's pass wrote the account's wash-adjusted file
    (`wash_current`: stage_blended_wash_pass, stage_wash_pass, the registered
    accounts' book included); the account's own engine pass where that is
    the whole check: a Canadian crypto account with no other taxable crypto
    account to blend with (`crypto_blend`, _run_taxable's) and no configured
    registered account with inputs (as `_run_sheltered`'s `_lost` test reads
    them: their folders are recorded, so an input put there later undoes
    it); else not yet (`tjs run --account` without the pass, an account
    waiting on elections). Advisory: a failure is a warning."""
    from taxjson.lib.report_model import (LOSS_RULE_NONE, LOSS_RULE_OWN, LOSS_RULE_PASS,
                                          account_kinds, record_loss_checks)
    country = _country(settings)
    registered = [n for n, c in accounts.items() if not c.taxable]
    with_inputs = [n for n in registered
                   if input_files(inputs_dir / n, ".csv") or input_files(inputs_dir / n, ".tt")]
    decided: Dict[str, Optional[str]] = {}
    for name in built:
        acfg = accounts[name]
        flags = _wash_flags(acfg.taxable, bool(acfg.crypto), country)
        if "--taxable" not in flags or "--no-wash" in flags:
            decided[name] = LOSS_RULE_NONE
        elif name in run_state.current.wash_current:
            decided[name] = LOSS_RULE_PASS
        elif acfg.crypto and not crypto_blend and not with_inputs:
            decided[name] = LOSS_RULE_OWN
        else:
            decided[name] = None
    try:
        record_loss_checks(root, decided, kinds=account_kinds(accounts, country),
                           full=not args.account,
                           no_inputs_in=[os.path.relpath(inputs_dir / n, root)
                                         for n in registered])
    except OSError as e:
        _say("warning", f"could not record what checked each account's gains: {e}",
             "The basis labels read the last record written until a `tjs run` "
             "writes it.",
             prog=_PROG)


def _say_washes_no_stage_writes(root: Path, accounts: Dict[str, AccountSettings]) -> None:
    """The run's word on each wash file in work/ no stage of the project
    writes (lib/report_model `no_stage_writes`, by the checks this run
    recorded): no run lists or cures it, so its cure, to move it out of
    work/, from the run that decided what it writes, whatever the file's
    time or a check an earlier run saved (TJ-6220); the filing commands
    refuse the books until then."""
    from taxjson.lib.report_model import (
        account_books, no_stage_writes, unlisted_books_do)
    work = root / "work"
    found = {a: [n for n in account_books(work, a)
                 if n == f"{a}_gains_wash.json" and no_stage_writes(work, a, n)]
             for a in accounts}
    found = {a: n for a, n in found.items() if n}
    if found:
        files = ", ".join(f"work/{n}" for ns in found.values() for n in ns)
        _say("warning", f"no `tjs run` built or lists {files}: the filing commands refuse "
             f"the books until you {unlisted_books_do(root, found, accounts)}", prog=_PROG)


def _say_rates_after_published(root: Path, settings: Settings,
                               accounts: Dict[str, AccountSettings]) -> None:
    """The run's word on each currency a row of the books it built is dated
    after the last published rate of (lib/report_model `rates_late`, kept
    in its list for `tjs sum`, `tjs checklist` and the filing commands:
    kind `rates-not-published`, the rows whose figures land in the
    project's year or before): one line naming the pair, that day and the
    rows' count, one for those of later years, which filing the project's
    year reads none of, and one for a sheltered account's, which no filed
    figure reads and nothing refuses (`sheltered_books`; as lib/readiness
    says a sheltered account's unapplied row, TJ-6125); the rows, and the
    cure, with --details (TJ-6213)."""
    from taxjson.lib.report_model import (rates_after_published, rates_after_published_text,
                                          rates_late, sheltered_books)
    late = run_state.current.rates_late = rates_late(root / "work", settings)
    year, sheltered = settings.year, sheltered_books(accounts)
    for later, of_sheltered in ((False, False), (True, False), (False, True)):
        for cur, to, end, rows, day in rates_after_published(
                root / "work", settings, later=later, late=late, sheltered=sheltered,
                of_sheltered=of_sheltered):
            line = rates_after_published_text(cur, to, end, rows, day,
                                              later_than=year if later else None,
                                              sheltered=of_sheltered)
            if not run_state.current_details:
                run_state.current.details_hidden = True
                _say("warning", line, prog=_PROG)
                continue
            last = max(r[:10] for r in rows)
            first = ("No filed figure reads them (a sheltered account's). A `tjs run` online"
                     if of_sheltered else
                     f"Their figures are after {year}'s: filing {year} reads none of them. A "
                     "`tjs run` online" if later else
                     "The filing commands refuse the books until a `tjs run` online")
            _say("warning", line, *[f"- {r}" for r in rows],
                 first + f", once the source has published the rate of {last}, "
                 "converts them at their own.", prog=_PROG)


def _say_rates_not_noon(root: Path, settings: Settings,
                        accounts: Dict[str, AccountSettings]) -> None:
    """The run's word on each currency a row of the books it built converted
    at another source's rate in, for want of the Bank of Canada's noon rate
    (lib/report_model `rates_not_noon`, kept in its list: kind
    `rates-not-noon`): said, scoped and refused as
    `_say_rates_after_published`'s rows are (TJ-6525)."""
    from taxjson.lib.report_model import (rates_not_noon, rates_not_noon_text,
                                          rates_without_noon, sheltered_books)
    found = run_state.current.rates_not_noon = rates_not_noon(root / "work", settings)
    year, sheltered = settings.year, sheltered_books(accounts)
    for later, of_sheltered in ((False, False), (True, False), (False, True)):
        for cur, to, rows in rates_without_noon(
                root / "work", settings, later=later, found=found, sheltered=sheltered,
                of_sheltered=of_sheltered):
            line = rates_not_noon_text(cur, to, rows, later_than=year if later else None,
                                       sheltered=of_sheltered)
            if not run_state.current_details:
                run_state.current.details_hidden = True
                _say("warning", line, prog=_PROG)
                continue
            first = ("No filed figure reads them (a sheltered account's). A `tjs run` online"
                     if of_sheltered else
                     f"Their figures are after {year}'s: filing {year} reads none of them. A "
                     "`tjs run` online" if later else
                     "The filing commands refuse the books until a `tjs run` online")
            _say("warning", line, *[f"- {r}" for r in rows],
                 first + " that gets the Bank's noon rates (the rates before March 2017) "
                 "converts them at their own.", prog=_PROG)


def _run_reports(root: Path, settings: Settings, cache: Path, ticker_map_arg: Optional[Path],
                 mh_arg: Optional[Path], cfg: Dict[str, Any], _tmap_parsed: Any,
                 pending_accounts: List[PendingElectionsError], args: argparse.Namespace,
                 _blend_names: List[str], reports_dir: Path, sheltered_base: Optional[Path],
                 _crypto_blend_names: List[str], _crypto_blend: bool,
                 taxable_outputs: List[Tuple[str, Dict[str, Path], bool]],
                 sheltered_outputs: List[Tuple[str, Dict[str, Path]]],
                 accounts: Dict[str, AccountSettings]) -> None:
    """`tjs run`'s passes once every account's books are built: short
    positions, the dated events' state and renames, the blended wash
    passes, the moved holdings, each account's reports, and the notes
    said across accounts; a sheltered account's stale wash files removed
    (_cmd_run)."""
    _report_short_positions(root, settings, cache, ticker_map_arg, mh_arg)
    _rename_records = _write_dated_events_state(root, cfg, cache,
                                                _tmap_parsed)
    if not pending_accounts:
        _warn_unused_renames(_rename_records,
                             strict=getattr(args, "strict", False))
        _check_renamed_late(root, strict=getattr(args, "strict", False))
        _check_year_end_exact(cache, strict=getattr(args, "strict", False))
    _check_cash_ids(root, cfg, strict=getattr(args, "strict", False))
    _check_refund_lines(root, cfg, cache)
    _check_withholding_lines(cfg, cache, [n for n, _o, crypto in taxable_outputs if not crypto]
                             + [n for n, _o in sheltered_outputs])
    if _blend_names and not args.account and not pending_accounts:
        stage_blended_wash_pass(_blend_names, settings, cache,
                                reports_dir, sheltered_base,
                                incomplete_history=mh_arg,
                                strict=getattr(args, "strict", False))
    if args.account and not pending_accounts:
        # No pass across accounts: the undated-listing check from the
        # account's own books (TJ-5202); what they did with the row is
        # said only where no other taxable account shares their pools.
        from taxjson.lib.country import basis_pooled_across_accounts
        _apart = (basis_pooled_across_accounts(_country(settings))
                  and sum(1 for _a in accounts.values()
                          if not _a.sheltered and not _a.crypto) > 1)
        for _n, _o, _c in taxable_outputs:
            echo_own_cost_rows(_o["gains"], None)       # (TJ-6541)
            if not _c:
                flag_undated_account(_n, cache, settings, _o["gains"],
                                     pooled_apart=_apart,
                                     strict=getattr(args, "strict", False))
    if _crypto_blend_names and not args.account and not pending_accounts:
        stage_blended_wash_pass(_crypto_blend_names, settings, cache,
                                reports_dir, sheltered_base,
                                incomplete_history=mh_arg,
                                tag="cryptoblend",
                                no_wash=not _crypto_blend,
                                spot_crypto=not _crypto_blend,
                                strict=getattr(args, "strict", False))
    if not args.account and not pending_accounts:
        # Units moved in from another of your accounts: their cost from
        # the passes just run, in the holdings files (TJ-0598).
        stage_moved_holdings(_blend_names + _crypto_blend_names, taxable_outputs)
    stage_reports(sheltered_outputs, taxable_outputs)
    _say_transfer_windows(settings)
    if not pending_accounts:
        _say_loss_overrides(root, settings, cache,
                            full=not args.account)
    _say_in_kind(root, cache, settings,
                 strict=getattr(args, "strict", False))
    if not args.account and not pending_accounts:
        # A ticker.map line naming a bare ticker whose US listing the
        # books hold (v0.24.1 leftovers, 1), said before the radar.
        _say_listing_spellings(root)
        # A trade in an ended interlisting after its tobase.map `until`
        # date: the ticker may now be another security's (CA-XLIST-06).
        _say_tobase_until(root)
        # Every account's gains are final: a loss on one listing, the
        # other listing bought in the window (QA F3).
        _say_xlist_losses(root, cfg, cache,
                          strict=getattr(args, "strict", False))
        # A loss on a fund with a SIMILAR fund bought in the window.
        _say_similar_losses(root, cfg, cache)
        # Written options carried in from an earlier year and closed in
        # this one, on transition close timing (CA-OPT-11).
        _say_option_transition(root, cfg)
        # A broker whose exports stop while it holds positions.
        _say_export_coverage(root, cfg)
    if not args.account and not pending_accounts:
        # A sheltered account never gets a wash pass. One re-typed from
        # taxable kept its old <name>_gains_wash.json / _wash.sum, which
        # resolve_gains_files prefers forever — the "run a full `tjs
        # run`" remedy never cleared them (S038-19).
        for _n, _c in accounts.items():
            if not _c.sheltered:
                continue
            for _stale in (cache / f"{_n}_gains_wash.json",
                           cache / f"{_n}_gains_wash.traces",
                           cache / f"{_n}_gains_wash.json.diag",
                           cache / f"{_n}_listing_evidence.diag",
                           reports_dir / f"{_n}_wash.sum"):
                if remove_written(_stale):
                    _say("note", f"removed stale {_stale.name} ({_n} is "
                         f"sheltered: no wash pass)", indent="  ",
                         file=sys.stdout)


# --- The second reading of Questrade split rows (TJ-5947) ---------------
def _say_split_findings(cache: Path, names: List[str],
                        accounts: Dict[str, AccountSettings]) -> None:
    """`run --details`: each finding of the accounts this run built, with
    its detail (lib/questrade_split_readings `said`: the taxable accounts' books
    carry one another's splits); its headline is the closing block's in
    any run."""
    from taxjson.lib.questrade_split_readings import said
    for a, head, detail in said(cache, names, [n for n, c in accounts.items() if c.taxable]):
        _say("attention", f"[{a}] Split: {head}", *detail, indent="  ")
# --- end of the second reading ------------------------------------------


def _run_pending_elections(pending_accounts: List[PendingElectionsError], cache: Path,
                           args: argparse.Namespace, root: Path) -> None:
    """`tjs run`'s corp-action elections: with an account deferred on
    them, work/pending_elections.json written and exit 3 with the `tjs
    elections` lines; otherwise the file kept for the other accounts under
    --account, or removed (_cmd_run)."""
    if pending_accounts:
        # Some account(s) stopped at unresolved corp-action elections.
        # Aggregate the per-account pending JSONs into ONE document a
        # GUI (or the user) can act on, explain the resolution path,
        # and exit 3 — the cross-account passes below would be built
        # from incomplete books.
        import json as _json
        agg: Dict[str, Any] = {"schema_version": 1, "accounts": {}}
        agg_path = cache / "pending_elections.json"
        # Under --account only a SUBSET was re-examined: other accounts'
        # pending entries in the existing aggregate are still live —
        # overwriting (or, below, unlinking) the file lost their
        # ready-to-copy --set lines (REVIEW #33).
        if args.account and agg_path.exists():
            try:
                prior = _load_pending_agg(agg_path)
                agg["accounts"].update(
                    {a: d for a, d in (prior.get("accounts")
                                       or {}).items()
                     if a != args.account})
            except ValueError:
                pass                    # damaged: rebuilt below
        for pe in pending_accounts:
            try:
                agg["accounts"][pe.account] = _json.loads(
                    pe.pending_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                agg["accounts"][pe.account] = {"pending": []}
        # tmp + replace: a reader never sees half a file (A2-0779)
        write_text_atomic(agg_path,
                          _json.dumps(agg, indent=2, sort_keys=True))
        from taxjson.lib import out as _out
        _n = len(pending_accounts)
        _sets = []
        for pe in pending_accounts:
            doc = agg["accounts"].get(pe.account) or {}
            for ev in doc.get("pending", []):
                opts = "|".join(o["election"] for o in ev.get("options",
                                                             []))
                _sets.append(f"  tjs elections {pe.account} --set "
                             f"{ev['event_id']}=<{opts}>")
        _shown = _out.width(sys.stderr) > 0
        if not _shown:
            _out.put("", file=sys.stderr)
        _lines = _out.message(
            "error", f"{_n} account{'s' if _n != 1 else ''} "
            f"need{'' if _n != 1 else 's'} corp-action elections "
            f"before {'their' if _n != 1 else 'its'} books can build",
            prog=f"{_PROG} run")
        # The ready lines are commands to copy: never wrapped (shown to
        # a person, flush-left like every continuation).
        _lines += [ln.strip() if _shown else ln for ln in _sets]
        _lines += _out.wrap(
            "`tjs elections --pending` shows what each option books "
            "and the hints it needs (also in "
            f"{_out.relpath(agg_path, root)}). Set each with `tjs "
            "elections ACCOUNT --set` (add --hint KEY=VALUE where "
            "required), or run `tjs run` at a terminal to be "
            "asked; then run again.", indent="" if _shown else "  ",
            stream=sys.stderr)
        _out.show(_lines, sys.stderr)
        raise SystemExit(EXIT_ELECTIONS_REQUIRED)
    _agg_path = cache / "pending_elections.json"
    if args.account and _agg_path.exists():
        # This run only proved args.account resolved — drop just its
        # entry; other accounts' pending elections are untouched
        # (REVIEW #33: the unconditional unlink made `elections --pending`
        # claim everything was resolved).
        import json as _json
        try:
            _doc = _load_pending_agg(_agg_path)
        except ValueError:
            # A damaged or wrong-shape aggregate is a rebuildable work
            # file: dropped, never a traceback after a good run
            # (re-audit A2-1439, A2-1457, A2-1419).
            _doc = None
            remove_written(_agg_path)
        if _doc is not None:
            _accts = dict(_doc.get("accounts") or {})
            _accts.pop(args.account, None)
            _accts = {a: d for a, d in _accts.items() if d.get("pending")}
            if _accts:
                _doc["accounts"] = _accts
                write_text_atomic(
                    _agg_path, _json.dumps(_doc, indent=2, sort_keys=True))
            else:
                remove_written(_agg_path)
    else:
        remove_written(_agg_path)


def _run_cross_reports(args: argparse.Namespace, cache: Path, reports_dir: Path,
                       accounts: Dict[str, AccountSettings],
                       sheltered_outputs: List[Tuple[str, Dict[str, Path]]],
                       taxable_outputs: List[Tuple[str, Dict[str, Path], bool]],
                       settings: Settings, sheltered_base: Optional[Path],
                       ticker_map_arg: Optional[Path], mh_arg: Optional[Path],
                       _booked_twice: List[str], _crypto_blend: bool) -> List[str]:
    """A full `tjs run`'s sweep and reports across accounts, and its notes
    on symbols in two accounts and on one broker account in two (an exit
    with --strict); what that books twice is added to the run's input
    record's list (_cmd_run)."""
    if not args.account:
        stage_sweep(cache, reports_dir, accounts=list(accounts))

        all_gains = ([o["gains"] for _, o in sheltered_outputs] +
                     [_wash_preferred_gains(o["gains"])
                      for _, o, _ in taxable_outputs])
        # Radar/lint bases: equity always; crypto too when the
        # jurisdiction's wash rule covers it (Canada s.54 identical
        # property — same condition as the second pass above).
        _crypto_wash_covered = _country(settings) not in ("us", "usa")
        taxable_equity_base = [
            o["base"] for _, o, is_crypto in taxable_outputs
            if not is_crypto or _crypto_wash_covered]
        stage_cross_reports(all_gains, taxable_equity_base, sheltered_base, reports_dir,
                            ticker_map_arg, missing_history=mh_arg,
                            country=_country(settings))
        # Overlap notes per blended group — the note says the blended
        # pass covers the symbol, so it must only name accounts a blend
        # actually spans (crypto blends only in Canada; equity and
        # crypto never blend with each other).
        _warn_cross_taxable_overlap(
            [(n, o["base"]) for n, o, c in taxable_outputs if not c],
            settings)
        _shared_brokers = _warn_shared_broker_accounts(
            [(n, o["base"]) for n, o in sheltered_outputs]
            + [(n, o["base"]) for n, o, _c in taxable_outputs])
        _booked_twice += _shared_brokers
        if _shared_brokers and getattr(args, "strict", False):
            # Every row of that broker account is booked twice (A2-0366).
            _die("--strict: one broker account feeds two taxjson "
                 "accounts (warning above) — aborting.")
        if _crypto_blend:
            _warn_cross_taxable_overlap(
                [(n, o["base"]) for n, o, c in taxable_outputs if c],
                settings)
    return _booked_twice


def _run_finish(cache: Path, settings: Settings, rates: Path, reports_dir: Path,
                sheltered_outputs: List[Tuple[str, Dict[str, Path]]],
                taxable_outputs: List[Tuple[str, Dict[str, Path], bool]], root: Path,
                accounts: Dict[str, AccountSettings], args: argparse.Namespace,
                cfg: Dict[str, Any], _booked_twice: List[str],
                _started: Optional[Tuple[Dict[str, str], Any, Optional[str]]], inputs_dir: Path,
                unconverged: Sequence[str] = ()) -> None:
    """`tjs run`'s close: the fees report, the year and option-grant
    warnings, the filed years checked, the inputs' fingerprint recorded
    (against `_started`, the run's start's, and what its stages read:
    `_versions_read`; with `unconverged`, the accounts whose books the superficial-loss
    solver built without converging: `_solver_not_converged_in`), the
    fx-cash report, the filing reminder, the late sweep, the exports,
    an earlier run's summary removed (`_first_run_summary` writes this
    run's) and the rebuild records, then "Done" (_cmd_run). Each report
    out of the stage table that this run does not write is gone before
    the run is recorded (TJ-5620)."""
    stage_fees(cache, settings, rates, reports_dir)
    _warn_year_without_activity(
        settings.year,
        [o["base"] for _, o in sheltered_outputs]
        + [o["base"] for _, o, _c in taxable_outputs])
    # After the books: said only when they hold a written option (a
    # crypto-only project writes none — nothing to warn about).
    _since_warn = _grant_since_warning(settings, root, accounts)
    if _since_warn:
        _say("warning", *_split_msg(_since_warn), prog=_PROG)

    # Filed-year lock: recompute every closed year from the fresh books
    # and shout if a filed number moved (warn-only; --strict aborts).
    try:
        from taxjson.lib import filed_locks as _tf
        _snaps = _tf.list_snapshots(root)
        if _snaps and args.account:
            # A single-account run skipped the cross-account wash pass,
            # so the books the recompute would read are NOT the books
            # a full run produces: printing "OK" here right after
            # declaring the wash pass skipped was a false all-clear
            # that the next full run contradicted with DRIFTED
            # (2026-09 audit). Say so instead of checking.
            _step("Checking the filed years")
            for _year, _ in _snaps:
                _say("note", f"filed {_year}: not checked (a single-account "
                     f"run skips the wash pass; run without --account)",
                     indent="  ", file=sys.stdout)
        elif _snaps or _lock_missing_year(root, settings) is not None:
            # (A frozen year whose lock was deleted: said as a damaged
            # one is; backlog TJ-0263.)
            _step("Checking the filed years")
            # The books this run lists when it completes (its commit is
            # later), as `tjs check-filed` reads them then (TJ-6185).
            from taxjson.lib.report_model import unlisted_books
            _check_filed_years(root, cache, settings,
                               strict=getattr(args, "strict", False),
                               console=True, unlisted=unlisted_books(
                                   cache, accounts, listed=ST.ran_now(cache)))
    except SystemExit:
        raise
    except Exception as _e:              # advisory guard, never a crash
        _say("warning", f"filed-year check failed: {_e}", prog=_PROG)

    if not args.account:
        # What these reports were built from (content hashes), so the
        # checklist's run-clean step sees a deleted input or a
        # corrected export copied with an old mtime (S067-07).
        try:
            from taxjson.lib.checklist import (RUN_WRITES, VersionsRead,
                                               record_input_fingerprint)
            _fp_started, _cfg_started, _cfg_digest = _started or (None, None, None)
            _edited = record_input_fingerprint(
                root, cfg, booked_twice=_booked_twice,
                started=_fp_started, code=package_fingerprint(),
                config_started=_cfg_started, solver_not_converged=unconverged,
                writes=RUN_WRITES.seen,
                read=VersionsRead(_versions_read(root), _cfg_digest, RUN_WRITES.own))
            if _edited:
                _say("warning", f"{len(_edited)} input(s) changed while "
                     f"this run read them: {', '.join(_edited[:3])}"
                     + (" ..." if len(_edited) > 3 else ""),
                     "The books may hold either version, so they are recorded "
                     "as stale until the next full run, even with the file put "
                     "back: run `tjs run` again.",
                     prog=_PROG, cmd="tjs run")
        except Exception as _e:          # advisory, never a crash
            _say("warning", f"could not record the input fingerprint: "
                 f"{_e}", prog=_PROG)

    try:
        _fx_cash_after_run(root, cache, reports_dir)
    except Exception as _e:              # advisory guard, never a crash
        _say("warning", f"fx-cash report failed, so reports/{FX_CASH_REPORT} "
             f"is not written: {_e}", prog=_PROG)

    _say_filing_reminder(cfg, settings, inputs_dir, cache, root)

    # The stages' outputs are vouched for (what the sweep and the views read).
    if not args.account:
        stage_sweep(cache, reports_dir, late=True, accounts=list(accounts))
        # After the late sweep: never a copy of a report it removed (a
        # radar of an account no longer taxable: TJ-5620).
        try:
            _write_exports(root, settings, reports_dir)
        except Exception as _e:          # advisory guard, never a crash
            _say("warning", f"exports not written: {_e}", prog=_PROG)
        # Written again once the run is recorded (`_first_run_summary`):
        # none of an earlier run's is left meanwhile, or when that fails.
        from taxjson.lib.first_run import SUMMARY_FILE
        _drop_unwritten(reports_dir / SUMMARY_FILE, root, again=True)
    if ST.commit_run(cache, full=not args.account):
        _say("warning", "the rebuild records could not be written (is work/ "
             "full?): the next `tjs run` writes them again", prog=_PROG)
    _say_older_files()
    if not args.account:
        # reports/ are one full run's again (lib/compare, TJ-0254).
        from taxjson.lib import compare as _cmp_done
        _cmp_done.full_run_done(root)
    if run_state.current_details:
        # (after the base's notes, TJ-5947)
        _say_split_findings(cache, [n for n, _o, _c in taxable_outputs]
                            + [n for n, _o in sheltered_outputs], accounts)
    _say_kept_yours()
    _step(f"Done. Reports are in {_out_relpath(reports_dir, root)}/")


def _versions_read(root: Path) -> Dict[str, Set[Optional[str]]]:
    """{a file's resolved path, or the path a stage read it through a link
    by: the sha256 of each version of it (None: no file) a stage of this run
    asked to build from}: the inputs of every record the run is to vouch for
    (pipeline/freshness: the run's `pending_records`, each input named
    relative to the project `root`), taxjson.toml's as each record's
    `config`, and what a stage asked through a link (run_state
    `asked_through_links`) (lib/checklist VersionsRead, TJ-6036)."""
    out: Dict[str, Set[Optional[str]]] = {}
    config = str((root / "taxjson.toml").resolve())
    for rec in run_state.current.pending_records.values():
        for name, digest in (rec.get("inputs") or {}).items():
            out.setdefault(str(root / name), set()).add(digest)
        if "config" in rec:
            out.setdefault(config, set()).add(rec["config"])
    for own, digests in run_state.current.asked_through_links.items():
        out.setdefault(own, set()).update(digests)
    return out


def _cmd_run(args: argparse.Namespace) -> None:
    """`tjs run` (cli/books `cmd_run`): the run (`_run_all`), and its
    state told it ended, however it ends: what only a full run's stages
    are asked (stage_table `_refuse_unbuilt`, TJ-5619) is not asked of a
    build after it in this process (a view later in a chain, a test's)."""
    from taxjson.lib.safe_write import keeping
    try:
        with keeping(ST.keep_from_run):
            _run_all(args)
    finally:
        run_state.current.full_run = False
        _end_keeping()


def _end_keeping() -> None:
    """The run ended, whatever ended it: the files of yours it moved said
    (`_say_kept_yours`, where the run did not reach its close)."""
    if run_state.current.keeps_in is not None:
        _say_kept_yours()
        run_state.current.keeps_in = None


def _say_kept_yours() -> None:
    """The files of yours this run moved to work/kept/ before it wrote, or
    removed, its own at their names (stage_table `keep_from_run`, TJ-6240),
    in one line, where they went first (the list behind `--details`)."""
    kept, run_state.current.kept_yours = run_state.current.kept_yours, []
    if len(kept) == 1:
        (rel, to, why), = kept
        there = run_state.current.keeps_in and os.path.isfile(
            run_state.current.keeps_in.parent / rel)
        _say("note", ST.moved_aside_text(rel, to, why, **({} if there else {"tail": ""})),
             indent="  ", file=sys.stdout)
    elif kept:
        _say("note", f"moved {len(kept)} files to work/{ST.KEPT_DIR}/: "
             f"{', '.join(f for f, _t, _w in kept[:3])}"
             f"{f' +{len(kept) - 3} more' if len(kept) > 3 else ''}; each was at a name taxjson "
             f"uses and not as taxjson wrote it; taxjson reads nothing there and deletes "
             f"nothing there",
             *[f"{f} ({why}) -> {to}" for f, to, why in kept], indent="  ", file=sys.stdout)


def _run_all(args: argparse.Namespace) -> None:
    root, cfg, accounts, settings, config_read = _run_config(args)

    inputs_dir, cache, reports_dir, _started, _stopped_before = _run_folders(
        root, args, cfg, config_read)
    ticker_map_arg, _tmap_parsed, sec_overrides_arg, mh_arg = _run_maps(root, accounts, cache)

    _booked_twice = _run_duplicate_inputs(inputs_dir, accounts, args)

    rates, sheltered_items, taxable_items, no_input, pending_accounts = _run_first_pass(
        settings, cache, root, inputs_dir, accounts, args, reports_dir, ticker_map_arg,
        sec_overrides_arg, mh_arg, cfg)
    if not args.account:
        _refuse_unnamed_box18(root, cfg, accounts, lambda: _elections_pending(
            settings, cache, inputs_dir, [(n, a) for n, a in sheltered_items + taxable_items
                                          if not a.crypto and _has_inputs(root, n)],
            args, reports_dir, rates, (ticker_map_arg, sec_overrides_arg, mh_arg)))

    sheltered_outputs, _skipped_no_input, sheltered_base, _sheltered_merge_inputs = (
        _run_sheltered(sheltered_items, settings, inputs_dir, cache, reports_dir, rates,
                       ticker_map_arg, sec_overrides_arg, mh_arg, no_input, args,
                       pending_accounts, accounts))

    taxable_outputs, _blend_names, _crypto_blend_names, _crypto_blend = _run_taxable(
        settings, accounts, cache, args, taxable_items, inputs_dir, reports_dir, rates,
        ticker_map_arg, sec_overrides_arg, mh_arg, no_input, pending_accounts,
        _skipped_no_input, sheltered_base)
    _run_box18(cache, cfg, settings, args, accounts, (sheltered_outputs, taxable_outputs),
               pending_accounts)

    # An in-kind contribution's plan acquisition is a purchase for the
    # loss rule (CA-INKIND-04): marked in the combined book (or the book
    # written for it) once every taxable account's transfer evidence is
    # read, before the cross-account passes use it.
    if not args.account or _sheltered_merge_inputs:
        sheltered_base = stage_in_kind_context(root, cache, settings,
                                               sheltered_base)
    _run_crypto_pass(taxable_outputs, settings, cache, reports_dir, sheltered_base, mh_arg)
    _record_skipped_accounts(cache, _skipped_no_input,
                             only=args.account or None)
    if (not args.account and not pending_accounts
            and not sheltered_outputs and not taxable_outputs):
        # Every account was skipped for having no inputs: "Done" with
        # exit 0 read as success on an empty project (2026-09 CLI audit).
        # The exports folder as configured (../inputs, backlog TJ-0133).
        # It built no books, so it leaves no mark of a run that stopped
        # (_drop_run_records): the commands say "the last run had no input"
        # (cli/command_checks `_refuse_no_input_books`, TJ-0155). An earlier run's
        # mark stays: that run stopped, and the rows it wrote are still in
        # work/, which an export put back would let the commands read as
        # clean books (the review of TJ-5722).
        if not _stopped_before:
            from taxjson.lib.fingerprint_record import RUN_STARTED_FILE
            _drop_work_file(cache / RUN_STARTED_FILE)
        _in = _PL.shown(_PL.inputs_dir(root), root)
        # It returns before the sweep: the books of earlier runs stay, said
        # as they are (a run with --account told the next full run would
        # remove them: one that builds an account's books; TJ-6185).
        from taxjson.lib.report_model import account_books, book_names
        _kept = [f"work/{n}" for a in dict.fromkeys([*accounts, *book_names(cache)])
                 for n in account_books(cache, a)]
        _say("warning", "no account had any input — nothing was computed",
             f"Drop broker CSV exports (or .tt files) into "
             f"{_in}/<account>/ and re-run.",
             *([f"The books in work/ from earlier runs stay as they were: "
                f"{', '.join(_kept)}. A run that builds no account's books removes "
                f"none of them."] if _kept else []), prog=f"{_PROG} run",
             short=f"no account had any input — nothing was computed: put "
                   f"each broker's export in {_in}/<account>/ "
                   f"(docs/brokers.md) and re-run"
                   + (f" (the books in work/ from earlier runs stay: "
                      f"{', '.join(_kept)})" if _kept else ""))
        if getattr(args, "strict", False):
            raise SystemExit(EXIT_FAILURE)
        return
    try:
        _run_reports(root, settings, cache, ticker_map_arg, mh_arg, cfg, _tmap_parsed,
                     pending_accounts, args, _blend_names, reports_dir, sheltered_base,
                     _crypto_blend_names, _crypto_blend, taxable_outputs, sheltered_outputs,
                     accounts)
    finally:
        # The passes across accounts run inside `_run_reports`, the reports
        # and the `--strict` exits after them: whatever ends it, the files
        # the passes wrote are the ones served (TJ-5473, the verify's V4).
        _record_loss_checks(root, settings, accounts, args, inputs_dir,
                            [n for n, _o, _c in taxable_outputs]
                            + [n for n, _o in sheltered_outputs], _crypto_blend)

    if pending_accounts:
        # The run ends at its elections (exit 3) before the solver's check
        # below: the books it did build are checked first and said, in the
        # same words, so they are not read as clean meanwhile (TJ-5656).
        # The exit stays 3: the elections are what to do next, and the run
        # after them stops on the solver with exit 1.
        _say_unconverged_before_elections(_solver_not_converged_in(
            cache, [n for n, _o, _c in taxable_outputs] + [n for n, _o in sheltered_outputs]))
    _run_pending_elections(pending_accounts, cache, args, root)

    try:
        _booked_twice = _run_cross_reports(args, cache, reports_dir, accounts, sheltered_outputs,
                                           taxable_outputs, settings, sheltered_base,
                                           ticker_map_arg, mh_arg, _booked_twice, _crypto_blend)
    finally:
        if not args.account:
            # Again, of the books as its sweep left them (TJ-6221, TJ-6222).
            _record_loss_checks(root, settings, accounts, args, inputs_dir,
                                [n for n, _o, _c in taxable_outputs]
                                + [n for n, _o in sheltered_outputs], _crypto_blend)
    _say_washes_no_stage_writes(root, accounts)
    _say_rates_after_published(root, settings, accounts)
    _say_rates_not_noon(root, settings, accounts)
    _unconverged = _solver_not_converged_in(
        cache, [n for n, _o, _c in taxable_outputs] + [n for n, _o in sheltered_outputs])
    _run_finish(cache, settings, rates, reports_dir, sheltered_outputs, taxable_outputs, root,
                accounts, args, cfg, _booked_twice, _started, inputs_dir, _unconverged)

    if not args.account:
        _first_run_summary(root, cfg, cache, mh_arg, _unconverged)
    if args.account:
        # A single-account run can't do cross-account wash detection or the
        # combined cross-account reports — those are SKIPPED (previously they
        # ran on just this account's data and silently OVERWROTE the combined
        # ccd/leaps/crosslistings with one-account truncations).
        # `<account>_wash.sum` and the combined reports keep whatever the
        # last FULL run wrote.
        # Canada's rule is the superficial-loss rule (audit A2-1360).
        _rule_n = ("wash-sale" if _country(settings) == "usa"
                   else "superficial-loss")
        _say("warning", f"single-account run ({args.account}): cross-account "
             f"{_rule_n} detection and the combined cross-account reports "
             f"were skipped",
             "They keep the last full run's contents. Run `tjs run` "
             "with no --account before filing.", prog=f"{_PROG} run",
             short=f"single-account run ({args.account}) skipped the "
                   f"cross-account {_rule_n} pass, so `tjs run` fully "
                   f"before filing")
    _stop_on_unconverged_solver(_unconverged)


def _solver_not_converged_in(cache: Path, names: Iterable[str]) -> List[str]:
    """The accounts among `names` (the ones this run built) whose books the
    superficial-loss solver built without converging: a gains book of
    theirs, the account's own (`<name>_gains.json`) or the pass across
    accounts' (`<name>_gains_wash.json`, the blended pass's summary split
    into it), whose summary says `wash_solver_converged` false (engine/ca/
    taxrules; only Canada's engine has the solver, TJ-5615). A book that
    does not read is left to the checks that read it; a wash file no record
    vouches for is none of the run's (lib/report_model `stray_wash`,
    TJ-6185)."""
    from taxjson.lib.pipeline import solver_converged_in
    from taxjson.lib.report_model import stray_wash
    return [name for name in names
            if not all(solver_converged_in(p) for p in (
                cache / f"{name}_gains.json", cache / f"{name}_gains_wash.json")
                if not stray_wash(p))]


def _say_unconverged_before_elections(names: Sequence[str]) -> None:
    """An Error, no exit, for the books of `names` the solver built without
    converging in a run that ends at its elections (exit 3, the elections'
    message last: `_run_pending_elections`)."""
    if not names:
        return
    from taxjson.lib.fingerprint_record import (SOLVER_NOT_CONVERGED_FIX,
                                                solver_not_converged_text)
    _say("error", solver_not_converged_text(list(names)),
         "The books built so far are written so you can look at them; the "
         "filing commands refuse them.", SOLVER_NOT_CONVERGED_FIX, prog=f"{_PROG} run")


def _stop_on_unconverged_solver(names: Sequence[str]) -> None:
    """Exit 1, last, when the superficial-loss solver did not converge on
    the books of `names` (`_solver_not_converged_in`): an Error naming them
    and what it means, every book and report already written so they can
    be read, and the full run's record says it so the filing commands
    refuse them (lib/fingerprint_record `solver_not_converged`). Exit 1 as
    a failed stage's: not a `--strict` gate, as such books are never to be
    filed (TJ-5615; the console said nothing, the run exited 0)."""
    if not names:
        return
    from taxjson.lib.fingerprint_record import (SOLVER_NOT_CONVERGED_FIX,
                                                solver_not_converged_text)
    _die(solver_not_converged_text(list(names)),
         "The books and reports are written so you can look at them; the "
         "filing commands refuse them.", SOLVER_NOT_CONVERGED_FIX)


def _short_positions_cands(base_json: Path, account: str,
                           ticker_map: Optional[Path],
                           missing_history: Optional[Path],
                           country: Optional[str] = None) -> List[Any]:
    """A taxable account's positions that go short in its books — a sale
    with no purchase in the files, unless the broker marks it a short
    sale or codes it closing (those are said as ATTENTION lines) — read
    like find-missing-history reads them (a journal's same-day legs —
    lib/missing_history.walk_journal_symbols — and the .tt OPENING
    cost=unknown lines are not missing history), a day's rows walked as
    `country`'s engine books them (TJ-5264). [] when the
    books cannot be read (advisory: never breaks a run)."""
    try:
        from taxjson.lib.tx_load import load_transactions
        from taxjson.lib.first_run import read_missing_history_pairs
        from taxjson.lib.missing_history import (account_types_near,
                                                  detect_missing_history,
                                                  forward_dated,
                                                  owed_reading,
                                                  owed_stock_dividends,
                                                  walk_journal_symbols)
        # (A stock dividend the gains engine booked on a short, as it
        # booked it: TJ-5281.)
        txs = owed_reading(load_transactions(base_json), owed_stock_dividends(
            Path(base_json).parent, accounts=[account]))
        journal = walk_journal_symbols(
            Path(base_json).parent,
            ticker_map if ticker_map and Path(ticker_map).is_file()
            else None)
        from taxjson.lib.first_run import replaced_openings
        covered = {(sym, a.lower()) for sym, a in
                   read_missing_history_pairs(missing_history)}
        # (A line an opening snapshot replaced opens nothing: TJ-5007.)
        covered -= replaced_openings(Path(base_json).parent)
        # A line's units under the symbol a rename row gave them: the
        # walk reports a renamed holding under its new symbol (backlog
        # TJ-5042: the dated rename moves an unknown-cost opening).
        _fwd = forward_dated(txs)
        for _ in range(len(_fwd) + 1):
            _more = {(new.upper(), a.lower())
                     for (old, a), news in _fwd.items()
                     if (old.upper(), a.lower()) in covered
                     for new, _d in news} - covered
            if not _more:
                break
            covered |= _more

        def _cands(rows, registered):
            return [c for c in detect_missing_history(
                        rows, include_broker_shorts=True,
                        registered_accounts=registered,
                        journal_symbols=journal, country=country)
                    if c.account == account and not c.broker_marked_short
                    and not c.broker_says_closing
                    and (str(c.symbol).upper(), account.lower())
                    not in covered]
        found = _cands(txs, {account: False})
        if not found:
            return found
        # A split another taxable account reports re-denominates this
        # account's units too, as in the engine and find-missing-history
        # (backlog TJ-0832): a sale of those units is no short (TJ-1258).
        types = dict(account_types_near(base_json), **{account: False})
        splits = []
        for f in _project_base_files(Path(base_json).parent):
            if f == Path(base_json):
                continue
            try:
                splits += [t for t in load_transactions(f)
                           if t.action == "SPLIT" and t.account != account
                           and types.get(t.account) is False]
            except (OSError, ValueError):
                continue
        return _cands(txs + splits, types) if splits else found
    except Exception:                               # noqa: BLE001
        return []


def _short_positions_note(account: str, symbols: List[str],
                          booked: str = "open") -> Tuple[str, ...]:
    """The note (headline, detail) naming a taxable account's positions
    that go short (_short_positions_cands) and bear on the tax year.
    `booked`: what the gains engine did with their sales
    (lib/first_run.engine_booking, the split the run's closing summary
    and `tjs sum` say too): "open" — not in any total —,
    "short_cover" — a short sale a later purchase closed, in the totals
    — or "matched" — sold from a purchase in the files."""
    shown = ", ".join(symbols[:5]) \
        + (f" +{len(symbols) - 5} more" if len(symbols) > 5 else "")
    if booked == "short_cover":
        return (f"{len(symbols)} position(s) go short in {account}'s data "
                f"({shown}): booked as short sales closed by a later "
                f"purchase",
                "Sales with no purchase in your files, unless they were "
                "real short sales. Their gain is in the totals at the "
                "covering purchase's cost — not yours if you held the "
                "shares before your files start; `tjs "
                "find-missing-history` lists them with the fixes.")
    if booked == "matched":
        return (f"{len(symbols)} position(s) read short in {account}'s "
                f"data by the missing-history check ({shown})",
                "The gains engine sold them from purchases in your files, "
                "so they are in the totals; the check reads that day's "
                "rows in another order: compare it with the broker's "
                "trades.")
    return (f"{len(symbols)} position(s) go short in {account}'s data "
            f"({shown})",
            "Sales with no purchase in your files, unless they were real "
            "short sales. Until the purchase is supplied their gain is in "
            "no total — `tjs find-missing-history` lists them with "
            "the fixes.")


def _short_blocks(gains_json: Path) -> List[List[str]]:
    """The `ATTENTION: short:` messages of a gains stage's .diag, each
    with its continuation lines."""
    from taxjson.lib.pipeline import ATTENTION_SHORT
    out: List[List[str]] = []
    cur: Optional[List[str]] = None
    for line in _diag_lines(gains_json):
        if cur is not None and line[:1] in (" ", "\t") and line.strip():
            cur.append(line)
            continue
        cur = None
        if line.startswith(ATTENTION_SHORT):
            cur = [line]
            out.append(cur)
    return out


def _report_short_positions(root: Path, settings: Settings,
                            cache: Path, ticker_map: Optional[Path],
                            missing_history: Optional[Path]) -> None:
    """The positions that go short in this run's books (sales with no
    purchase in the files), once, after every account's books: the ones
    that bear on the tax year one by one — a row of the year draws on
    the missing purchase or touches the position at all, or (Canada) an
    other taxable account of its ACB pool trades it that year; the test
    find-missing-history sorts by (lib/missing_history.
    classify_year_shorts) — and the rest in ONE line that names the
    command recording them. Display only: each gains stage's .diag and
    the .sum DIAGNOSTICS keep every line (owner request: a position
    that went short years ago and never comes up again is noise)."""
    sources = list(run_state.current.short_sources)
    run_state.current.short_sources.clear()
    year = settings.year
    blocks: List[Tuple[Tuple[str, str], List[str]]] = []
    unmarked: List[Tuple[str, List[Any]]] = []
    for name, base_json, gains_json, taxable_equity in sources:
        for b in _short_blocks(gains_json):
            m = _SHORT_KEY_RE.match(b[0])
            blocks.append(((m["sym"], m["acct"]) if m else ("", ""), b))
        if taxable_equity:
            unmarked.append((name, _short_positions_cands(
                base_json, name, ticker_map, missing_history,
                _country(settings))))
    if not blocks and not any(c for _n, c in unmarked):
        return
    rows = (_year_short_rows(root, _project_base_files(cache), year)
            if year else {})

    def _listed(key) -> bool:
        r = rows.get(key)
        return r is None or r.year_listed

    shown_blocks, outside = [], {}
    for key, b in blocks:
        if _listed(key):
            shown_blocks.append(b)
        else:
            outside[key] = rows[key]
            # (a later pass's echo of it — the blended pass, a failed
            # stage — is not shown either)
            run_state.current.shown.add(("short",) + key)
    # What the gains engine booked for each listed pair (the split the
    # closing summary and `tjs sum` make, lib/first_run.
    # engine_booking): a short a later purchase of the year closed is IN
    # the totals — "in no total" said for it contradicted both. This
    # run's plain gains files: the cross-account wash pass has not yet
    # rebuilt <acct>_gains_wash.json, the last run's (third pre-release
    # review, finding 5).
    booked: Dict[Tuple[str, str], str] = {}
    if rows:
        try:
            from taxjson.lib.first_run import engine_booking
            booked = engine_booking(
                cache, [rows[(c.symbol, c.account)]
                        for _n, cands in unmarked for c in cands
                        if (c.symbol, c.account) in rows],
                year, date_basis=_tax_date_basis(settings),
                prefer_wash=False)
        except Exception:                           # noqa: BLE001
            booked = {}
    notes: List[Tuple[str, List[str], str]] = []
    for name, cands in unmarked:
        keep: Dict[str, List[str]] = {}
        for c in cands:
            key = (c.symbol, c.account)
            if _listed(key):
                keep.setdefault(booked.get(key, "open"), []).append(
                    c.symbol)
            else:
                outside[key] = rows[key]
        for how in ("open", "short_cover", "matched"):
            if keep.get(how):
                notes.append((name, keep[how], how))
    _step("Checking for missing purchase history")
    for b in shown_blocks:
        for line in b:
            _echo_captured(line, once=True)
    for name, syms, how in notes:
        _say("note", *_short_positions_note(name, syms, how), indent="  ",
             file=sys.stdout)
    if notes:
        # A day a TOBASE line's two listings trade opposite ways with no
        # journal on it reads in clock order: the line to add when the
        # units were journaled (lib/missing_history.
        # undeclared_journal_days).
        try:
            from taxjson.lib.missing_history import undeclared_journal_days
            _named = {n[0] for n in notes}
            _undecl = [u for u in undeclared_journal_days(cache, ticker_map)
                       if u[0] in _named]
        except Exception:                           # noqa: BLE001
            _undecl = []
        if _undecl:
            _say("note", f"{len(_undecl)} day(s) with a buy of one listing "
                 f"and a sale of the other that a ticker.map TOBASE line "
                 f"joins, the same quantity, and no journal",
                 "A TOBASE line says two listings are one security, not "
                 "that units moved between them: such a day reads in "
                 "clock order, and a sale stamped before the buy is a "
                 "sale with no purchase. If the units were journaled (a "
                 "Norbert's gambit), declare each journal in a .tt file "
                 "of its account: "
                 + "; ".join(f"`JOURNAL {d} {b} {s_} {q:g}` ({a})"
                             for a, d, b, s_, q in _undecl[:5])
                 + (" ..." if len(_undecl) > 5 else "") + ".",
                 indent="  ", file=sys.stdout)
    # A cover traded the year before and delivered in this one: its loss
    # is this year's (US-DATE-01), though the walk dates it by its trade
    # (backlog TJ-1266).
    in_year = _with_a_gain_in_year(cache, outside, year) if outside else []
    if in_year:
        n = len(in_year)
        _say("note", f"{n} position{'' if n == 1 else 's'} went short "
             f"before {year} with missing history; the cover's loss is in "
             f"{year}'s numbers",
             f"No purchase in your files. The cover was traded before {year} "
             f"and delivered in it, which dates a short's loss. `tjs gains` "
             f"has the row; `tjs find-missing-history` lists the position.",
             indent="  ", file=sys.stdout)
        outside = {k: v for k, v in outside.items() if k not in in_year}
    if outside:
        n = len(outside)
        when = ("before" if all(
            (r.candidate.first_negative_date or "") < f"{year}-01-01"
            for r in outside.values()) else "outside")
        _say("note", f"{n} position{'' if n == 1 else 's'} went short "
             f"{when} {year} with missing history; no effect on {year}'s "
             f"numbers",
             f"No purchase in your files and no {year} activity. `tjs "
             f"find-missing-history` lists {'it' if n == 1 else 'them'}; "
             f"`tjs find-missing-history --write-missing-history "
             f"--outside-year` records {'it' if n == 1 else 'them'} in "
             f"inputs/<account>/missing_history.tt so the run stops listing "
             f"{'it' if n == 1 else 'them'}.", indent="  ",
             file=sys.stdout)


def _with_a_gain_in_year(cache: Path, keys: Iterable[Tuple[str, str]],
                         year: Any) -> List[Tuple[str, str]]:
    """Of the (symbol, account) `keys`, those whose plain gains file has a
    disposition dated in `year`."""
    import json
    from taxjson.lib.report_model import resolve_gains_files
    try:
        files = resolve_gains_files(cache, prefer_wash=False)
    except Exception:                                   # noqa: BLE001
        return []
    out = []
    for sym, acct in keys:
        try:
            doc = json.loads(Path(files[acct]).read_text(encoding="utf-8"))
        except (KeyError, OSError, TypeError, ValueError):
            continue
        rows = doc.get("transactions") if isinstance(doc, dict) else None
        if any(isinstance(t, dict) and t.get("qty") and t.get("symbol") == sym
               and str(t.get("date") or "").startswith(str(year))
               for t in rows or []):
            out.append((sym, acct))
    return out


def _first_run_summary(root: Path, cfg: Dict[str, Any], cache: Path,
                       mh_file: Optional[Path],
                       unconverged: Sequence[str] = ()) -> None:
    """What the books show is still incomplete, each with the command
    that lists it (lib/first_run): printed after a full run when any
    count is nonzero, silent when clean; the counts also go to
    reports/run_summary.json. Advisory — never breaks a run. The run
    removed the last run's file before it was recorded (`_run_finish`):
    a summary that cannot be built or written is said, and none is left
    (TJ-5620). The file carries the solver's verdict too: `solver_not_converged`,
    the accounts (`unconverged`) whose books the superficial-loss solver built
    without converging, [] on a clean run (TJ-5656; the run's record has the
    same list)."""
    from taxjson.lib import first_run as FR
    from taxjson.lib.holdings_dir import where_used
    # In reports/, not work/: every work/*.json is read as a stage file by
    # the fees report (and a planted symlink there must not break the next
    # run's fees stage).
    _summary = cache.parent / "reports" / FR.SUMMARY_FILE
    try:
        doc = FR.collect(root, cfg, missing_history=mh_file,
                         arrivals=transfer_arrivals(root, cache,
                                                    accounts_of(cfg)))
        # Splits booked on one of two readings (lib/split_readings, TJ-6145):
        # the run's own state, vouched for by now (`_run_finish`); the key
        # only where there is something to say (None: the check could not run).
        from taxjson.lib.split_readings import summary_of
        _said = summary_of(cache)
        if _said != []:
            doc["split_readings"] = _said
        # Worked out here, never written to run_summary.json: a holdings
        # file is a check-only input. The doc's `unchecked_accounts`
        # (lib/first_run) is read from the same files and is written,
        # though input_fingerprint hashes none of them (backlog TJ-5386).
        holdings = where_used(root, cfg.get("accounts"))
    except Exception as e:                          # noqa: BLE001
        _drop_unwritten(_summary, root)
        _say("warning", f"the closing summary could not be built, so "
             f"reports/{FR.SUMMARY_FILE} is not written ({type(e).__name__}: {e})",
             prog=_PROG)
        return
    import json as _json
    try:
        if _summary.is_dir() and not _summary.is_symlink():
            raise IsADirectoryError(f"{_out_relpath(_summary, root)} is a folder")
        from taxjson.lib.safe_write import write_changed
        write_changed(_summary, _json.dumps(
            dict(doc, solver_not_converged=[str(n) for n in unconverged]),
            indent=2, sort_keys=True) + "\n")
    except OSError as e:
        _say("warning", f"reports/{FR.SUMMARY_FILE} could not be written: {e}",
             "`tjs checklist` and `tjs sanity` read its counts: run `tjs run` "
             "again once it can be.", prog=_PROG)
    from taxjson.lib.out import show_blocks
    # (a project with only .tt OPENING cost=unknown lines: named so)
    show_blocks(FR.render_blocks(doc, mh_name="missing_history.tt",
                                 concise=_run_concise(sys.stdout),
                                 details_hint=run_state.current.details_hidden,
                                 holdings=holdings),
                sys.stdout)


def _manifest_path_for(acct_dir: Path, cache: Path, name: str) -> Path:
    """The corp-action elections manifest the pipeline uses for an account.
    Delegates to _resolve_manifest (read-only mode) so `tjs elections` and
    the run pipeline can never disagree about which file is live — a
    legacy work/ manifest is migrated to inputs/ on first touch."""
    return _resolve_manifest(acct_dir, cache, name, create=False)


def _load_pending_agg(path: Path) -> Dict[str, Any]:
    """work/pending_elections.json, shape-checked: an object whose
    `accounts` maps each account to {"pending": [event, ...]}, each
    event an object with a text `event_id` and `options` a list of
    objects with a text `election`. Anything else (truncated, not
    UTF-8, a directory, a list, a pending row that is a number) is an
    InputFileError naming the file — elections --pending, elections --set and
    run --account read it bare and tracebacked (re-audit A2-0471,
    A2-0779, A2-1419, A2-1439, A2-1457, A2-1460)."""
    from taxjson.lib.json_input import InputFileError, read_json_doc
    doc = read_json_doc(path, list_key=None)
    accts = doc.get("accounts")
    if accts is None:
        doc["accounts"] = accts = {}
    if not isinstance(accts, dict):
        raise InputFileError(f'{path}: "accounts" must be an object')
    for a, ad in accts.items():
        if not isinstance(ad, dict):
            raise InputFileError(f'{path}: account {a!r} must be an '
                                 f'object')
        pend = ad.get("pending")
        if pend is None:
            ad["pending"] = pend = []
        if not isinstance(pend, list):
            raise InputFileError(f'{path}: {a}: "pending" must be a list')
        for i, ev in enumerate(pend):
            if not isinstance(ev, dict) \
                    or not isinstance(ev.get("event_id"), str):
                raise InputFileError(f'{path}: {a}: pending entry {i} '
                                     f'must be an object with an '
                                     f'"event_id"')
            opts = ev.get("options")
            if opts is None:
                ev["options"] = opts = []
            if not isinstance(opts, list) or any(
                    not isinstance(o, dict)
                    or not isinstance(o.get("election"), str)
                    or not isinstance(o.get("hints") or [], list)
                    or any(not isinstance(h, dict)
                           or not isinstance(h.get("key"), str)
                           for h in (o.get("hints") or []))
                    for o in opts):
                raise InputFileError(f'{path}: {a}: {ev["event_id"]}: '
                                     f'"options" must be a list of '
                                     f'{{"election": ...}} objects')
    return doc


# Native (pre-base) per-account transaction file, in preference order: the raw
# equity merge, then the crypto native (post fill-crypto-prices), then sorted.
# These carry NATIVE currency with NO TOBASE / currency-to-base mapping —
# exactly what `tjs events` shows.
_NATIVE_TX_SUFFIXES = CGD_NATIVE_SUFFIXES


def _native_tx_file(cache: Path, account: str, crypto: Optional[bool] = None
                    ) -> Optional[Path]:
    """`account`'s native transaction file in `cache`, of the kind
    `crypto` taxjson.toml gives it when known: lib/cg_dividends
    `native_file`, the one choice every view and slip-audit make."""
    return native_file(cache, account, crypto)


def _locked_grant_since(root: Path, settings: Settings
                        ) -> Optional[Tuple[int, str]]:
    """(since, lock label) from the most recent filed-year lock — the
    project's own or the one [settings] prior_year_record names — that
    records grant timing with an option_grant_since; None otherwise."""
    from taxjson.lib import filed_locks as _tfl
    try:
        locks = _tfl.project_locks(root, settings)
    except _tfl.PriorRecordError:
        return None
    for _y, p, _w in sorted(locks, key=lambda t: t[0], reverse=True):
        try:
            # The one lock check (read_lock): a damaged or other-country
            # lock is not the year to copy (backlog TJ-0069).
            ot = _tfl.read_lock(p, settings,
                                prior=_w != "local").get("option_timing")
        except ValueError:              # LockProblem; a bad country
            continue
        if not isinstance(ot, dict) or str(
                ot.get("option_premium_timing") or "").lower() != "grant":
            continue
        try:
            return int(ot.get("option_grant_since")), \
                _tfl.lock_label(root, p)
        except (TypeError, ValueError):
            continue
    return None


def _books_write_options(root: Path, accounts: Mapping[str, AccountSettings]
                         ) -> Optional[bool]:
    """Whether a taxable equity account's books (work/<acct>_base.json)
    hold a written option (lib/option_boundary.write_lots): True /
    False, or None when no such book can be read."""
    import json as _json
    from taxjson.model.transaction import TaxTransaction
    from taxjson.lib.option_boundary import write_lots
    fields = TaxTransaction.__dataclass_fields__
    seen = False
    for name, acfg in sorted((accounts or {}).items()):
        if not acfg.taxable or acfg.crypto:
            continue
        try:
            doc = _json.loads((Path(root) / "work" / f"{name}_base.json")
                              .read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        raw = doc.get("transactions") if isinstance(doc, dict) else doc
        txs = []
        for r in raw if isinstance(raw, list) else []:
            if isinstance(r, dict):
                try:
                    txs.append(TaxTransaction(
                        **{k: v for k, v in r.items() if k in fields}))
                except TypeError:
                    continue
        seen = True
        if write_lots(txs):
            return True
    return False if seen else None


def _grant_since_after_year(settings: Settings) -> Optional[str]:
    """One line when a Canadian project's option_grant_timing_since is
    later than its year: its written options are then taxed at the
    close, not when written — usually `year` lowered (filing an earlier
    year) with the key left as an earlier project wrote it."""
    if _country(settings) in ("us", "usa"):
        return None
    since, yr = settings.option_grant_timing_since, \
        settings.year
    if not (isinstance(since, int) and isinstance(yr, int)) \
            or isinstance(since, bool) or isinstance(yr, bool) \
            or since <= yr:
        return None
    if premium_timing(settings) != "grant":
        return None
    return (f"option_grant_timing_since = {since} is after year = {yr}: "
            f"{yr}'s written options are taxed at the close (right only "
            f"if {yr} was filed that way)")


def _grant_since_warning(settings: Settings,
                         root: Optional[Path] = None,
                         accounts: Optional[Dict[str, Any]] = None
                         ) -> Optional[str]:
    """The warning for a Canada project on grant timing with no explicit
    `option_grant_timing_since`: the default is the PROJECT year, which
    moves every year — consecutive default projects tax a year-straddling
    premium twice (2026-09 audit: +399 in 2025, +298 in 2026, for a 298
    economic gain). None when the key is set or does not apply — also
    when `accounts` (the [accounts] table) has no non-crypto taxable
    account: a crypto-only project writes no options (one gate for run,
    carryover and option-boundary, A2-1144)."""
    if _country(settings) in (
            "us", "usa"):
        return None
    accounts = typed_accounts(accounts) if accounts is not None else None
    if accounts is not None and not any(
            _c.taxable and not _c.crypto for _c in accounts.values()):
        return None
    if premium_timing(settings) != "grant":
        return None
    if settings.option_grant_timing_since not in (None, ""):
        return None
    if root is not None and accounts is not None \
            and _books_write_options(root, accounts) is not True:
        # No written option in the books, or no taxable equity books at
        # all (the scaffold's empty margin account, skipped: a crypto-
        # only use, backlog TJ-0162): the default (the project year)
        # decides nothing (init leaves the key commented).
        return None
    yr = settings.year
    if not isinstance(yr, int) or isinstance(yr, bool):
        # No year: the missing year is the real error (run and
        # option-boundary say so); never suggest "since = None"
        # (S044-06).
        return None
    # A filed-year lock that records an earlier `since` is the year to
    # copy: "e.g. <project year>" put last year's year-straddling
    # contracts back on close timing and taxed their premium twice
    # (A2-1142).
    locked = _locked_grant_since(root, settings) if root else None
    example = (f"{locked[0]}, the year {locked[1]} records"
               if locked else f"{yr}")
    return (f"[settings] option_grant_timing_since is not set, so grant "
            f"timing (ITA s.49(1)) starts at the project year ({yr}) — a "
            f"default that MOVES when you bump `year`: next year's project "
            f"would put this year's year-straddling written options back "
            f"on close timing and tax their premium a second time. Add "
            f"`option_grant_timing_since = <first year you file under "
            f"grant timing>` (e.g. {example}) to [settings] once and keep "
            f"it unchanged in every later year's project.")


def _write_dated_events_state(root: Path, cfg: Dict[str, Any], cache: Path,
                              tmap: Any) -> List[Dict[str, Any]]:
    """work/dated_events.state (lib/dated_events): every declared journal
    with its status, and every rename event the books carry (each
    account's base rows) with its source and declarations, plus each
    declaration no account's books carried. Returns the rename records."""
    from taxjson.lib import dated_events as DE
    from taxjson.lib.renames import _book_rows
    decl = run_state.current.dated_events.get(cache.resolve())
    if decl is not None and decl.events:
        # Every event, the map's included, merged (resolve_renames).
        declared = list(decl.events)
    else:
        declared = list(getattr(tmap, "dated", ()) or ()) if tmap else []
        declared += list(decl.renames) if decl is not None else []
    try:
        rows = _book_rows(root, cfg)
    except ValueError:
        rows = []
    mapping: Dict[str, str] = {}
    if tmap is not None:
        from taxjson.lib.ticker_map_rules import merge_renames
        try:
            mapping = merge_renames(tmap, to_base=True)
        except ValueError:
            mapping = {}
    records = DE.rename_records(rows, declared, mapping)
    doc = DE.state_doc(decl.journals if decl is not None else (), records)
    import json
    text = json.dumps(doc, indent=2, sort_keys=True,
                      ensure_ascii=False) + "\n"
    path = cache / DE.STATE
    _write_work_stamp(path, text, changed_only=True)
    return records


def _warn_unused_renames(records: List[Dict[str, Any]], *,
                         strict: bool = False) -> None:
    """A declared rename no account's books carry (a typo of the symbol,
    a date after the last OLD row was sold, an account of the other kind):
    one Warning per declaration, naming its line (second pre-release
    review, 11); --strict stops, like the other unresolved rename items
    (third pre-release review, 7)."""
    unused = [r for r in records if r.get("status") == "unused"]
    for r in unused:
        where = ", ".join(r.get("where") or []) or "a declaration"
        _say_once(("rename-unused", where, r["old"], r["new"]), "warning",
                  f"{where}: RENAME {r['date']} {r['old']} {r['new']} books "
                  f"nothing",
                  f"No account's books hold {r['old']} before "
                  f"{r['date']} (in an account of the line's kind: "
                  f"securities or crypto) — check the symbols (a typo?) "
                  f"and the date, or delete the line. `tjs renames` "
                  f"lists it.", prog=_PROG)
    if unused and strict:
        _die(f"--strict: {len(unused)} declared rename(s) book nothing "
             f"— aborting",
             "See the warnings above and `tjs renames --pending`.")


def _check_renamed_late(root: Path, *, strict: bool) -> None:
    """A trade in a renamed ticker after its rename date that no
    declaration resolves (a .tt `RENAME <date> OLD NEW late=...` line, or
    a legacy ticker.map one: lib/renames, A2-0197): ATTENTION, and
    --strict stops."""
    from taxjson.lib.renames import unresolved_late
    try:
        rows = unresolved_late(root, load_config(root))
    except ValueError as e:
        _say("warning", *_split_msg(str(e)), indent="  ")
        return
    seen: Dict[Tuple[str, str], int] = {}
    for x in rows:
        k = (x["symbol"], x["rename_date"])
        seen[k] = seen.get(k, 0) + 1
    for (sym, d), n in sorted(seen.items()):
        new = next(x["renamed_to"] for x in rows
                   if (x["symbol"], x["rename_date"]) == (sym, d))
        _say("attention", f"{n} trade(s) in {sym} after its rename to "
             f"{new} on {d}",
             "Booked as a separate security until a .tt RENAME line says "
             "which it is (`late=fold` or `late=separate`; `tjs "
             "renames` prints the lines).", indent="  ")
    if rows and strict:
        _die(f"--strict: {len(rows)} trade(s) in a renamed ticker after "
             f"its rename are not declared — aborting",
             "See the warnings above and `tjs renames`.")


def _check_year_end_exact(cache: Path, *, strict: bool) -> None:
    """A year-end position the engine could not read exactly on the
    project's tax_date (its own rows cross the two date orders: an
    ATTENTION of each account's gains stage, echoed there; TJ-4984):
    --strict stops."""
    from taxjson.lib.stage_msg import YEAR_END_INEXACT
    said = set()
    for p in sorted(cache.glob("*_gains.json.diag")):
        try:
            said.update(ln for ln in p.read_text(errors="replace").splitlines()
                        if ln.startswith(YEAR_END_INEXACT))
        except OSError:
            continue
    if said and strict:
        _die(f"--strict: {len(said)} year-end position(s) are not exact on "
             f"the project's tax_date — aborting",
             "See the warnings above (\"… at the end of … not exact\") and "
             "docs/troubleshooting.md.")


def _check_cash_ids(root: Path, cfg: Dict[str, Any], *, strict: bool) -> None:
    """A broker's id that two exports of a taxable account hold on a cash
    event with different content (lib/cash_events `id_conflicts`, from
    the parse's sidecars; backlog TJ-5034): an ATTENTION per id, whole,
    whatever the ledger and fx_cash_gains settings are (the cash
    commands refuse it; the run said nothing without fx_cash_gains:
    TJ-5221), and --strict stops. Nothing where the sidecars are not
    all there (a `run --account`, a country not set: said elsewhere)."""
    from taxjson.lib import cash_events as CE
    from taxjson.lib.country import CountryError, settings_country
    try:
        found = CE.id_conflicts(root, cfg, settings_country(settings_of(cfg)))
    except (CountryError, OSError, ValueError):
        return
    for text in found:
        _say("attention", *_split_msg(text), whole=True)
    if found and strict:
        _die(f"--strict: {len(found)} broker's id(s) on cash events are in two "
             f"exports with different content — aborting",
             "See the warnings above: delete the wrong copy's row from its "
             "export, keeping both files.")


def _check_refund_lines(root: Path, cfg: Dict[str, Any], cache: Path) -> None:
    """A .tt CASHMOVE line written for a broker's row that is read as a
    commission refund now (an RBC or Questrade trade rebate, a deposit to
    declare until backlog TJ-5689; lib/cash_events `refund_declarations`)
    stops the run, whatever its amount, its year and the ledger setting:
    the row's cash is in the books already, the line would count it a
    second time, and a statement balance within its tolerance shows no
    such line. Where the check cannot be made (the cash events or a .tt
    cash file cannot be read) a Warning says so and why: the cash commands
    refuse such a line themselves, and a run that skipped the check
    without a word had not checked."""
    from taxjson.lib import cash_events as CE
    from taxjson.lib.country import CountryError, settings_country
    settings = settings_of(cfg)

    def natives() -> Dict[str, List[Dict[str, Any]]]:
        by_label: Dict[str, List[Dict[str, Any]]] = {}
        for name, acfg in accounts_of(cfg).items():
            f = _native_tx_file(cache, name, acfg.crypto) if acfg.taxable else None
            if f is not None:
                by_label[name] = list(_read_work_doc(f).get("transactions", []))
        return by_label
    try:
        found = CE.refund_declarations(root, cfg, settings_country(settings), natives,
                                       str(_base(settings)).upper(), work=cache)
    except (CountryError, OSError, ValueError) as e:
        _say("warning", "the run could not check the .tt CASHMOVE lines against the "
             f"commission refunds of the exports: {' '.join(str(e).split())}",
             "A line written for a refund's row when it was read as a deposit counts "
             "its cash a second time: `tjs cash` and `tjs fx-cash` refuse such a line.",
             prog=_PROG, whole=True)
        return
    if found:
        _die(f"{len(found)} .tt CASHMOVE line(s) declare a deposit or a withdrawal "
             f"for a row that is a commission refund — aborting", *found,
             "Delete each such line and run `tjs run` again. A trade rebate is "
             "no deposit, and one taken back no withdrawal: it changes the "
             "commission of the trade it refunds.")


def _check_withholding_lines(cfg: Dict[str, Any], cache: Path, built: List[str]) -> None:
    """The ticker.map WITHHOLD lines against the books this run built
    (`built`: its accounts, a crypto account's aside; lib/assumed_withholding
    `line_findings`; TJ-6176): a line that would miss a payment silently
    (it names the payment as a dated rename or the base-currency books
    show it, not as the parse read it) stops the run; with --details, each
    stated payment of the year and the line it records, and each line
    that matched none, are said (the default console only points to
    --details). Another account's books, older than the run, are not
    read: a skipped account has no payment of this run to miss."""
    from taxjson.lib import assumed_withholding as AW
    from taxjson.lib import markets as MK
    from taxjson.lib.income_dating import IncomeRules
    lines = MK.overrides().withhold
    if not lines:
        return
    books = {}
    for name, acfg in accounts_of(cfg).items():
        f = _native_tx_file(cache, name, acfg.crypto) if name in built else None
        if f is not None and not acfg.crypto:
            base = cache / f"{name}_base.json"
            books[name] = (list(_read_work_doc(f).get("transactions", [])),
                           list(_read_work_doc(base).get("transactions", []))
                           if base.is_file() else [])
    settings = settings_of(cfg)
    found = AW.line_findings(books, lines, year=settings.year,
                             income_date=IncomeRules.from_settings(settings).income_date,
                             in_force=MK.in_force)
    if found.problems:
        _die(f"{len(found.problems)} ticker.map WITHHOLD line(s) do not reach a "
             f"payment they name — aborting", *found.problems,
             f"A WITHHOLD line is read under the symbol the export gives the "
             f"payment, through the listing fix and the map's GLOBAL lines: the "
             f"one `tjs divs` shows unless a dated rename or a TOBASE line moves "
             f"it later ({MK.ticker_map_path()}).")
    if not (found.stated or found.unmatched):
        return
    if _run_concise(sys.stderr):
        run_state.current.details_hidden = True
        return
    if found.stated:
        n = len(found.stated)
        _say("note", f"{n} {AW.plural(n, 'payment')} of {settings.year} at "
             f"the payer's rate a ticker.map WITHHOLD line gives, not the assumed "
             f"{AW.RATE_TEXT}:", *found.stated)
    if found.unmatched:
        n = len(found.unmatched)
        _say("note", f"{n} {AW.plural(n, 'ticker.map WITHHOLD line')} "
             f"matched no payment this run booked (only a dividend whose export "
             f"gives just the net reads one):", *found.unmatched)


def _filed_run_gains(cmd_tail, out_path):
    """taxjson-gains invocation for the filed-year recompute (and close-year's
    and handoff's recomputes, which pass it on). A recompute the
    superficial-loss solver did not converge on is no figure to compare or
    lock: a SolverNotConverged (a ValueError) in the run's words, which
    each caller says as a recompute that failed (lib/pipeline
    `unconverged_file_text`, TJ-5656)."""
    run_to_file(_cmd("taxjson-gains") + cmd_tail, Path(out_path),
                capture_diag=False)
    from taxjson.lib.pipeline import SolverNotConverged, unconverged_file_text
    if said := unconverged_file_text(out_path):
        raise SolverNotConverged(said)


def _child_error_line(e: BaseException) -> str:
    """One line for a failed sub-tool: the child's own last error line,
    never the CalledProcessError repr with the full argv (A2-0676)."""
    if isinstance(e, subprocess.CalledProcessError):
        lines = [ln.strip() for ln in str(e.stderr or "").splitlines()
                 if ln.strip()]
        if lines:
            return lines[-1]
        return f"the gains engine exited {e.returncode}"
    from taxjson.lib.pipeline import SolverNotConverged
    if isinstance(e, SolverNotConverged):
        return str(e)                   # (the run's own words: TJ-5656)
    return f"{type(e).__name__}: {e}"


def _recompute_hint(said: str) -> str:
    """What to do about a filed year's recompute that failed, said as
    `said`: fix the input it names, or, for exact money's stop, report
    a bug in taxjson (TJ-3316)."""
    from taxjson.lib.fingerprint_record import (SOLVER_NOT_CONVERGED,
                                                SOLVER_NOT_CONVERGED_FIX)
    from taxjson.model import money as M
    if said.startswith(SOLVER_NOT_CONVERGED):
        return f"{SOLVER_NOT_CONVERGED_FIX} The lock itself was not judged."
    if M.STOPPED in said:
        return ("The recompute stopped on a bug in taxjson: report it with "
                "that line (the lock itself was not judged).")
    return "Fix that input and re-run `tjs run` (the lock itself was not judged)."


def _frozen_inputs_changed(root: Path, frozen: Dict[str, str]
                           ) -> List[str]:
    """The frozen inputs (a lock's `frozen.inputs` hashes) that differ
    from the project's files now: changed, added or missing, by name.
    [] when the project cannot be fingerprinted."""
    from taxjson.lib.checklist import (fingerprint_changes,
                                       unrecorded_generated)
    try:
        now = _soft_fingerprint(root)
    except Exception:                                   # noqa: BLE001
        return []
    if now is None:
        return []
    return fingerprint_changes(frozen,
                               unrecorded_generated(root, frozen, now))


# A date on an export line, in each form a supported export writes
# (the parsers' date formats): the year is the group named `y`; `m`
# and `d`, when there, are checked as a month and a day (YYYYMMDD and
# YYYY/MM/DD are also a run of digits); a 2-digit year reads as
# strptime's %y does.
_LINE_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
_LINE_DATE_RES = tuple(re.compile(p, re.IGNORECASE) for p in (
    # ISO (Questrade, Kraken, Coinbase, IB, .tt lines)
    r"(?<!\d)(?P<y>(?:19|20)\d\d)-\d\d-\d\d(?!\d)",
    # YYYYMMDD (IB Flex)
    r"(?<!\d)(?P<y>(?:19|20)\d\d)(?P<m>\d\d)(?P<d>\d\d)(?!\d)",
    # YYYY/MM/DD (RBC Direct)
    r"(?<![\d/])(?P<y>(?:19|20)\d\d)/(?P<m>\d\d?)/(?P<d>\d\d?)(?!\d)",
    # M/D/YYYY or D/M/YYYY (RBC Direct, a generic mapping)
    r"(?<![\d/])\d{1,2}/\d{1,2}/(?P<y>(?:19|20)\d\d)(?!\d)",
    # DD-MM-YYYY (Webull; backlog TJ-0574) or MM-DD-YYYY
    r"(?<![\d-])\d{1,2}-\d{1,2}-(?P<y>(?:19|20)\d\d)(?!\d)",
    # D.M.YYYY (a generic mapping)
    r"(?<![\d.])\d{1,2}\.\d{1,2}\.(?P<y>(?:19|20)\d\d)(?!\d)",
    # January 30, 2025 / Jan 30, 2025 (RBC Direct)
    rf"(?<![a-z]){_LINE_MONTH}[a-z]*\.? \d{{1,2}}, "
    rf"(?P<y>(?:19|20)\d\d)(?!\d)",
    # 10-Jan-22 / 10-Jan-2022 (RBC Direct)
    rf"(?<!\d)\d{{1,2}}-{_LINE_MONTH}-(?P<y>(?:19|20)\d\d|\d\d)(?!\d)",
))


def _line_year(line: str) -> Optional[int]:
    """The earliest year an export line is dated in (a row's trade
    date, before its settlement date), None for a line with no date (a
    header, a total). Every date form a supported export writes counts
    (_LINE_DATE_RES): a Webull row's DD-MM-YYYY was no date, so a
    correction of it showed nowhere (backlog TJ-0574)."""
    years = []
    for rx in _LINE_DATE_RES:
        for m in rx.finditer(line):
            g = m.groupdict()
            if g.get("m") is not None and not (
                    1 <= int(g["m"]) <= 12 and 1 <= int(g["d"]) <= 31):
                continue
            y = int(g["y"])
            if len(g["y"]) == 2:
                y += 2000 if y < 69 else 1900
            years.append(y)
    return min(years) if years else None


def _frozen_year_accounts(root: Path, fz: Dict[str, Any]) -> List[str]:
    """The accounts of a year closed with its inputs frozen: those the
    freeze copied a file of (the lock's inputs/<account>/<file> keys)
    and those its taxjson.toml names (an account with no export at the
    close). Only the frozen ones when taxjson.toml cannot be read."""
    pre = f"{_PL.INPUTS}/"
    out = {k[len(pre):].split("/")[0] for k in (fz.get("inputs") or {})
           if k.startswith(pre) and k.count("/") == 2}
    try:
        doc = read_toml(root / "taxjson.toml")
    except Exception:                                   # noqa: BLE001
        doc = {}
    accts = doc.get("accounts") if isinstance(doc, dict) else None
    if isinstance(accts, dict):
        out |= {str(a) for a in accts if str(a) and "/" not in str(a)}
    return sorted(out)


def _frozen_shared_src(root: Path, fz: Dict[str, Any]) -> Optional[Path]:
    """The shared folder a filed year's frozen inputs were copied from:
    the lock's `inputs_dir`; for a year frozen as a single folder and
    then moved by `migrate --to-years` (its lock names none), the
    inputs/ beside the year folders the later years read, as new-year
    and check-dates take it (lib/project_layout.migrated_shared_inputs;
    backlog TJ-0610). None for a partial lock or no shared folder."""
    if fz.get("partial"):
        return None
    v = fz.get("inputs_dir")
    if isinstance(v, str) and v.strip():
        src = Path(v.strip()).expanduser()
        return src if src.is_absolute() else root / src
    return _PL.migrated_shared_inputs(root, fz)


def _shared_exports_moved(root: Path, fz: Dict[str, Any], year: int
                          ) -> List[str]:
    """The shared exports whose rows of `year` or earlier differ from
    what the filed year was closed with (_shared_inputs_moved's
    `exports`)."""
    return _shared_inputs_moved(root, fz, year)["exports"]


def _mapping_views(root: Path, mine: Path, theirs: Path, then: Optional[Path]
                   ) -> Tuple[bool, Optional[Tuple[str, BaseException]]]:
    """Whether the year's copy of a CSV (`mine`, its mapping file `then`
    when one exists) and the shared one (`theirs`) are read with the same
    mapping: the mapping as the importer reads it, the layout a file
    names included, this project's layouts on both sides (generic.
    mapping_documents; a layout edit is a mapping edit, TJ-2138). Equal
    bytes, the layout's included, are read alike and judged no further.
    (same, error): the error names which copy ('theirs' or 'mine') could
    not be judged."""
    from taxjson.lib.brokerages.generic import mapping_bytes, mapping_documents
    has_mine = then is not None and then.is_file()
    try:
        if has_mine and mapping_bytes(mine, project=root) == mapping_bytes(
                theirs, project=root):
            return True, None
        theirs_doc = mapping_documents(theirs, project=root)
    except (OSError, ValueError) as e:
        return True, ("theirs", e)
    try:
        mine_doc = mapping_documents(mine, project=root) if has_mine else None
    except (OSError, ValueError) as e:
        return True, ("mine", e)
    return mine_doc == theirs_doc, None


def _shared_inputs_moved(root: Path, fz: Dict[str, Any], year: int
                         ) -> Dict[str, List[Any]]:
    """What changed for `year` in the shared folder a filed year's
    inputs were frozen from, each file shown from `root`:

    `exports` — the shared exports whose rows of `year` or earlier
    differ from what the filed year was closed with: each .csv / .tt
    of the lock's frozen inputs (inputs/<account>/<file>) against its
    namesake in the shared folder the freeze copied it from
    (`inputs_dir`), row by row and counting repeats — a row of the year
    changed, removed (one of two identical rows too, backlog TJ-0587)
    or added (the late-December trades a re-download has, backlog
    TJ-0421) — and each export put in an account's shared folder since
    the close that holds a row of the year no frozen copy of the
    account has (TJ-0421). A correction saved there (a sale's proceeds,
    the cost of a lot sold that year, a missing sale) reaches neither
    the filed year, which reads its copy, nor the next year's handoff,
    which compares Dec 31 positions and cost (backlog TJ-0091). Rows of
    later years are no difference, nor is a row added to one file that
    another frozen copy of the account has (a moved row); a namesake no
    longer there is not judged. Each file is read as the parsers read
    it (brokerages/base.decode_broker_text): a UTF-16 export was read
    as UTF-8, no row of it had a date, and its correction showed
    nowhere (backlog TJ-0707).

    `mappings` — the shared generic mappings (<csv>.toml, generic.toml)
    that now read a frozen CSV holding a row of `year` or earlier
    otherwise than the mapping the year was closed with (another
    column, action or format; a mapping new since the close): the CSV's
    bytes are the same, its figures are not (backlog TJ-0708). Which
    mapping reads a CSV: brokerages/detect.generic_mapping, on both
    sides; the mappings are compared as parsed TOML (a comment or the
    layout is no difference).

    `unread` — [(file, why)]: a file of the comparison that could not
    be read (not UTF-8 or UTF-16 text, not TOML, no permission): not
    judged, so named, never passed as unchanged (TJ-0707).

    The shared folder: _frozen_shared_src (a year frozen as a single
    folder, then migrated: ../inputs, backlog TJ-0610)."""
    from collections import Counter
    from taxjson.lib import crypto_sends as _CS
    from taxjson.lib.brokerages.base import (BrokerageParseError,
                                             decode_broker_text)
    from taxjson.lib.brokerages.detect import generic_mapping
    from taxjson.lib.checklist import _skipped_input_name
    res: Dict[str, List[Any]] = {"exports": [], "mappings": [],
                                 "unread": []}
    src = _frozen_shared_src(root, fz)
    if src is None:
        return res
    pre = f"{_PL.INPUTS}/"

    def _export(name: str) -> bool:
        return (Path(name).suffix.lower() in (".csv", ".tt")
                and name.lower() != _CS.TT_NAME
                and not _skipped_input_name(name))

    def _why(e: BaseException) -> str:
        if isinstance(e, BrokerageParseError):
            return "not UTF-8 or UTF-16 text"
        if isinstance(e, OSError):
            return str(e.strerror or e)
        return " ".join(str(e).split())

    def _rows(p: Path) -> "Counter[str]":
        """The rows of `year` or earlier, each with its count.
        OSError / BrokerageParseError when it cannot be read."""
        out: "Counter[str]" = Counter()
        for ln in decode_broker_text(p.read_bytes(), p.name).splitlines():
            ln = ln.rstrip()
            if not ln.strip() or (p.suffix.lower() == ".tt"
                                  and ln.lstrip().startswith("#")):
                continue
            if (_line_year(ln) or year + 1) <= year:
                out[ln] += 1
        return out

    def _unread(p: Path, e: BaseException) -> None:
        item = (_PL.shown(p, root), _why(e))
        if item not in res["unread"]:
            res["unread"].append(item)

    frozen: Dict[str, List[str]] = {}
    for key in fz.get("inputs") or {}:
        if key.startswith(pre) and key.count("/") == 2:
            acct, name = key[len(pre):].split("/")
            frozen.setdefault(acct, []).append(name)
    for acct in _frozen_year_accounts(root, fz):
        names = sorted(n for n in frozen.get(acct, []) if _export(n))
        mine: Dict[str, "Counter[str]"] = {}
        for n in names:
            p = root / _PL.INPUTS / acct / n
            try:
                mine[n] = _rows(p)
            except FileNotFoundError:
                continue            # the frozen-input check names it
            except (OSError, BrokerageParseError) as e:
                _unread(p, e)
        folder = src / acct
        try:
            added_files = sorted(p.name for p in folder.iterdir()
                                 if p.is_file() and _export(p.name)
                                 and p.name not in frozen.get(acct, []))
        except (FileNotFoundError, NotADirectoryError):
            added_files = []
        except OSError as e:
            _unread(folder, e)
            added_files = []
        for n in [x for x in names if x in mine] + added_files:
            theirs = folder / n
            try:
                if not theirs.is_file():
                    continue
                if n in mine and (root / _PL.INPUTS / acct / n
                                  ).read_bytes() == theirs.read_bytes():
                    continue
                have = _rows(theirs)
            except (OSError, BrokerageParseError) as e:
                _unread(theirs, e)
                continue
            had = mine.get(n, Counter())
            # A row another frozen copy of the account has is not new
            # to the year (moved between files, an overlapping export).
            others = {ln for m, c in mine.items() if m != n for ln in c}
            if (had - have) or any(ln not in others
                                   for ln in (have - had)):
                res["exports"].append(_PL.shown(theirs, root))
        # The generic mapping each frozen CSV of the year is read with,
        # then and now (a CSV that could not be read counts as one of
        # the year: it is not known to hold none).
        for n in names:
            if Path(n).suffix.lower() != ".csv" or (
                    n in mine and not mine[n]):
                continue
            then = generic_mapping(root / _PL.INPUTS / acct / n, root)
            now = (generic_mapping(folder / n, root)
                   if (folder / n).is_file() else None)
            if now is None:
                continue            # no longer there: not judged
            shown = _PL.shown(now, root)
            if shown in res["mappings"]:
                continue
            if not now.is_file():
                continue            # a dangling link: the run says so
            same, err = _mapping_views(root, root / _PL.INPUTS / acct / n,
                                       folder / n, then)
            if err is not None:
                _unread(now if err[0] == "theirs" else then, err[1])
                continue
            if not same:
                res["mappings"].append(shown)
    return res


# The decisions files a frozen year copied from the shared folder, and
# the table of entries each keeps (lib/corp_actions.Manifest,
# lib/crypto_sends.load_decisions). The elections file is one file under
# either of its names (_decision_file): a year frozen with manifest.json
# is compared with the shared elections.json `tjs migrate` renamed it to.
_DECISION_FILES = {_PL.ELECTIONS: "elections", "sends.json": "sends"}
_ENTRY_DATE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})-[01]\d-[0-3]\d(?!\d)")


def _decisions_moved(mine: Optional[Path], theirs: Path, table: str,
                     year: int) -> List[str]:
    """The entries (ids) of a shared decisions file that differ from
    the filed year's frozen copy `mine` (None: it had none) and concern
    `year` or earlier: a decision changed, removed or added since the
    close. Later years rewrite these files whole, so the comparison is
    per entry, never of the bytes (backlog TJ-0211): an entry dated
    after `year` (the date in its summary — an election's event, a
    send's — else in its id) is no difference, nor is an added one with
    no date. ValueError / OSError when a file cannot be read."""
    import json as _json

    def _entries(p: Optional[Path]) -> Dict[str, Any]:
        if p is None:
            return {}
        doc = _json.loads(p.read_text(encoding="utf-8-sig"))
        t = doc.get(table) if isinstance(doc, dict) else None
        return t if isinstance(t, dict) else {}
    a, b = _entries(mine), _entries(theirs)
    out = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) == b.get(k):
            continue
        years = [int(m.group(1)) for v in (a.get(k), b.get(k))
                 if isinstance(v, dict)
                 for m in [_ENTRY_DATE_RE.search(str(v.get("summary")
                                                     or ""))] if m]
        if not years:
            m = _ENTRY_DATE_RE.search(str(k))
            years = [int(m.group(1))] if m else []
        if years and min(years) > year:
            continue
        if not years and k not in a:
            continue
        out.append(str(k))
    return out


def _shared_tobase_moved(root: Path, fz: Dict[str, Any], year: int
                         ) -> Tuple[str, List[str], str]:
    """(the shared tobase.map shown from `root`, its pairs that differ
    from the copy the filed year was closed with and name a symbol with a
    row of `year`, why they could not be compared) (TJ-0712). A pair added
    or gone can change pooling, so the year's cost and gains, but the
    year reads its copy. Each file is read as a run reads it, over the
    year's ticker.map (lib/tobase_map.compute_overlay), so a pair
    ticker.map decides is no difference. Bytes and lines say nothing:
    `update-tobase-map` rewrites the shared file with every master."""
    from taxjson.lib import tobase_map as _TB
    from taxjson.lib.cli_diag import read_text_utf8
    v = fz.get("tobase_map")
    if (fz.get("partial") or not isinstance(v, str) or not v.strip()
            or _TB.project_country(root) != "canada"):
        return "", [], ""
    src = Path(v.strip()).expanduser()
    src = src if src.is_absolute() else root / src
    own = root / _PL.TOBASE_MAP
    if not src.is_file() or not own.is_file():
        return "", [], ""       # (no file to compare: nothing to say)
    shown = _PL.shown(src, root)
    try:
        tm = _PL.ticker_map_path(root)
        ticker = read_text_utf8(tm) if tm.is_file() else ""

        def _pairs(p: Path) -> Set[str]:
            return {ln for ln in _TB.compute_overlay(
                        ticker, _TB.parse_tobase(read_text_utf8(p), p.name),
                        True).lines if ln.startswith("TOBASE ")}
        moved = _pairs(src) ^ _pairs(own)
    except (OSError, ValueError) as e:
        return shown, [], str(e)
    if not moved:
        return shown, [], ""
    rows = _TB.books_symbol_dates(root)
    if not rows:
        return shown, [], "no books in work/: `tjs run` there"
    ys = str(year)
    held = {s for s, days in rows.items() if any(d[:4] == ys for d in days)}
    return shown, sorted(ln for ln in moved
                         if held & set(ln.split()[1:])), ""


def _shared_decisions_moved(root: Path, fz: Dict[str, Any], year: int
                            ) -> List[Tuple[str, int]]:
    """[(the shared file shown from `root`, how many entries)] — each
    decisions file of the lock's frozen inputs (inputs/<account>/
    elections.json — or its old name manifest.json, on either side:
    _decision_file —, sends.json) whose namesake in the shared folder the
    freeze copied it from holds a decision on `year` or earlier that
    differs from the copy (_decisions_moved). A late election or send
    decision saved there reaches neither the filed year, which reads
    its copy, nor its return; `elections` and `crypto-sends --set` name the
    frozen years when they write (_note_shared_decision), a hand edit
    showed nowhere (backlog TJ-0211). A file that cannot be read is not
    judged (the run that reads it says why). The shared folder:
    _frozen_shared_src (backlog TJ-0610)."""
    src = _frozen_shared_src(root, fz)
    if src is None:
        return []
    pre = f"{_PL.INPUTS}/"
    # Each account the freeze copied (a decisions file it had none of
    # is compared with an empty one: a first election saved later).
    accounts = sorted({k[len(pre):].split("/")[0]
                       for k in (fz.get("inputs") or {})
                       if k.startswith(pre) and k.count("/") == 2})
    out = []
    for acct in accounts:
        for name, table in sorted(_DECISION_FILES.items()):
            mine = _decision_file(root / _PL.INPUTS / acct, name)
            theirs = _decision_file(src / acct, name)
            try:
                if not theirs.is_file() or (
                        mine.is_file()
                        and mine.read_bytes() == theirs.read_bytes()):
                    continue
                moved = _decisions_moved(mine if mine.is_file() else None,
                                         theirs, table, year)
            except (OSError, ValueError):
                continue
            if moved:
                out.append((_PL.shown(theirs, root), len(moved)))
    return out


def _amend_advice(root: Path, year: int) -> str:
    """check-filed's advice after a late decision in the shared folder:
    the same decision in the filed year's own copy, named as that year
    reads it (_frozen_elections_name)."""
    return (f"to amend, make the same decision in {year}'s folder "
            f"(`tjs elections` / `tjs crypto-sends --set` there: they "
            f"write its own copy, {_frozen_elections_name(root)} for the "
            f"elections), `tjs run`, and after filing "
            f"`tjs close-year --force`; else undo it in the shared file")


def _frozen_elections_name(root: Path) -> str:
    """The name the filed year `root` reads its elections under: its
    frozen copy's (manifest.json for a year frozen before v3.0.0,
    lib/project_layout.elections_file), elections.json otherwise."""
    try:
        names = {p.name for p in (root / _PL.INPUTS).glob("*/*")}
    except OSError:
        names = set()
    return (_PL.OLD_ELECTIONS if _PL.OLD_ELECTIONS in names
            and _PL.ELECTIONS not in names else _PL.ELECTIONS)


def _decision_file(folder: Path, name: str) -> Path:
    """The decisions file `name` of the account folder `folder`: the
    elections file under its name before v3.0.0 (manifest.json) when that
    is the one there, so a frozen copy and the shared file `tjs migrate`
    renamed are compared as one file."""
    p = folder / name
    old = folder / _PL.OLD_ELECTIONS
    if name == _PL.ELECTIONS and not p.is_file() and old.is_file():
        return old
    return p


def _carry_in_moved(later: Any, record: Any, ry: int
                    ) -> Optional[Tuple[float, float, float]]:
    """(taken in, applied, carried now) when a later year's lock
    `later` took its net capital loss in from the `ry` close-year
    record (its opening_source names that record) and that record, as
    it is now (`record`), carries another balance into the next year:
    `ry` was closed again since (an amendment), so the later return
    applied, and its lock carried forward, a balance the record no
    longer has (backlog TJ-0430). None otherwise: another source ([estimate]
    other_losses), a lock without the block, the same balance."""
    import math as _math

    def _ncl(doc: Any) -> Optional[Dict[str, Any]]:
        cf = doc.get("carryforwards") if isinstance(doc, dict) else None
        b = cf.get("net_capital_loss") if isinstance(cf, dict) else None
        return b if isinstance(b, dict) else None
    a, b = _ncl(later), _ncl(record)
    if a is None or b is None or (f"(the {ry} close-year record)"
                                  not in str(a.get("opening_source") or "")):
        return None
    try:
        got = (float(a.get("opening") or 0.0), float(a.get("applied") or 0.0),
               float(b.get("closing") or 0.0))
    except (TypeError, ValueError):
        return None
    if not all(_math.isfinite(x) for x in got) \
            or M.cents_apart(got[0], got[2]) <= 1:   # whole cents (TJ-3381)
        return None
    return got


def _carry_in_detail(year: int, ry: int, got: Tuple[float, float, float],
                     record: str, then: str) -> str:
    """The detail of a _carry_in_moved message: what `year`'s return
    did with the balance `ry`'s record (`record`, shown) carried
    before, and `then` (what to run)."""
    taken, applied, now = got
    over = applied > now + 0.005
    return (f"{ry}'s close-year record ({record}) was closed again since "
            f"(an amendment). The {year} "
            f"return applied {M.shown(applied, 2):,.2f} of the {M.shown(taken, 2):,.2f}"
            + (f", more than the {M.shown(now, 2):,.2f} now carried in: no more "
               f"than the balance carried in can be applied (ITA "
               f"s.111(1)(b)), so {year} needs a T1-ADJ too"
               if over else
               f"; the balance its lock carried into {year + 1} is "
               f"built on the old {M.shown(taken, 2):,.2f}")
            + f" (its minimum tax carryover can move with it). {then}")


def _frozen_settings_back(root: Path) -> List[str]:
    """The shared folders a frozen filed year names again in its
    [settings] (`inputs_dir = "../inputs"`, `tobase_map = ...`): the
    freeze commented them out, so a live one means the year reads the
    shared files, not its frozen copy. [] when it names none."""
    out = []
    if _PL.shared_inputs(root):
        out.append(f"{_PL.INPUTS_KEY} ({_PL.shown(_PL.inputs_dir(root), root)})")
    if _PL.shared_tobase(root):
        out.append(f"{_PL.TOBASE_KEY} "
                   f"({_PL.shown(_PL.tobase_map_path(root), root)})")
    return out


def _soft_fingerprint(root: Path) -> Optional[Dict[str, str]]:
    from taxjson.lib.checklist import input_fingerprint
    try:
        cfg = load_config(root, missing_ok=True)
    except Exception:                                   # noqa: BLE001
        return None
    return input_fingerprint(root, cfg)


def _lock_missing_year(root: Path, settings: Settings
                       ) -> Optional[int]:
    """The project's year when its filed/<year>.json was deleted while
    taxjson.toml still carries close-year's freeze note
    (lib/project_layout.lock_missing_frozen; backlog TJ-0263), else
    None."""
    year = settings.year
    if not isinstance(year, int) or isinstance(year, bool):
        return None
    return year if _PL.lock_missing_frozen(root, year) else None


def _closed_with(lock: Dict[str, Any]) -> List[str]:
    """A drifted lock's detail line naming the taxjson that closed it
    and this one (backlog TJ-0341), or [] for a lock that records none
    (closed before the record was kept)."""
    from taxjson.lib import channels as _ch
    then = _ch.build_label(lock.get("taxjson"))
    if then is None:
        return []
    now_build = _ch.running_build()
    now = _ch.build_label(now_build) or "an unknown taxjson"
    same = _ch.same_build(lock.get("taxjson"), now_build)
    if same:
        return [f"It was closed with this taxjson ({then}): the change is "
                f"in the inputs or the settings, not the code."]
    return [f"It was closed with {then}; this is {now}: the releases "
            f"between them say what each moved (docs/upgrading.md)."]


def _unchecked(said: List[str], text: str, *details: str) -> None:
    """A filed year `_check_filed_years` could not check: the warning
    (`text`, then `details`), and `text` kept in `said` (its record says
    why the check is not OK: lib/project_layout `record_filed_check`)."""
    from taxjson.lib import out as _out
    said.append(text)
    _out.warn(text, prog=_cmd_prog(), details=list(details))


def _lock_timing_notes(year: int, settings: Settings, timing: Dict[str, Any],
                       line: Callable[[str], None]) -> None:
    """The notes of a filed year recomputed with the option timing its lock
    records (`timing`) where this project's settings differ: a contract's
    year, or the buy-back flag (A2-0348)."""
    from taxjson.lib.pipeline import option_timing_from_settings
    _cur = option_timing_from_settings(settings) or {}
    if _cur and (
            _cur.get("option_premium_timing")
            != timing.get("option_premium_timing")
            or _cur.get("option_grant_since")
            != timing.get("option_grant_since")):
        line(f"note: filed {year} recomputed with the option "
             f"timing its lock records "
             f"({timing.get('option_premium_timing')}, "
             f"since {timing.get('option_grant_since')}); "
             f"this project uses "
             f"{_cur.get('option_premium_timing')}, since "
             f"{_cur.get('option_grant_since')} — set "
             f"option_grant_timing_since to match or contracts "
             f"written around {year} are taxed in the wrong "
             f"year or twice")
    # The buy-back flag is recomputed from the lock too: an OK
    # line said nothing while the project's own .sum for that
    # year moved (A2-0348).
    if _cur and "option_buyback_loss_superficial" in timing \
            and bool(timing.get(
                "option_buyback_loss_superficial")) \
            != bool(_cur.get("option_buyback_loss_superficial")):
        line(f"note: filed {year} recomputed with "
             f"option_buyback_loss_superficial = "
             f"{str(bool(timing['option_buyback_loss_superficial'])).lower()}"
             f" as its lock records; this project now says "
             f"{str(bool(_cur.get('option_buyback_loss_superficial'))).lower()}"
             f" — this project's reports for {year} no longer "
             f"match what was filed")


def _unlisted_in(root: Path, unlisted: Mapping[str, Sequence[str]]) -> Optional[Tuple[str, str]]:
    """The books no run lists (`unlisted`, lib/report_model `unlisted_books`),
    of any account, whatever accounts a filed year's recompute reads: what to
    say, and what to do, as `tjs check-filed` refuses them before it narrows
    to the lock's accounts (TJ-6185); None when there are none."""
    left = [f"work/{n}" for a in unlisted for n in unlisted[a]]
    if not left:
        return None
    from taxjson.lib.report_model import unlisted_books_do
    do = unlisted_books_do(root, {a: list(unlisted[a]) for a in unlisted})
    return (f"its books include {', '.join(left)}, which the run neither built nor listed",
            f"{do[:1].upper()}{do[1:]}; `tjs check-filed` refuses them until then.")


def _check_filed_years(root: Path, cache: Path,
                       settings: Settings, *,
                       strict: bool,
                       counts: Optional[Dict[str, int]] = None,
                       console: bool = False,
                       unlisted: Optional[Mapping[str, Sequence[str]]] = None) -> int:
    """Drift check for every filed/<year>.json. Returns the number of
    years that drifted or could not be checked; prints per-year
    OK/DRIFT lines. `counts` (when given) receives them split:
    drifted, lock (unreadable, damaged or other-country locks) and
    input (the recompute itself failed on the books or an input).
    `unlisted`: the books no run lists (lib/report_model `unlisted_books`,
    the run's own before its commit): a year that would be recomputed from
    one of them is not checked, as `tjs check-filed` refuses them, and is
    counted with the inputs that failed (`--strict` stops on it; TJ-6185)."""
    from taxjson.bin import taxjson_filed
    from taxjson.lib import filed_locks
    from taxjson.lib import out as _out
    _prog = _cmd_prog()

    def _line(text: str) -> None:
        # A per-year line: wrapped, its continuation indented under it
        # (a `note: ` line shown with its label, lib/out.labelled).
        # On the run's console (`console`), shown to a person: a message
        # of its own, the label at column 0 (`Info: Filed 2024: OK ...`),
        # continuations flush-left, a blank line after it when it wraps.
        if console and _out.width(sys.stdout) > 0:
            _t = _out.labelled(text)
            if not _t.startswith(("Info: ", "Warning: ", "Error: ")):
                _t = "Info: " + _t[:1].upper() + _t[1:]
            _out.show(_out.wrap(_t, None, "", ""), sys.stdout)
            return
        # Flush-left like the OK / DRIFT lines (docs/output-style.md).
        _out.show(_out.wrap(_out.labelled(text), None, "", ""), sys.stdout)

    snaps = filed_locks.list_snapshots(root)
    # A bad [settings] value is the CONFIG's problem: refuse it in the
    # plain settings words before any lock is touched, not as "lock
    # could not be checked — fix or restore the lock" (A2-1134).
    if snaps:
        try:
            from taxjson.lib.pipeline import option_timing_from_settings
            _income_rules(settings)
            option_timing_from_settings(settings)
            taxjson_filed._tax_date(
                settings, filed_locks._canonical_country(settings))
        except ValueError as e:
            _die(f"{e}", "Fix taxjson.toml; the filed-year locks were not "
                 "checked.")
    drifting = 0
    # Which snapshot accounts are crypto (they blend only with each
    # other, and only in a Canadian project with two or more);
    # equity accounts recompute via ONE blended combined run — exactly
    # how close-year's numbers were produced — or the check would
    # falsely drift every multi-account book.
    try:
        _acct_cfg = accounts_of(load_config(root))
    except SystemExit:
        _acct_cfg = {}
        if snaps:
            _out.warn("taxjson.toml unreadable — the filed-year check "
                      "cannot tell crypto from equity accounts", prog=_prog,
                      details=["Crypto books would be blended into the "
                               "combined equity recompute and may report "
                               "false drift."])
    _taxable_cfg = {a for a, c in _acct_cfg.items() if c.taxable}
    unreadable = 0
    input_failed = 0
    mismatched = 0
    settings_back = 0               # frozen years naming shared folders
    carry_moved = 0                 # built on an earlier record replaced
    # Each judged year's verdict, kept for `tjs years` (backlog
    # TJ-0159: a filed year whose run DRIFTED looked clean there).
    _verdicts: Dict[int, str] = {}
    _said: List[str] = []           # each year not checked, said (_unchecked)
    _lost = _lock_missing_year(root, settings)
    if _lost is not None:
        # A frozen year whose lock was deleted: said and counted as a
        # damaged lock is (backlog TJ-0263).
        unreadable += 1
        _h, _d = _PL.lock_missing_parts(_lost)
        _unchecked(_said, f"filed {_lost} could not be checked: {_h}",
                   f"{_d} The lock is the record of the filed return; the "
                   f"next year's estimate, amt, carryover and handoff need it too.")
    for year, path in snaps:
        _stage = "lock"
        # One lock at a time: an unreadable or hand-edited lock is
        # reported BY NAME and counted as a failure, and the other
        # locks are still checked. A KeyError/JSONDecodeError here used
        # to escape the loop, skip --strict's exit and every later lock
        # (R1-189).
        try:
            try:
                # The one check every reader of a lock applies: a lock
                # the next year's estimate, amt, carryover or handoff
                # refuses as damaged (its carryforwards block, a year
                # field naming another year) was called OK here
                # (2026-10-25 audit year-end#6).
                snap = filed_locks.read_lock(path,
                                               label=f"filed/{path.name}")
            except filed_locks.LockProblem as e:
                unreadable += 1
                _unchecked(_said, f"filed {year} could not be checked: {e}",
                           "The lock is the record of the filed return; the next "
                           "year's estimate, amt, carryover and handoff refuse it too.")
                continue
            # A lock closed under the other country is never recomputed
            # under this one's law (partition COMMANDS-08).
            _cp = filed_locks.lock_country_problem(
                snap, settings, f"filed/{path.name}")
            if _cp:
                mismatched += 1
                _unchecked(_said, f"filed {year}: {_cp}")
                continue
            _snap_accts = list(snap.get("accounts", {}))
            # A locked account that is no longer a configured taxable
            # account (renamed/removed) is NOT recomputed from its
            # orphan work/<label>_base.json — that blended stale books
            # into the check and said OK (S002-06).
            _gone = ({a for a in _snap_accts if a not in _taxable_cfg}
                     if _acct_cfg else set())
            _snap_accts = [a for a in _snap_accts if a not in _gone]
            # Taxable accounts the BOOKS have but the lock does not
            # (added or renamed after close-year) are recomputed too —
            # in the same blend — so diff_snapshot can report them
            # instead of saying OK.
            _snap_accts += sorted(
                a for a in _taxable_cfg
                if a not in _snap_accts
                and (cache / f"{a}_base.json").exists())
            if _left := _unlisted_in(root, unlisted or {}):
                input_failed += 1
                _unchecked(_said, f"filed {year} could not be checked: {_left[0]}", _left[1])
                continue
            # Merge in taxjson.toml order, as the run's blended pass
            # does (CA-DATE-14 / US-DATE-13: rows of different accounts
            # at one moment follow the accounts' order). The lock's
            # keys are alphabetical (sort_keys), so its order gave a
            # false DRIFT right after close-year (A2-0512).
            if _acct_cfg:
                _toml_order = {a: i for i, a in enumerate(_acct_cfg)}
                _snap_accts.sort(key=lambda a: _toml_order.get(
                    a, len(_toml_order)))
            _crypto = [a for a in _snap_accts
                       if account_of(_acct_cfg, a).crypto]
            _equity = [a for a in _snap_accts if a not in _crypto]
            _lock_timing = snap.get("option_timing")
            _stage = "recompute"
            recomputed = taxjson_filed.recompute_accounts(
                cache, _equity, _crypto, year,
                taxjson_filed.lock_settings(snap, settings),
                snap.get("basis", ""), _filed_run_gains,
                option_timing=_lock_timing, box18=filed_locks.run_parts(load_config(root), cache, snap))
            filed_locks.box18_now(snap, load_config(root), cache, year, recomputed)
            _stage = "lock"
            _diff_notes: List[str] = []
            lines = taxjson_filed.diff_snapshot(snap, recomputed, unconfigured=_gone,
                                                notes=_diff_notes)
            for _dn in _diff_notes:
                _line(f"note: filed {year}: {_dn}")
        except SystemExit:
            raise
        except Exception as e:          # this lock only
            if _stage == "recompute":
                # The books or an input failed, not the lock: say what
                # failed in the child's words and do not send the user
                # to edit the filed record (A2-0676).
                input_failed += 1
                _unchecked(_said, f"filed {year}: {path.name} could not be checked: "
                           f"{_child_error_line(e)}", _recompute_hint(_child_error_line(e)))
                continue
            unreadable += 1
            _unchecked(_said, f"filed {year}: {path.name} could not be checked: "
                       f"{type(e).__name__}: {e}",
                       "Fix or restore the lock (it is the record of the filed return).")
            continue
        if isinstance(_lock_timing, dict):
            _lock_timing_notes(year, settings, _lock_timing, _line)
        # Likewise the date basis (lock_settings): the lock is checked
        # on the basis it was filed on, so OK says nothing about this
        # project's own report for that year (A2-0672).
        _fz = snap.get("frozen")
        # A lock taken before the year ended (close-year --force): its
        # inputs were hashed, not frozen — the year reads the shared
        # exports, so its later trades are expected to move it
        # (workflow audit 2026-10-23).
        _partial = filed_locks.partial_year_note(snap, year)
        if isinstance(_fz, dict) and isinstance(_fz.get("inputs"), dict):
            # The lock hashed the inputs the filed books came from: one
            # edited or replaced since is named, so a DRIFT (or an OK
            # with other books) is not blamed on the code.
            _moved = _frozen_inputs_changed(root, _fz["inputs"])
            # taxjson.toml as `tjs migrate` left it, the edit its
            # lock records (frozen.migrated): migrate's own, explained
            # by check-filed, never a changed input; any later edit is
            # one (backlog TJ-0231).
            _mig = (_migrate_edit(root, _fz) if _PL.CONFIG in _moved
                    else None)
            if _mig is not None:
                _moved = [m for m in _moved if m != _PL.CONFIG]
                if not console:
                    _keys = ", ".join(str(k) for k in
                                      (_mig.get("keys") or [])) or "layout"
                    _line(f"note: filed {year}: taxjson.toml is as "
                          f"`{_mig.get('by') or 'tjs migrate'}` "
                          f"rewrote it on {_mig.get('on') or '?'} "
                          f"({_keys}), the edit its lock records — not "
                          f"a changed input")
            # The freeze is the project's own year's: a lock of an
            # earlier year kept in this year's filed/ (a single-folder
            # project gone on to the next year, then `migrate
            # --to-years`) is checked from the inputs this year reads,
            # rightly shared — never "delete inputs_dir" (backlog
            # TJ-0087).
            _cur_year = settings.year
            _own = year == _cur_year
            _back = ([] if _partial or not _own
                     else _frozen_settings_back(root))
            if _partial and _moved:
                _line(f"note: filed {year}: {len(_moved)} input(s) "
                      f"changed since the partial lock was taken: "
                      f"{', '.join(_moved[:4])}"
                      + (" ..." if len(_moved) > 4 else "")
                      + " — not frozen while the year was open: "
                      "they reach the books")
            elif not _own:
                if _moved:
                    _line(f"note: filed {year} is checked from the inputs "
                          f"this {_cur_year} project reads "
                          f"({len(_moved)} changed since {year} was "
                          f"closed: {', '.join(_moved[:4])}"
                          + (" ..." if len(_moved) > 4 else "") + ")")
            elif _back:
                # taxjson.toml names the shared folders again (an older
                # `align`, or by hand): the books read them, not the
                # frozen copy — restoring files would change nothing
                # (workflow audit 2026-10-22). Something to act on: a
                # Warning, and `run --strict` stops (backlog TJ-0108).
                settings_back += 1
                _out.warn(f"filed {year} was closed with its inputs "
                          f"frozen, but taxjson.toml names the shared "
                          f"{' and '.join(_back)} again", prog=_prog,
                          details=[
                              f"The books no longer read the frozen "
                              f"copy: delete "
                              f"{'those lines' if len(_back) > 1 else 'that line'}"
                              f" from [settings], then `tjs run`."])
            elif _moved:
                _line(f"note: filed {year}: {len(_moved)} frozen input(s) "
                      f"changed since the year was closed: "
                      f"{', '.join(_moved[:4])}"
                      + (" ..." if len(_moved) > 4 else "")
                      + " — the books no longer come from the exports "
                      "as filed (restore them from your records; for "
                      "an amendment, re-close once it is filed)")
            _shared = ({"exports": [], "mappings": [], "unread": []}
                       if _partial or _back
                       else _shared_inputs_moved(root, _fz, year))
            _shared_moved = _shared["exports"]
            if _shared_moved:
                # A correction saved in the shared folder: the one place
                # it shows (backlog TJ-0091).
                _line(f"note: filed {year}: {len(_shared_moved)} shared "
                      f"export(s) gained, changed or lost a row of "
                      f"{year} or earlier since the year was closed: "
                      f"{', '.join(_shared_moved[:4])}"
                      + (" ..." if len(_shared_moved) > 4 else "")
                      + f" — the filed year reads its frozen copy and "
                      f"{year + 1}'s handoff checks only Dec 31 positions "
                      f"and cost, so a correction there shows nowhere "
                      f"else: compare each with its copy in inputs/ (a "
                      f"file new since the close has none); to "
                      f"amend, copy it in, `tjs run`, and after "
                      f"filing `tjs close-year --force`")
            _map_moved = _shared["mappings"]
            if _map_moved:
                # A generic mapping corrected in the shared folder: the
                # CSV's bytes are the same, its figures not (backlog
                # TJ-0708).
                _line(f"note: filed {year}: {len(_map_moved)} shared "
                      f"generic mapping(s) changed since the year was "
                      f"closed: {', '.join(_map_moved[:4])}"
                      + (" ..." if len(_map_moved) > 4 else "")
                      + f" — {'it reads' if len(_map_moved) == 1 else 'they read'}"
                      f" a CSV with rows of {year} or earlier otherwise "
                      f"than the copy {year} was closed with (a column, an "
                      f"action, a format), and the filed year reads its "
                      f"copy, so a correction there shows nowhere else: "
                      f"compare each with its copy in inputs/ (a mapping "
                      f"new since the close has none); to amend, copy it "
                      f"in, `tjs run`, and after filing `tjs "
                      f"close-year --force`")
            _tob_file, _tob_moved, _tob_why = (
                ("", [], "") if _partial or _back
                else _shared_tobase_moved(root, _fz, year))
            if _tob_moved:
                # A pair added or gone in the shared tobase.map: pooling
                # moves, and the filed year reads its copy (TJ-0712).
                _line(f"note: filed {year}: {_tob_file} differs from the "
                      f"copy {year} was closed with by "
                      f"{_count_noun(len(_tob_moved), 'pair')} naming a "
                      f"symbol with rows of {year}: "
                      f"{', '.join(_tob_moved[:4])}"
                      + (" ..." if len(_tob_moved) > 4 else "")
                      + f" — pooling can change {year}'s cost and gains, "
                      f"and the filed year reads its copy, so this shows "
                      f"nowhere else: to amend, make the same change in "
                      f"{year}'s tobase.map, `tjs run`, and after filing "
                      f"`tjs close-year --force`")
            if _tob_why:
                _line(f"note: filed {year}: {_tob_file} could not be "
                      f"compared with the copy {year} was closed with: "
                      f"{_tob_why}")
            _dec_moved = ([] if _partial or _back
                          else _shared_decisions_moved(root, _fz, year))
            if _dec_moved:
                # A late election or send decision saved by hand in the
                # shared folder (backlog TJ-0211).
                _line(f"note: filed {year}: "
                      + ", ".join(f"{p} ({_count_noun(n, 'entry', 'entries')})"
                                  for p, n in _dec_moved[:4])
                      + (" ..." if len(_dec_moved) > 4 else "")
                      + f" in the shared folder "
                      f"{'holds' if len(_dec_moved) == 1 else 'hold'} "
                      f"a decision on {year} "
                      f"or earlier that differs from the copy {year} was "
                      f"closed with — the filed year reads its copy, so "
                      f"it reaches neither its books nor its return: "
                      + _amend_advice(root, year))
            _unread = _shared["unread"]
            if _unread:
                # Not judged, so never passed as unchanged (backlog
                # TJ-0707).
                _line(f"note: filed {year}: "
                      f"{_count_noun(len(_unread), 'file')} could not be "
                      f"compared with the copy {year} was closed with: "
                      + ", ".join(f"{p} ({why})" for p, why in _unread[:4])
                      + (" ..." if len(_unread) > 4 else "")
                      + " — a correction there would show nowhere: "
                      "compare it with its copy in inputs/ yourself, or "
                      "save it readable (CSV UTF-8, a TOML mapping) and "
                      "check again")
        _rb = snap.get("date_basis")
        _now_basis = _tax_date(settings)
        if _rb in ("settle", "trade") and _rb != _now_basis:
            _line(f"note: filed {year} recomputed on the {_rb} date "
                  f"basis its lock records; this project uses "
                  f"tax_date = \"{_now_basis}\" — sales near Dec 31 "
                  f"fall in another year in this project's reports than "
                  f"on the filed return")
        _verdicts[year] = "drifted" if lines else "ok"
        if lines:
            drifting += 1
            _out.warn(f"filed {year} DRIFTED vs {path.name}", prog=_prog,
                      details=[f"- {ln}" for ln in lines]
                      + _closed_with(snap)
                      + ([f"The lock is a snapshot taken before {year} "
                          f"ended: trades and corrections since then "
                          f"move the year. Close it again after filing "
                          f"(`tjs close-year --force` with "
                          f"[settings].year = {year})."] if _partial else
                         [f"A code/data change moved an already-filed "
                          f"year. Review; then either amend the return or "
                          f"refresh the lock (`tjs close-year --force` "
                          f"with [settings].year = {year})."]))
        else:
            _line(f"filed {year}: OK (matches {path.name}; "
                  f"{taxjson_filed.NOT_LOCKED})")
        if _partial:
            _line(f"note: filed {year}: {_partial}")
        elif year == settings.year:
            # The year's own lock took its net capital loss in from the
            # earlier year's record: that year amended and closed again
            # since leaves this return built on the old balance (backlog
            # TJ-0430).
            from taxjson.lib import carryforward as _CFw
            _pl = _CFw.prior_lock(root, settings)
            try:
                _rec = (filed_locks.load_lock_json(_pl[1])
                        if _pl is not None else None)
            except (OSError, ValueError):
                _rec = None                 # its readers name it
            _cm = (_carry_in_moved(snap, _rec, _pl[0])
                   if _pl is not None else None)
            if _cm is not None:
                carry_moved += 1
                _out.warn(f"filed {year} took in a {M.shown(_cm[0], 2):,.2f} net "
                          f"capital loss from {_pl[0]}, whose record now "
                          f"carries {M.shown(_cm[2], 2):,.2f} into {year}", prog=_prog,
                          details=[_carry_in_detail(
                              year, _pl[0], _cm, _pl[2],
                              f"`tjs run` here (the estimate reads "
                              f"the {_pl[0]} record as it is now), then "
                              f"after filing `tjs close-year "
                              f"--force`.")])
    _PL.record_filed_check(root, _verdicts, why=_said[0] if _said else "", outcome=(
        "" if drifting or not _said else _PL.FILED_CHECK_UNCHECKED))
    if counts is not None:
        counts.update(drifted=drifting, lock=unreadable + mismatched,
                      input=input_failed)
    unreadable += input_failed
    if (unreadable or mismatched) and strict:
        sys.exit(exit_text(f"tjs run --strict: {unreadable + mismatched} "
                           f"filed-year lock(s) could not be checked"
                           + (f" ({mismatched} closed under another country)"
                    if mismatched else "")
                           + (f" and {drifting} drifted" if drifting else "")
                           + " — aborting."))
    if drifting and strict:
        sys.exit(exit_text(f"tjs run --strict: {drifting} filed year(s) "
                           f"drifted — aborting."))
    if settings_back and strict:
        sys.exit(exit_text(f"tjs run --strict: {settings_back} filed "
                           f"year(s) no longer read their frozen inputs "
                           f"— aborting."))
    if carry_moved and strict:
        sys.exit(exit_text(f"tjs run --strict: the filed year took in "
                           f"a net capital loss its earlier year's record "
                           f"no longer carries — aborting."))
    return drifting + unreadable + mismatched


# What the newest year's run copies into [settings] exports_dir for other
# tools (lib/project_layout): reports/ files by pattern.
_EXPORT_PATTERNS = ("*_holdings.toml", "wash_radar_*.json",
                    "wash_radar_*.rpt")
_EXPORTS_README = """\
Written by `tjs run` of the {year} project ({folder}/), the newest
year folder here; every run of the newest year replaces these files.
Read them; do not edit them.

  <account>_holdings.toml   the account's positions at the end of the
                            books, at the account's own cost, before the
                            passes across accounts: not the filing cost
                            (as reports/<account>_holdings.toml)
  wash_radar_<account>.json the superficial-loss / wash-sale radar: the
  wash_radar_<account>.rpt  sales and purchases whose window is open
                            (JSON for programs, the text report)
  wash_radar_COMBINED.*     the same across the taxable accounts
"""


_EXPORTS_README_NAME = "README.txt"
# The files the last export wrote: the next one removes only those it no
# longer writes (`_write_exports`), and so does `tjs clean`
# (lib/project_layout exports_record).
_EXPORTS_MANIFEST = _PL.EXPORTS_MANIFEST


def _exports_manifest(dst: Path) -> List[str]:
    """The plain file names the previous export recorded writing ([]
    without a readable manifest; a name with a path in it is never
    one)."""
    rec = _PL.exports_record(dst)
    return rec[1] if rec is not None else []


def _this_runs_exports(reports_dir: Path) -> Tuple[List[Path], List[Path]]:
    """(the reports/ files the export copies, those this run wrote under a
    name it takes that no record shows are as it wrote them): only a file
    a stage of this run wrote (run_state `stage_outputs`, or the radar's
    JSON beside its report: stage_table `companions`) whose record holds
    its bytes (lib/records `vouched`); a file of yours there under such a
    name is never copied as the run's (TJ-6193)."""
    from taxjson.lib import records as _R
    ran: Dict[Path, str] = {}
    for p, ident in run_state.current.stage_outputs.items():
        for q in [Path(p), *ST.companions(ident[0] or "", Path(p))]:
            ran.setdefault(Path(os.path.abspath(q)), ident[0] or "")
    srcs, unproven = [], []
    for f in sorted({f for pat in _EXPORT_PATTERNS for f in reports_dir.glob(pat)
                     if not f.name.startswith(".")}):
        if Path(os.path.abspath(f)) not in ran:
            continue
        (srcs if _R.vouched(f) == _R.OK else unproven).append(f)
    return srcs, unproven


def _copy_as_written(p: Path, digests: Sequence[str], new: Optional[bytes] = None) -> bool:
    """Whether the copy at `p` in the exports folder may be replaced or
    removed: not there, or holding bytes an export's record says it wrote
    (`digests`), or already the bytes `new` (TJ-6193). A file of yours
    there, or a copy edited since, is not."""
    from taxjson.lib import records as _R
    got = _R.read_regular(p)
    if got.status == _R.ABSENT:
        return True
    if got.status != _R.OK:
        return False
    return got.digest in digests or (
        new is not None and got.digest == hashlib.sha256(new).hexdigest())


def _write_exports(root: Path, settings: Settings,
                   reports_dir: Path) -> None:
    """The newest year's run: copy its positions and wash radar from
    reports/ into exports_dir with a README naming the year; an older
    year's run leaves them alone. Only what this run's stages wrote, as
    they wrote it (`_this_runs_exports`), and an earlier copy is replaced
    or removed only while it holds bytes an export recorded (its record's
    hashes, `_copy_as_written`): any other file at a name the export
    writes or wrote is kept, said (TJ-6193); an older taxjson's copies,
    which its record holds no hash of, are moved aside first
    (`_older_exports_aside`). The record is written before the first copy
    too, each copy's hash to come beside the earlier ones
    (`_exports_record`), and a copy that fails part-way, or a stop, leaves
    none of the export's files, the earlier run's included
    (`_drop_exports`, TJ-5620): the folder holds one run's or none, and
    whatever a stop leaves is known as taxjson's."""
    dst = _PL.exports_folder(root)
    if dst is None:
        return
    year = settings.year
    newer = [y for y, _d in _PL.year_dirs(root.parent)
             if isinstance(year, int) and y > year]
    if newer:
        return
    # (each copy written when it changed: a run that changed nothing
    # writes nothing)
    from taxjson.lib.safe_write import write_changed
    from taxjson.lib import records as _R
    if dst.is_symlink():
        raise OSError(f"{dst} is a symlink")
    # (load_config refused an exports_dir overlapping another folder:
    # lib/project_layout.exports_overlap; said again here, never a
    # write into inputs, holdings or a year folder.)
    _ov = _PL.exports_overlap(root, settings)
    if _ov:
        raise OSError(_ov)
    dst.mkdir(parents=True, exist_ok=True, mode=0o700)
    srcs, unproven = _this_runs_exports(reports_dir)
    for f in unproven:
        _say("warning", f"not exported: {_out_relpath(f, root)}: no record shows it is "
             f"as this run wrote it", "Run `tjs run` again.", prog=_PROG)
    data = {f.name: f.read_bytes() for f in srcs}
    data[_EXPORTS_README_NAME] = _EXPORTS_README.format(
        year=year, folder=root.name).encode("utf-8")
    stay = _older_exports_aside(dst, root, data)
    before = _PL.exports_digests(dst)
    # A file at a name this export writes, or that the earlier one wrote and
    # this one does not, that holds bytes no export wrote: kept, said.
    kept = sorted(n for n in set(data) | set(_exports_manifest(dst))
                  if n not in stay
                  and not _copy_as_written(dst / n, before.get(n, ()), data.get(n)))
    held = {n: d for n in sorted(set(data) | set(_exports_manifest(dst)))
            if n not in stay and n not in kept
            and (d := _R.read_regular(dst / n).digest) is not None}
    new = {n: hashlib.sha256(data[n]).hexdigest()
           for n in sorted(set(data) - set(kept) - stay)}
    written: Dict[str, str] = {}
    try:
        if set(held) - set(new) or any(held.get(n) != d for n, d in new.items()):
            _exports_record(dst, year, held, new)   # (first: a stop's known)
        # Only the files the previous export wrote (its manifest) and this
        # one no longer writes are removed, each as it wrote it: a file
        # someone else put in the folder is never touched.
        for old in sorted(set(held) - set(new)):
            p = dst / old
            if p.is_file() or p.is_symlink():
                p.unlink()
        for name in new:
            write_changed(dst / name, data[name])
            written[name] = new[name]
        _exports_record(dst, year, written)
    except BaseException as e:   # (advisory: said, never the run's end)
        stuck = _drop_exports(dst, written, before)
        if not isinstance(e, (OSError, ValueError)):
            raise                       # (a stop: none of the export left)
        _say("warning", f"exports not written: {e}",
             f"These earlier copies in {_PL.shown(dst, root)}/ could not be "
             f"removed: {', '.join(stuck)}; remove them by hand." if stuck else
             f"None of an earlier run's copies is left in {_PL.shown(dst, root)}/.",
             prog=_PROG)
        return
    if kept:
        shown = [f"{_PL.shown(dst, root)}/{n}" for n in kept]
        _say("warning", f"kept {len(kept)} file(s) in {_PL.shown(dst, root)}/ "
             f"that no export of taxjson's wrote as they are: {', '.join(shown)}",
             "An earlier copy edited since, or a file of yours: this run's copy "
             "of each is not written there. Move them out of the folder, then "
             "`tjs run`.", prog=_PROG)
    _say("note", f"{len([n for n in written if n != _EXPORTS_README_NAME])} "
         f"file(s) for other tools -> {_PL.shown(dst, root)}/ (the newest year's)",
         indent="  ", file=sys.stdout)


def _exports_record(dst: Path, year: Any, held: Mapping[str, str],
                    pending: Optional[Mapping[str, str]] = None) -> None:
    """The export's record in `dst`: the copies there (`held`, each with the
    hash of its bytes) and, written before the first copy, those it is
    about to write (`pending`, each with the hash it will hold): whatever a
    stop leaves there is known as an export's (TJ-6193)."""
    from taxjson.lib.safe_write import write_changed
    import json
    doc: Dict[str, Any] = {"schema_version": 1, "year": year,
                           "files": sorted(set(held) | set(pending or ())),
                           _PL.EXPORTS_DIGESTS: dict(sorted(held.items()))}
    if pending is not None:
        doc[_PL.EXPORTS_PENDING] = dict(sorted(pending.items()))
    write_changed(dst / _EXPORTS_MANIFEST, json.dumps(doc, indent=2) + "\n")


def _older_exports_aside(dst: Path, root: Path, data: Mapping[str, bytes]) -> Set[str]:
    """An older taxjson's export in `dst`, whose record holds no hash of
    its copies (lib/project_layout `exports_unhashed`): each copy it lists,
    a regular file, moved to work/kept/ (stage_table `move_aside`, from
    another file system too), said in one line (the list behind
    `--details`), so this run's are written in their place and the folder
    holds one run's. No record shows whether one was edited since: moved,
    never removed (TJ-6193); one holding the bytes this run writes there
    (`data`) stays. Returns the names that could not be moved (each said;
    this run writes no copy there)."""
    names = _PL.exports_unhashed(dst)
    moved: List[Tuple[str, str]] = []
    stuck: Set[str] = set()
    from taxjson.lib import records as _R
    for n in names:
        p = dst / n
        try:
            if not stat.S_ISREG(os.lstat(p).st_mode):
                continue
            if n in data and _R.read_regular(p).digest == hashlib.sha256(data[n]).hexdigest():
                continue
            to = ST.move_aside(root / "work", p)
        except FileNotFoundError:
            continue
        except OSError as e:
            stuck.add(n)
            _say("warning", f"{_PL.shown(p, root)}: an older taxjson's copy could not be "
                 f"moved to work/{ST.KEPT_DIR}/: {e.strerror or e}",
                 "This run's copy is not written there: move it out of the "
                 "folder, then `tjs run`.", prog=_PROG)
            continue
        moved.append((_PL.shown(p, root), _out_relpath(to, root)))
    if moved:
        _say("note", f"moved {len(moved)} {'copy' if len(moved) == 1 else 'copies'} an "
             f"older taxjson's export wrote in {_PL.shown(dst, root)}/ to "
             f"work/{ST.KEPT_DIR}/ (its record holds no hash, so an edit since cannot be "
             f"told): {', '.join(f for f, _to in moved[:3])}"
             f"{f' +{len(moved) - 3} more' if len(moved) > 3 else ''}; this run's are "
             f"written in their place: delete those there if they are not yours",
             *([f"{f} -> {to}" for f, to in moved] if run_state.current_details else []),
             indent="  ", file=sys.stdout)
    return stuck


def _drop_exports(dst: Path, written: Mapping[str, str],
                  before: Mapping[str, Sequence[str]]) -> List[str]:
    """An export into `dst` that failed part-way, or stopped (TJ-5620): the
    files its record lists (the earlier export's and this one's) and those
    this one wrote (`written`, each with its hash), then the record,
    removed, each only as one of the two exports wrote it (`before`: the
    hashes the earlier record holds; TJ-6193); a file someone else put
    there is never touched. Returns the names that could not be removed."""
    stuck: List[str] = []
    for name in sorted(set(_exports_manifest(dst)) | set(written)):
        p = dst / name
        if not _copy_as_written(p, (*before.get(name, ()),
                                    *([written[name]] if name in written else []))):
            continue
        try:
            if p.is_symlink() or p.is_file():
                p.unlink()
        except OSError:
            stuck.append(name)
    p = dst / _EXPORTS_MANIFEST
    try:
        if p.is_symlink() or p.is_file():
            p.unlink()
    except OSError:
        stuck.append(_EXPORTS_MANIFEST)
    return stuck


def _say_older_files() -> None:
    """The older taxjson's files the run's commit moved to work/kept/ (stage_table
    `commit_run`, TJ-6194), in one line (the list behind `--details`), and those
    it could not move."""
    older = run_state.current.older_files
    moved = [(f, to) for f, to, _e in older if to is not None]
    if moved:
        _say("note", f"moved {len(moved)} file(s) an older taxjson kept in work/, which "
             f"no command reads now and no record shows taxjson wrote, to "
             f"work/{ST.KEPT_DIR}/: {', '.join(f for f, _to in moved[:3])}"
             f"{f' +{len(moved) - 3} more' if len(moved) > 3 else ''}; delete them "
             f"there if they are not yours", *[f"{f} -> {to}" for f, to in moved],
             indent="  ", file=sys.stdout)
    for f, _to, e in older:
        if e is not None:
            _say("warning", f"{f}: an older taxjson's file, which no record shows "
                 f"taxjson wrote, could not be moved to work/{ST.KEPT_DIR}/: {e}",
                 "No command reads it: move it out of work/ yourself.", prog=_PROG)


def _drop_unwritten(p: Path, root: Path, *, again: bool = False) -> Optional[str]:
    """Remove `p`, a report out of the stage table (reports/fx_cash.rpt,
    reports/run_summary.json) an earlier run wrote, before the run is
    recorded: reports/ holds one run's outputs, the summary (`again`) the
    one this run writes after (TJ-5620). Only as taxjson wrote it (its
    record holds its bytes: lib/records `vouched`), or a summary whose bytes
    the list of what taxjson wrote holds (stage_table `listed_own`: its record
    gone, or an older taxjson's, which noted nothing), when it reads as a run
    summary (lib/first_run `reads_as_summary`): it goes, as before; any other
    file there, edited since or with no record (yours), is moved to
    work/kept/ and named (stage_table `move_aside`, TJ-6194). "removed" or
    "moved" when one went (None: none); a folder there is no report and
    stays; one that cannot go is said."""
    from taxjson.lib import records as _R
    from taxjson.lib.first_run import reads_as_summary
    try:
        if not os.path.lexists(p) or (p.is_dir() and not p.is_symlink()):
            return None
        got = _R.vouched(p)
        if got != _R.OK and not (again and ST.listed_own(p) and reads_as_summary(p)):
            why = ST.aside_why(got, p)       # (before the move takes its record)
            to = ST.move_aside(root / "work", p)
            _say("note", ST.moved_aside_text(
                _out_relpath(p, root), _out_relpath(to, root), why,
                "; this run writes its own" if again else ", a report this run does not write"),
                indent="  ", file=sys.stdout)
            return "moved"
        p.unlink()
        _R.drop_note(p)
        return "removed"
    except OSError as e:
        _say("warning", f"{_out_relpath(p, root)} is an earlier run's and could "
             f"not be removed: {e}", "This run did not write it: remove it by hand.",
             prog=_PROG)
        return False


# The FX-cash report a run writes when [settings] fx_cash_gains is true
# (`_fx_cash_after_run`; `tjs clean` removes it: lib/clean REPORT_FILES).
FX_CASH_REPORT = "fx_cash.rpt"


def _fx_cash_after_run(root: Path, cache: Path,
                       reports_dir: Path) -> None:
    """End-of-run FX-cash report (`_write_fx_cash_report`). A run that
    does not write it (the setting off, the ledger skipped, or a failure:
    the caller says that) removes the one an earlier run wrote, so
    reports/ holds this run's outputs alone (TJ-5620)."""
    rpt = reports_dir / FX_CASH_REPORT
    written = False
    try:
        written = _write_fx_cash_report(root, cache, rpt)
    finally:
        if not written:
            _drop_unwritten(rpt, root)


def _write_fx_cash_report(root: Path, cache: Path, rpt: Path) -> bool:
    """The FX-cash report written to `rpt` (True), ONLY when [settings]
    fx_cash_gains is true — the ledger is advisory and many filers have
    never reported s.39(1.1), so it stays opt-in and touches no other
    output. False: the setting off (an earlier run's report removed and
    said once), or the ledger stopped (SystemExit: a warning)."""
    settings = load_settings(root, missing_ok=True)
    from taxjson.bin import taxjson_fx_cash as FX
    if not settings.fx_cash_gains:
        if _drop_unwritten(rpt, root) == "removed":
            _say("note", f"removed {_out_relpath(rpt, root)}, an earlier run's: "
                 f"fx_cash_gains is off", indent="  ", file=sys.stdout)
        return False
    _step("Calculating FX gains on cash (fx_cash_gains = true)")
    from taxjson.lib.safe_write import write_atomic
    try:
        if _fx_cash_ledger_choice(settings) == "v2":
            from taxjson.lib import fx_cash_v2 as V2
            doc, verdict, _c, base, year, country = _fx_cash_v2_doc(root,
                                                                    cache)
            write_atomic(rpt, V2.render(doc, verdict, country, width_=0)
                         + "\n")
            _w = V2.warned(doc, _out_relpath(rpt, root))
            _say("note", f"{V2.headline(doc, verdict)}"
                 + (f"; {_w}" if _w else f" -> {_out_relpath(rpt, root)}"),
                 indent="  ", file=sys.stdout)
            return True
        ledger, verdict, base, year, country = _fx_cash_doc(root, cache)
    except SystemExit as e:
        _say("warning", f"FX gains on cash skipped, so {_out_relpath(rpt, root)} "
             f"is not written: {e}", indent="  ")
        return False
    # A file, like the captured stage reports: never wrapped.
    text = FX.render_report(ledger, base, year, country, verdict,
                            width_=0)
    write_atomic(rpt, text + "\n")
    # Never a reportable figure from the default ledger (CA-FX-07).
    st = FX.unreliable_status(ledger, year, verdict)
    _say("note", f"{st['headline']} -> {_out_relpath(rpt, root)}",
         indent="  ", file=sys.stdout)
    return True


FX_CASH_LEDGERS = ("v1", "v2")


def _fx_cash_ledger_choice(settings: Settings,
                           flag: Optional[str] = None) -> str:
    """Which FX-on-cash ledger: `--ledger` when given, else [settings]
    fx_cash_ledger, else "v1" — the default, flagged NOT RELIABLE
    (CA-FX-07 / US-FX-03). v2 stays opt-in until it has been audited."""
    v = flag or settings.fx_cash_ledger or "v1"
    v = str(v).strip().lower()
    if v not in FX_CASH_LEDGERS:
        sys.exit(exit_text(f"tjs fx-cash: fx_cash_ledger must be "
                           f"\"v1\" or \"v2\" (got {v!r})"))
    return v


def _fx_cash_native(root: Path, cache: Path, prog: str = "tjs fx-cash"):
    """(rows, base, year, country, fx history) for the FX-on-cash
    ledgers (and `tjs cash`, `prog` naming it in the errors): every
    TAXABLE account's native rows (each with `account`) — s.39(1.1) /
    §988 reach the person's taxable holdings; registered accounts are
    exempt."""
    from taxjson.lib.price_chain import load_fx_history
    cfg = load_config(root, missing_ok=True)
    settings = settings_of(cfg)
    base = str(_base(settings)).upper()
    year = settings.year
    if not year:
        sys.exit(exit_text(f"{prog}: needs [settings] year in "
                           "taxjson.toml."))
    country = _country(settings)
    txs: List[Dict[str, Any]] = []
    found = False
    for name, acfg in sorted(accounts_of(cfg).items()):
        if not acfg.taxable:
            continue
        f = _native_tx_file(cache, name, acfg.crypto)
        if f is None:
            if _has_inputs(root, name):
                # A partial ledger flipped the line-15300 figure's sign
                # with rc 0 (S005-04, S046-19).
                sys.exit(exit_text(f"{prog}: no native transaction file "
                                   f"for taxable account {name!r} — run `tjs "
                                   f"run` first; a ledger without it would be "
                                   f"partial."))
            continue
        try:
            doc = _read_work_doc(f)
        except WithholdingBasisError:
            raise           # another mark: exit 2, as at every reader (TJ-5548)
        except (OSError, ValueError) as e:
            _m = str(e)                 # (named once: A2-1413)
            sys.exit(exit_text(f"{prog}: "
                               f"{_m if str(f) in _m else f'could not read {f}: {_m}'}"
                               + ("" if "tjs run" in _m else
                        " — re-run `tjs run` to rebuild it")
                               + f"; a ledger without account {name!r} would be "
                       f"partial."))
        found = True
        for t in doc.get("transactions", []):
            t.setdefault("account", name)
            txs.append(t)
    if not found:
        sys.exit(exit_text(f"{prog}: no native transaction files in "
                           f"{cache} (run `tjs run` first)."))
    try:
        fx = load_fx_history(cache / "to_base.csv", base)
    except (OSError, ValueError) as e:
        from taxjson.lib.cli_diag import InputContentError
        if isinstance(e, InputContentError):
            raise       # a refused rates row: the command's guard, exit 2
        sys.exit(exit_text(f"{prog}: error: {e}"))
    return txs, base, int(year), country, fx


def _fx_cash_doc(root: Path, cache: Path):
    """(doc, verdict, base, year, country) for the default (v1) FX-cash
    report — shared by the fx-cash command and the end-of-run hook."""
    from taxjson.bin import taxjson_fx_cash as FX
    txs, base, year, country, fx = _fx_cash_native(root, cache)
    try:      # a futures refusal (A2-1424/1434)
        ledger = FX.build_ledger(txs, base, fx, int(year), country=country)
    except (OSError, ValueError) as e:
        sys.exit(exit_text(f"tjs fx-cash: error: {e}"))
    verdict = FX.apply_jurisdiction(ledger["net_gain"], country)
    return ledger, verdict, base, int(year), country


def _fx_cash_carry(root: Path, settings: Settings, year: int,
                   country: Optional[str] = None
                   ) -> Optional[Dict[str, Any]]:
    """The prior year's v2 close (close-year's `fx_cash_v2` in the
    prior-year record: filed/<year-1>.json, or the record [settings]
    prior_year_record names). None when there is no record, or it
    carries no close (closed under the default ledger). A record that
    EXISTS but cannot be read, is not a close-year record, carries
    another year's close, or was closed under the other country
    (`country`: this project's) is {"year", "books": {}, "problem":
    text}: lib/fx_cash_v2.build lists the problem and computes nothing.
    It used to read as no record, and an empty year was certified on it
    (2026-10 audit C02, C04)."""
    from taxjson.lib.filed_locks import (PriorRecordError, load_lock_json,
                                         prior_record_setting)
    from taxjson.lib.country import (CountryError, canonical_country,
                                     display_name, home_currency)

    def bad(text: str) -> Dict[str, Any]:
        return {"year": year - 1, "books": {}, "problem": text}
    try:
        p = prior_record_setting(root, settings)
    except PriorRecordError as e:
        return bad(str(e))
    label = (f"[settings] prior_year_record ({p})" if p is not None
             else f"filed/{year - 1}.json")
    if p is None:
        p = root / "filed" / f"{year - 1}.json"
    p = Path(p)
    if not p.exists():
        # A filed year's deleted lock is a problem, not "no record"
        # (backlog TJ-0272); a year never closed has none to miss.
        from taxjson.lib.filed_locks import missing_lock_problem
        _gone = missing_lock_problem(p, label)
        return bad(_gone) if _gone else None
    try:
        # As `tjs check-filed` reads it: a key written twice is damage, not
        # its last value (backlog TJ-6178).
        rec = load_lock_json(p)
    except (OSError, ValueError) as e:
        return bad(f"{label}: the prior-year record cannot be read ({e}) "
                   f"— restore it from git or re-close {year - 1}; until "
                   f"then this year's opening pool is unknown")
    if not isinstance(rec, dict):
        return bad(f"{label}: not a close-year record (not a JSON "
                   f"object) — restore it from git or re-close {year - 1}")
    # A record closed under the default ledger carries no pool, whatever
    # its country: no carry (backlog TJ-0022: the country check came
    # first and refused a year that had nothing to carry).
    close = rec.get("fx_cash_v2")
    if close is None:
        return None
    rc = rec.get("country")
    if country is not None and rc not in (None, ""):
        here = canonical_country(country)
        try:
            rcc = canonical_country(rc, what=f"{label} country")
        except CountryError as e:
            return bad(f"{e} — the record cannot be checked against this "
                       f"project; restore it from git or re-close "
                       f"{year - 1}")
        if rcc != here:
            # `foreign`: CASHOPEN lines open the year instead, and the
            # record is then only noted (lib/fx_cash_v2._carry_openings).
            return dict(bad(
                f"{label} was closed under country = \"{rcc}\" "
                f"({display_name(rcc)} law) but this project is "
                f"country = \"{here}\" ({display_name(here)}): its "
                f"foreign-cash pool (costs in {home_currency(rcc)}) "
                f"cannot open a {display_name(here)} year — set "
                f"[settings] country = \"{rcc}\" if that is wrong, "
                f"else open the year with CASHOPEN lines "
                f"(docs/settings.md)"), foreign=(
                f"{label} was closed under country = \"{rcc}\" "
                f"({display_name(rcc)} law): its foreign-cash pool is not "
                f"carried into this {display_name(here)} year, which opens "
                f"from its CASHOPEN lines"))
    if not isinstance(close, dict) or not isinstance(close.get("books"),
                                                     dict):
        return bad(f"{label}: its fx_cash_v2 close is not a table of books "
                   f"— the record is damaged; restore it from git or "
                   f"re-close {year - 1} with this ledger")
    if close.get("year") != year - 1:
        return bad(f"{label}: its fx_cash_v2 close is {close.get('year')!r}'s, "
                   f"not {year - 1}'s — the record is damaged or names the "
                   f"wrong year; restore it from git or re-close {year - 1}")
    return close


def _fx_cash_carry_record(settings: Settings, year: int) -> str:
    """The prior-year record a carry's repair names
    (lib/fx_cash_v2._carry_openings): [settings] prior_year_record as
    written, else filed/<year-1>.json. A repair used to name
    filed/<year-1>.json whatever file was read (backlog TJ-0068)."""
    rec = str(settings.prior_year_record or "").strip()
    return rec or f"filed/{year - 1}.json"


def _fx_cash_v2_doc(root: Path, cache: Path, holdings: bool = False,
                    holdings_basis: str = "settle"):
    """(doc, verdict or None, cash, base, year, country) of the opt-in
    ledger v2 (lib/fx_cash_v2): the native rows attributed to their
    broker account's book, the cash events (lib/cash_events), the prior
    year's close. `holdings`: the doc carries each book's cash day by
    day (lib/fx_cash_v2.build; `tjs t1135`), on the date basis
    `holdings_basis` (the project's tax_date: backlog TJ-0627)."""
    import re as _re
    from taxjson.lib import cash_events as CE
    from taxjson.lib import fx_cash_v2 as V2
    from taxjson.bin import taxjson_fx_cash as FX
    from taxjson.lib.price_chain import latest_rate
    txs, base, year, country, fx = _fx_cash_native(root, cache)
    cfg = load_config(root, missing_ok=True)
    settings = settings_of(cfg)
    by_label: Dict[str, List[Dict[str, Any]]] = {}
    for t in txs:
        by_label.setdefault(str(t.get("account")), []).append(t)
    try:
        cash = CE.collect(root, cfg, country, by_label, work=cache)
    except (OSError, ValueError) as e:
        sys.exit(exit_text(f"tjs fx-cash: error: {e}"))
    books = cash["books"]
    for t in txs:
        src = _re.sub(r"#\d+$", "", str(t.get("source") or ""))
        t["_book"] = books.for_file(str(t.get("account")), src,
                                    str(t.get("source_account") or ""))

    def rate_of(cur: str, d: str):
        r, _d = latest_rate(fx, cur, d,
                            max_age_days=FX.FX_MAX_RATE_AGE_DAYS)
        return r
    carry = _fx_cash_carry(root, settings, year, country=country)
    if carry:
        carry = dict(carry, record=_fx_cash_carry_record(settings, year))
    try:
        doc = V2.build(txs, cash, base, year, rate_of, country=country,
                       carry=carry,
                       inflow_spot=str(settings.fx_cash_inflow_cost
                                       or "").strip().lower() == "spot",
                       holdings=holdings, holdings_basis=holdings_basis,
                       # The income views' dates (backlog TJ-6178).
                       income_rules=_income_rules(settings))
    except ValueError as e:
        sys.exit(exit_text(f"tjs fx-cash: error: {e}"))
    verdict = FX.v2_verdict(doc, country)
    return doc, verdict, cash, base, year, country


def _refuse_map_problems(ticker_map: Path, problems: Sequence[str],
                         effect: str, code: int = EXIT_FAILURE) -> None:
    """Stop on ticker.map / tobase.map lines map_file_problems found
    (`effect`: what a dropped or contradictory rule changes), naming
    each line, exit `code`. `tjs run` and the wash checks refuse
    the same map with the same words."""
    # The files the problems are in (tobase.map is read with
    # ticker.map): a tobase.map line was headed "ticker.map
    # problem(s)" (backlog TJ-0125).
    files: List[str] = []
    for p in problems:
        m = re.match(r"(.+?):\d+: ", p)
        n = Path(m.group(1)).name if m else ticker_map.name
        if n not in files:
            files.append(n)
    files.sort(key=lambda n: n != ticker_map.name)
    (_die_input if code == EXIT_INPUT else _die)(
        f"{len(problems)} {' and '.join(files)} problem(s)",
        *[f"- {p}" for p in problems],
        f"A malformed line's rule would be silently dropped, and "
        f"contradictory rules (a cycle, two targets for one symbol, a "
        f"DISTINCT pair the renames pool) have no single meaning; "
        f"{effect}. Fix the line (its keyword's fields separated by "
        f"spaces, as the ticker.map header and docs/settings.md give "
        f"them; notes after `#`) or delete it.")


def _project_base_files(cache: Path) -> List[Path]:
    """work/<account>_base.json of every account (not the raw/native
    books, not the combined sheltered book, not a dot-prefixed pass)."""
    return sorted(p for p in cache.glob("*_base.json")
                  if not p.name.endswith("_raw_base.json")
                  and p.name != "sheltered_base.json"
                  and not p.name.startswith("."))


def _year_short_rows(root: Path, files: List[Path], year: Any):
    """{(symbol, account): MissingHistoryRow} of every pair that goes
    short in the project's books, judged against `year`
    (lib/missing_history.classify_year_shorts) — the one test the run's
    console and `find-missing-history --outside-year` share."""
    from taxjson.lib.tx_load import load_transactions
    from taxjson.lib.missing_history import (account_types_near,
                                              classify_year_shorts,
                                              walk_journal_symbols)
    txs = []
    for f in files:
        try:
            txs.extend(load_transactions(f))
        except (OSError, ValueError):
            continue
    settings = load_settings(root, missing_ok=True)
    tm = _PL.ticker_map_path(root)
    journal = walk_journal_symbols(root / "work",
                                   tm if tm.is_file() else None)
    types = (account_types_near(files[0]) if files else {})
    return classify_year_shorts(
        txs, year, country=_country(settings), registered=types,
        date_basis=_tax_date_basis(settings), journal_symbols=journal)
