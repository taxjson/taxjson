"""The checks of the books a command reads, made before it reads them (cli/books_state
says which command makes which): the run's state (`_run_state_problems`, the views'
banner `_warn_run_state`, and the same problems in their documents: `books_state`),
books older than the inputs (`_refuse_books_older_than_inputs`,
the cash events' `_refuse_cash_older_than_inputs`), books built under the other country
(`_refuse_other_country_books`), gains files built for another tax year
(`_warn_artifact_year`) and a write from books older than the inputs
(`_refuse_stale_write`)."""
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast

from taxjson.project.settings import settings_of
from taxjson.lib import json_contract
from taxjson.lib.run_problems import RunProblem, as_doc, has_kind

from taxjson.cli.books_state import BOOKS_STATE, NONE, REFUSE
from taxjson.pipeline import run_state
from taxjson.pipeline.diagnostics import _count_noun
from taxjson.pipeline.messages import _cmd_prog, _die, _die_input, _say
from taxjson.pipeline.stages import _read_work_doc


def _artifact_year_mismatch(files: Dict[str, Path],
                            config_year) -> Dict[str, str]:
    """{account: artifact_year} for each gains file whose recorded tax
    year (summary.year, written by the engine) differs from
    [settings].year. After a year bump without a rebuild, work/ still
    holds LAST year's books: close-year would lock them under the new
    year and sum/estimate/form-export would present them as the new
    year's figures (2026-09 CLI audit B2). Unreadable files and files
    without a recorded year are skipped (their own readers complain)."""
    out: Dict[str, str] = {}
    if config_year is None:
        return out
    for acct, pth in files.items():
        try:
            doc = _read_work_doc(Path(pth))
        except (OSError, ValueError):
            continue
        yr = ((doc.get("summary") or {}).get("year")
              if isinstance(doc, dict) else None)
        if yr is not None and str(yr) != str(config_year):
            out[acct] = str(yr)
    return out


def _warn_artifact_year(files: Dict[str, Path], config_year) -> None:
    """Loud stderr banner for _artifact_year_mismatch (report commands:
    they still print, but the numbers belong to another year)."""
    bad = _artifact_year_mismatch(files, config_year)
    if not bad:
        return
    got = ", ".join(f"{a} ({y})" for a, y in sorted(bad.items()))
    if _brief(sys.stderr):
        _say("warning", f"these figures are NOT {config_year}'s: work/ "
             f"was built for another year — run `tjs run`",
             prog=_cmd_prog())
        return
    _say("warning", f"[settings].year is {config_year} but the work/ "
         f"books were built for another tax year: {got}",
         f"These figures are NOT {config_year}'s — rebuild with `tjs "
         f"run` first.", prog=_cmd_prog())


def _brief(stream=None) -> bool:
    """A shared report-command warning shows only its headline: shown to
    a person (width > 0) without --details (docs/output-style.md,
    Essentials first). Captured (width 0) it keeps every detail line."""
    from taxjson.lib.out import width as _w
    return (not run_state.current_details
            and _w(sys.stderr if stream is None else stream) > 0)


# The warning's headline, said where the books are not the clean result of
# the current inputs (`_say_problems`): one text, which a command that
# relays a child's stderr matches as it is (cli/file `_relay_child_stderr`).
STALE_HEADLINE = "these books are not the clean result of the current inputs"

# Its closing sentence when every problem is a row dated after the last
# published rate (kind `rates-not-published`, TJ-6213): the figures are
# provisional, and what makes them final; `where`, the years named.
LATE_RATES_CURE = ("The figures below convert those rows at the last published rate: once the "
                   "source publishes their day's rate (the Bank of Canada about 16:30 Toronto "
                   "time), a `tjs run` online{where} converts them at it.")

# _run_state_problems' entry for a run that died after writing work/:
# close-year refuses those books even with --force (backlog TJ-0015).
_RUN_UNFINISHED = ("the last `tjs run` did not finish: reports/ has "
                   "no .sum, but work/ holds the partial books it wrote")


def _state_unchecked(e: BaseException) -> RunProblem:
    """The run-state problem for a check of the books that raised: every
    view says it, never its figures with no word (TJ-5618). A stop
    (SystemExit from lib/out `fail`) is said by its headline."""
    why = getattr(e, "headline", None) or str(e) or type(e).__name__
    return RunProblem("unchecked", f"the books' state could not be checked: {_one_line(why)}")


