"""A command whose BOOKS_STATE entry is NONE, and a mode the table lists as
`unchecked`, makes no check of the books because it reads none (cli/
books_state), unless the entry's `why` says what it reads instead; and a
command whose entry is not NONE reads no book before its check. Nothing
held that: `tjs ticker-map --suggest` (TJ-5664), `tjs slip-audit
--import-cra` (TJ-5800), `tjs update-tobase-map` (TJ-5804) and `tjs
format-map`'s move of a dated RENAME line (TJ-5821) each read the books
with no check, under an entry that said they read none, and each was found
only after it shipped; `tjs format-map`'s advice for a legacy JOURNAL line
read the last run's holdings with no check, under a WARN entry whose other
branch checked, and `tjs check-tt` judged an option's INKIND line on work/'s
transfer rows under a NONE entry (TJ-5850).

Each such command runs here as `tjs` does, on its working path, with the
open tracer (tests/_opentrace) in every Python process it starts: no file it
opens to read is under work/ or reports/ of the project (or of any year of
it), but the records `_RECORDS` names, each held by its reason, and, for
`tjs clean` only, its reads `_CLEAN_READS` holds (`_a_clean_read`: each by
lib/records `read_regular`, called by the one reader of that place, the
path at that reader's place; a book's or a report's bytes hashed only:
clean removes one only when its record holds its bytes, TJ-4973) (the
folders themselves may be opened: a descriptor reads no file). The projects:
one a full run built, and a per-year one (2023 run and closed, 2024 run)
for the commands of years (`_YEARS`: a new year, `align`, an opening
snapshot, `compare-versions` of this tree against a copy of itself) and
the modes of an earlier year. The tracer
sees every open of a Python process, whatever the call path: a static
reading of the calls could not (the commands hand modules and objects
around, start tools by name and dispatch through `args.func`; a sound
over-reading of them reaches a book reader from every command but `help`).

What it does not see: a command line not run (each runs once, as `_ARGV`
gives it); a file looked at without being opened (os.stat, os.listdir,
os.scandir, glob: a test of existence); an open for reading and writing at
once (`r+`, `O_RDWR`), which it counts as a write; an open relative to a
directory descriptor (`dir_fd`), which it names from the process's folder;
and the reads of a child that is no Python process (pdftotext, git), or of
a Python child whose environment drops the tracer from PYTHONPATH (a copy's
launcher: `compare-versions` runs each version on a copy of the project, not
on it).

Not run: an entry whose `why` names what it reads (`run` builds the books,
`checklist`'s run-clean step is the check; `unclose-year` compares a frozen
generated crypto_sends.tt with work/'s copy, removing it only when the bytes
are the same), held to a list, and the release and version commands (cli/main `_RELEASE_CMDS`),
which read a git checkout or the installs and never a tax project.

Every entry that is not NONE runs too, each once on its working path
(`_CHECKED_ARGV`), on a project that holds what its readers look for
(`_checked_project`: an IB export whose transfer row states an option's
contract size, so work/ holds its transfer sidecar, and a legacy JOURNAL
line in ticker.map beside the run's holdings reports; the commands of a
lock in `_checked_years`, whose closed year holds a crypto account; made-up
prices, two runs for `tjs compare`), each to its end (its exit code held:
`_CHECKED_EXIT`), and no file under work/ or reports/ is opened before the
check's own first read (`_is_check_read`: the last full run's record, or the
reports the run-clean step reads) in its process, but the records the reads
before it are held to (`_BEFORE_THE_CHECK`) and the gains files' tax year
that a command checks first by its own decision (`_OWN_CHECK_FIRST`). The
same limits as above, and: the order is a process's own (a child reads
after its own check); the check's first read is known by its file, so any
read of the record counts as the check (a reader of the record before the
check proper would pass), and `_OWN_CHECK_FIRST` allows any gains file of
work/ before the check to its commands, not only the year check's reads.

Synthetic data only."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import _hermetic
import _paths
import _style
from _support.cli_checked_books_projects import checked_project, checked_years
from _support.cli_command_runs import _run_project
from _support.years_carryover_folders import _build_years
from _tmpfiles import private_dir

from taxjson.cli import books_state as BS
from taxjson.cli import main as cli_main
from taxjson.lib import json_contract as J
from taxjson.lib.dispatch import python_module_argv
from taxjson.lib.fingerprint_record import FINGERPRINT_FILE

TRACER = _paths.TESTS / "_opentrace"
_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQA.TO 10 CAD 100.00 -1000.00 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQA.TO -5 CAD 110.00 550.00 0\n")
# A made-up positions report `tjs opening` reads (lib/positions_reports).
_POSITIONS = ("positions.toml", '[meta]\naccount = "99900099"\nas_of = "2023-12-29"\n\n'
              '[[holding]]\nsymbol = "ZZQE.TO"\nquantity = 5\ncurrency = "CAD"\n'
              'total_cost = 50.0\n')
# The year folder of the per-year project a command or mode runs in.
_YEARS = {"years": "2024", "new-year": "2024", "align": "2024", "opening": "2024",
          "compare-versions": "2024", "amt YEAR": "2024"}
# The command line of a command or mode, where its name is not enough:
# what it needs to run its working path. (`compare-versions`: `_cv_argv`.)
_ARGV = {"init": ("init", "made-up-new", "--country", "canada"),
         "new-year": ("new-year", "2025"), "align": ("align", "--from", "2023"),
         "migrate": ("migrate", "--dry-run"), "fetch": ("fetch", "--list", "--json"),
         "clean": ("clean", "--dry-run"), "opening": ("opening", "margin", _POSITIONS[0]),
         "amt YEAR": ("amt", "2023")}
# What may be read under work/ and reports/ by a command that reads no
# books, by its path in the year's folder: {path: why}. None holds a figure.
_RECORDS = {
    "work/.deps/run.json": "the last run's list of what it wrote: `clean` removes only what "
                           "is taxjson's (lib/clean `known`)",
    "work/.inputs_fingerprint.json": "the last full run's record of what it read: `years` "
                                     "says what changed since each year's run "
                                     "(lib/checklist `inputs_changed`)",
    "work/filed_check.state": "check-filed's record of how it ended: `years` says a filed "
                              "year's last check (lib/project_layout `filed_check`)",
}

# `tjs clean`'s reads under work/ and reports/ (lib/clean, TJ-4973), none
# taking a figure: each opened by lib/records `read_regular` (the event's
# `at`), called by one reader (its `via`), the path (from work/ or reports/)
# at that reader's place: {caller frame prefix: (the paths, why)}. A book's
# or a report's bytes are hashed only (`vouched` and clean's `_unproven` call
# `read_regular` without `keep`: `test_the_hashers_keep_no_bytes`).
_CLEAN_READER = "lib/records.py:read_regular:"
_CLEAN_READS = {
    "lib/records.py:vouched:": (r"(work|reports)/[^/]+", "a file of work/ or reports/: its "
                                "bytes hashed and the hash held against its own record's"),
    "lib/clean.py:_unproven:": (r"(work|reports)/[^/]+", "the same file, when it could not "
                                "be read: whether it can be (hashed only)"),
    "lib/records.py:read_strict:": (r"work/\.deps/(reports/)?[^/]+",
                                    "a file of the records' folder, read as a record"),
    "lib/records.py:files_written:": (r"work/\.files_written",
                                      "the list of the files taxjson wrote: hashes alone"),
}


def _a_clean_read(name: str, top: Path, e: dict) -> bool:
    """Whether the open `e` of the command `name` is one `_CLEAN_READS`
    holds: `tjs clean`'s, by `read_regular`, through a reader at its own
    place (callee and caller both matched, and the path)."""
    if name != "clean" or not str(e.get("at") or "").startswith(_CLEAN_READER):
        return False
    try:
        parts = Path(e["path"]).relative_to(os.path.realpath(top)).parts
    except ValueError:
        return False
    at = next((i for i, p in enumerate(parts[:2]) if p in ("work", "reports")), None)
    rel = "/".join(parts[at:]) if at is not None else ""
    via = str(e.get("via") or "")
    return any(via.startswith(k) and re.fullmatch(pat, rel) is not None
               for k, (pat, _why) in _CLEAN_READS.items())


_BASE = {}


def setUpModule():
    """A project a full run built; a per-year one (2023 run and closed,
    2024 run); and, for `compare-versions`, a HOME whose versions folder
    holds a copy of this tree and a development checkout of it."""
    _BASE["root"] = _run_project(Path(private_dir(prefix="taxjson-unchecked-")),
                                 trades=_TRADES)
    top = Path(private_dir(prefix="taxjson-unchecked-")) / "years"
    _build_years(top, {}, {2023: ("ZZQC", 520.0), 2024: ("ZZQD", 450.0)}, close=(2023,))
    _BASE["years"] = top


def _versions() -> tuple:
    """(the environment `compare-versions` runs in, its command line): a
    HOME with made-up rates whose versions folder holds a copy of this tree
    under its own version's tag, as the installer leaves one (its marker,
    the installer's shim, a launcher), the manager a `tjs` of this tree on
    PATH, and a development checkout whose launcher runs this tree too."""
    import re
    from taxjson.lib import channels as ch
    from taxjson.lib import versions as vs
    if "versions" in _BASE:
        return _BASE["versions"]
    d = Path(private_dir(prefix="taxjson-unchecked-cv-"))
    home = d / "home"
    env = _hermetic.home_env(str(home))
    launcher = ("#!/bin/sh\nPYTHONPATH=" + str(_paths.SRC) + "\nPYTHONDONTWRITEBYTECODE=1\n"
                "export PYTHONPATH PYTHONDONTWRITEBYTECODE\n"
                "exec " + " ".join(python_module_argv("taxjson.bin.taxjson_run"))
                + ' "$' + '@"\n')
    shim = re.search(r"<<'SHIM'\n(.*?\n)SHIM\n", (_paths.REPO / "install.sh").read_text(
        encoding="utf-8"), re.S).group(1)
    tjs = d / "bin" / "tjs"
    tjs.parent.mkdir()
    tjs.write_text(launcher, encoding="utf-8")
    tjs.chmod(0o755)
    said = subprocess.run([str(tjs), "--version"], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=True)
    tag = "v" + said.stdout.split()[-1]
    copy = Path(env["XDG_DATA_HOME"]) / "taxjson-versions" / tag
    for folder, text in ((copy / "venv" / "bin", launcher), (copy / "bin", shim),
                         (d / "dev" / "venv" / "bin", launcher)):
        folder.mkdir(parents=True)
        (folder / "tjs").write_text(text, encoding="utf-8")
        (folder / "tjs").chmod(0o755)
    (copy / ch.PINNED_MARKER).write_text(tag + "\n", encoding="utf-8")
    (copy.parent / vs.MANAGER_PTR).write_text(f"{tjs}\n", encoding="utf-8")
    (d / "dev" / ".git").mkdir()
    env.update(PATH=f"{tjs.parent}:/usr/bin:/bin", TAXJSON_DEV_DIR=str(d / "dev"))
    _BASE["versions"] = (env, ("compare-versions", "dev", tag))
    return _BASE["versions"]


def _copy(name: str) -> tuple:
    """(the folder the command runs in, the copy's top folder): the
    per-year project's year `_YEARS` names, else the single one."""
    year = _YEARS.get(name)
    to = Path(private_dir(prefix="taxjson-unchecked-")) / ("years" if year else "p")
    shutil.copytree(_BASE["years" if year else "root"], to, symlinks=True)
    root = to / year if year else to
    if name == "opening":
        (root / _POSITIONS[0]).write_text(_POSITIONS[1], encoding="utf-8")
    return root, to


def _held() -> dict:
    """{command or mode: the entry's command}: every NONE entry with no `why`
    but the release and version commands, and every `unchecked` mode."""
    out = {c: c for c, r in BS.BOOKS_STATE.items()
           if r.state == BS.NONE and not r.why and c not in cli_main._RELEASE_CMDS}
    out.update({o: J.command_of(o) for r in BS.BOOKS_STATE.values() for o in r.unchecked})
    return out


def _of_the_books(top: Path, path: str) -> bool:
    """`path` is a file under work/ or reports/ of the project at `top`, or
    of a year folder of it, and no record `_RECORDS` holds. The folder
    itself opened (a descriptor of it: `compare-versions` checks it is
    private) reads no file."""
    try:
        parts = Path(path).relative_to(os.path.realpath(top)).parts
    except ValueError:
        return False
    at = next((i for i, p in enumerate(parts[:2]) if p in ("work", "reports")), None)
    return (at is not None and len(parts) > at + 1
            and "/".join(parts[at:]) not in _RECORDS)


def _traced(root: Path, argv: tuple, trace: Path, env_extra: dict):
    """`tjs argv` in `root`, every Python process of it traced into `trace`:
    (the exit code, stderr, each process's events, in its order, each
    with the process's `proc`)."""
    trace.mkdir()
    env = _style.env(TAXJSON_WIDTH=0, TAXJSON_TRACE_OPENS=str(trace), **env_extra)
    env.pop("TAXJSON_DISPATCH", None)
    env["PYTHONPATH"] = os.pathsep.join([str(TRACER), env["PYTHONPATH"]])
    r = subprocess.run(python_module_argv("taxjson.bin.taxjson_run", list(argv)), cwd=root,
                       capture_output=True, text=True, env=env, timeout=900, umask=0o077,
                       stdin=subprocess.DEVNULL, check=False)
    events = [dict(json.loads(line), proc=p.stem) for p in sorted(trace.iterdir())
              for line in p.read_text(encoding="utf-8").splitlines()]
    return r.returncode, r.stderr, events


class TestNoUncheckedCommandReadsTheBooks(unittest.TestCase):

    def test_the_entries_that_say_what_they_read(self):
        # A NONE entry this test does not run names what it reads in its
        # `why`: these, each a decision (a new one is added here on purpose).
        self.assertEqual(sorted(c for c, r in BS.BOOKS_STATE.items()
                                if r.state == BS.NONE and r.why),
                         ["checklist", "crypto-sends", "elections", "run", "unclose-year"])

    def test_the_held_commands(self):
        held = _held()
        # The NONE entries every reading of the table holds, and the one
        # mode of an earlier year's lock.
        self.assertLessEqual({"init", "years", "format", "clean", "tax-logic", "help",
                              "new-year", "align", "opening", "compare-versions",
                              "amt YEAR"}, set(held))
        self.assertLessEqual(set(_ARGV) | set(_YEARS), set(held))
        self.assertFalse(set(held) & {"run", "checklist", "deploy", "promote", "install"})

    def test_each_opens_no_book(self):
        for name, cmd in sorted(_held().items()):
            with self.subTest(command=name):
                root, top = _copy(name)
                argv, env = _ARGV.get(name, (name,)), {}
                if name == "compare-versions":
                    env, argv = _versions()
                trace = Path(private_dir(prefix="taxjson-unchecked-trace-")) / "trace"
                code, err, events = _traced(root, argv, trace, env)
                self.assertEqual(code, 0, err[-1500:])
                read = sorted({(e["path"], e.get("at"), e.get("via")) for e in events
                               if e["ev"] == "open" and not e["write"]
                               and _of_the_books(top, e["path"])
                               and not _a_clean_read(name, top, e)})
                self.assertEqual(read, [], f"tjs {' '.join(argv)} read the books with no check "
                                           f"of them; its entry says it reads none")


class TestCleansReads(unittest.TestCase):
    """`_CLEAN_READS` holds `tjs clean`'s own reads, and nothing else: not
    another command's, not another reader's, not a read of a book at a
    record's reader."""

    def test_the_hashers_keep_no_bytes(self):
        import ast
        for path, fn in (("lib/records.py", "vouched"), ("lib/clean.py", "_unproven_why")):
            tree = ast.parse((_paths.SRC / "taxjson" / path).read_text(encoding="utf-8"))
            f = next(n for n in ast.walk(tree)
                     if isinstance(n, ast.FunctionDef) and n.name == fn)
            calls = [c for c in ast.walk(f) if isinstance(c, ast.Call)
                     and (getattr(c.func, "attr", None) or getattr(c.func, "id", None))
                     == "read_regular"]
            self.assertTrue(calls, fn)
            for c in calls:
                self.assertEqual([k.arg for k in c.keywords], [], fn)
                self.assertEqual(len(c.args), 1, fn)

    def test_only_cleans_own_reads(self):
        top = Path("/p")
        rr = _CLEAN_READER + "134"

        def ev(path, at, via):
            return {"path": f"/p/{path}", "at": at, "via": via}
        held = [ev("work/margin_gains.json", rr, "lib/records.py:vouched:248"),
                ev("reports/fees.rpt", rr, "lib/records.py:vouched:248"),
                ev("reports/fees.rpt", rr, "lib/clean.py:_unproven:915"),
                ev("work/.deps/reports/fees.rpt.json", rr, "lib/records.py:read_strict:201"),
                ev("work/.deps/notes.txt", rr, "lib/records.py:read_strict:201"),
                ev("work/.deps/run.json", rr, "lib/records.py:read_strict:201"),
                ev("work/.files_written", rr, "lib/records.py:files_written:74")]
        for e in held:
            self.assertTrue(_a_clean_read("clean", top, e), e)
        refused = [
            # A figure read in the hasher itself (the gains file parsed
            # inside lib/records).
            ev("work/margin_gains.json", "lib/records.py:vouched:250", "lib/clean.py:_plan_work:600"),
            # The same read by another command.
            *[dict(e, _cmd="list") for e in held[:1]],
            # A record's reader reading a book or a report.
            ev("work/margin_gains.json", rr, "lib/records.py:read_strict:201"),
            ev("reports/margin.sum", rr, "lib/records.py:read_strict:201"),
            ev("work/margin_gains.json", rr, "lib/records.py:files_written:74"),
            # A hash of a file deeper than the reader's place.
            ev("work/sub/margin_gains.json", rr, "lib/records.py:vouched:248"),
            # Another reader of lib/clean's.
            ev("work/margin_gains.json", rr, "lib/clean.py:_plan_work:600")]
        for e in refused:
            self.assertFalse(_a_clean_read(e.pop("_cmd", "clean"), top, e), e)


# The checked commands run in the per-year project, by year folder: those
# that read a lock (the prior year's record, the year's own).
_CHECKED_YEARS = {"amt": "2024", "carryover": "2024", "estimate": "2024", "handoff": "2024",
                  "instalments": "2024", "sum": "2024", "close-year": "2024",
                  "check-filed": "2023"}
# What a checked command needs on its command line to run its working path.
_CHECKED_ARGV = {"buy-check": ("buy-check", "ZZQA.TO"), "sell-check": ("sell-check", "ZZQA.TO"),
                 "reconcile-slips": ("reconcile-slips", "slips.csv"),
                 "close-year": ("close-year", "--yes"), "ticker-map": ("ticker-map", "--suggest"),
                 "stress": ("stress", "-10", "--benchmark", "ZZQA.TO"),
                 "plot-tax": ("plot-tax", "--province", "ON"),
                 "handoff": ("handoff", "--prior", "../2023/filed/2023.json")}
# The exit code of each checked command on its project, where it is not 0:
# every one runs its working path to its end (one that stops early, before
# its reads, would hold nothing). {command: (code, why)}.
_CHECKED_EXIT = {"reconcile-slips": (1, "a finding: the made-up slip file lacks the option's "
                                        "disposition (MISSING_FROM_SLIP)")}
# A read that is the check's own first (the order is the process's): the
# last full run's record (every check of the books' age, the other
# country's books, another taxjson's), or a report of the run read by the
# run-clean step (lib/checklist `_read_sums`, under `d_run_clean`).
_FINGERPRINT = f"work/{FINGERPRINT_FILE}"
# What may be read under work/ and reports/ before the check, by its path in
# the year's folder: the records `_RECORDS` holds, these, and an output's
# record of what it was built from (work/.deps/, lib/records). None holds a
# figure of the books.
_BEFORE_THE_CHECK = dict(_RECORDS, **{
    "work/skipped_accounts.json": "the last run's list of the accounts it skipped for an "
                                  "empty folder: the commands that name them say so first "
                                  "(cli/common `_accounts_skipped_for_no_inputs`)"})
# A read of the books that is part of their check, held by the frame that
# makes it (an event's `at` or `via`): {frame prefix: why}.
_CHECK_READERS = {
    "lib/report_model.py:_sha256:": "the stale-wash check's hashes, among them the wash file's "
                                    "against its record (lib/report_model `wash_replaced`, "
                                    "backlog TJ-6000): the books' check, before any figure",
    "lib/report_model.py:wash_replaced:": "the same check reading a wash file that is not the "
                                          "recorded one, to tell a replaced file from a damaged one"}
# A command that checks the gains files' tax year first, by its own design
# (cli/books_checks `_artifact_year_mismatch`, a check of the books too: a
# gains file built for another year stops it, or is said, before the run
# state): {command: why}. It reads the gains files, nothing else, before.
_OWN_CHECK_FIRST = {
    "close-year": "the gains files' tax year is among its own refusals, before the "
                  "run state (cli/file `_close_year_refusals`)",
    "plot-tax": "after its config, year and gains-file checks (its entry's `why`): the "
                "gains files' tax year, then the run state (cli/summaries `cmd_plot_tax`)"}


def _checked_project() -> Path:
    """The project the checked commands read (built once,
    _support/cli_checked_books_projects `checked_project`)."""
    if "checked" not in _BASE:
        _BASE["checked"] = checked_project(
            Path(private_dir(prefix="taxjson-checked-")) / "p")
    return _BASE["checked"]


def _checked_years() -> Path:
    """The per-year project of the commands that read a lock (built once,
    `checked_years`: 2023 closed with a crypto account, 2024 run)."""
    if "checked_years" not in _BASE:
        _BASE["checked_years"] = checked_years(
            Path(private_dir(prefix="taxjson-checked-")) / "years")
    return _BASE["checked_years"]


def _checked_copy(cmd: str) -> tuple:
    """(the folder a checked command runs in, the copy's top folder)."""
    year = _CHECKED_YEARS.get(cmd)
    base = _checked_years() if year else _checked_project()
    to = Path(private_dir(prefix="taxjson-checked-")) / base.name
    shutil.copytree(base, to, symlinks=True)
    return (to / year if year else to), to


def _is_check_read(e: dict, path: str) -> bool:
    """`path` (`_of_the_books`' name of the event's file) is the check's own
    first read: the last full run's record, or a run report the run-clean
    step reads."""
    return (path == _FINGERPRINT
            or (path.startswith("reports/") and path.endswith(".sum")
                and str(e.get("at") or "").split(":")[1:2] == ["_read_sums"]))


def _book_path(top: Path, path: str) -> str:
    """The event's file under work/ or reports/ of a year (or of the
    project at `top`), as `_RECORDS` names it; "" for any other."""
    try:
        parts = Path(path).relative_to(os.path.realpath(top)).parts
    except ValueError:
        return ""
    at = next((i for i, p in enumerate(parts[:2]) if p in ("work", "reports")), None)
    return "/".join(parts[at:]) if at is not None and len(parts) > at + 1 else ""


def _before_the_check(cmd: str, top: Path, events: list) -> tuple:
    """(each file under work/ or reports/ a process of `cmd` opened to read
    before its check's own first read, with where; every such file read
    after it). A record (`_BEFORE_THE_CHECK`, work/.deps/) never counts; a
    gains file does not for a command of `_OWN_CHECK_FIRST`."""
    early, later = [], set()
    procs: dict = {}
    for e in events:
        procs.setdefault(e["proc"], []).append(e)
    for evs in procs.values():
        checked = False
        for e in evs:
            if e["ev"] != "open" or e["write"]:
                continue
            path = _book_path(top, e["path"])
            if not path or any(str(e.get(k) or "").startswith(tuple(_CHECK_READERS))
                               for k in ("at", "via")):
                continue
            checked = checked or _is_check_read(e, path)
            if (path in _BEFORE_THE_CHECK or path.startswith("work/.deps/")
                    or (cmd in _OWN_CHECK_FIRST and path.startswith("work/")
                        and "_gains" in path and path.endswith(".json"))):
                continue
            if checked:
                later.add(path)
            else:
                early.append((path, e.get("at"), e.get("via")))
    return early, later


class TestNoCheckedCommandReadsTheBooksBeforeItsCheck(unittest.TestCase):
    """Every entry that is not NONE, on a project that holds what its
    readers look for: no book opened before the check's own first read."""

    def test_the_decisions(self):
        # Each a command the table warns or refuses for; a new one is
        # added here on purpose.
        checked = {c for c, r in BS.BOOKS_STATE.items() if r.state != BS.NONE}
        self.assertLessEqual(set(_CHECKED_YEARS) | set(_CHECKED_ARGV) | set(_OWN_CHECK_FIRST),
                             checked)
        self.assertEqual(sorted(_OWN_CHECK_FIRST), ["close-year", "plot-tax"])

    def test_each_reads_the_books_after_its_check(self):
        reads = {}
        for cmd, rule in sorted(BS.BOOKS_STATE.items()):
            if rule.state == BS.NONE:
                continue
            with self.subTest(command=cmd):
                root, top = _checked_copy(cmd)
                trace = Path(private_dir(prefix="taxjson-checked-trace-")) / "trace"
                code, err, events = _traced(root, _CHECKED_ARGV.get(cmd, (cmd,)), trace, {})
                self.assertEqual(code, _CHECKED_EXIT.get(cmd, (0,))[0], err[-1500:])
                early, reads[cmd] = _before_the_check(cmd, top, events)
                self.assertEqual(early, [], f"tjs {cmd} (exit {code}) read the books before "
                                            f"its check of them: {err[-600:]}")
        # The readers the re-read found (TJ-5850) had their files to read.
        self.assertIn("reports/margin_holdings.toml", reads.get("format-map", ()))
        self.assertIn("work/margin_ib_transfers.json", reads.get("check-tt", ()))
