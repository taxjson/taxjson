"""The stages a run builds, as a table (PLAN step 12; the design's section 2).

One row per output a `needs_rebuild` ask decides (pipeline/freshness): the
stage's name, what it is built per (PER: the project, an account, a broker
group of an account, a .tt file, a blend of accounts), its output, its inputs
as typed references, when it runs and the grounds of its own it rebuilds on.

`execute` runs every row, of a table its steps are bound to (`bound`: the
module whose code they are binds them, as this one cannot import it; the run's
stages, run.py's sheltered merge and cli/common.py's on-demand builders each
bind their own): for each instance `when` admits, `prepare` (the stamps the
ask reads, written first), the ask over the inputs the row declares, `build`,
and `every_run` (the .diag echoes and --strict gates a stage holds on every
run). Every instance is built every time (`tjs run` always rebuilds
everything, and a view its full-history gains: the owner's decisions of
2026-11-17, "i don't want to take any chance of stale data", PLAN step 12);
the ask records what each is built from, which the sweep reads (`_vouched`).
One kind of row may `reuse` a build its record says is fresh: one whose
output is data `fetched` from outside, not derived from the books (the
rates, refetched when stale or on the row's own `grounds`, vouched for as the
ask would, `mark_built`). `execute` refuses `reuse` for any other row, and
tests/test_stage_table.py's `test_only_a_fetched_row_reuses_its_record`
holds every call. It is the only `needs_rebuild` ask: the inputs a record
holds are the row's. A command that builds a view of its own vouches for
each build at once (`at_once`); a run's are vouched for when it completes. A
path the row declares that is a folder stops the command in one line
(TJ-4180).

Two rows may share an output (base and crypto_base: an account is one kind or
the other; gains_all and gains_all_split: an account the run blended with
others is split from their full history, `_gains_all_file`). What a run built
is kept by output (run_state's `stage_outputs`), so a sweep of the outputs no
row built (step 7) never takes one another row now builds. A row whose `when`
reads what another row's every_run found (the native books: the raw row's
`raw_mixed`) names that row in `after`; `execute` refuses it unless that row
ran first on the same context. On a full run, `execute` refuses a row that
would read an output of another row this run has not built, an earlier
run's file (`_refuse_unbuilt`, TJ-5619).

The references (`resolve`):

- File(path): one file, a template over the instance ({work} the work
  folder, {root} the project, {a} the account, {b} the broker group, {tag}
  the blend, {mh} the folder --incomplete-history names) or a fact of the
  run (`@ticker_map`: the map the stage is given); declared present or absent
  (an absent file records None), unless `keep` says otherwise.
- Out(row): the output of another row, or of a stamp the run writes before
  the stage asks (STAMPS: a work/ file holding what a stage takes from files
  it does not name whole, rewritten only when that changes). An Out of a
  narrower row is every one of its instances: each broker group's parse for
  an account, each .tt file's, each member account's book for a blend.
- Tree(select): a set of files the run selects, each its own input: a glob
  (`glob:` and a template, sorted), or one of the run's selections (TREES:
  a broker group's exports, the account's .tt files, the filed-year locks).

A ref's `when` is asked of each instance it expands to; `keep` is what
declares a file: ANY (present or absent), FILE (only a file), NONEMPTY (only
a file with bytes in it), NOT_DIR (anything but a folder). A folder declared
is refused, as an ask refuses one (freshness.FolderInputError).

A row with no steps bound is built at its own call site.

A finding a stage writes beside the table's outputs, from them, is no row's
output: work/split_readings.state (pipeline/stages `_write_split_readings`,
TJ-6145) is recorded with freshness `mark_built`, and a full run removes it
before any stage runs (pipeline/run `_run_folders`), so none outlives the pass
that wrote it and no sweep needs to know it.
"""
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import (
    Any, Callable, Dict, FrozenSet, List, Mapping, NamedTuple, Optional,
    Sequence, Tuple, Union,
)

from taxjson.lib.pipeline import tt_json_path
from taxjson.lib.safe_write import keep_yours, move_file, write_changed
from taxjson.lib.project_layout import _GAINS_ALL_SUFFIX
from taxjson.pipeline.config import CORP_ACTION_BROKERS, RATE_READING_BROKERS
from taxjson.lib import project_layout as _PL
from taxjson.pipeline import run_state
from taxjson.lib import records as _R
from taxjson.pipeline.dispatch import _use_subprocess
from taxjson.pipeline.freshness import (
    PENDING, FolderInputError, commit_records, mark_built, needs_rebuild,
    record_now, record_written, timeline_beside, unmark,
)
from taxjson.pipeline.inputs import (
    _account_sidecars, _country_has_corp_rules, _is_generic_group,
    _LOOKALIKE_RENAME_BROKERS, _lock_files,
)
from taxjson.pipeline.messages import _die_input
from taxjson.parsers.registry import SPECS as _PARSERS

# A folder each process notes the rows it executed in (a file per row and
# process, <row>.<pid>.log, holding the row's name): the test that the books
# reach every row (tests/test_freshness_edges).
REACHED_LOG_ENV = "TAXJSON_STAGE_REACHED_LOG"

# What a row is built per.
PROJECT, ACCOUNT, BROKER, TT, BLEND = "project", "account", "broker", "tt", "blend"
PER = (PROJECT, ACCOUNT, BROKER, TT, BLEND)
# What declares a file (a ref's `keep`).
ANY, FILE, NONEMPTY, NOT_DIR = "any", "file", "nonempty", "not-dir"


# ---------------------------------------------------------------- the instance

@dataclass
class StageCtx:
    """What a row's inputs resolve against: the run's facts when the stage
    asks. An account's stages share one (stage_account), filled in as they
    run: the effective map from the cross listings on, the .tt files from the
    crypto sends on, the elections manifest from the corporate actions on.
    `own`: what the steps bound to the rows read beyond these (their
    module's record of the account's run)."""
    work: Path
    settings: Any = None
    account: str = ""
    crypto: bool = False
    taxable: bool = True
    transfers: bool = False
    # broker group -> its exports, in the folder's order
    grouped: Mapping[str, Sequence[Path]] = field(default_factory=dict)
    # a generic export -> its mapping choice (inputs._mapping_choice)
    choices: Mapping[Path, Any] = field(default_factory=dict)
    tt_files: Sequence[Path] = ()
    # (account, .tt file) of the project's other taxable accounts: a share
    # exchange may be booked by hand there (TJ-6644)
    pooled_tts: Sequence[Tuple[str, Path]] = ()
    ticker_map: Optional[Path] = None
    overrides: Optional[Path] = None        # securities.map
    manifest: Optional[Path] = None         # the elections manifest
    mh: Optional[Path] = None               # what --incomplete-history names
    dists: bool = False                     # [[distributions]] apply
    # the other taxable accounts whose merged books the base row sizes the
    # [[distributions]] with (`beside`)
    peers: Sequence[str] = ()
    siblings: Sequence[str] = ()            # longer account names' prefixes
    # a blend's (or the sheltered merge's) accounts, and which are crypto
    members: Sequence[str] = ()
    crypto_members: FrozenSet[str] = frozenset()
    tag: str = ""
    # the registered books a blend's, a wash pass's or a full-history run reads
    sheltered: Optional[Path] = None
    root_dir: Optional[Path] = None         # the project, when not work/'s parent
    # the rates: their source currencies, the window the inputs need and
    # the one the file was built from (stages.RATES_START_STAMP), and the
    # last day the books need a rate for (lib/rates_window `need_end`)
    currencies: Sequence[str] = ()
    window: Optional[str] = None
    built_from: Optional[str] = None
    rates_need: Optional[str] = None
    # the native books pool mixed currencies (the raw row's every_run): their
    # gains and base are not built
    raw_mixed: bool = False
    own: Any = None
    # the rows `execute` ran on this context, in order (a row's `after`)
    ran: List[str] = field(default_factory=list)

    @property
    def root(self) -> Path:
        return self.root_dir if self.root_dir is not None else self.work.parent


@dataclass(frozen=True)
class Inst:
    """One instance of a row: the row, the run's facts, and which broker
    group, .tt file or member account it is."""
    row: str
    ctx: StageCtx
    broker: Optional[str] = None
    tt: Optional[Path] = None
    member: Optional[str] = None

    @property
    def account(self) -> str:
        return self.member if self.member is not None else self.ctx.account

    @property
    def crypto(self) -> bool:
        if self.member is not None:
            return self.member in self.ctx.crypto_members
        return self.ctx.crypto

    def fields(self) -> Dict[str, str]:
        c = self.ctx
        return {"work": str(c.work), "root": str(c.root), "a": self.account,
                "b": self.broker or "", "tag": c.tag,
                "mh": str(c.mh) if c.mh is not None else ""}



# ---------------------------------------------------------------- references

Pred = Callable[[Inst], bool]
PathSpec = Union[str, Callable[[Inst], Optional[Path]]]


def always(_i: Inst) -> bool:
    return True


def never(_i: Inst) -> bool:
    return False


def both(a: Pred, b: Pred) -> Pred:
    if b is always:
        return a
    return lambda i: a(i) and b(i)


@dataclass(frozen=True)
class File:
    path: PathSpec
    when: Pred = always
    keep: str = ANY


@dataclass(frozen=True)
class Out:
    row: str
    when: Pred = always
    keep: str = ANY


@dataclass(frozen=True)
class Tree:
    select: str
    when: Pred = always
    keep: str = ANY


Ref = Union[File, Out, Tree]


class Ready(NamedTuple):
    """What a row's build and every_run are given beside the instance: the
    inputs its ask declared, and what its prepare returned."""
    inputs: List[Path]
    prep: Any


Step = Callable[[Inst, Ready], Any]


@dataclass(frozen=True)
class Stage:
    """A row of the table (the module docstring)."""
    name: str
    per: str
    out: PathSpec
    inputs: Tuple[Ref, ...]
    build: Optional[Step] = None
    when: Pred = always
    # the output is data fetched from outside the project (the rates), not
    # derived from the books: the one kind of row `execute` may `reuse`
    fetched: bool = False
    # a ground of the stage's own, asked when a reused record says fresh
    # (rates that end early)
    grounds: Pred = never
    every_run: Optional[Step] = None
    # a BROKER row's order over the account's groups (a sort key)
    order: Optional[Callable[[str], Any]] = None
    # the stamps the ask reads, written before it (returns the build's prep)
    prepare: Optional[Callable[[Inst], Any]] = None
    # the rows whose every_run `when` reads, run first on the same context
    after: Tuple[str, ...] = ()


def _path(spec: PathSpec, i: Inst) -> Optional[Path]:
    if callable(spec):
        return spec(i)
    if spec.startswith("@"):
        v = i.tt if spec == "@tt" else getattr(i.ctx, spec[1:])
        return Path(v) if v else None
    return Path(spec.format(**i.fields()))


def _kept(p: Path, keep: str) -> bool:
    if keep == FILE:
        return p.is_file()
    if keep == NONEMPTY:
        return p.is_file() and p.stat().st_size > 0
    if keep == NOT_DIR:
        return not p.is_dir()
    return True


def output(i: Inst) -> Path:
    """The output of instance `i` (a row's, or a stamp's)."""
    spec = TABLE[i.row].out if i.row in TABLE else STAMPS[i.row][1]
    p = _path(spec, i)
    assert p is not None, i.row
    return p


def instances(row: str, i: Inst) -> List[Inst]:
    """The instances of `row` that instance `i` reads: each broker group of
    its account for a BROKER row, each .tt file for a TT row, each member
    account for an ACCOUNT row read by a blend (one that is not a member's
    own), else the one `i` names."""
    st = TABLE.get(row)
    per = st.per if st is not None else STAMPS[row][0]
    c = i.ctx
    if per == BROKER and i.broker is None:
        brokers = list(c.grouped)
        if st is not None and st.order is not None:
            brokers.sort(key=st.order)
        return [Inst(row, c, broker=b) for b in brokers]
    if per == TT and i.tt is None:
        return [Inst(row, c, tt=t) for t in c.tt_files]
    if per == ACCOUNT and i.member is None and c.members:
        return [Inst(row, c, member=m) for m in c.members]
    return [Inst(row, c, broker=i.broker, tt=i.tt, member=i.member)]