def _one_line(text: str) -> str:
    """`text` as one problem line: its lines folded (a list under a
    heading that ends with ":" after it; the others after "; ")."""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    if len(lines) < 2:
        return lines[0] if lines else ""
    return lines[0] + (" " if lines[0].endswith(":") else "; ") + "; ".join(lines[1:])


def _run_state_problems(root: Path, cfg: Dict[str, Any]) -> List[RunProblem]:
    """What `tjs checklist`'s run-clean step finds wrong with the
    books the filing commands read: validation ERRORs in the last run,
    an account deferred on pending elections, inputs changed since the
    last full run (a failed run leaves them newer than the artifacts), or
    that cannot be read (`inputs-unreadable`, as the refusals say it: it was
    `unchecked` here, TJ-5896), an account with inputs but no report, books
    another taxjson built (TJ-5613) or an unconverged solver did (TJ-5615),
    a taxable account's gains file missing or not the last full run's, as the
    filing commands refuse it (lib/checklist `gains_problems`: TJ-6002,
    TJ-6003), a check that raised (TJ-5618); a lock of the project's year closed from
    these books since is no change, as the refusals read it (run-clean's
    `read_upto`: a US project's lock is an input, backlog TJ-4377). [] when
    clean or when there is nothing to judge (no
    reports yet). The report commands used to serve these books with rc 0
    and no word (R1-252, S049-11). A "blocked" step with work/ books but
    no reports/ (a run that died before writing them) is a problem too:
    close-year locked those with rc 0 (A2-0035, A2-0658); so is one after a
    run that began and stopped at any stage (`_no_reports_problems`)."""
    from taxjson.lib.checklist import Ctx, RunHelpersMissing, d_run_clean
    from taxjson.lib.report_model import books_judged
    from taxjson.pipeline.freshness import package_fingerprint
    # Its problems are said where it judged them (a stale wash file's too:
    # the resolver's own line beside a clean document, TJ-6003).
    books_judged(root / "work")
    try:
        from datetime import date as _d
        year = int(settings_of(cfg).year or 0)
        # (No run's readers: d_run_clean asks none; one that came to would
        # stop here, never read as clean books: TJ-3539.)
        res = d_run_clean(Ctx(root, cfg, year, _d.today(),
                              lambda *a, **k: (0, "", ""),
                              package_fingerprint=package_fingerprint))
        if res.status == "blocked":
            # (a check of the record there that raises: `_state_unchecked`)
            return _no_reports_problems(root, cfg)
    except RunHelpersMissing:
        raise
    except Exception as e:                              # noqa: BLE001
        return [_state_unchecked(e)]
    if res.status != "attention":
        return []
    # Each problem whole, of its kind (lib/run_problems; TJ-5853): one may
    # hold "; " itself ("inputs changed ... (changed: X; added: Y)" was two
    # problems, backlog TJ-0109).
    # (Each a RunProblem: d_run_clean makes no other, and as_doc refuses one.)
    return [cast(RunProblem, x) for x in res.problems or [] if str(x).strip()]


def _no_reports_problems(root: Path, cfg: Dict[str, Any]) -> List[RunProblem]:
    """`_run_state_problems` with no .sum in reports/ (run-clean "blocked"):
    nothing to judge before any run, or after a `tjs clean` that finished
    (work/ holds no run's mark and no account's books: a work/ that
    `tjs checklist --run`, or a run with no input, wrote in is no run's).
    Otherwise the
    books in work/ are not a full run's, said as the refusing commands say
    it (`_books_older_than_inputs`: "no full `tjs run` recorded what the
    books in work/ were built from"), so a view's warning and document and
    `tjs cash`'s refusal give one answer:
    - a run began and no full run finished since (fingerprint_record
      `run_started`): a first run, or the first after `tjs clean`, that
      stopped at any stage, its parse or crypto chain already in work/ (the
      views showed those rows as clean: the review of TJ-5722), a run with
      no input after it keeping its mark;
    - work/ holds an account's books (lib/clean `holds_books`, the names the
      stages give them): one an older taxjson's run left when it stopped,
      which wrote no mark;
    - the books of the last stages are there (lib/clean PARTIAL_BOOKS, what
      sum / t1135 / list read: A2-0658), said first as such (`_RUN_UNFINISHED`):
      a run that died after writing them, or a `tjs clean` stopped part-way
      (it removes the .sum files first and these books last), the record
      then perhaps still there."""
    from taxjson.lib.clean import PARTIAL_BOOKS, holds_books
    from taxjson.lib.fingerprint_record import run_started
    cache = root / "work"
    try:
        partial = any(
            not p.name.startswith(".")
            for pat in PARTIAL_BOOKS
            for p in cache.glob(pat))
    except OSError:
        partial = False
    if not partial and not run_started(root) and not holds_books(cache):
        return []
    # (the project's year, as run-clean reads the record: TJ-4377)
    year = int(settings_of(cfg).year or 0) or None
    return ([RunProblem("run-stopped", _RUN_UNFINISHED)] if partial else []) \
        + _books_older_than_inputs(root, cfg, read_upto=year)


