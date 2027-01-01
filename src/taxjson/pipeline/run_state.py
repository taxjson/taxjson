"""What one process's commands share and rebind.

A module's `from x import y` copies a binding, so a value more than one module
reads and any of them rebinds has to be reached through this module:
`run_state.current_cmd`, never `from ...run_state import current_cmd`.

`RunState` is what one `tjs run` keeps in memory between its stages, and what a
command has already warned about. A command another one builds on, run in this
process, gets a copy (`nested_command`), so what it says does not count as said for
its caller, whose user may never see it (its stderr can be dropped), unless the
caller shows it (`relayed`, with the marks kept with that command's result).
"""
import contextlib
import copy
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from taxjson.lib import once

# The command currently executing (set by main's dispatch loop) so
# shared helpers' errors can say WHICH command in a chain failed.
current_cmd = ""
# --details on the command currently executing (docs/output-style.md,
# Essentials first): shared helpers print a warning's detail lines only
# then; the default view shows its headline.
current_details = False
# True while `main` is on the stack: `main` refuses a call then (a command
# another builds on is a function call, never a second `main`: TJ-5931).
in_main = False
# The project's taxjson.toml, set by the run: an implicit input of every
# needs_rebuild call.
config_path: Optional[Path] = None
# The newest file time in the package, read once per process.
package_fingerprint: Optional[str] = None
# The held work/.run.lock (a contextlib.ExitStack): `tjs run run` chains.
run_lock: Any = None


