"""The checks cli/main makes before a command runs (`_before_command`) that
are the command's own, not its project's: a command another runs in this
process makes them again under its own name, where the project's are the
caller's, made of the same project (the estimate amt, instalments and
close-year build on: cli/estimate `_estimate_run`, TJ-5915; the harvest
`tjs watch --harvest` reads: cli/plan `_harvest_run`, TJ-5920, which makes
its BOOKS_STATE entry's check, `_banner_run_state`, alone: the other two
give the same answer for watch, whose dispatcher made them)."""
import argparse
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional

from taxjson.project.settings import settings_of
from taxjson.lib import project_layout as _PL
from taxjson.cli.books_state import (
    BOOKS_STATE, CASH_ALWAYS, CASH_CHECKED, CASH_LEDGER_V2, NONE, REFUSE, BooksState,
    no_input_refused,
)
from taxjson.cli.books_checks import (
    _books_to_judge, _refuse_books_older_than_inputs,
    _refuse_cash_older_than_inputs, _refuse_other_country_books, _say_run_state,
    _state_unchecked, _warn_run_state, note_books,
)
from taxjson.cli.common import _accounts_skipped_for_no_inputs
from taxjson.pipeline.config import _country, _no_project_message, load_config, load_settings
from taxjson.pipeline.messages import _die
from taxjson.pipeline.stages import _SKIPPED_ACCOUNTS_FILE


# The commands that read the books, stopped when the last run had no input
# (cli/books_state `no_input_refused`: every entry that is not NONE, but those
# whose `no_input` says why not, `tips`'s own "no account has any input yet"
# among them). It was a hand list (TJ-5664).
_NO_INPUT_REPORT_CMDS = no_input_refused()


def _refuse_no_input_books(args: argparse.Namespace) -> None:
    """Stop a report command when the last `tjs run` had no input at
    all (every configured account skipped for an empty folder, which
    still is, and no books in work/), naming the empty folders as the
    project reads them (../inputs/margin with shared exports): `sum`
    said "Run `tjs run` first" right after that run exited 0 with
    "nothing was computed" (backlog TJ-0155). The fix is the export, not
    another run, so the run is not named (option-boundary's contract,
    workflow audit 2026-10-22 item 12)."""
    if args.cmd not in _NO_INPUT_REPORT_CMDS:
        return
    flag = BOOKS_STATE[args.cmd].no_input_flag   # (without it, its usage error first)
    if flag and not getattr(args, flag, False):
        return
    root = Path(args.dir).resolve()
    cache = root / "work"
    if not _PL.has_config(root) \
            or not (cache / _SKIPPED_ACCOUNTS_FILE).is_file():
        return
    try:
        accounts = [str(n) for n, a in (load_config(root, missing_ok=True).get("accounts")
                                        or {}).items()
                    if isinstance(a, dict)]
        books = any(not p.name.startswith(".")
                    for pat in ("*_base.json", "*_gains.json",
                                "*_gains_wash.json")
                    for p in cache.glob(pat))
    except Exception:                                   # noqa: BLE001
        return
    if not accounts or books \
            or not set(accounts) <= _accounts_skipped_for_no_inputs(root):
        return
    _empty = [_PL.shown(_PL.inputs_dir(root) / n, root) for n in accounts]
    # (a folder of a positions report only builds no books either: TJ-6002;
    # one of a README only is empty, as the run says)
    _held = any(p.suffix.lower() == ".csv" and p.is_file() and not _PL.input_file_skipped(p)
                for n in accounts if (_PL.inputs_dir(root) / n).is_dir()
                for p in (_PL.inputs_dir(root) / n).iterdir())
    _die(f"the last run had no input: {', '.join(_empty[:3])}"
         + (f" +{len(_empty) - 3} more" if len(_empty) > 3 else "")
         + (f" {'holds' if len(_empty) == 1 else 'hold'} no activity export or .tt (a "
            f"positions report builds none)" if _held
            else f" {'is' if len(_empty) == 1 else 'are'} empty")
         + ", so it made no books",
         "Save each account's exports there (docs/brokers.md), or delete "
         "the [accounts.NAME] table of an account you do not have.")