def _books_older_than_inputs(root: Path, cfg: Dict[str, Any], *,
                             read_upto: Optional[int] = None,
                             unread: Tuple[str, ...] = ()) -> List[RunProblem]:
    """Why the books in work/ are not what a full `tjs run` of the inputs
    as they are now builds, by the last full run's record of what it read:
    the one text of the record's state for every refusal (the filing
    commands, the cash events' check, find-missing-history's write flags:
    cli/books `_refuse_stale_books_write`), and for a document's when there
    are no reports (`_no_reports_problems`). The record's answer is
    run-clean's, made by the same function (lib/checklist `record_problems`:
    each kind one maker, one fact one text and one count whichever path
    says it, backlog TJ-5874, TJ-5896): the inputs changed since, or cannot
    be read; a run that set the record aside and did not finish a full one,
    with what changed since the last full run (TJ-5664); no record
    (TJ-4309); one that cannot be read; books another taxjson built
    (TJ-4310); the run's T5 box 18 split missing or stale (TJ-5674), named
    beside each of these. [] when they are current (books the superficial-
    loss solver built without converging are current: their refusal is the
    caller's, TJ-5615). `read_upto`: the latest year the caller reads (a
    lock of that year or a later one, closed from these books since, moves
    none of its figures); `unread`: the names of files the caller writes
    itself (checklist `inputs_changed`). A refusal says each problem
    (`_refusal_lines`)."""
    from taxjson.lib.checklist import record_problems
    from taxjson.pipeline.freshness import package_fingerprint
    stale, problems = record_problems(root, cfg, read_upto=read_upto, unread=unread,
                                      package_fingerprint=package_fingerprint)
    return problems if stale else []


def _refusal_lines(why: Sequence[str], head: str = "") -> List[str]:
    """A refusal's lines for the problems `why` (`_books_older_than_inputs`,
    not empty): the first the headline (after `head`, a flag's "--write: "),
    each other one below it, each in its own words (backlog TJ-5874)."""
    return [head + str(why[0]), *(str(p) for p in why[1:])]


# The fix of a refusal over books whose builder cannot be told because the
# running taxjson's own code cannot be read (`code-unknown`): no run fixes
# that (the review of 2026-12-10, backlog TJ-5896).
CODE_UNKNOWN_FIX = ("The running taxjson's own files cannot be read: reinstall it (run the "
                    "installer again, or `tjs install` its release from another copy), then run "
                    "the command again.")


def _rebuild_first(root: Path, cfg: Dict[str, Any],
                   why: Sequence[RunProblem | str] = ()) -> str:
    """The fix of a refusal of books older than the inputs (`why`, its
    problems, or a caller's own text: `_refuse_stale_write`): `tjs run`, or,
    when the last run deferred accounts at pending elections (it leaves no
    record: TJ-4356), the elections first (backlog TJ-0148); a reinstall
    when the running taxjson's code cannot be read (`code-unknown`,
    CODE_UNKNOWN_FIX; a caller's text is never that)."""
    if has_kind([p for p in why if isinstance(p, RunProblem)], "code-unknown"):
        return CODE_UNKNOWN_FIX
    deferred = sorted(n for n in (cfg.get("accounts") or {})
                      if (root / "work" / f"{n}_pending_elections.json").exists())
    if deferred:
        return (f"The last `tjs run` deferred {', '.join(deferred)} at pending "
                f"elections (`tjs elections --pending`): make the elections, then "
                f"run `tjs run`.")
    return "Run `tjs run` first."