def _tree(select: str, i: Inst) -> List[Path]:
    if select.startswith("glob:"):
        p = Path(select[len("glob:"):].format(**i.fields()))
        return sorted(p.parent.glob(p.name))
    return list(TREES[select](i))


def resolve(refs: Sequence[Ref], i: Inst) -> List[Path]:
    """The paths `refs` declare for instance `i`, in order."""
    out: List[Path] = []
    for r in refs:
        if isinstance(r, Out):
            paths = [output(j) for j in instances(r.row, i) if r.when(j)]
        elif isinstance(r, Tree):
            paths = _tree(r.select, i) if r.when(i) else []
        else:
            p = _path(r.path, i) if r.when(i) else None
            paths = [p] if p is not None else []
        out += [p for p in paths if _kept(p, r.keep)]
    return out


def member_books(i: Inst) -> List[Path]:
    """The books BOOK declares for `i`'s members, in the members' order:
    what a merge of them reads (taxjson-merge keeps its books' order).
    `resolve(BOOK, i)` holds the same paths, but each ref's in turn, the
    equity books before the crypto ones: a sheltered merge of both kinds
    would reorder (a blend is of one kind: the same list)."""
    return [p for m in i.ctx.members for p in resolve(BOOK, replace(i, member=m))]


# ---------------------------------------------------------------- the executor

def _reached(row: str) -> None:
    """Note that this process executed `row` (REACHED_LOG_ENV)."""
    folder = os.environ.get(REACHED_LOG_ENV)
    if folder:
        mark = Path(folder) / f"{row}.{os.getpid()}.log"
        if not mark.exists():
            from taxjson.lib.safe_write import write_atomic
            write_atomic(mark, row + "\n")


def _refuse_folder(e: FolderInputError, root: Path) -> None:
    """A path a row declares is a folder (freshness.FolderInputError): one
    `tjs <command>: error:` line naming it, exit 2, not a traceback, for every
    command that reaches the executor (TJ-4133, TJ-4180). Nothing was vouched
    for: a run's records are written when it completes, a view's as each
    build ends."""
    _die_input(f"{_PL.shown(e.path, root)} is a folder where a file was "
               f"expected — rename or remove it, then run again")


def _refuse_unbuilt(st: Stage, i: Inst) -> None:
    """On a full run, a row reads only what this run built (TJ-5619): each
    `Out` of another row `st` declares for `i` whose file is there must be
    an output the executor ran in this run (run_state's `stage_outputs`),
    or the build would read an earlier run's bytes (a stage moved before
    its producer, a producer whose `when` is false now: a run does not
    empty work/, and its sweep runs after the reads). LookupError naming
    both rows. A file that is not there is read as absent, as declared.

    A stamp (STAMPS) is no row's output: the run writes it itself before
    a stage reads it (stage_account's source stamps, each other in the
    prepare of a row that reads it), so it is not asked here. No row is
    excepted, and none needs to be: a crypto account's first pass and its
    books pass both run the parse in this run (the second takes the
    first's bytes: run_state `parsed`), a merge across accounts (the
    sheltered books, a blend) reads books their own contexts built in this
    run, and the empty rates file of a project with no source currency is
    the rates row's too (stages.stage_currency_rates). A view's build
    (`at_once`) is outside a run: it reads the last full run's books."""
    built: Optional[FrozenSet[str]] = None
    for r in st.inputs:
        if not isinstance(r, Out) or r.row not in TABLE:
            continue
        for j in instances(r.row, i):
            p = output(j)
            if not r.when(j) or not os.path.lexists(p):
                continue
            if built is None:
                built = frozenset(os.path.abspath(q) for q in run_state.current.stage_outputs)
            if os.path.abspath(p) in built:
                continue
            raise LookupError(
                f"the stage table's {st.name} row reads {_PL.shown(p, i.ctx.root)}, "
                f"the {r.row} row's output, which this run has not built (an "
                f"earlier run's file): run {r.row} first, or remove its file when "
                f"it does not run")


class Steps(NamedTuple):
    """What builds a row: its build, the stamps it writes before the ask
    (`prepare`, whose return is the build's `Ready.prep`), and its every-run
    hook."""
    build: Step
    prepare: Optional[Callable[[Inst], Any]] = None
    every_run: Optional[Step] = None


def bound(steps: Mapping[str, Steps]) -> Dict[str, Stage]:
    """The table with `steps` bound to their rows: the module whose code
    they are keeps it (this one cannot import that module)."""
    unknown = sorted(set(steps) - set(TABLE))
    if unknown:
        raise KeyError(f"no row of the stage table: {', '.join(unknown)}")
    return {name: (replace(st, build=steps[name].build, prepare=steps[name].prepare,
                           every_run=steps[name].every_run)
                   if name in steps else st)
            for name, st in TABLE.items()}


def execute(table: Mapping[str, Stage], ctx: StageCtx, *rows: str,
            reuse: bool = False, at_once: bool = False) -> List[Inst]:
    """Run `rows` of `table` (`bound`), in order, for `ctx` (the design's
    section 4): each instance `when` admits is prepared, asked over the
    inputs its row declares, built, and given its every_run. `reuse`, for a
    `fetched` row only (the rates; a derived row is refused, LookupError):
    built only when the record says stale or on its row's grounds; a build
    on a ground is vouched for before it runs, as a stale ask is, and one
    that returns False kept nothing to vouch for. Every other build is made
    every time: no derived figure comes from a record's word.
    `at_once`: each build is vouched for as it ends (`record_now`: a command
    that builds a view of its own, outside a run); else the run's
    `commit_records` vouches for it when the run completes, and its bytes
    are noted as the run's as it ends (`record_written`: a run that stops
    later still wrote them, TJ-5273); a build that kept the file it found
    (`unmark`ed it) is neither (TJ-6188). Each output run
    is kept in run_state's `stage_outputs`, with what names its instance
    (what work/.deps/run.json lists: `commit_run`). On a full run, an
    instance whose row reads another row's output this run has not built
    is refused before it prepares (`_refuse_unbuilt`, LookupError). Returns
    the instances run, in order."""
    ran: List[Inst] = []
    for row in rows:
        st = table[row]
        if st.build is None:
            raise LookupError(f"the stage table's {row} row has no build bound")
        if reuse and not st.fetched:
            raise LookupError(f"the stage table's {row} row is derived: it is "
                              f"built every time, never reused on its record")
        before = [r for r in st.after if r not in ctx.ran]
        if before:
            raise LookupError(f"the stage table's {row} row reads what "
                              f"{', '.join(before)} found: run it first")
        for i in instances(row, Inst(row, ctx)):
            if not st.when(i):
                continue
            if run_state.current.full_run and not at_once:
                _refuse_unbuilt(st, i)
            prep = st.prepare(i) if st.prepare is not None else None
            out = output(i)
            try:
                ready = Ready(resolve(st.inputs, i), prep)
                stale = needs_rebuild(out, *ready.inputs, force=not reuse)
            except FolderInputError as e:
                _refuse_folder(e, ctx.root)
                raise                       # not reached: _die_input exits
            built = stale
            if stale:
                if _use_subprocess():       # (a tool there asks nobody: TJ-6240)
                    for p in companions(row, out):
                        keep_yours(p)
                st.build(i, ready)
            elif st.grounds(i):
                mark_built(out, *ready.inputs)
                built = st.build(i, ready) is not False
                if not built:
                    unmark(out)
            # A build that kept the file it found (unmarked it: a refresh of
            # the rates that failed) wrote no bytes of this run's: its record
            # stays as it was, no note (TJ-6188).
            built = built and out in run_state.current.pending_records
            if built and at_once:
                record_now(out)
            elif built:
                record_written(out)
            run_state.current.stage_outputs[out] = (
                row, i.account or None, i.broker,
                i.tt.name if i.tt is not None else None, i.ctx.tag or None)
            if st.every_run is not None:
                st.every_run(i, ready)
            _reached(row)
            ran.append(i)
        ctx.ran.append(row)
    return ran


# ---------------------------------------------------------------- the last run

# The rows a full run asks after its sweep of what vanished (`sweep_vanished`
# before the cross-account reports): the project's reports and the radars.
LATE_ROWS = ("ccd", "leaps", "radar", "radar_combined", "crosslistings", "fees")
# The rows a view builds on demand (cli/common: no run lists them): a removed
# account's go with its books.
VIEW_ROWS = ("gains_all", "gains_all_split")
# What names an instance in work/.deps/run.json: its row, and the account,
# broker group, .tt file and blend tag it is for. The sweep takes the files
# from the table by these (`derived`), never a name the list holds.
_ID = _R.RUN_ID
# The export groups an account's BROKER rows run per: a parser's id, or a
# generic mapping's own (`generic-<name>`: pipeline/inputs).
_GROUPS = frozenset(s.id for s in _PARSERS)
# What the sweep never removes, whatever a listed name derives: the elections
# (pipeline/stages: a shared-inputs project still reads the legacy manifest in
# work/, and neither can be built again).
_NEVER_SWEPT = ("_manifest.json", "_pending_elections.json")
# Where the sweep may remove a file, relative to the project: work/,
# reports/ and the records' folders (lib/records).
_SWEPT_DIRS = (("work",), (_R.REPORTS_DIR,), ("work", _R.DEPS_DIR),
               ("work", _R.DEPS_DIR, _R.REPORTS_DIR))


def companions(row: str, out: Path) -> List[Path]:
    """The files a row's build writes beside its output, which go with it
    when its instance is gone: the stage's captured stderr (`.diag`), a
    gains run's traces and cost timeline, a radar's sidecar, a parse's
    transfer evidence, cash events and split evidence (TJ-5947), an
    equity merge's split findings (TJ-5947), a holdings handoff's last
    copy (the diff it shows)."""
    out = Path(out)
    also = [out.with_name(out.name + ".diag")]
    if out.suffix == ".json":
        also += [timeline_beside(out), out.with_suffix(".traces")]
    if row in ("radar", "radar_combined"):
        also.append(out.with_suffix(".json"))
    if row == "parse":
        from taxjson.lib.cash_events import sidecar_path
        from taxjson.lib.listing_evidence import SIDECAR_SUFFIX
        also += [out.with_name(out.stem + "_transfers.json"), sidecar_path(out),
                 out.with_name(out.stem + SIDECAR_SUFFIX)]
    if row in ("holdings", "crypto_holdings"):
        also.append(out.parent.parent / "work" / out.name.replace(
            "_holdings.toml", "_holdings_prev.toml"))
    acct = (out.name[1:-len("_merged.json")] if row == "merged" and out.name.startswith(".")
            and out.name.endswith("_merged.json") else out.name[:-len("_base.json")]
            if row == "base" and out.name.endswith("_base.json") else "")
    if acct:
        # (the merge's second reading of Questrade split rows, beside the
        # account's books whichever row merges: work/<a>_split_findings.state)
        from taxjson.lib.questrade_split_readings import findings_path
        also.append(findings_path(out.parent, acct))
    return also


# `v` (an account, a broker group, a .tt file, a tag) can be one part of a
# file name (lib/records: the filing checks read the list by it too, TJ-6185).
_name_part = _R.name_part


def _group(b: str) -> bool:
    """`b` an export group a BROKER row runs per (TJ-4273)."""
    return b in _GROUPS or (b.startswith("generic-") and _name_part(b[len("generic-"):]))