@dataclass
class RunState:
    """What the stages of one `tjs run` leave for each other in memory, and
    the warnings a command says once."""
    # Accounts whose per-file detection lines this run printed already (a
    # crypto account is staged twice: parse first, then books).
    detection_shown: Set[Any] = field(default_factory=set)
    # The broker parses this run made, by output: (what the parse read: its
    # command and the bytes of every file it reads; what it wrote: its outputs
    # as left on disk). An account read in the first pass (transfers / sends
    # between your accounts) is staged again for its books: the same command
    # over the same bytes is the same parse, so the books' pass takes it
    # instead of parsing (and printing its messages) a second time
    # (_reused_parse).
    parsed: Dict[Path, Tuple[Any, Any]] = field(default_factory=dict)
    # Run-console messages a stage shows once per run although the account is
    # staged twice (first pass, then books): their keys.
    shown: Set[Any] = field(default_factory=set)
    # The gains files of this run's passes WITH the sheltered context (the
    # blended passes, a crypto account's wash pass): their
    # `transfers_in_loss_windows` make the run's one transfer warning.
    loss_context_gains: List[Path] = field(default_factory=list)
    # The cross-listing joins this run computed: {work dir: (map path or None,
    # analysis)}, once per run (lib/cross_listings).
    cross_listings: Dict[Path, Tuple[Optional[Path], Dict[str, Any]]] = field(default_factory=dict)
    # The dated events the project's .tt files declare (lib/dated_events):
    # {work dir: Declarations}, read once per run, up front (cmd_run), and
    # settled against the broker's legs once (stage_dated_events).
    dated_events: Dict[Path, Any] = field(default_factory=dict)
    dated_settled: Set[Any] = field(default_factory=set)
    # {work dir: stages._InKindState}, computed once per run.
    in_kind: Dict[Path, Any] = field(default_factory=dict)
    # The accounts whose gains this run built or echoed, in run order: (name,
    # base book, gains book, taxable equity), for _report_short_positions.
    short_sources: List[Tuple[str, Path, Path, bool]] = field(default_factory=list)
    # The cost rows this run's blended pass flagged on a listing no dated
    # row shows held (stages._flag_undated_listings), as --strict names them.
    undated_rows: List[str] = field(default_factory=list)
    # The currency-suffix groups staged this run: {(work dir, account):
    # {broker: csvs}} (stage_listing_suffix; the first pass re-reads a group
    # whose listings changed once every account is parsed).
    listing_groups: Dict[Tuple[Path, str], Dict[str, List[Path]]] = field(default_factory=dict)
    # The run's console left a message's detail out (_run_concise): the closing
    # lines then name `tjs run --details`.
    details_hidden: bool = False
    # The continuation lines of a message _echo_captured left out are next.
    echo_skip: bool = False
    # The last message _echo_captured showed was an error (its continuation
    # lines are shown whole).
    echo_last_error: bool = False
    # taxjson.toml warnings said for `config_project`: a new run does not repeat
    # them, another project's file gets its own.
    config_warned: Set[str] = field(default_factory=set)
    # What needs_rebuild said was stale and from what: vouched for by
    # commit_records when the run completes (pipeline/freshness).
    pending_records: Dict[Path, Dict[str, Any]] = field(default_factory=dict)
    # What a stage asked of a file through a link (the file's path, or a
    # folder above it, a link: pipeline/freshness `_asked_through_link`):
    # {the path as declared, absolute: the sha256 of each version (None: no
    # file)}. A record names the file a path resolves to, so a link changed
    # and put back while the run read it would hide the version read
    # (pipeline/run `_versions_read`, TJ-6036).
    asked_through_links: Dict[str, Set[Optional[str]]] = field(default_factory=dict)
    # The outputs the stage table's executor ran (built or found fresh), each
    # with what names its instance (its row, account, broker group, .tt file
    # and blend tag: pipeline/stage_table `_ID`): kept by output, as two rows
    # share one (base and crypto_base, gains_all and gains_all_split), so the
    # sweep of the outputs no instance built takes none another row builds
    # now (pipeline/stage_table `sweep_vanished`, `commit_run`).
    stage_outputs: Dict[Path, Tuple[str, Optional[str], Optional[str], Optional[str],
                                    Optional[str]]] = field(default_factory=dict)
    # A full `tjs run` (no --account): what the last run built and this one
    # does not, it sweeps (pipeline/stage_table `sweep_vanished`, TJ-4265).
    full_run: bool = False
    # What was at the last run's list's place as this run began is no list a
    # run writes (pipeline/stage_table `list_rejected`): the run is no first
    # run, whatever its passes write there (`commit_run`, TJ-6185).
    list_rejected: bool = False
    # Why this run kept an earlier run's rates after its refresh failed
    # (pipeline/stages `_rates_build`): written in its list (pipeline/
    # stage_table `commit_run`, lib/report_model RATES_KEPT_FIELD, TJ-6184).
    rates_kept: Optional[str] = None
    # The rows of the books this run built dated after the last published
    # rate (pipeline/run `_say_rates_after_published`): written in its list
    # (lib/report_model RATES_LATE_FIELD, TJ-6213); None: none.
    rates_late: Optional[Dict[str, Any]] = None
    # The rows converted at a rate that stands in for a noon rate the run did
    # not have (pipeline/run `_say_rates_not_noon`): written in its list too
    # (lib/report_model RATES_NOT_NOON_FIELD, TJ-6525); None: none.
    rates_not_noon: Optional[Dict[str, Any]] = None
    # An older taxjson's files the first run that lists moved to work/kept/
    # (pipeline/stage_table `commit_run`, TJ-6194), each (where it was,
    # where it went or None, why it could not be moved or None): the run
    # says them.
    older_files: List[Tuple[str, Optional[str], Optional[str]]] = field(default_factory=list)
    # The work/ this run keeps files of yours in from being written over
    # (pipeline/stage_table `begin_keeping`; None: no run began), and the files
    # moved to work/kept/, each (where it was, where it went, why) until the
    # run says them (pipeline/run `_say_kept_yours`, TJ-6240).
    keeps_in: Optional[Path] = None
    kept_yours: List[Tuple[str, str, str]] = field(default_factory=list)
    # taxjson.toml names T5 box 18 capital-gains dividends
    # ([[capital_gains_dividends]]): the run splits them once every
    # account's books are built (the stage table's box18 row), and the
    # summaries that read the split are rendered after it
    # (run._run_box18, TJ-5651).
    box18: bool = False
    # The accounts whose wash-adjusted gains this run built or kept as
    # current (stages._wash_preferred_gains reads it).
    wash_current: Set[str] = field(default_factory=set)
    # One content hash per (path, size, mtime_ns, inode) this run read
    # (pipeline/freshness._file_hash).
    hash_cache: Dict[Tuple[str, int, int, int], str] = field(default_factory=dict)
    config_project: Optional[Path] = None
    # A lone positional that names a period and an account (_warn_period_or_account).
    ambiguous_warned: Set[str] = field(default_factory=set)
    # Base books already named as missing (warned_missing_base_once).
    missing_base_warned: Set[Any] = field(default_factory=set)
    # The full-history gains this command built (cli/common `_gains_all_file`,
    # `_gains_all_blend`), by absolute path: a view builds them every time it
    # runs, and a later read in the same command (another account of the
    # blend, the grant expiries, a pool's covers) takes the one it built. Its
    # own build, not a record's word: emptied as each command starts
    # (`begin_command`), and by `begin_run`.
    views_built: Set[str] = field(default_factory=set)
    # What each of those builds checked for the loss rule (pipeline/basis_label
    # `build_check`), by resolved path: the command's label reads its own
    # build's word here, the file's record only for a file it did not build (a
    # record that could not be written keeps an earlier build's word for the
    # same bytes: TJ-5473, the second verify's N1). Emptied with `views_built`.
    view_checks: Dict[str, str] = field(default_factory=dict)
    # The broker parses and corporate-action reads this run staged, by
    # (work dir, account): their outputs, which `spellings_checked`
    # reads together (lib/symbol_case, backlog TJ-4606).
    broker_sources: Dict[Tuple[Path, str], List[Path]] = field(default_factory=dict)