def _refuse_stale_write(cmd: str, dest: str, root: Path, cfg: Dict[str, Any], what: str, *,
                        why: Optional[Sequence[str]] = None) -> None:
    """Exit 1 before command `cmd`'s write flag `dest` (its argparse dest)
    writes a user file from books older than the inputs
    (`_books_older_than_inputs`, the filing commands' rule), as its
    BOOKS_STATE entry says (cli/books_state: `write` REFUSE; the files its
    write changes itself, whose changes do not count, its `write_keeps`;
    backlog TJ-5877, the table read here, not restated by each caller): the
    problem, `what` the write would carry from them, that nothing was
    written, and `tjs run` (`_rebuild_first`). An entry whose `write` is not
    REFUSE refuses nothing here; a flag the entry does not name is a bug
    (ValueError). `why`: the caller's one reading of them, when what it wrote
    depends on it. find-missing-history's write flags (cli/books
    `_refuse_stale_books_write`), slip-audit --import-cra --write (cli/slips
    `_stale_import`) and ticker-map --suggest --write (cli/maps
    `cmd_ticker_map`): the entries whose `write` is REFUSE but crypto-sends'
    own check (backlog TJ-5854); the rest of the run state is the banner's."""
    rule = BOOKS_STATE[cmd]
    if dest not in rule.write_flags:
        raise ValueError(f"{cmd}: {dest!r} is no write flag of its BOOKS_STATE entry")
    if rule.write != REFUSE:
        return
    flag = "--" + dest.replace("_", "-")
    if why is None:
        why = _books_older_than_inputs(root, cfg, unread=rule.write_keeps)
    if why:
        _die(*_refusal_lines(why, f"{flag}: "),
             f"{what}; nothing was written. " + _rebuild_first(root, cfg, why))


def _refuse_cash_older_than_inputs(root: Path, cfg: Dict[str, Any]) -> None:
    """Exit 1 before a command reads the cash events (lib/cash_events
    `collect`: `tjs cash`, `tjs fx-cash --ledger v2`, `tjs t1135` with cash
    held outside Canada, `tjs sum` with the ledger v2, the checklist) when the
    books in work/ are older than the inputs (`_books_older_than_inputs`,
    the books' own check): the events are the parse's sidecars
    (work/<account>_<broker>.cash), written by the same full run, so they are
    as old as the books. No flag skips it: `tjs run` always rebuilds
    everything, and nothing reads data older than the inputs (the owner's
    decision of 2026-11-17). A lock of the project's year closed from these
    books since is no change, as close-year reads it (`read_upto`: a US
    project's lock is an input, review of commit 6). The dispatcher asks it
    before the books' banner too (cli/command_checks `_banner_run_state`). Books
    as new as the inputs with an export group's events missing, or not the
    run's (cash_events `_sidecar_files`), are refused here too, before any
    output."""
    try:
        year: Optional[int] = int(settings_of(cfg).year)
    except (TypeError, ValueError):
        year = None
    why = _books_older_than_inputs(root, cfg, read_upto=year)
    if why:
        _die(*_refusal_lines(why), "The cash events are read from the last `tjs run`'s parse "
                  "(work/<account>_<broker>.cash), not from the exports. "
             + _rebuild_first(root, cfg, why))
    from taxjson.lib import cash_events as CE
    from taxjson.lib.country import CountryError, settings_country
    try:
        CE.collect(root, cfg, settings_country(settings_of(cfg)), {})
    except CountryError:
        return                  # (the command says the country is missing)
    except CE.CashIdConflict as e:
        _die_cash_ids(e.conflicts)
    except (OSError, ValueError) as e:
        _die(str(e))


def _die_cash_ids(conflicts: List[str]) -> None:
    """Exit 2 on a broker's id that two exports hold with different
    content (lib/cash_events `CashIdConflict`: an input refused, backlog
    TJ-5034): one conflict the error itself, several one below the
    other under a line that counts them."""
    if len(conflicts) == 1:
        _die_input(conflicts[0])
    _die_input(f"{len(conflicts)} broker's ids are in two exports with different content",
               *conflicts)