def derived(work: Path, ident: Mapping[str, Any]) -> Optional[Path]:
    """The output the table's row writes today for the account, broker
    group, .tt file or blend tag `ident` names (a run.json instance, or a
    stamp's): None for a row the table does not have, a name that is not one
    part of a file name, a broker that is no export group, one the row's
    kind needs and `ident` lacks, or an elections file (`_NEVER_SWEPT`)."""
    row = ident.get("row")
    if not isinstance(row, str) or (row not in TABLE and row not in STAMPS):
        return None
    v = {k: ident.get(k) for k in _ID[1:]}
    if any(x is not None and not _name_part(x) for x in v.values()):
        return None
    if v["broker"] is not None and not _group(v["broker"]):
        return None
    per = TABLE[row].per if row in TABLE else STAMPS[row][0]
    need = {ACCOUNT: ("account",), BROKER: ("account", "broker"),
            TT: ("account", "tt"), BLEND: ("tag",)}.get(per, ())
    if any(not v[k] for k in need):
        return None
    work = Path(os.path.abspath(work))
    ctx = StageCtx(work=work, account=v["account"] or "", tag=v["tag"] or "",
                   root_dir=work.parent)
    try:
        p = _path(TABLE[row].out if row in TABLE else STAMPS[row][1],
                  Inst(row, ctx, broker=v["broker"],
                       tt=Path(v["tt"]) if v["tt"] else None))
    except (AssertionError, KeyError, IndexError, TypeError, ValueError):
        return None
    if p is None or str(p).endswith(_NEVER_SWEPT):
        return None
    return Path(os.path.abspath(p))


def _sweepable(root: Path, p: Path) -> bool:
    """`p` a file the sweep may remove: in the project's work/ or reports/
    (or the records' folders), no link on the way from the project folder
    (each part's lstat: a folder link inside work/ leads out of it) but
    work/ itself, when it is a link to a folder in the project, the run's
    work/, which it writes through (`_linked_work`: TJ-5071), and a file
    or a link itself (the link alone goes)."""
    try:
        rel = Path(os.path.abspath(p)).relative_to(root)
    except ValueError:
        return False
    if rel.parts[:-1] not in _SWEPT_DIRS:
        return False
    try:
        cur = root
        for i, part in enumerate(rel.parts[:-1]):
            cur = cur / part
            if not stat.S_ISDIR(os.lstat(cur).st_mode) and not (
                    i == 0 and part == "work" and _linked_work(root)):
                return False
        mode = os.lstat(p).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def _is_record_place(root: Path, p: Path) -> bool:
    """`p` is in the records' folders (work/.deps/, its reports/): a record,
    which has no record of its own."""
    try:
        rel = Path(os.path.abspath(p)).relative_to(root)
    except ValueError:
        return False
    return rel.parts[:-1] in _SWEPT_DIRS[2:]


def _linked_work(root: Path) -> bool:
    """Whether the project's work/ is a link to a folder in the project
    (`.w`, say: every command refuses one leading out of it), resolved
    once: the sweeps treat that folder as work/."""
    work = Path(root) / "work"
    try:
        if not os.path.islink(work):
            return False
        real, top = Path(os.path.realpath(work)), Path(os.path.realpath(root))
        return real != top and real.is_relative_to(top) and real.is_dir()
    except (OSError, ValueError):
        return False


def _vouched(p: Path) -> Optional[bool]:
    """Whether taxjson wrote `p` as it is now (TJ-4274): True when its record
    (lib/records, format 2: written for an output a run built) holds the hash
    of its bytes, as the output of a run that completed (`out`) or as what a
    run's stage wrote before that run stopped (`pending`:
    freshness.record_written, TJ-5273); False when it holds others (edited
    since: a link's target is read, if a file); None when there is no such
    record or no hash in it (not taxjson's)."""
    rec = _R.read_record(p)
    hashes = [h for h in (rec.get("out"), rec.get(PENDING)) if isinstance(h, str)] \
        if rec is not None else []
    if not hashes:
        return None
    try:
        if not stat.S_ISREG(os.stat(p).st_mode):
            return False
    except OSError:
        return False
    return _R.sha256_file(p) in hashes


def vouched_for(p: Path) -> bool:
    """Whether taxjson wrote `p` as it is now (`_vouched`): what a step that
    removes a file of the run's by its name asks first, so that one it cannot
    tie to a run stays (pipeline/run `_run_taxable`'s stale wash file, TJ-6185)."""
    return _vouched(p) is True


def radar_gains(found: Dict[str, Path], work: Path, name: str) -> Optional[Path]:
    """The gains of account `name` the wash radar's engine pools: the one
    `found` (lib/report_model `resolve_gains_files`) names, as the run reads
    it (lib/report_model `vouched_gains`: for a wash file no record shows
    taxjson wrote, the plain gains), so such a file never reaches the radar
    (it failed on one and stopped the run); the filing commands refuse it,
    naming it (TJ-6185)."""
    from taxjson.lib.report_model import vouched_gains
    return vouched_gains(Path(work), name, found.get(name))


# Where the stale-parse cleanup moves what it cannot vouch for (work/kept/:
# no reader of work/<account>_*.json sees it there, and no sweep goes in).
KEPT_DIR = "kept"
# Why a file is moved there (`stale_parse_fates`), and what is left alone.
OTHER_BYTES = "its bytes are not the ones taxjson's record of it holds"
NO_RECORD = "taxjson has no record of writing it"
LEFT = "left"