# The run's state. Read it as `run_state.current.x` every time: `begin_run`
# replaces the object.
current = RunState()


@dataclass
class NestedMarks:
    """What a nested command said once (`nested_command`'s, filled when it
    returns): its run state, whose sets hold its marks, and lib/once's
    (`once.nested`). Kept with its result (pipeline/dispatch `Captured`
    `said`, cli/estimate `EstimateRun` `said`) for `relayed` when its caller
    shows what it said: close-year's estimate, relayed after the ledger ran,
    adopted the ledger's marks, never shown, and not its own (TJ-5950)."""
    state: Optional[RunState] = None
    once: List[Set[Any]] = field(default_factory=list)


def begin_run(*, full: bool = False) -> None:
    """The state of a new `tjs run` (`full`: no --account): empty, and `lib`'s
    warnings said again, but for what taxjson.toml's warnings have said (that
    file has not changed)."""
    global current
    once.forget_all()
    current = RunState(config_warned=current.config_warned,
                       config_project=current.config_project, full_run=full)


def begin_command() -> None:
    """A command starts (each of a chain, `tjs stats all -- winners all`):
    what an earlier one built for its own reads serves it no more
    (`views_built`)."""
    current.views_built.clear()
    current.view_checks.clear()


def config_warnings_for(root: Path) -> None:
    """The command about to run reads this project: `tjs -C a sum -- -C b sum`
    says b's taxjson.toml warnings even when a's have the same words."""
    root = Path(root).resolve()
    if current.config_project not in (None, root):
        current.config_warned = set()
    current.config_project = root


@contextlib.contextmanager
def nested_command() -> Iterator[NestedMarks]:
    """For a command another one builds on, run in this process (cli/
    carry_ledger `_ledger_run`, cli/estimate `_estimate_run`, cli/plan
    `_harvest_run`): it starts knowing what its caller said, so it doesn't
    repeat that into a stderr its caller may show, and what it says is
    forgotten when it returns, kept in the marks this yields (filled then)
    for `relayed`."""
    global current
    outer = current
    current = RunState(**{f.name: copy.copy(getattr(outer, f.name))
                          for f in fields(RunState)})
    marks = NestedMarks()
    try:
        with once.nested() as said:
            marks.once = said
            yield marks
    finally:
        marks.state = current
        current = outer


def relayed(marks: Optional[NestedMarks]) -> None:
    """The caller showed a nested command's stderr to the person: what it
    said (`marks`, its `nested_command`'s) is said, so a later command in the
    chain doesn't say it again. None: nothing is adopted."""
    if marks is None:
        return
    if marks.state is not None:
        for f in fields(RunState):
            mine = getattr(current, f.name)
            if isinstance(mine, set):
                mine.update(getattr(marks.state, f.name))
    once.adopt(marks.once)