def _refuse_books_older_than_inputs(root: Path, cfg: Dict[str, Any], *,
                                    read_upto: Optional[int] = None,
                                    advisory: Sequence[str] = ()) -> None:
    """Exit 1 before check-filed or form-export reads books a full
    `tjs run` did not build from the inputs as they are now (`tjs run`
    always rebuilds everything: the owner's decision of 2026-11-17; backlog
    TJ-4305): older than the inputs (`_books_older_than_inputs`), or the
    gains files they read missing or not the last full run's (lib/checklist
    `gains_problems`: a taxable account with no activity input, or with
    inputs and no gains file, a wash file older than a book it read or
    replaced, a plain gains file replaced, an equity account with plain
    gains only that no election defers, a book the last run's list does not
    name: TJ-6185). Books with no record, built by
    another taxjson or by a superficial-loss solver that did not converge
    (its own fix: TJ-5615) are refused too. close-year asks the same among
    its own refusals (cli/file `cmd_close_year`). `advisory`: the kinds of
    the gains' problems that refuse nothing here, said by the command's
    banner and `books_state` instead (`tjs sum` and `tjs estimate` in the
    year still running: `rates-not-published`, cli/estimate
    `_refuse_sum_books`, TJ-6213); with another problem, every one is said
    in the refusal."""
    from taxjson.lib.fingerprint_record import SOLVER_NOT_CONVERGED_FIX, solver_not_converged
    why = _books_older_than_inputs(root, cfg, read_upto=read_upto)
    fix = _rebuild_first(root, cfg, why)
    if why:
        _die(*_refusal_lines(why), fix)
    if unconverged := solver_not_converged(root):
        _die(unconverged, SOLVER_NOT_CONVERGED_FIX)
    # The gains files they read: a taxable account's missing or with nothing a
    # run builds them from (TJ-6002), or not the last full run's (a wash file
    # replaced: TJ-6000; a plain one: TJ-6038), as run-clean and the views'
    # `books_state` say them (TJ-6003). An account with no activity input is
    # cured by its export, and books no run lists by their export or their
    # move out of work/ (TJ-6185), their texts say: no run is named for them
    # alone (CURE_IN_TEXT).
    from taxjson.lib.checklist import CURE_IN_TEXT, gains_problems
    gains = gains_problems(root, cfg)
    if any(p.kind not in advisory for p in gains.problems):
        rerun = [p for p in gains.problems if p.kind not in CURE_IN_TEXT]
        _die(*_refusal_lines(gains.problems), *([gains.why + fix] if rerun else []))


def _other_country_books(root: Path, cfg: Dict[str, Any]) -> str:
    """Why work/ is the other country's books, "" when it is not: the last
    full run's record names the country it built them for."""
    from taxjson.lib.fingerprint_record import books_country
    from taxjson.lib.country import CountryError, settings_country
    built = books_country(root)
    try:
        now = settings_country(settings_of(cfg))
    except CountryError:
        return ""
    if built and built != now:
        return RunProblem("other-country",
                          f"the books in work/ were built by the last full run for country = "
                          f"\"{built}\", but taxjson.toml now says \"{now}\" — their figures "
                          f"follow the other country's law")
    return ""


def _refuse_other_country_books(root: Path, cfg: Dict[str, Any]) -> None:
    """Die when work/ was built under the other country: its figures
    follow that country's law (a superficial-loss denial, an s.47 pool,
    CAD amounts) and every view would print them under this country's
    labels and citations at exit 0 (audit A2-0147). The country comes
    from the last full run's record."""
    why = _other_country_books(root, cfg)
    if why:
        _die(f"{why}. Run `tjs run` to rebuild them before using any report.")


def _warn_run_state(root: Path, cfg: Dict[str, Any]) -> List[RunProblem]:
    """Loud stderr banner for _run_state_problems (`_say_run_state`);
    returns them. Books built under the other country are refused outright."""
    _refuse_other_country_books(root, cfg)
    probs = _run_state_problems(root, cfg)
    _say_run_state(root, cfg, probs)
    return probs