def _enforce_command_country(args: argparse.Namespace,
                             years_root: FrozenSet[str] = frozenset()) -> None:
    """Refuse a command (or command:variant) the project's country does
    not own — lib/country.COMMAND_COUNTRY — before it runs, once, for
    every entry point (partition audit R3: t1135, option-boundary and
    form-export --form schedule3 ran in US projects and gave Canadian
    advice; 8949/txf in a Canada project failed only by accident).
    `years_root`: the commands that work on the folder holding the year
    folders (cli/main `_YEARS_ROOT_CMDS`), which read the newest year's
    country there."""
    from taxjson.lib.country import (command_country, command_country_problem,
                                     flag_country_problems, given_flags)
    cmd = getattr(args, "cmd", "") or ""
    variant = getattr(args, "form", None) if cmd == "form-export" else None
    flags = {f: v for f, v in given_flags(args).items()
             if v not in (None, False, "")}
    if command_country(cmd, variant) is None and not flags:
        return
    settings = load_settings(Path(args.dir).resolve(), missing_ok=True)
    if settings.empty and cmd in years_root:
        # The folder holding the year folders: the newest year's
        # country (a command that works on what the years share).
        _yrs = _PL.year_dirs(Path(args.dir).resolve())
        if _yrs:
            settings = load_settings(_yrs[-1][1], missing_ok=True)
    if settings.empty:
        if not _PL.has_config(Path(args.dir)) \
                and not _PL.year_dirs(Path(args.dir)):
            _die(*_no_project_message(Path(args.dir).resolve(), cmd))
        _die("no taxjson.toml here — this command needs a project "
             "(its country decides whether it applies).")
    country = _country(settings)
    msg = command_country_problem(cmd, country, variant)
    if msg:
        _die(msg)
    # `estimate --province XX` in a US project was silently ignored
    # (partition COMMANDS-10 / SPEC-09): FLAG_COUNTRY, like the config.
    problems = flag_country_problems(country, flags)
    if problems:
        _die("; ".join(problems))


def _refused_books_judged(args: argparse.Namespace) -> None:
    """A REFUSE entry's refusal (cli/books_checks
    `_refuse_books_older_than_inputs`, made by the dispatcher or by its
    `handler` after the command's own checks, which read the gains files)
    says a stale or replaced wash file itself (lib/checklist
    `gains_problems`): the gains-file resolver says nothing of it above that
    refusal (lib/report_model `books_judged`; `tjs sum`, `tjs form-export`,
    `tjs gains-cra` and `tjs t1135` printed its line first: TJ-6003). Not an
    entry that refuses through its cash events' check (CASH_ALWAYS), as the
    dispatcher reads it."""
    rule = BOOKS_STATE.get(getattr(args, "cmd", "") or "")
    if rule is None or rule.state != REFUSE or rule.cash == CASH_ALWAYS:
        return
    from taxjson.lib.report_model import books_judged
    books_judged(Path(args.dir).resolve() / "work")


def _banner_run_state(args: argparse.Namespace) -> None:
    """What the command's BOOKS_STATE entry asks of the dispatcher (cli/
    books_state): a refusal (REFUSE: the other country's books, then books
    older than the inputs, read to the project's year), the cash events'
    check where it reads them, then the run-state banner. Nothing outside
    a project or before any run (no taxjson.toml, no work/): no books to
    judge (an entry's `no_books` functions refuse there themselves), which
    a document the command still prints says as the check does of books
    with nothing to judge: no problem (`books_state`, TJ-5722). A
    project whose taxjson.toml cannot be read is not that: the check could
    not be made, which is said as its problem (cli/books_checks
    `_state_unchecked`; it returned in silence: TJ-5618)."""
    root = Path(args.dir).resolve()
    if not _books_to_judge(root):
        note_books(args, [])
        return
    try:
        cfg = load_config(root, missing_ok=True)
    except Exception as e:                              # noqa: BLE001
        unchecked = [_state_unchecked(e)]
        _say_run_state(root, {}, unchecked)
        note_books(args, unchecked)
        return
    rule = BOOKS_STATE.get(args.cmd, BooksState(NONE))
    if rule.state == REFUSE and rule.cash != CASH_ALWAYS:
        _refuse_other_country_books(root, cfg)     # (the more telling reason)
        try:
            year: Optional[int] = int(settings_of(cfg).year)
        except (TypeError, ValueError):
            year = None
        _refuse_books_older_than_inputs(root, cfg, read_upto=year)
    if _reads_cash_events(args, cfg):
        # Refused before the banner, whose "The figures below may..." would
        # head no figures (review of commit 6). Made once: the entry's
        # `no_books` functions read the mark (TJ-5664).
        _refuse_cash_older_than_inputs(root, cfg)
        setattr(args, CASH_CHECKED, True)
    note_books(args, _warn_run_state(root, cfg))


def _reads_cash_events(args: argparse.Namespace, cfg: Dict[str, Any]) -> bool:
    """Whether the command reads the parse's cash events (lib/cash_events
    `collect`), by its BOOKS_STATE entry's `cash`: always (`tjs cash`), or
    on the ledger v2 (`tjs fx-cash`)."""
    cash = BOOKS_STATE.get(args.cmd, BooksState(NONE)).cash
    if cash != CASH_LEDGER_V2:
        return cash == CASH_ALWAYS
    from taxjson.pipeline.run import _fx_cash_ledger_choice
    try:
        return _fx_cash_ledger_choice(settings_of(cfg),
                                      getattr(args, "ledger", None)) == "v2"
    except (SystemExit, ValueError, TypeError):
        return False        # (the command says what is wrong with the choice)