def _has_records(work: Path) -> bool:
    """Whether work/ holds records (work/.deps/: an output's, or the last
    run's list, run.json). A record that holds nothing but a run's note of
    the bytes it wrote (`pending`: freshness.record_written, this run's or a
    stopped one's) is none: an older taxjson's work/ stays one while the run
    writes its notes (TJ-5273)."""
    try:
        for rp in (Path(work) / _R.DEPS_DIR).glob("*.json"):
            try:
                doc = json.loads(rp.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                return True
            if not (isinstance(doc, dict) and set(doc) <= {"format", PENDING}):
                return True
    except OSError:
        return False
    return False


def stale_parse_fates(work: Path, account: str,
                      stale: Sequence[Path]) -> Dict[Path, Optional[str]]:
    """What an account's stale-parse cleanup (pipeline/stages
    `_sweep_stale_parses`) does with each of `stale`, the
    work/<account>_<x>.json no export group, .tt file or corp file of the
    account names now (by absolute path). taxjson never deletes or reads a
    file it did not write (TJ-5071, TJ-4275): None, it goes, only when it
    can vouch for it (a parse a run wrote, that run completed or not:
    `_vouched`, TJ-5273); otherwise why it is moved aside (`move_aside`):
    OTHER_BYTES (its record holds other bytes: edited since) or NO_RECORD;
    LEFT for one
    the sweep may not touch (`_sweepable`: a folder, a path through a
    link other than work/ itself), which stays where it is.

    With records in work/ (`_has_records`), what goes is what its own
    record vouches for (`_vouched`): the _transfers.json beside a parse
    too, which taxjson notes as it writes it (lib/safe_write `noted`), and
    never by the parse's (a file of yours at its name goes aside: TJ-6194).
    With none at all (a work/ from before the records), a file, not a
    link, named as an export group's parse (<account>_<group>.json, and
    the _corp.json and _transfers.json beside it: `_group`)."""
    work = Path(os.path.abspath(work))
    records = _has_records(work)
    out: Dict[Path, Optional[str]] = {}
    for p in [Path(os.path.abspath(q)) for q in stale]:
        if not _sweepable(work.parent, p):
            out[p] = LEFT
        elif records:
            ok = _vouched(p)
            out[p] = None if ok is True else OTHER_BYTES if ok is False else NO_RECORD
        else:
            stem = p.name[len(account) + 1:-len(".json")]
            ours = not os.path.islink(p) and p.name.startswith(f"{account}_") \
                and p.name.endswith(".json") and (_group(stem) or any(
                    stem.endswith(s) and _group(stem[:-len(s)])
                    for s in ("_corp", "_transfers")))
            out[p] = None if ours else NO_RECORD
    return out


def move_aside(work: Path, p: Path, *, diag_too: bool = True) -> Path:
    """`p` (a file of work/, a folder at a file's name, or a link: the link
    itself, still leading where it led) moved to work/kept/ (KEPT_DIR), with
    the .diag beside it (`diag_too`: not when the run has just written that
    one, `keep_from_run`), under its own name or, when that is taken,
    <stem>-<n><suffix>, the record of each left behind removed; returns where
    it went. From another file system, copied and then removed (lib/
    safe_write `move_file`). OSError when work/kept/ is not a folder of its
    own (a link, a file) or the move fails."""
    kept = Path(os.path.abspath(work)) / KEPT_DIR
    if not os.path.lexists(kept):
        kept.mkdir(mode=0o700)
    if not stat.S_ISDIR(os.lstat(kept).st_mode):
        raise OSError(f"{KEPT_DIR}/ in work/ is not a folder")
    dest, n = kept / p.name, 1
    while os.path.lexists(dest) or (diag_too and os.path.lexists(f"{dest}.diag")):
        n += 1
        dest = kept / f"{p.stem}-{n}{p.suffix}"
    to = os.readlink(p) if os.path.islink(p) else None
    if to is not None and not os.path.isabs(to):
        # Read from the folder the link is in, work/ resolved (`_linked_work`).
        os.symlink(os.path.relpath(os.path.join(os.path.realpath(p.parent), to),
                                   os.path.realpath(kept)), dest)
        os.unlink(p)
    else:
        move_file(p, dest)
    diag = p.with_name(p.name + ".diag")
    root = Path(os.path.abspath(work)).parent
    moved = [p]
    if diag_too and _sweepable(root, diag):
        move_file(diag, f"{dest}.diag")
        moved.append(diag)
    for q in moved:
        # (a record vouches for nothing where its file was: TJ-6194)
        rec = _R.record_path(Path(os.path.abspath(q)))
        if os.path.lexists(rec) and _sweepable(root, rec):
            try:
                os.unlink(rec)
            except OSError:
                pass
    return dest


# The run's mark (lib/fingerprint_record RUN_STARTED_FILE): how each release's
# begins, and this one's, whose runs list what they write (lib/records
# LIST_FILE): `_ran_unlisted`.
MARK_BEGINS = "a `tjs run` began here"
MARK_TEXT = (f"{MARK_BEGINS}; the full run that finishes removes this file\n"
             f"the files taxjson wrote are listed in work/{_R.LIST_FILE}\n")

# How a report a run writes begins (its first lines hold one; a JSON one's
# keys: `_reads_as_ours`).
_REPORT_SIGNS = ("# taxjson holdings snapshot", " DIAGNOSTICS — ", "WASH RADAR",
                 "TRADING FEES BY BROKERAGE", "No trading fees found", "CROSS-LISTING LINT",
                 "COVERED CALLS", "LONG OPTIONS")
_JSON_SIGNS = ({"schema_version", "generated_at"},      # (a radar's; a run summary alone is none)
               {"metadata", "transactions"}, {"by_ticker"})      # (a book of work/)


def _reads_as_ours(p: Path) -> bool:
    """`p` holds what a run writes in reports/, or a book of work/, by its
    text: a sign that a run was there, where no list says so
    (`_adopted`). Never whether `p` itself is as taxjson wrote it."""
    data = _R.read_regular(p, keep=True).data
    if data is None:
        return False
    if p.suffix != ".json":
        return any(s in data[:1000].decode("utf-8", "replace") for s in _REPORT_SIGNS)
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        return False
    return isinstance(doc, dict) and any(keys <= set(doc) for keys in _JSON_SIGNS)


def _adopted(work: Path) -> Dict[str, List[str]]:
    """The list of the files taxjson has in `work` and reports/ (lib/records
    LIST_FILE) where there is none: a first run's, an older taxjson's work/,
    one whose list could not be kept, a project copied without its hidden
    files, a work/ deleted and its reports/ left (TJ-6240). No list is no
    proof that a file is yours: in a folder a run has written in, each file
    is taken as taxjson's as it is now, as before (whatever its name: a run
    alone knows all of its own, and one it does not write it never touches);
    in one no run has, only what its own record holds the bytes of, and any
    other there is yours. An edited run summary is not taken so
    (`_summary_edited`)."""
    from taxjson.lib.fingerprint_record import (FINGERPRINT_FILE, RUN_STARTED_FILE,
                                                SET_ASIDE_FILE)
    out: Dict[str, List[str]] = {}
    for d in (work, work.parent / _R.REPORTS_DIR):
        files = [p for p in _entries(d) if p.name != _R.LIST_FILE]
        ran = any(_reads_as_ours(p) for p in files) or d == work and (
            os.path.lexists(_run_file(work))
            or any(_run_wrote_mark(work / n) for n in (FINGERPRINT_FILE, SET_ASIDE_FILE,
                                                       RUN_STARTED_FILE))
            or any(_R.read_strict(rp)[0] == _R.OK and not _R.note_only(rp)
                   for f in (work / _R.DEPS_DIR, work / _R.DEPS_DIR / _R.REPORTS_DIR)
                   for rp in _entries(f) if rp.suffix == ".json"))
        for p in files:
            got = _R.read_regular(p).digest
            if got is not None and (ran and not _summary_edited(p, work)
                                    or _R.vouched(p) == _R.OK):
                out[f"{d.name}/{p.name}"] = [got]
    return out


def _summary_edited(p: Path, work: Path) -> bool:
    """`p` is reports/run_summary.json and you edited it: the run then moves
    it to work/kept/ (pipeline/run `_drop_unwritten`), list or none, as
    releases before the list did (TJ-6194). Its record holds other bytes, and
    either they are not laid out as every release writes the file, or the run
    that wrote here last noted what it wrote: its marks and its holdings
    snapshots are as their records say. An older release notes nothing, and a
    work/ put back from an older copy has the records of another run: there a
    summary in taxjson's own layout is taken as taxjson's."""
    from taxjson.lib.fingerprint_record import (FINGERPRINT_FILE, RUN_STARTED_FILE,
                                                SET_ASIDE_FILE)
    from taxjson.lib.first_run import SUMMARY_FILE
    if (p.name != SUMMARY_FILE or p.parent.name != _R.REPORTS_DIR
            or _R.vouched(p) != _R.CHANGED):
        return False
    data = _R.read_regular(p, keep=True).data or b""
    try:
        if data != (json.dumps(json.loads(data), indent=2, sort_keys=True) + "\n").encode():
            return True
    except (ValueError, RecursionError):
        return True
    marks = [_R.vouched(work / n) for n in (FINGERPRINT_FILE, SET_ASIDE_FILE, RUN_STARTED_FILE)]
    books = [_R.vouched(h) for h in _entries(p.parent) if h.name.endswith("_holdings.toml")]
    return _R.OK in marks and set(marks + books) <= {_R.OK, _R.ABSENT}


def _run_wrote_mark(p: Path) -> bool:
    """`p`, a place of a run's own marks in work/ (its record of the inputs,
    the one set aside, RUN_STARTED_FILE), holds one as some release writes it."""
    data = _R.read_regular(p, keep=True).data or b""
    if data.startswith(MARK_BEGINS.encode()):
        return True
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        return False
    return isinstance(doc, dict) and {"version", "files"} <= set(doc)


def _ran_unlisted(work: Path, listed: Dict[str, List[str]]) -> bool:
    """A run wrote here since the list did, and is not in it: a taxjson that
    keeps none (an older release, installed again: the marks a run leaves
    hold bytes the list does not), or a work/ put back from a copy older than
    reports/ (a holdings snapshot not as listed, taken after the list: a hand
    edit keeps the time it was taken)."""
    from taxjson.lib.fingerprint_record import (FINGERPRINT_FILE, RUN_STARTED_FILE,
                                                SET_ASIDE_FILE)
    if any(_run_wrote_mark(work / n) and _R.read_regular(work / n).digest
           not in listed.get(f"{work.name}/{n}", ())
           for n in (FINGERPRINT_FILE, SET_ASIDE_FILE, RUN_STARTED_FILE)):
        return True
    since = _R.list_written_at(work) or ""
    for p in _entries(work.parent / _R.REPORTS_DIR):
        got = _R.read_regular(p, keep=True) if p.name.endswith("_holdings.toml") else None
        if got is not None and got.data and got.digest not in listed.get(
                f"{_R.REPORTS_DIR}/{p.name}", ()):
            m = re.search(rb"^generated_at = (\S+)", got.data, re.M)
            if m and _reads_as_ours(p) and m.group(1).decode("ascii", "replace") > since:
                return True
    return False


def _settled(work: Path) -> Dict[str, List[str]]:
    """The list as a run that completed leaves it: a file gone is out of it,
    one written several times has the bytes it holds alone (or all, when it
    holds none of them), one its own record vouches for is in it."""
    listed = _R.files_written(work)
    if listed is None:                  # (a write that could not be listed)
        return _adopted(work)
    out: Dict[str, List[str]] = {}
    for d in (work, work.parent / _R.REPORTS_DIR):
        for p in _entries(d):
            rel = f"{d.name}/{p.name}"
            was = listed.get(rel, [])
            if len(was) == 1:
                out[rel] = was
            elif was or _R.vouched(p) == _R.OK:
                got = _R.read_regular(p).digest
                out[rel] = [got] if got is not None and (not was or got in was) else was
    return out


def begin_keeping(work: Path) -> None:
    """A run begins, before it writes: from here a file at one of its names
    that is not taxjson's is moved aside (`keep_from_run`), as the list of
    those it wrote says, begun here where there is none that is whole
    (`_adopted`). Moved now, at a name lib/clean knows as taxjson's
    (`work_ours`, `report_ours`): a folder, on which a step that reads the
    file before one writes it would stop (TJ-6341), and what is at the place
    of such a file's record, or of the list, and is none taxjson writes
    (TJ-6248). OSError when one cannot be moved, or the list not written."""
    from taxjson.lib.clean import known, report_ours, work_ours
    work = Path(os.path.abspath(work))
    reports, deps = work.parent / _R.REPORTS_DIR, work / _R.DEPS_DIR
    run_state.current.keeps_in = work
    found = [(p, p, aside_why(_R.SPECIAL)) for d in (work, reports) for p in _entries(d)
             if p.is_dir() and not p.is_symlink()]
    for d, place in ((deps, work), (deps / _R.REPORTS_DIR, reports)):
        found += [(rp, out, "no record taxjson writes") for rp in _entries(d)
                  if rp.name.endswith(".json") and rp != _run_file(work)
                  for out in [place / rp.name[:-len(".json")]]
                  if _R.read_strict(rp)[0] == _R.BAD and not _R.older_record(out)]
    k = known(work.parent) if found else None
    for p, out, why in found:
        if k is not None and (work_ours(out.name, False, k) if out.parent == work
                              else report_ours(out.name, k)):
            _keep(work, p, why)
    lst = work / _R.LIST_FILE
    listed = _R.files_written(work)
    if listed is None and os.path.lexists(lst):
        _keep(work, lst, "not the list taxjson keeps there")
    if listed is None or _ran_unlisted(work, listed):
        try:
            _R.write_list(work, _adopted(work))
        except OSError as e:
            raise _NotMoved(e.errno or 0, f"cannot write work/{_R.LIST_FILE}, the list of the "
                            f"files taxjson wrote: {e.strerror or e}") from e


class _NotMoved(OSError):
    """What the run could not do for a file at its names (`_keep`,
    `begin_keeping`), said in its own words."""

    def __str__(self) -> str:
        return str(self.strerror)


def _entries(folder: Path) -> List[Path]:
    """What is in `folder`, by name ([]: no folder of its own)."""
    if not os.path.isdir(folder) or os.path.islink(folder) and folder.name == _R.DEPS_DIR:
        return []
    return sorted(folder.iterdir())


def _keep(work: Path, p: Path, why: str) -> None:
    """`p` moved to work/kept/ (`move_aside`), for the run to name."""
    root = work.parent
    rel = _inside(p, root) or str(p)
    try:
        to = move_aside(work, p, diag_too=False)
    except OSError as e:
        raise _NotMoved(e.errno or 0, f"cannot move {rel} to work/{KEPT_DIR}/ ({why}), and the "
                        f"run writes over nothing of yours: {e.strerror or e}. Move it "
                        f"yourself, then run again") from e
    run_state.current.kept_yours.append((rel, _inside(to, root) or str(to), why))


def keep_from_run(p: Path, digest: Optional[str] = None) -> None:
    """The run is about to write over `p`, or to remove it (lib/safe_write
    `keep_yours`, for the time of a `tjs run`: `begin_keeping`): when `p` is a
    file straight in work/ or reports/ that taxjson did not write as it is
    now, it is moved to work/kept/ first (`move_aside`), for the run to name
    (run_state `kept_yours`; pipeline/run `_say_kept_yours`). The owner's
    ruling of 2026-12-29: a file of yours, or a hand edit of a generated one,
    at one of taxjson's names is never written over or removed in silence,
    and never stops the run (TJ-6240, TJ-6241).

    One rule says whose a file is: the list of all taxjson wrote there (lib/
    records `files_written`) is there, so it is whole, and does not hold the
    file's bytes; nor does its record (`vouched`). Without a list whatever
    is no link and no folder is written over, as before: taxjson's own file
    is never taken for yours. A file holding the bytes the writer has
    (`digest`) and an empty one hold nothing to keep. OSError, naming `p`,
    when a move fails: it stays."""
    work = run_state.current.keeps_in
    if (work is None or p.parent not in (work, work.parent / _R.REPORTS_DIR)
            or p == work / _R.LIST_FILE):
        return
    got = _R.vouched(p)
    if got in (_R.LINK, _R.SPECIAL):
        _keep(work, p, aside_why(got))
    elif got not in (_R.ABSENT, _R.OK):
        listed = _R.files_written(work)
        there = _R.read_regular(p)
        own = (digest, hashlib.sha256(b"").hexdigest()) + tuple(
            (listed or {}).get(f"{p.parent.name}/{p.name}", ()))
        if listed is not None and (there.status == _R.UNREADABLE
                                   or there.status == _R.OK and there.digest not in own):
            _keep(work, p, aside_why(got, p))


def listed_own(p: Path) -> bool:
    """The list of what taxjson wrote (lib/records `files_written`) holds the
    bytes `p` has."""
    p = Path(os.path.abspath(p))
    work = p.parent.parent / "work" if p.parent.name == _R.REPORTS_DIR else p.parent
    got = _R.read_regular(p).digest
    return got is not None and got in (_R.files_written(work) or {}).get(
        f"{p.parent.name}/{p.name}", ())


def aside_why(got: str, path: Optional[Path] = None) -> str:
    """Why a run moves the file `path` at a place it writes to work/kept/
    (`move_aside`), by lib/records `vouched`'s answer for it (`got`; a
    record an older taxjson wrote is none, as a note reads it: `older_record`):
    the words of each such note (`moved_aside_text`: a report out of the
    stage table, pipeline/run `_drop_unwritten`, TJ-6194; the rates file,
    pipeline/stages `_rates_ours`, TJ-6212)."""
    if got == _R.BAD and path is not None and _R.older_record(path):
        got = _R.NONE
    return {_R.CHANGED: "edited since taxjson wrote it", _R.LINK: "a link",
            _R.SPECIAL: "no regular file", _R.BAD: "its record is no record taxjson writes",
            _R.UNREADABLE: "it or its record cannot be read"}.get(
                got, "no record shows taxjson wrote it")


def moved_aside_text(rel: str, to: str, why: str, tail: str = "; this run writes its own"
                     ) -> str:
    """The note of a file a run moved from a place it writes to work/kept/
    (`rel` and `to` as shown, `why` from `aside_why`; `tail` what the run
    writes in its place, "" for nothing). Where it went comes first: a narrow
    console cuts the line's end."""
    return (f"moved {rel} to {to} ({why}){tail}: taxjson reads nothing in work/{KEPT_DIR}/ "
            f"and deletes nothing there")


def _run_file(work: Path) -> Path:
    return Path(work) / _R.DEPS_DIR / _R.RUN_FILE


def last_run(work: Path) -> Dict[str, Dict[str, Optional[str]]]:
    """The row instances work/.deps/run.json lists, by output (relative to
    the project), each its `_ID` names (lib/records `run_instances`, the one
    reader of the list). Empty when there is none or it is an older
    format's; an entry of another shape is left out."""
    return {k: v for k, v in (_R.run_instances(work) or {}).items() if v is not None}


def _ran_now() -> Dict[Path, Dict[str, Optional[str]]]:
    """The row instances this run executed, by output, each its `_ID`."""
    return {Path(os.path.abspath(p)): dict(zip(_ID, ident))
            for p, ident in run_state.current.stage_outputs.items()}


def _this_run(root: Path) -> Dict[str, Dict[str, Optional[str]]]:
    """The row instances this run executed, as run.json lists them."""
    return {rel: ident for p, ident in _ran_now().items()
            for rel in [_inside(p, root)] if rel is not None}


def listed_as(work: Path, rel: str) -> bool:
    """Whether the last run's list names `rel` (a file of the project, by its
    path from it) by an instance whose output it is (`derived`): what the
    sweep takes as that run's (TJ-6185)."""
    ident = last_run(work).get(rel)
    p = derived(work, ident) if ident is not None else None
    return p is not None and p == Path(os.path.abspath(Path(work).parent / rel))


def ran_now(work: Path) -> Dict[str, Dict[str, Optional[str]]]:
    """What a full run's commit lists (`commit_run`): the row instances this
    run executed, as run.json lists them; what a check before that commit
    judges the books by (pipeline/run's filed-year check, TJ-6185)."""
    return _this_run(Path(os.path.abspath(work)).parent)


def _inside(p: Path, root: Path) -> Optional[str]:
    """`p` relative to the project, or None when it is not in it."""
    try:
        return Path(os.path.abspath(p)).relative_to(root).as_posix()
    except ValueError:
        return None


def recorded_input(work: Path, path: Path) -> bool:
    """Whether a report's record (work/.deps/reports/) holds `path` as there
    when the report was built: what the run reads for a file the stages
    declared and that is gone now (ticker.map removed: TJ-1807)."""
    p = Path(os.path.abspath(path))
    name = _inside(p, Path(os.path.abspath(work)).parent) or str(p)
    try:
        recs = sorted((Path(work) / _R.DEPS_DIR / _R.REPORTS_DIR).glob("*.json"))
    except OSError:
        return False
    for rp in recs:
        try:
            rec = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("format") != _R.RECORD_FORMAT:
            continue
        got = rec.get("inputs")
        if isinstance(got, dict) and got.get(name) is not None:
            return True
    return False


def swept_accounts(work: Path, accounts: Sequence[str]) -> List[str]:
    """The `accounts` (ones taxjson.toml no longer names) whose books the
    last run's instances built: a full run's sweep takes them, before any
    report reads the books (`sweep_vanished`)."""
    return sorted({str(v.get("account")) for v in last_run(work).values()}
                  & set(accounts))


def unfinished(work: Path, accounts: Sequence[str]) -> Dict[str, Dict[str, Optional[str]]]:
    """The row instances of `accounts` whose output a run's stage wrote and no
    run that completed vouched for since (its record holds that run's note of
    the bytes alone: `pending`, no `out`), by output relative to the project,
    each its `_ID`: what a run that stopped or failed built, which run.json,
    the list of the last run that completed, does not name (TJ-6038). A
    per-.tt row's from the work/ files named as one's, a broker row's for
    each export group (a generic mapping's from the files named as one's)."""
    work = Path(os.path.abspath(work))
    root = work.parent
    try:
        names = os.listdir(work)
    except OSError:
        return {}
    out: Dict[str, Dict[str, Optional[str]]] = {}
    for a in accounts:
        if not _name_part(a):
            continue
        mine = [n[len(a) + 1:-len(".json")] for n in names
                if n.startswith(f"{a}_") and n.endswith(".json")]
        groups = sorted(_GROUPS | {s for m in mine if m.startswith("generic-")
                                   for s in (m, m.removesuffix("_corp"))})
        tts = [m[len("tt_"):] + ".tt" for m in mine if m.startswith("tt_")]
        idents = [{"row": r, "account": a, **x} for r, st in TABLE.items()
                  for x in ([{}] if st.per == ACCOUNT else
                            [{"broker": b} for b in groups] if st.per == BROKER else
                            [{"tt": t} for t in tts] if st.per == TT else [])]
        for ident in idents:
            p = derived(work, ident)
            rec = _R.read_record(p) if p is not None else None
            if rec is None or rec.get("out") is not None or not isinstance(rec.get(PENDING), str):
                continue
            rel = _inside(p, root)
            if rel is not None:
                out.setdefault(rel, {f: ident.get(f) for f in _ID})
    return out


def account_files(work: Path, account: str, brokers: Sequence[str] = ()) -> List[Path]:
    """An account's own files beyond its rows' outputs, from the table: its
    stamps (STAMPS', per account and per broker group of `brokers`), its
    detection notes, the blend's mirror of what it said, its transfer
    costs and own moves, and what the views build for it on demand
    (VIEW_ROWS) with the files beside them."""
    work = Path(os.path.abspath(work))
    if not _name_part(account):
        return []
    files = [p for s, (per, _spec) in STAMPS.items() if per == ACCOUNT
             for p in [derived(work, {"row": s, "account": account})] if p is not None]
    files += [p for s, (per, _spec) in STAMPS.items() if per == BROKER
              for b in brokers
              for p in [derived(work, {"row": s, "account": account, "broker": b})]
              if p is not None]
    files += [Path(spec.format(work=work, a=account)) for spec in (
        "{work}/{a}_detect.diag", "{work}/{a}_blend.diag",
        "{work}/{a}_cryptoblend.diag", TRANSFER_COSTS, OWN_MOVES)]
    for row in VIEW_ROWS:
        out = derived(work, {"row": row, "account": account})
        if out is not None:
            files += [out, *companions(row, out), _R.record_path(out)]
    return files


class Swept(NamedTuple):
    """What `sweep_vanished` did, relative to the project: the files it
    removed; those it could not vouch for (edited since taxjson wrote them,
    or with no record of taxjson's: TJ-4274), each moved to work/kept/
    (`move_aside`, TJ-5274) as (file, where it went, why); and, only when
    asked not to move (`move` False), those left where they are, as (file,
    why)."""
    gone: List[str]
    moved: List[Tuple[str, str, str]]
    kept: List[Tuple[str, str]]


# Why `sweep_vanished` moved a file aside: its record holds other bytes, it
# has no record of taxjson's, or (no record of its own) it was written beside
# an output moved aside.
EDITED, NOT_OURS, BESIDE = "edited", "not taxjson's", "beside"


class SweepMoveError(OSError):
    """A file `sweep_vanished` cannot vouch for could not be moved to
    work/kept/ (`move_aside`): `rel` (relative to the project), `why` (EDITED,
    NOT_OURS, BESIDE) and `swept`, what the sweep did before it (the caller
    names what was moved, then stops)."""

    def __init__(self, rel: str, why: str, error: OSError, swept: Swept) -> None:
        super().__init__(error.errno, error.strerror or str(error))
        self.rel, self.why, self.swept = rel, why, swept


def sweep_vanished(work: Path, *, spare: Sequence[str] = (),
                   configured: Optional[Sequence[str]] = None,
                   unnamed: Sequence[str] = (),
                   move: bool = True) -> Swept:
    """A full run, once the instances of every row but `spare`'s ran: what
    the last run's instances built and this run's did not goes, so an
    account, a broker export or a kind gone from the project leaves no
    book a view or a report could read (backlog TJ-4265). Each output is
    the table's (`derived` from the instance run.json lists, which must
    name that output too), only one `_sweepable` (backlog TJ-4269), and
    only one its record vouches for as taxjson wrote it (`_vouched`). One
    edited since, or not taxjson's (TJ-4274), is moved to work/kept/ with
    its .diag (`move_aside`), where no reader of work/ sees it (TJ-5274):
    taxjson reads nothing it did not write. The files beside a removed
    output go with it, and its record: the row's `companions`, each one
    with a record of its own only when that record vouches for it (moved
    aside when it does not). Those beside an output moved aside go with it
    to work/kept/ (BESIDE; one with a record of its own as its record
    says), and its record goes. A spared row's instance goes too when its
    account ran nothing now (a removed account's radar, with its books). An
    account `configured` no longer names, that ran nothing and whose
    outputs went, leaves none of its own files either (`account_files`:
    TJ-4264). An account `configured` names that ran nothing (skipped: no
    inputs) is swept the same whether its books came from a run that
    completed or from one that stopped or failed (`unfinished`, TJ-6038),
    and so is an account `unnamed` (books in work/ of a name `configured`
    no longer names: lib/checklist `orphan_work_accounts`).
    What a current instance writes or keeps beside its output
    stays, and so do the stamps of an account that ran. `move` False: what
    it cannot vouch for is left where it is (`Swept.kept`; the run's commit,
    after the run's own sweeps moved each one and said so). A move that
    fails raises SweepMoveError."""
    work = Path(os.path.abspath(work))
    root = work.parent
    now = _ran_now()
    ran = {v["account"] for v in now.values() if v["account"]}
    brokers_now: Dict[str, List[str]] = {}
    for v in now.values():
        if v["account"] and v["broker"]:
            brokers_now.setdefault(v["account"], []).append(v["broker"])
    keep = {Path(os.path.abspath(q)) for p, v in now.items()
            for q in [p, *companions(v["row"] or "", p)]}
    keep.update(Path(os.path.abspath(q)) for a in ran
                for q in account_files(work, a, brokers_now.get(a, ())))
    swept = Swept([], [], [])

    def remove(p: Path) -> bool:
        try:
            p.unlink()
        except OSError:          # (one that cannot go is left, and not said)
            return False
        rel = _inside(p, root)
        if rel is not None and not rel.startswith(f"work/{_R.DEPS_DIR}/") \
                and rel not in swept.gone:
            swept.gone.append(rel)
        return True

    def aside(p: Path, why: str) -> None:
        rel = _inside(p, root) or str(p)
        if not move:
            swept.kept.append((rel, why))
            return
        try:
            to = move_aside(work, p)
        except OSError as e:
            raise SweepMoveError(rel, why, e, swept) from e
        swept.moved.append((rel, _inside(to, root) or str(to), why))
        rec = _R.record_path(p)             # it vouched for nothing there
        if _sweepable(root, rec):
            remove(rec)

    def remove_beside(files: Sequence[Path], *, moved: bool = False) -> None:
        # Each file beside an output only as its own record says taxjson
        # wrote it, never by the output's: one with none is moved aside
        # (`moved`: beside an output moved aside, BESIDE), a record (in the
        # records' folders) goes as one (TJ-6194).
        for q in files:
            q = Path(os.path.abspath(q))
            if q in keep or not _sweepable(root, q):
                continue
            if not _is_record_place(root, q):
                ok = _vouched(q)
                if ok is not True:
                    aside(q, EDITED if ok is False else BESIDE if moved else NOT_OURS)
                    continue
                if remove(q):                   # (its note goes with it)
                    rec = _R.record_path(q)
                    if os.path.lexists(rec) and _sweepable(root, rec):
                        remove(rec)
                continue
            remove(q)

    listed = last_run(work)
    if configured is not None:
        # An account it names that ran nothing (skipped: no inputs), or one
        # it no longer names, leaves what a run that stopped or failed built
        # for it as what the last run built (TJ-6038).
        for rel, ident in unfinished(work, sorted((set(configured) | set(unnamed))
                                                  - ran)).items():
            listed.setdefault(rel, ident)
    owners: Dict[str, List[str]] = {}     # an account whose outputs went: their brokers
    for rel, ident in sorted(listed.items()):
        account = ident["account"]
        if ident["row"] in spare and (account is None or account in ran):
            continue
        out = derived(work, ident)
        if out is None or _inside(out, root) != rel or out in keep:
            continue
        if not os.path.lexists(out):
            # Gone already (a stage removed it): its record vouches for nothing.
            remove_beside([_R.record_path(out)])
            continue
        if not _sweepable(root, out):
            continue
        why = _vouched(out)
        if why is not True:
            aside(out, EDITED if why is False else NOT_OURS)
            if move:
                remove_beside(companions(ident["row"] or "", out), moved=True)
            continue
        if not remove(out):
            continue
        remove_beside([*companions(ident["row"] or "", out), _R.record_path(out)])
        if account:
            owners.setdefault(account, []).extend([ident["broker"]] if ident["broker"] else [])
    if configured is not None:
        gone_accounts = {v["account"] for v in listed.values()
                         if v["account"]} - ran - set(configured)
        for a in sorted(gone_accounts & set(owners)):
            remove_beside(account_files(work, a, owners[a]))
    return swept


# What an older taxjson kept beside the records, moved to work/kept/ by the
# first run that writes run.json (no record can show taxjson wrote it,
# TJ-6194): the wash passes' own record (in the records now: TJ-1804), the
# markers and `invalidate`'s bumps (the inputs are declared: TJ-1807), the
# code stamp (the records hold the code: TJ-1800).
_LEGACY = (".wash_inputs.json", ".missing_history_applied", ".phantoms_applied",
           ".project_maps_applied", ".code_fingerprint")


def list_rejected(work: Path) -> bool:
    """Whether something is at the last run's list's place
    (work/.deps/run.json) that is no list a run writes (lib/records
    `read_strict`: a link, no regular file, one that cannot be read, of
    another shape): never a first run's, so the run keeps an older
    taxjson's files on its account (`commit_run`, TJ-6185)."""
    got, _doc = _R.read_strict(_run_file(work), _R.run_list_shape)
    return got not in (_R.ABSENT, _R.OK)


def commit_run(work: Path, *, full: bool) -> List[Path]:
    """A run completed: its records vouched for (freshness.commit_records)
    and work/.deps/run.json written, the row instances it executed: a full
    run's in place of the last run's (what vanished since swept first:
    `sweep_vanished`; what it cannot vouch for left where it is, unsaid: a
    run's own sweeps, `stage_sweep`, moved each such file aside and said
    so), a partial run's added to them; the list of the files taxjson wrote
    settled (`_settled`, TJ-6240); the run's record of what checked
    each account's gains (lib/report_model `record_loss_checks`) kept, and
    why this run kept an earlier run's rates (run_state `rates_kept`: in
    this run's list alone, never carried from the last one, TJ-6184), and
    the rows of its books dated after the last published rate (`rates_late`,
    TJ-6213) or converted for want of a noon rate (`rates_not_noon`,
    TJ-6525). An older taxjson's files (`_LEGACY`, the bumps) are moved to
    work/kept/ (`move_aside`; run_state `older_files`, which the run says) by
    the first run that lists, never after a list that is rejected
    (`list_rejected`): no record can show taxjson wrote one (TJ-6194).
    Returns the files that could not be written (the next run writes them
    again)."""
    work = Path(os.path.abspath(work))
    unwritten = commit_records()
    last = last_run(work)
    if full:
        sweep_vanished(work, move=False)
    _R.drop_gone_notes(work)    # (no note outlives its file: TJ-6186)
    # (a list rejected as the run began, run_state `list_rejected`, whatever
    # its passes wrote at its place since, is no first run's either)
    if not last and not run_state.current.list_rejected and not list_rejected(work):
        deps = work / _R.DEPS_DIR
        try:
            bumps = sorted(deps.glob("*.bump")) if not deps.is_symlink() else []
        except OSError:
            bumps = []
        for p in [*(work / name for name in _LEGACY), *bumps]:
            if _sweepable(work.parent, p):
                # no record can show taxjson wrote it: moved aside, said by
                # the run (run_state `older_files`, TJ-6194)
                rel = _inside(p, work.parent) or str(p)
                try:
                    to = move_aside(work, p)
                except OSError as e:
                    run_state.current.older_files.append((rel, None, e.strerror or str(e)))
                    continue
                run_state.current.older_files.append(
                    (rel, _inside(to, work.parent) or str(to), None))
    now = _this_run(work.parent)
    listed = now if full else {**last, **now}
    if not listed and not last:
        return unwritten
    from taxjson.lib.report_model import (LOSS_CHECKS_FIELD, RATES_KEPT_FIELD, RATES_LATE_FIELD,
                                          RATES_NOT_NOON_FIELD)
    # (read as every reader reads it, lib/records `run_doc`: a link at its
    # place, or JSON nested too deeply, carries none, TJ-6185)
    kept = _R.run_doc(work).get(LOSS_CHECKS_FIELD)
    doc: Dict[str, Any] = {"format": _R.RECORD_FORMAT, "instances": listed}
    if kept is not None:
        doc[LOSS_CHECKS_FIELD] = kept
    if run_state.current.rates_kept is not None:
        doc[RATES_KEPT_FIELD] = run_state.current.rates_kept
    if run_state.current.rates_late:
        doc[RATES_LATE_FIELD] = run_state.current.rates_late
    if run_state.current.rates_not_noon:
        doc[RATES_NOT_NOON_FIELD] = run_state.current.rates_not_noon
    try:
        _run_file(work).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_changed(_run_file(work), json.dumps(doc, indent=1, sort_keys=True) + "\n")
    except OSError:
        unwritten.append(_run_file(work))
    try:
        _R.write_list(work, _settled(work))
    except OSError:                     # (as it was: whole still, only longer)
        pass
    return unwritten


# ---------------------------------------------------------------- predicates

def _equity(i: Inst) -> bool:
    return not i.crypto


def _crypto(i: Inst) -> bool:
    return i.crypto


def _questrade(i: Inst) -> bool:
    return i.broker == "questrade"


def _qt(i: Inst) -> bool:
    return i.broker == "questrade" and not i.crypto


def _ib(i: Inst) -> bool:
    return i.broker == "ib" and not i.crypto


def _lookalike(i: Inst) -> bool:
    return i.broker in _LOOKALIKE_RENAME_BROKERS and not i.crypto


def _suffix(i: Inst) -> bool:
    from taxjson.lib.listing_suffix import CURRENCY_SUFFIX_BROKERS
    return i.broker in CURRENCY_SUFFIX_BROKERS and not i.crypto


def _generic(i: Inst) -> bool:
    return _is_generic_group(i.broker or "")


def _reads_rates(i: Inst) -> bool:
    return i.broker in RATE_READING_BROKERS


def _corp(i: Inst) -> bool:
    return (not i.crypto and i.broker in CORP_ACTION_BROKERS
            and _country_has_corp_rules(i.ctx.settings.country))


def _has_map(i: Inst) -> bool:
    return bool(i.ctx.ticker_map)


def _no_map(i: Inst) -> bool:
    return not i.ctx.ticker_map


def _crypto_map(i: Inst) -> bool:
    return i.crypto and bool(i.ctx.ticker_map)


def _arrivals(i: Inst) -> bool:
    # stage_transfer_arrivals: a taxable equity account's arrivals at a
    # stated book value (present only when there are some)
    return i.ctx.taxable and not i.crypto and not i.ctx.transfers


def _own_moves(i: Inst) -> bool:
    return i.ctx.taxable and not i.ctx.transfers


def _has_mh(i: Inst) -> bool:
    return i.ctx.mh is not None


def _native(i: Inst) -> bool:
    return not i.crypto and not i.ctx.raw_mixed


def washed(i: Inst) -> bool:
    """This run's pass across accounts wrote the account's wash file (a
    blend's split, or its own pass): its report model is wash-adjusted."""
    return i.account in run_state.current.wash_current


def _not_washed(i: Inst) -> bool:
    return not washed(i)


def box18(_i: Inst) -> bool:
    """taxjson.toml names T5 box 18 capital-gains dividends
    ([[capital_gains_dividends]]): the box18 row splits them, and the
    summaries read its split (run_state `box18`, TJ-5651)."""
    return run_state.current.box18


def _diags(i: Inst, keep: Callable[[str], bool]) -> List[Path]:
    """The account's persisted stage diagnostics a banner folds
    (diagnostics.collect_diagnostics: every `<account>_*.diag`)."""
    return [p for p in sorted(i.ctx.work.glob(f"{i.account}_*.diag")) if keep(p.name)]


def _sum_diags(i: Inst) -> List[Path]:
    """The pre-blend summary's: the passes across accounts' sidecars left out."""
    from taxjson.pipeline.diagnostics import _POST_PASS_DIAG_SUFFIXES
    return _diags(i, lambda n: not n.endswith(_POST_PASS_DIAG_SUFFIXES))


def _wash_sum_diags(i: Inst) -> List[Path]:
    """The wash twin's: a blended account's without its own gains run's."""
    blended = bool(getattr(i.ctx.own, "blended", False))
    return _diags(i, lambda n: not (blended and n == f"{i.account}_gains.json.diag"))


def _taxable(i: Inst) -> bool:
    return i.ctx.taxable


def _dists(i: Inst) -> bool:
    """[[distributions]] apply to the account: its merge is the merged row's,
    and the base row applies them (stages `_base_build`)."""
    return i.ctx.dists


def _merged_here(i: Inst) -> bool:
    return not i.ctx.dists


def _only(when: Pred, refs: Tuple[Ref, ...]) -> Tuple[Ref, ...]:
    """`refs`, each declared only where `when` holds too."""
    return tuple(replace(r, when=both(r.when, when)) for r in refs)


def _venue_books(i: Inst) -> List[Path]:
    """A crypto account's per-venue books its holdings read (`--venue-book`)."""
    return sorted(i.ctx.work.glob(f"{i.account}_*_transfers.json"))


def _checked_books(i: Inst) -> List[Path]:
    """The parse and corporate-action outputs this run checked so far
    (`--spellings-from`) and the transfers kept out of each: how many of the old
    shares each account holds (a Questrade share exchange, TJ-6644)."""
    found = [Path(p) for (work, _a), paths in run_state.current.broker_sources.items()
             if work == i.ctx.work for p in paths]
    beside = [p.with_name(p.stem + "_transfers.json") for p in found]
    return found + [p for p in beside if p.is_file()]


def _cross_gains(i: Inst) -> List[Path]:
    """Every account's gains the cross-account reports read (a taxable
    account's wash file when its pass wrote one)."""
    return list(i.ctx.own.gains)


def _radar_bases(i: Inst) -> List[Path]:
    """The taxable books the radar and the cross-listing lint read."""
    return list(i.ctx.own.bases)


def _radar_gains(i: Inst) -> List[Path]:
    """The gains the radar's engine pools: each taxable book's, as the
    queries resolve them (the wash file when there is one), and the
    blended passes' documents beside them, whose `split_dates` place each
    split copy where the engine applied it (TJ-6029)."""
    from taxjson.lib.positions_check import BLEND_GAINS
    from taxjson.lib.report_model import resolve_gains_files
    out: List[Path] = []
    for b in i.ctx.own.bases:
        b = Path(b)
        if b.name.endswith("_base.json"):
            name = b.name[:-len("_base.json")]
            g = radar_gains(resolve_gains_files(b.parent, name, warn_stale=False),
                            b.parent, name)
            if g is not None:
                out.append(g)
    out += [Path(i.ctx.work) / n for n in BLEND_GAINS]   # (absent too: one appearing is a change)
    return out


def _fees_books(i: Inst) -> List[Path]:
    """The books the fees report reads, as its prepare found them
    (stages._fees_prepare): the broker-tagged ones, else every work/*.json."""
    return list(i.ctx.own.books)


def radar_json(i: Inst) -> Path:
    """The radar's structured sidecar beside its .rpt (harvest --radar)."""
    return output(i).with_suffix(".json")


def wash_traces(i: Inst) -> Path:
    """The full traces a wash pass writes beside its file (`tjs wash-sales`)."""
    return i.ctx.work / f"{i.account}_gains_wash.traces"


def _parse_order(broker: str) -> Tuple[bool, bool]:
    """Questrade last (its internal codes are read from the other exports),
    and a broker that names a listing from the row currency alone after
    the ones that name it (lib/listing_suffix)."""
    from taxjson.lib.listing_suffix import CURRENCY_SUFFIX_BROKERS
    return (broker in CURRENCY_SUFFIX_BROKERS, broker == "questrade")


# ---------------------------------------------------------------- the files

def _codes(i: Inst) -> Path:
    from taxjson.lib.symbol_codes import SUFFIX
    return i.ctx.work / f"{i.account}{SUFFIX}"


def _listing_suffix(i: Inst) -> Path:
    from taxjson.lib.listing_suffix import state_path
    return state_path(i.ctx.work, i.account, i.broker or "")


def _markets_map(_i: Inst) -> Optional[Path]:
    # The ticker.map whose MULT lines size an option line's total check
    # (lib/markets; backlog TJ-0864).
    from taxjson.lib.markets import ticker_map_path
    p = ticker_map_path()
    return Path(p) if p else None


def _loss_state(i: Inst) -> Path:
    from taxjson.lib.loss_overrides import state_path
    return state_path(i.ctx.work)


def _tt_out(i: Inst) -> Path:
    assert i.tt is not None
    return tt_json_path(i.ctx.work, i.account, i.tt.name)


# The stamps a stage reads, by what writes them (pipeline/stages): each a
# work/ file rewritten only when what it holds changes, as (per, path).
STAMPS: Dict[str, Tuple[str, PathSpec]] = {
    # _write_source_stamps: the account's inputs, membership and content
    "sources": (ACCOUNT, "{work}/{a}_sources.list"),
    "fingerprint": (ACCOUNT, "{work}/{a}_inputs.fingerprint"),
    # stage_symbol_codes: the Questrade codes the other exports resolve
    "codes": (ACCOUNT, _codes),
    # stage_ib_project: the project's other IB statements
    "ib_project": (ACCOUNT, "{work}/{a}_ib_project.state"),
    # _ib_tt_state: the .tt lines the IB parse reads (TJ-4129)
    "ib_tt": (ACCOUNT, "{work}/{a}_ib_tt.state"),
    # stage_declared_renames: the .tt RENAME lines
    "renames": (PROJECT, "{work}/declared_renames.list"),
    # stage_listing_suffix: the listings read from the evidence
    "suffix": (BROKER, _listing_suffix),
    # stage_account: the map's CRYPTO lines fill-crypto reads
    "crypto_map": (ACCOUNT, "{work}/{a}_crypto_ticker_map.state"),
    # _missing_history_deps: the OPENING cost=unknown lines (TJ-4128)
    "missing_history": (PROJECT, "{mh}/work/missing_history.state"),
    # stages._write_today: the day the wash radar counts its windows from
    "today": (PROJECT, "{work}/radar_today.state"),
}

TRANSFER_COSTS = "{work}/{a}_transfer_costs.json"     # stages.TRANSFER_COSTS_SUFFIX
OWN_MOVES = "{work}/{a}_own_moves.json"               # stages.OWN_MOVES_SUFFIX


def _ib_statements(i: Inst) -> List[Path]:
    """The project's other IB statements the account's IB project state
    lists (stage_ib_project writes it just before the parse asks)."""
    try:
        doc = json.loads(output(Inst("ib_project", i.ctx, broker=i.broker))
                         .read_text(encoding="utf-8"))
        accounts = doc.get("accounts") or {}
    except (OSError, ValueError, AttributeError):
        return []
    return [Path(p) for label in sorted(accounts) for p in accounts[label]]


def _mappings(i: Inst) -> List[Path]:
    return [p for c in TREES["csvs"](i) for p in i.ctx.choices[c].deps]


def beside_books(ctx: "StageCtx", account: str) -> List[Path]:
    """The merged books (the merged row's) of the taxable accounts `ctx`
    names as its `peers`, `account`'s own left out: what an account's
    [[distributions]] are sized with beside its own books (stages
    `_distributions_build`)."""
    return [output(Inst("merged", ctx, member=m)) for m in ctx.peers if m != account]


def _split_evidence(i: Inst) -> List[Path]:
    """The split evidence beside the account's Questrade parse, which the
    account's merge reads a second time (stages `_split_readings_args`,
    lib/questrade_split_readings; TJ-5947): in its record where the parse wrote it
    (the account's export holds a split row the parse books, TJ-6344), else
    none."""
    from taxjson.lib.listing_evidence import SIDECAR_SUFFIX
    name = f"{i.account}_questrade.json"
    return [q for q in (p.with_name(p.stem + SIDECAR_SUFFIX)
                        for p in (output(j) for j in instances("parse", i)) if p.name == name)
            if q.exists()]


def _mh_maps(i: Inst) -> List[Path]:
    from taxjson.lib.missing_history import missing_history_maps
    return missing_history_maps(i.ctx.mh) if i.ctx.mh is not None else []


# The run's selections a Tree names.
TREES: Dict[str, Callable[[Inst], Sequence[Path]]] = {
    "csvs": lambda i: i.ctx.grouped[i.broker or ""],
    "mappings": _mappings,
    "tt_files": lambda i: i.ctx.tt_files,
    "pooled_tts": lambda i: [p for _name, p in i.ctx.pooled_tts],
    "ib_statements": _ib_statements,
    "checked_books": _checked_books,
    "sidecars": lambda i: _account_sidecars(i.ctx.work, i.account, i.ctx.siblings),
    "locks": lambda i: _lock_files(i.ctx.root, i.ctx.settings),
    "mh_maps": _mh_maps,
    "sum_diags": _sum_diags,
    "wash_sum_diags": _wash_sum_diags,
    "venue_books": _venue_books,
    "cross_gains": _cross_gains,
    "radar_bases": _radar_bases,
    "radar_gains": _radar_gains,
    "fees_books": _fees_books,
    "beside": lambda i: beside_books(i.ctx, i.account),
    "split_evidence": _split_evidence,
}


def _map_overlay(i: Inst) -> Optional[Path]:
    """The tobase.map the map a stage is given is read with (TJ-6036): a
    ticker.map's own (lib/map_file `parse_map_file`, lib/tobase_map
    `overlay_for`, at the stage); the run's effective map the project's
    ticker.map's, with whose text it was written (lib/cross_listings
    `effective_map_text`). None with no map: tobase.map is read only with
    a ticker.map. Declared beside the map (TOBASE), so that the version a
    stage read is in its record and the run's end compares it (lib/checklist
    `_read_in_between`)."""
    tm = i.ctx.ticker_map
    if not tm:
        return None
    tm = Path(tm)
    if tm.name != _PL.TICKER_MAP:
        tm = _PL.ticker_map_path(i.ctx.root)
        if not tm.is_file():
            return None
    from taxjson.lib.tobase_map import tobase_path
    return tobase_path(tm.parent)


# The overlay of the map a stage is given (`_map_overlay`), declared beside
# every `@ticker_map`; a folder at its name is no map (lib/tobase_map
# `read_tobase`), so it is not declared.
TOBASE = File(_map_overlay, keep=NOT_DIR)


def _mh(when: Pred = always) -> Tuple[Ref, ...]:
    """What a stage given --incomplete-history declares: the lines' stamp
    and the maps they are read through (`_missing_history_deps`)."""
    w = both(_has_mh, when)
    return (Out("missing_history", when=w), Tree("mh_maps", when=w))


# What a taxable account's holdings handoff reads after the passes: their
# figures for units moved in from another of your accounts.
MOVED_COST: Tuple[Ref, ...] = (File("{work}/{a}_gains_wash.json", when=_taxable),)


# What the wash radar reads: the taxable books and the gains it pools, the
# registered books, the map, the losses you allowed, the missing history and
# the day it counts from.
RADAR_READS: Tuple[Ref, ...] = (
    Tree("radar_bases"), Tree("radar_gains"), File("@sheltered"),
    File("@ticker_map"), TOBASE, File(_loss_state), Out("today")) + _mh()


# The account's books' sources: its .tt files', its parses', its corporate
# actions', its arrivals at a stated book value and its moves between your
# own accounts.
SOURCES: Tuple[Ref, ...] = (
    Out("tt"), Out("parse"), Out("corp", when=_corp),
    File(TRANSFER_COSTS, when=_arrivals, keep=FILE),
    File(OWN_MOVES, when=_own_moves, keep=FILE),
)
# The account's .tt files, read whole by the dedup of a merge that holds
# their rows (taxjson_sort `tt_files_of`: an older conversion's lines beside
# a newer one's, and what it is told to do, TJ-5214). Declared by each row
# whose build runs that dedup, so the version it read is in the record and
# the run's end compares it (TJ-6036).
TT_TEXTS = Tree("tt_files")
# An account's base book: the equity merge's, or the crypto chain's.
BOOK: Tuple[Ref, ...] = (Out("base", when=_equity), Out("crypto_base", when=_crypto))
# What a gains run reads beside its book: the ALLOWLOSS state, the filed-year
# locks, the missing history. One list for the per-account run, the blended
# one and the full-history ones, so a new engine input is declared in each
# (TJ-1821).
GAINS_READS: Tuple[Ref, ...] = (File(_loss_state), Tree("locks")) + _mh()


def _rates_grounds(i: Inst) -> bool:
    """The rates' own grounds: a source currency's rates hold no rate
    published on the last day the books need one for (inputs
    `_rates_coverage_stale`, `rates_need`: today while the project's year
    runs; a row dated after the last published rate is asked of the source,
    TJ-6213; a refresh that failed for one currency, S046-06), unless its
    source answered within the hour (inputs `_rates_asked`), or a rate there
    stands in for a noon rate the run did not have (TJ-6525), or the file was built from a later
    start than the window the inputs need (lib/rates_window), or the file
    there is none a completed run's record holds as `tjs clean` and the
    filing commands read it (a link among them: lib/records `vouched`; the
    build moves it to work/kept/, TJ-6212)."""
    from taxjson.pipeline.inputs import _rates_asked, _rates_coverage_stale
    c = i.ctx
    if not c.currencies:
        return False        # nothing to fetch: the file is empty (TJ-5619)
    return (_R.vouched(output(i), completed=True) not in (_R.OK, _R.ABSENT)
            or _rates_coverage_stale(output(i), currencies=list(c.currencies),
                                     need=c.rates_need, asked=_rates_asked(c.work))
            or (c.window is not None and c.built_from is not None
                and c.built_from > c.window))


ROWS: Tuple[Stage, ...] = (
    # stages.stage_currency_rates: its coverage and window are grounds
    Stage("rates", PROJECT, "{work}/to_base.csv", (), fetched=True,
          grounds=_rates_grounds),
    # stage_account, 1: the broker parse per group. The map: a parser's
    # identity hint the map now answers is dropped (taxjson-brokerage
    # --ticker-map, A2-1056). A crypto parse reads no .tt and no other line
    # of the sources list (its settings are taxjson.toml's): the list
    # changes again after the sends stage (TJ-4131). A mapping (or layout)
    # edit rebuilds the parse like a CSV edit (files only: a folder is no
    # mapping, TJ-4133).
    Stage("parse", BROKER, "{work}/{a}_{b}.json", (
        Tree("csvs"), Out("sources", when=_equity), File("@overrides"),
        File("@ticker_map"), TOBASE, Out("codes", when=_qt),
        Out("ib_project", when=_ib), Tree("ib_statements", when=_ib),
        Out("ib_tt", when=_ib), Out("renames", when=_lookalike),
        Out("suffix", when=_suffix), Tree("mappings", when=_generic, keep=FILE),
        Out("rates", when=_reads_rates, keep=NONEMPTY)),
        order=_parse_order),
    # 2: corporate actions per equity group. The sources list: deleting a
    # CSV must dirty this stage too, or its rows from the deleted file live
    # on (2026-09 audit). The rates: a cross-currency exchange's legs are
    # valued at the event-date rate. The map: a temporary code it now
    # renames is no longer warned about (S072-03). The Questrade codes: a
    # chain under an internal code books under the listing they resolve it
    # to (GitHub issue #4). The .tt files: a spin-off's fraction sold there
    # by hand books its cash in lieu (workflow audit 2026-10-22 #14); those of
    # the other taxable accounts: a Questrade exchange may be in the books there,
    # or in the rows of their parses, or its old shares kept there.
    Stage("corp", BROKER, "{work}/{a}_{b}_corp.json", (
        Tree("csvs"), File("@manifest", keep=NOT_DIR), Out("sources"),
        Out("rates"), File("@ticker_map"), TOBASE, Out("codes", when=_questrade, keep=FILE),
        Tree("tt_files"), Tree("pooled_tts", when=_questrade),
        Tree("checked_books", when=_questrade)), when=_corp),
    # 3: each .tt file
    Stage("tt", TT, _tt_out, (File("@tt"), Out("sources"), File(_markets_map))),
    # 4: the crypto chain. The sources list: deleting a whole broker group
    # (the only kr_*.csv) removes its parse from the sources. A record sees
    # an input gone too now, so no edit tells the list apart; it stays as the
    # merge's ask named it, its record checked (tests/test_record_edges,
    # TJ-4184).
    Stage("crypto_merged", ACCOUNT, "{work}/{a}_merged.json",
          SOURCES + (Out("sources"), Out("fingerprint")), when=_crypto),
    Stage("crypto_sorted", ACCOUNT, "{work}/{a}_sorted.json",
          (Out("crypto_merged"), TT_TEXTS), when=_crypto),
    Stage("crypto_mapped", ACCOUNT, "{work}/{a}_mapped.json",
          (Out("crypto_sorted"), File("@ticker_map"), TOBASE) + _mh(), when=_crypto_map),
    Stage("crypto_filled", ACCOUNT, "{work}/{a}_filled.json",
          (Out("crypto_mapped", when=_has_map), Out("crypto_sorted", when=_no_map),
           Out("crypto_map")), when=_crypto),
    Stage("crypto_base", ACCOUNT, "{work}/{a}_base.json",
          (Out("crypto_filled"), Out("rates")), when=_crypto),
    # 4: the equity merge of a taxable account when taxjson.toml has
    # [[distributions]]: the base row applies them once every taxable account
    # is merged, sized on all their merged books (`beside`: its context's
    # peers, the taxable accounts merged in the run) and the registered ones,
    # so a split another account reports dates the record-date count as the
    # engine does (backlog TJ-6029). Hidden, as a blend's files are: an account's own
    # globs (`<a>_*.diag`, `<a>_*.json`) never read it beside its base.
    Stage("merged", ACCOUNT, "{work}/.{a}_merged.json",
          SOURCES + (Out("rates"), Out("sources"), Out("fingerprint"),
                     File(TRANSFER_COSTS), File("@ticker_map"), TOBASE, TT_TEXTS) + _mh()
          + (Tree("split_evidence"),),
          when=both(_equity, _dists)),
    # 4: the equity merge, or the [[distributions]] applied to the merged
    # row's books: crypto_base's output, for an account that is not crypto.
    # The fingerprint, and the arrivals file declared present or absent
    # whatever the account: every change they carry moves a parse, a .tt, the
    # corporate actions, the map or taxjson.toml too (the review of step 12's
    # table, 65 edits). They stay as the merge's ask named them (FUZZ #J,
    # R1-253), their record checked (tests/test_record_edges, TJ-4184).
    Stage("base", ACCOUNT, "{work}/{a}_base.json",
          _only(_merged_here, SOURCES + (Out("rates"), Out("sources"), Out("fingerprint"),
                                         File(TRANSFER_COSTS), TT_TEXTS,
                                         Tree("split_evidence")))
          + (File("@ticker_map"), TOBASE) + _mh()
          + (Out("merged", when=_dists), Tree("beside", when=_dists),
             File("@sheltered", when=_dists)),
          when=_equity),
    # 5: gains
    Stage("gains", ACCOUNT, "{work}/{a}_gains.json", BOOK + GAINS_READS),
    # 5b: the native books. The sources list: deleting a .tt from a
    # .tt-only account kept its positions under --fast (S037-22). The
    # transfer evidence and the rates: the journals between listings are
    # written into this merge (_raw_book_journals).
    Stage("raw", ACCOUNT, "{work}/{a}_raw.json",
          SOURCES + (Out("sources"), File("@ticker_map"), TOBASE, Tree("sidecars"),
                     Out("rates", keep=FILE), TT_TEXTS) + _mh(), when=_equity),
    # Not built when the raw row's every_run finds the native books pool
    # mixed currencies (`raw_mixed`): after it.
    Stage("raw_gains", ACCOUNT, "{work}/{a}_raw_gains.json",
          (Out("raw"),) + _mh(), when=_native, after=("raw",)),
    Stage("raw_base", ACCOUNT, "{work}/{a}_raw_base.json",
          (Out("raw"), Out("rates")), when=_native, after=("raw",)),
    Stage("raw_base_gains", ACCOUNT, "{work}/{a}_raw_base_gains.json",
          (Out("raw_base"),) + _mh(), when=_native, after=("raw",)),
    # run._merge_sheltered: the registered books merged (bound in run._RUN_STAGES)
    Stage("sheltered", PROJECT, "{work}/sheltered_base.json", BOOK),
    # stages.stage_blended_wash_pass: the blend's merge, its gains and each
    # member's split of them. The split's books beside the blend's add no
    # edit (a member's book moves the blend's merge), as the old asks named
    # them; kept (tests/test_record_edges checks the record).
    Stage("blend_base", BLEND, "{work}/.{tag}_base.json", BOOK),
    Stage("blend_gains", BLEND, "{work}/.{tag}_gains_wash.json",
          (Out("blend_base"),) + GAINS_READS + (File("@sheltered"),)),
    Stage("split", ACCOUNT, "{work}/{a}_gains_wash.json",
          (Out("blend_gains"), Out("blend_base")) + BOOK),
    # stages.stage_wash_pass: a crypto account's own pass with the
    # sheltered books (a Canadian project's one crypto account). It shares
    # the split's output, never for one account: an account is blended or
    # passed alone.
    Stage("wash", ACCOUNT, "{work}/{a}_gains_wash.json",
          BOOK + GAINS_READS + (File("@sheltered"),)),
    # The renders (TJ-1828), each built every run, its step line said.
    # stage_account: a crypto account's validation, its holdings
    # handoff (an equity account's from the native books, a crypto
    # account's from its own: the two share the output) and its summary,
    # with the diagnostics its banner folds.
    Stage("crypto_validate", ACCOUNT, "{work}/{a}_validate.diag", BOOK,
          when=_crypto),
    # The holdings rows are built again once the passes across accounts
    # ran (stages.stage_moved_holdings), a taxable account's wash file
    # then what they wrote: units moved in from another of your accounts
    # take their cost from it (TJ-0598).
    Stage("holdings", ACCOUNT, "{root}/reports/{a}_holdings.toml",
          (Out("raw"), Out("raw_gains"), Out("raw_base_gains"), File("@ticker_map"), TOBASE)
          + MOVED_COST, when=_native, after=("raw",)),
    Stage("crypto_holdings", ACCOUNT, "{root}/reports/{a}_holdings.toml",
          (Out("gains"), Out("parse"), Tree("venue_books")) + BOOK + MOVED_COST,
          when=_crypto),
    # run._box18_build: the T5 box 18 capital-gains dividends taxjson.toml's
    # [[capital_gains_dividends]] names (lib/cg_dividends `box18_split`), each
    # row's part from its base book, once every account's books are built: an
    # amount is shared over the matching rows of every account, its members
    # (TJ-5651). The summaries below read it; with it, an account's summary is
    # rendered after it, not in the account's own stage.
    Stage("box18", PROJECT, "{work}/box18.json",
          (File("{root}/taxjson.toml"), Out("raw", when=_equity),
           Out("crypto_filled", when=_crypto)) + BOOK, when=box18),
    Stage("sum", ACCOUNT, "{root}/reports/{a}.sum",
          (Out("gains"),) + BOOK + (Tree("sum_diags"), Out("box18", when=box18))),
    # stages._render_wash_outputs: the wash twin, after its pass (split's
    # or wash's every_run); stages.stage_report: the report model once the
    # passes ran, on the basis this run's pass gave it (`washed`).
    Stage("wash_sum", ACCOUNT, "{root}/reports/{a}_wash.sum",
          (File("{work}/{a}_gains_wash.json"),) + BOOK
          + (Tree("wash_sum_diags"), Out("box18", when=box18))),
    Stage("report", ACCOUNT, "{work}/{a}_report.json",
          (Out("gains", when=_not_washed), File("{work}/{a}_gains_wash.json", when=washed))
          + BOOK + (Out("box18", when=box18),)),
    # stages.stage_cross_reports: the reports across accounts. The radar
    # pools every taxable book's gains and counts from today (its sidecar
    # JSON beside it); the COMBINED pair is every row.
    Stage("ccd", PROJECT, "{root}/reports/ccd.rpt", (Tree("cross_gains"),)),
    Stage("leaps", PROJECT, "{root}/reports/leaps.rpt", (Tree("cross_gains"),)),
    Stage("radar", ACCOUNT, "{root}/reports/wash_radar_{a}.rpt", RADAR_READS),
    Stage("radar_combined", PROJECT, "{root}/reports/wash_radar_COMBINED.rpt",
          RADAR_READS),
    Stage("crosslistings", PROJECT, "{root}/reports/crosslistings.rpt",
          (Tree("radar_bases"), File("@sheltered"), File("@ticker_map"), TOBASE)),
    # stages.stage_fees: every parsed book's fees, at the rates
    Stage("fees", PROJECT, "{root}/reports/fees.rpt",
          (Tree("fees_books"), Out("rates"), File("@ticker_map"), TOBASE)),
    # cli/common.py: the full-history gains, built every time a view reads
    # them (once per command). gains_all and gains_all_split share an
    # output: an account the run blended with others is split from their
    # full history, any other is its own (`_gains_all_file`). Bound in
    # cli/common._ON_DEMAND; vouched for as each is built (`at_once`: a view
    # command completes no run), for the sweep's `_vouched`. Each reads the
    # registered accounts' book its pass across accounts reads (`@sheltered`,
    # declared present or absent: pipeline/basis_label._registered_book, TJ-5347).
    Stage("gains_all", ACCOUNT, "{work}/{a}" + _GAINS_ALL_SUFFIX,
          BOOK + (File("{root}/taxjson.toml"),) + GAINS_READS + (File("@sheltered"),)),
    Stage("gains_all_blend", BLEND, "{work}/.{tag}" + _GAINS_ALL_SUFFIX,
          BOOK + (File("{root}/taxjson.toml"),) + GAINS_READS + (File("@sheltered"),)),
    Stage("gains_all_split", ACCOUNT, "{work}/{a}" + _GAINS_ALL_SUFFIX,
          (Out("gains_all_blend"),) + BOOK),
)
TABLE: Dict[str, Stage] = {st.name: st for st in ROWS}