def _warn_years_run_state(roots: Sequence[Path], here: Path,
                          typed: Optional[str] = None) -> List[RunProblem]:
    """`_warn_run_state` for a command that reads the books of several year
    projects (`tjs update-tobase-map`: every year that reads the tobase.map
    it updates, cli/maps `cmd_update_tobase_map`; `tjs format-map`'s move of
    a dated RENAME line and a legacy JOURNAL line's advice, one project:
    cli/maps `cmd_format_map`), which warns and never refuses: each year's
    books checked (`_year_run_state`), and whatever stops one year's check
    (a taxjson.toml that load_config refuses, books the other country's law
    built) one more problem of that year, never a stop; then said
    (`_say_years`), returned. A year with no taxjson.toml or no work/ has no
    books to judge (`_books_to_judge`). `typed`: the project folder as the
    command line gave it (`-C`, or "."), from which each year's check is
    named, so that it runs where the command was typed."""
    years = [(r, *_year_run_state(r)) for r in roots if _books_to_judge(r)]
    return _say_years(years, list(roots) == [here], here, typed)


def _books_to_judge(root: Path) -> bool:
    """`root` has books to judge: a taxjson.toml, and a work/ or a report in
    reports/ (a `.sum`: work/ removed by hand left reports a snapshot copied
    as clean books, backlog TJ-5876). The dispatcher's rule too (cli/main
    `_banner_run_state`)."""
    from taxjson.lib import project_layout as _PL
    if not _PL.has_config(root):
        return False
    try:
        return (root / "work").is_dir() or any((root / "reports").glob("*.sum"))
    except OSError:
        return True             # (reports/ there, unreadable: the check says it)


def _say_years(years: Sequence[Tuple[Path, Dict[str, Any], List[RunProblem]]], alone: bool,
               here: Path, typed: Optional[str] = None, *, banner: bool = True
               ) -> List[RunProblem]:
    """The checked books of `years` (each year's folder, config and
    problems: `_year_run_state`) said in one warning and one list in the
    command's document; returns the problems. One project alone (`alone`:
    the books read are `here`'s only) is said as every command says it
    (`_say_run_state`), the other country's books a problem too; several,
    each problem under its folder's name (`2023: inputs changed ...`,
    `_say_years_run_state`). `tjs check-tt` checks each project as it
    reads its books, and says them here once (cli/explain `cmd_check_tt`),
    in its document only (`banner` false: its BOOKS_STATE entry's `quiet`)."""
    if not banner:
        return _say_problems(years or [(here, {}, [])], alone, typed or ".", banner=False)
    if alone:
        probs = years[0][2] if years else []
        _say_run_state(here, years[0][1] if years else {}, probs)
        return probs
    return _say_years_run_state(years, typed if typed is not None else str(here))


def _year_run_state(root: Path) -> Tuple[Dict[str, Any], List[RunProblem]]:
    """(its config, the problems of its books) for one year of
    `_warn_years_run_state` (or one project whose books `tjs check-tt`
    reads, cli/explain `cmd_check_tt`): the run-state problems, the other country's
    books first; a taxjson.toml that cannot be read, or anything else
    that stops the check, is the one problem "the books' state could not
    be checked: <why>" (said nowhere else: what load_config prints is
    kept back)."""
    import contextlib
    import io
    from taxjson.pipeline.config import load_config
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            cfg = load_config(root, missing_ok=True)
        other = _other_country_books(root, cfg)
        # (`other`, when said, is the RunProblem "other-country".)
        return cfg, ([cast(RunProblem, other)] if other else []) + _run_state_problems(root, cfg)
    except (SystemExit, OSError, ValueError) as e:
        return {}, [_state_unchecked(e)]


def _say_years_run_state(years: Sequence[Tuple[Path, Dict[str, Any], List[RunProblem]]],
                         typed: str) -> List[RunProblem]:
    """The problems of several years' books (`_warn_years_run_state`), each
    of its year (`RunProblem.year`), said by the one renderer
    (`_say_problems`); returns them."""
    return _say_problems(years, False, typed)


def _year_of(root: Path) -> Optional[int]:
    """The year whose books `root` holds, for a problem of them: its year
    folder's name; None for a project of no year layout, which its folder
    names (`RunProblem.project`): two such projects' [settings] years may
    be the same (the second review of TJ-5853)."""
    return int(root.name) if root.name.isdigit() else None


def _say_problems(years: Sequence[Tuple[Path, Dict[str, Any], List[RunProblem]]],
                  alone: bool, typed: str, *, banner: bool = True) -> List[RunProblem]:
    """The one renderer of the run-state problems (backlog TJ-5853): of one
    project's books (`alone`), or of several projects' (each problem of its
    year folder's year, or else of its folder: `RunProblem.where`), in the
    warning on stderr; returns them, as said, for the command's documents
    (`note_books`: `books_state`). Shown to a person (`_brief`), its
    headline: the count (each year's with its own), what else it names, read
    on the problems' kinds (books another taxjson built, an unconverged
    solver, a filed year whose inputs changed), and the check to run (`tjs
    checklist --run`; each year's from where the command was typed, `tjs -C
    <year> checklist --run`: `typed`, joined, `_refuse_years_root`'s way);
    captured, every problem (a year's under its name), the closing sentence
    and each filed year's (`_filed_year_stale_hint`, naming that year's
    folder: TJ-5852). With `banner` false, the documents only (an entry's
    `quiet`, cli/books_state). Problems that are all rows dated after the
    last published rate (`rates-not-published`) are said whole to a person
    too, each the run's line, with their cure (`LATE_RATES_CURE`): `tjs sum`
    and `tjs estimate` answer them while the year runs (TJ-6213)."""
    import os
    from taxjson.lib.fingerprint_record import SOLVER_NOT_CONVERGED
    def named(r: Path) -> str:
        # Each year's folder as the command line names it, from where it was
        # typed: its check and its filed-year sentence run there (TJ-5852).
        return "." if alone else os.path.normpath(
            os.path.join(typed, os.path.relpath(r, Path(typed).resolve())))

    # A year two of the folders share (two projects in folders both named
    # 2024: `tjs check-tt` on files of each) tells them apart by neither:
    # each is said by its folder instead (backlog TJ-5879).
    _yrs = [_year_of(r) for r, _c, _g in years]

    def year_of(r: Path) -> Optional[int]:
        y = _year_of(r)
        return y if y is not None and _yrs.count(y) == 1 else None

    probs = [p if alone else (p.of_year(year_of(r)) if year_of(r) is not None
                              else p.of_project(named(r)))
             for r, _cfg, got in years for p in got]
    if not probs or not banner:
        return probs
    stale = [(r, cfg, got) for r, cfg, got in years if got]
    where = [named(r) for r, _c, _g in stale]
    hints = [_filed_year_stale_hint(r, cfg, got, w) for (r, cfg, got), w in zip(stale, where)]
    late_only = all(getattr(p, "kind", None) == "rates-not-published" for p in probs)
    if _brief(sys.stderr) and not late_only:
        counts = (_count_noun(len(probs), "problem") if alone else "; ".join(
            f"{r.name if year_of(r) is not None else w}: {_count_noun(len(got), 'problem')}"
            for (r, _c, got), w in zip(stale, where)))
        extra = ((("; the filed year's inputs changed" if alone
                   else "; a filed year's inputs changed") if any(hints) else "")
                 + ("; built by another taxjson" if has_kind(probs, "built-by-other-code")
                    else "")
                 + (f"; {SOLVER_NOT_CONVERGED}" if has_kind(probs, "solver-not-converged")
                    else ""))
        checks = ", ".join("`tjs checklist --run`" if w == "." else f"`tjs -C {w} checklist --run`"
                           for w in where)
        _say("warning", f"{STALE_HEADLINE} ({counts}{extra}): {checks}", prog=_cmd_prog())
        return probs
    _say("warning", STALE_HEADLINE,
         *[f"- {p}" if alone or p.where is None else f"- {p.where}: {p}" for p in probs],
         (LATE_RATES_CURE.format(where="" if alone else " in each year named") if late_only
          else "The figures below may leave sales out or carry default FX; fix and re-run "
          "`tjs run` " + ("" if alone else "in each year named ") + "before using them.")
         + "".join(hints), prog=_cmd_prog())
    return probs


def books_state(problems: Sequence[RunProblem]) -> Dict[str, Any]:
    """The value of `books_state` (lib/json_contract BOOKS_STATE_KEY), the
    key every `--json` document of a command that checks the state of the
    books it reads carries (cli/books_state WARN and REFUSE; the owner's
    ruling of 2026-12-05, backlog TJ-5722, and the refusing commands'
    documents with it: TJ-5801), and its one writer: `{"clean": true,
    "problems": []}` when the run-state check found nothing
    (`_run_state_problems`: clean books, or none to judge yet), else
    `"clean": false` with the problems, each an object (lib/run_problems
    `as_doc`: `{"kind", "text"}`, `"year"` where it has one; the owner's
    decision of 2026-12-09, backlog TJ-5853): `text` is a banner line's
    (`_say_problems`' `- ` lines: the same list, in its order, word for
    word, a year's without its "2024: "). The banner went to stderr only,
    so a script reading the document could not tell stale books from current
    ones. An added key: no `schema_version` moves."""
    return {"clean": not problems, "problems": [as_doc(p) for p in problems]}


def _says_in_documents(cmd: str) -> bool:
    """Whether `cmd`'s documents say the state of its books: a command the
    dispatcher runs (cli/main `main`) whose BOOKS_STATE entry warns or
    refuses. A refusing command prints no document over the books it
    refuses, but it prints one, under the same banner, over a problem its
    refusal does not cover (a check that could not be made, a validation
    ERROR of the last run, a lock added since the run): that document says
    it too (TJ-5801). A command that reads no books says nothing, and one
    called as a function says its banner as before and nothing in its
    document."""
    return bool(run_state.in_main and cmd in BOOKS_STATE and BOOKS_STATE[cmd].state != NONE)


def note_books(args: Any, problems: Sequence[RunProblem]) -> List[RunProblem]:
    """Keep on the command's arguments `args` what its check of the books
    found (`problems`, as said: `_warn_run_state`'s and the others'), for
    each of its documents (lib/json_contract `said_by`: `books_state`) and a file that
    records it (`tjs compare --save`'s snapshot, backlog TJ-5876); returns
    `problems`. Kept only where its documents say it (`_says_in_documents`)."""
    cmd = getattr(args, "cmd", None) or run_state.current_cmd
    if _says_in_documents(cmd):
        setattr(args, json_contract.SAID_ATTR, json_contract.said_of(cmd, books_state(problems)))
    return list(problems)


def relay_books(args: Any, doc: Any) -> None:
    """A command that builds its document on another command's (`tjs amt`
    and `tjs instalments` on `tjs estimate --json`, whose warning they
    relay): what that document says of the books (`books_state`, written
    by the check the other command made) is this command's word for its
    own documents too (kept on `args`, as `note_books` keeps it). Nothing
    when the document says none (a command called as a function, or one
    that reads no books)."""
    value = doc.get(json_contract.BOOKS_STATE_KEY) if isinstance(doc, dict) else None
    cmd = getattr(args, "cmd", None) or run_state.current_cmd
    if value is not None and _says_in_documents(cmd):
        setattr(args, json_contract.SAID_ATTR, json_contract.said_of(cmd, value))


def said_state(args: Any) -> Optional[Dict[str, Any]]:
    """What the command's check of the books found (lib/json_contract
    `said_by`), its value alone (`books_state`'s), for a file that records it
    (`tjs compare --save`'s snapshot); None when none was said."""
    said = json_contract.said_by(args)
    return said[1] if said is not None else None


def _say_run_state(root: Path, cfg: Dict[str, Any], probs: List[RunProblem]) -> None:
    """`probs`' warning on stderr, and the same list for the command's
    documents: one project's books, by the one renderer (`_say_problems`).
    Its headline alone (shown to a person) names books another taxjson
    built (TJ-5613), books an unconverged solver built (TJ-5615) and a filed
    year's changed inputs."""
    _say_problems([(root, cfg, list(probs))], True, ".")


def _filed_year_stale_hint(root: Path, cfg: Dict[str, Any],
                           probs: List[RunProblem], where: str = ".") -> str:
    """When the books' year is filed (filed/<year>.json) and one of
    `probs` (_run_state_problems) is that the inputs changed (its kind,
    `inputs-changed`): the
    sentence saying they may have moved the filed figures — in a
    multi-year project a shared input or ticker.map edited while
    working on a later year (lib/project_layout). Any other problem (a
    run that did not finish) gets no such sentence. `where`: the year's
    folder as the command line names it, from where it was typed ("."
    for that folder itself: "`tjs run` here"); the warning over several
    years names each (`_say_years_run_state`, backlog TJ-5852)."""
    year = settings_of(cfg).year
    if year is None or not (root / "filed" / f"{year}.json").is_file():
        return ""
    if not has_kind(probs, "inputs-changed"):
        return ""
    run = "`tjs run` here" if where == "." else f"`tjs -C {where} run`"
    return (f" {year} is filed (filed/{year}.json) and its inputs changed "
            f"since the last run: {run} recomputes the year "
            f"and says whether the filed figures moved (DRIFTED).")
