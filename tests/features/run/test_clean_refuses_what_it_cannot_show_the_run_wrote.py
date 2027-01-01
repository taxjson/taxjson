"""`tjs clean` removes a stage's output only when its own record shows the
run wrote it as it is now; when any file cannot be shown, it refuses and
removes nothing (lib/clean `Refused`, backlog TJ-4973).

- A stage's output (a book in work/, a report in reports/, a file a record
  names) goes only when its record (lib/records `vouched`: the completed
  run's hash, or the hash a stopped run's stage noted; the rates file
  work/to_base.csv the completed run's alone, TJ-6188) holds its bytes,
  read as a regular file, no link followed. A report of yours saved under a
  run's name (`fees.rpt`), a book changed since or without its record, a
  link, a folder, a pipe or an unreadable file at an output's name: exit 2,
  nothing removed (stdout empty, `--dry-run` and `--json` alike), each
  named with why, and what to do. A fresh run's files all go.
- The records' folder (work/.deps/): the last run's list, records of the
  shape a run writes, and a real reports/ folder of them; anything else
  there (a file of yours, a format alone, a third level of reports/, a
  bump or a temp, a .tt, a link at the folder, JSON nested too deeply to
  read, in any record the field the run's list holds when the run kept an
  earlier run's rates, or that list's of another type) refuses the same
  way. A record goes with its output, or when that is gone.
- From a year folder, the settings of the year folders beside it are read:
  another year's holdings file in this year's reports/ or in the export
  refuses (exit 2, nothing removed), as from the folder holding the years;
  so do another year's settings that cannot be read, a folder holding the
  years that cannot be listed, a year that is a link or cannot be looked
  into, this year reached through a link, a setting naming no path it can
  check (a date among the holdings files, a NUL, a number, a table) and a
  taxjson.toml that is no regular file (a pipe). A year's name that is no
  folder (a file, a link to one or to nothing) is no year.
- A folder made where a file was planned is never removed: left, named.
- The run is main's. After a completed run nothing refuses: the
  registered accounts' book a
  run writes for an in-kind contribution alone has no record and goes by
  its name, as before (lib/clean BY_NAME_OUTPUTS); the last run's list of
  a run that stopped for elections or under `--strict` (the checks of its
  passes alone) is the run's, and after such a stop the clean refuses the
  rates file alone (only that run's note holds its bytes), naming it, until
  a completed run or the file moved out of work/ (TJ-6188); the record of
  an input whose name holds a backslash is a record, while the conversion
  and the notes beside it stay, as before; a manifest.tt's conversion stays, as before (an older
  layout's name for your elections). After a stopped run the clean may
  refuse, naming the file, with what to do, until a completed run: a run
  stopped (Ctrl-C) after a stage wrote its output and before its record
  noted it leaves it with no record, and a run stopped (--strict) after a
  step rewrote a book (a USD adjustment restated, an IB corporate action
  renamed by ticker.map) leaves a record of the bytes before; a stage
  stopped claims no file. An input name too long for its record (222
  letters) has none, as before: the clean refuses its conversion. The
  in-kind book of a run whose registered account is gone goes to
  work/kept/, as before. work/.deps/ is taxjson's records' folder: the run
  writes a record over whatever is at its place, so a book put back after
  the run reads as replaced and every filing command refuses it or gives
  the rebuilt figure; a file of yours where the run writes no record, or
  put there after the run, the clean refuses, naming it.
- What main kept stays: a file of yours beside a conversion, after a
  failed or stopped run or a rename (the final re-check's P1s); a book a
  step rewrote before a stop and the notes beside it, a conversion put back
  beside a record of yours, and an account's earlier books the strict check
  stops on (the fifth review's P1s): each ends as main ends it.
- The refusal's text: a short heading, each file and why as a data line
  (one too long for a line: its path, then its why), one thing to do
  (docs/output-style.md's budget).
- The reviews' cases (first pass 1, 2, 12 and 13): the clean refuses and
  leaves the project as it was, so what follows runs as without it; (third
  pass 24 and 26) a draft or an edit in the comparison copy stays where it
  is, out of the inputs, and the filing figure is as before.

All data synthetic."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_clean_files import exported, files, plant, written
from _support.cli_command_runs import REPO, _run_project, _tjs
from _support.ib_merger_election import _SSL_RGLD_CSV
from _support.transfer_in_kind import _ib
from _tmpfiles import private_dir

from taxjson.lib import clean as CL
from taxjson.lib import out as OUT
from taxjson.lib import records as R
from taxjson.pipeline import run_state
from taxjson.pipeline import stage_table as ST

_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1000 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZQ.TO -4 CAD 90 360 0\n")
_SECOND = ("BUYSELL 2025-01-06 10:00:00 ZZB.TO 1 CAD 10 -10 0\n"
           "BUYSELL 2025-03-06 10:00:00 ZZB.TO -1 CAD 15 15 0\n")
_FEES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1001 1\n"
         "BUYSELL 2025-03-06 10:00:00 ZZQ.TO -4 CAD 90 359 1\n")
# A USD adjustment the run restates in the native book (the rates below),
# and a rename it never uses (--strict stops on it).
_USD_TRADES = ("BUYSELL 2025-01-06 10:00:00 ZZQ.TO 10 CAD 100 -1000 0\n"
               "ADJUST 2025-02-03 10:00:00 ZZQ.TO USD -10 type=roc\n"
               "RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
_RATES = ('{"_coverage": {"boc:USDCAD": [["2017-01-03", "2026-12-21"]]}, '
          '"_boc": {"USDCAD": {"obs": {"2025-02-03": 1.25}}}}\n')
_FIX = ("Left by a stopped run or an older taxjson: run the command its "
        "line names, then `tjs clean`. Others: move them out.")
# `tjs run`, stopped as Ctrl-C stops it (KeyboardInterrupt) the moment the
# stage writing the output named first has written it, before its record
# notes it (pipeline/stage_table `execute`, pipeline/stages
# `stage_in_kind_context`).
_STOPPED = ("import runpy, sys\n"
            "from pathlib import Path\n"
            "from taxjson.pipeline import stage_table as ST, stages\n"
            "name, noted = sys.argv.pop(1), ST.record_written\n"
            "def _stop(out):\n"
            "    if Path(out).name == name:\n"
            "        raise KeyboardInterrupt\n"
            "    noted(out)\n"
            "ST.record_written = stages.record_written = _stop\n"
            "runpy.run_module('taxjson.bin.taxjson_run', run_name='__main__',"
            " alter_sys=True)\n")


def _canada(trades: str, tt: str = "trades.tt") -> Path:
    """A project of one taxable account, `margin`, with `trades` in `tt`."""
    root = Path(private_dir()) / "p"
    plant(root / "taxjson.toml",
          '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
          'source_currencies = []\n\n[accounts.margin]\ntype = "taxable"\n')
    plant(root / "inputs/margin" / tt, trades)
    return root


def _usd_project() -> tuple:
    """A project whose USD adjustment the run restates in the native book
    (the rates in a HOME of its own), and a rename it never uses:
    (project, the environment that gives the rates)."""
    root = _canada(_USD_TRADES)
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace(
        "source_currencies = []", 'source_currencies = ["USD"]'), encoding="utf-8")
    home = Path(private_dir()) / "home"
    plant(home / ".currency_price_cache.json", _RATES)
    return root, {"HOME": str(home)}


def _merger_project(test: unittest.TestCase) -> Path:
    """A project whose IB merger ticker.map renames, its election made
    (the run that asked for it exits 3), and a rename no run uses."""
    root = _canada("RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
    plant(root / "inputs/margin/ib.csv",
          _SSL_RGLD_CSV.replace("ABG", "ZZG").replace("ABH", "ZZH"))
    plant(root / "ticker.map", "EXTRACT ZZG | CAD | ZZGX.TO\n")
    r = _tjs(root, "run", "--no-input")
    test.assertEqual(r.returncode, 3, r.stderr[-2000:])
    pending = json.loads((root / "work/margin_pending_elections.json").read_text(
        encoding="utf-8"))["pending"]
    r = _tjs(root, "elections", "margin", "--set",
             f"{pending[0]['event_id']}=taxable_disposition")
    test.assertEqual(r.returncode, 0, r.stderr)
    return root


def _annotated(rp: Path) -> None:
    """A record of the run's, a field of yours added to it."""
    doc = json.loads(rp.read_text(encoding="utf-8"))
    rp.write_text(json.dumps(dict(doc, notes="old book")) + "\n", encoding="utf-8")


def _renamed(root: Path, old: str, new: str) -> None:
    """The account `old` renamed `new`: its inputs' folder and its table."""
    os.rename(root / "inputs" / old, root / "inputs" / new)
    toml = root / "taxjson.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace(
        f"accounts.{old}", f"accounts.{new}"), encoding="utf-8")


def _deep(test: unittest.TestCase, top: Path, n: int = 1050) -> Path:
    """`top`, a folder of the user's `n` folders deep (past Python's
    recursion limit), made a level at a time and removed the same way when
    the test ends; its deepest folder."""
    top.mkdir(parents=True)
    q = top
    for _ in range(n):
        q = q / "d"
        q.mkdir()

    def gone(q: Path = q) -> None:      # (shutil.rmtree recurses a level a frame)
        while q != top.parent:
            if q.is_dir():
                for f in q.iterdir():
                    if not f.is_dir():
                        f.unlink()
                q.rmdir()
            q = q.parent
    test.addCleanup(gone)
    return q


def _said(path: str, why: str = "") -> "re.Pattern[str]":
    """The refusal's data line for `path`: the path, a colon, its why."""
    return re.compile(rf"(?m)^ *{re.escape(path)}: +{re.escape(why)}")


def _stopped_rates_refused(tc: unittest.TestCase, root: Path, *, move: bool = False) -> None:
    """After a run that stopped: `tjs clean`, a dry run and a real one,
    refuses work/to_base.csv alone (only that run's note holds its bytes,
    TJ-6188), exit 2, nothing removed; `move`: then moved out of the
    project, as the refusal says."""
    before = files(root)
    for args in (("--dry-run",), ()):
        r = _tjs(root, "clean", *args)
        tc.assertEqual(r.returncode, 2, r.stderr)
        tc.assertRegex(r.stderr, _said("work/to_base.csv",
                                       "noted only by a `tjs run` that did not complete"))
        tc.assertEqual(len(re.findall(r"(?m)^ *work/\S+: ", r.stderr)), 1, r.stderr)
        tc.assertIn(_FIX, r.stderr)
    tc.assertEqual(files(root), before)
    if move:
        os.replace(root / "work/to_base.csv", root.parent / "to_base.csv.saved")


class _Ran(unittest.TestCase):
    """One project of one taxable account, built by `tjs run` once; each
    test cleans its own copy."""

    ran: Path

    @classmethod
    def setUpClass(cls):
        cls.ran = _run_project(Path(private_dir()), trades=_TRADES)

    def project(self) -> Path:
        root = Path(private_dir()) / "p"
        shutil.copytree(self.ran, root, symlinks=True)
        return root

    def refused(self, root: Path, named: dict, *args: str, where: Path = None) -> str:
        """`tjs clean` in `where` (default `root`) refuses: exit 2, nothing
        on stdout, nothing under `root` changed, each path of `named` on a
        line with its why."""
        before = files(root)
        r = _tjs(where or root, "clean", *args)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("nothing was removed", r.stderr)
        for path, why in named.items():
            self.assertRegex(r.stderr, _said(path, why))
        self.assertEqual(files(root), before, "nothing removed")
        return r.stderr


class TestARunsOutputGoesOnlyAsItsRecordSays(_Ran):

    def test_a_fresh_runs_files_all_go(self):
        root = self.project()
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout)
        self.assertGreater(doc["files"], 50)
        self.assertEqual(doc["not_written"], [])
        for d in ("work", "reports"):
            self.assertFalse((root / d).exists(), d)

    def test_a_commands_own_file_names_that_command(self):
        """The checklist's verdicts an older taxjson wrote (no note): its line
        names `tjs checklist --run`, which notes them again; the run's
        outputs still name `tjs run` (TJ-6186)."""
        root = self.project()
        plant(root / "work/checklist_results.json", '{"schema_version": 1}\n')
        plant(root / "reports/fees.rpt", "my own fees notes\n")
        said = self.refused(root, {
            "work/checklist_results.json": "no record says `tjs checklist --run` wrote it",
            "reports/fees.rpt": "changed since `tjs run` wrote it"})
        self.assertIn(_FIX, said)

    def test_a_report_saved_under_a_runs_name_refuses(self):
        """TJ-4973 point 9: a fees.rpt of yours, in every form of the
        command."""
        root = self.project()
        plant(root / "reports/fees.rpt", "my own fees notes\n")
        for args in ((), ("--dry-run",), ("--json",), ("--dry-run", "--json")):
            with self.subTest(args=args):
                said = self.refused(root, {"reports/fees.rpt":
                                           "changed since `tjs run` wrote it"}, *args)
                self.assertIn(_FIX, said)
                self.assertIn("cannot show that 1 file is as `tjs run` wrote it: "
                              "nothing was removed", said)

    def test_the_refusal_keeps_to_the_budget(self):
        """Three files: a heading, the three as data lines, one thing to
        do (docs/output-style.md, rule 4); every path and why shown."""
        root = self.project()
        named = ("work/margin_base.json", "reports/margin.sum", "reports/margin_holdings.toml")
        for rel in named:
            with open(root / rel, "a", encoding="utf-8") as f:
                f.write("notes\n")
        r = _tjs(root, "clean", env_extra={"TAXJSON_WIDTH": "120"})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertRegex(r.stderr, r"\AError:\s+cannot show that 3 files are as `tjs run` "
                         r"wrote them: nothing was removed\n")
        for rel in named:
            self.assertRegex(r.stderr, _said(rel, "changed since `tjs run` wrote it"))
        self.assertEqual(OUT.prose_lines(r.stderr)[1:], [_FIX], r.stderr)
        self.assertEqual(OUT.lint(r.stderr, 120), [], r.stderr)

    def test_a_long_path_keeps_the_others_to_one_line(self):
        """One path too long for a line with its why is its path, then its
        why (whole: never cut where a line would wrap it); the others stay
        a line each, within the budget."""
        for n in (80, 95, 221):
            with self.subTest(n=n):
                root = Path(private_dir()) / "p"
                plant(root / "taxjson.toml",
                      '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
                      'source_currencies = []\n[accounts.margin]\ntype = "taxable"\n')
                plant(root / "inputs/margin" / ("Z" * n + ".tt"), _FEES)
                self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
                long_ = f"work/margin_tt_{'Z' * n}.json"
                named = ("work/margin_base.json", long_, "reports/margin.sum")
                for rel in named:
                    with open(root / rel, "a", encoding="utf-8") as f:
                        f.write("notes\n")
                r = _tjs(root, "clean", env_extra={"TAXJSON_WIDTH": "120"})
                self.assertEqual(r.returncode, 2, r.stderr)
                why = "changed since `tjs run` wrote it"
                for rel in named[0::2]:
                    self.assertRegex(r.stderr, rf"(?m)^{re.escape(rel)}: +{re.escape(why)}$")
                self.assertIn(f"\n{long_}:\n{why}\n", r.stderr)
                prose = OUT.prose_lines(r.stderr)
                self.assertEqual(prose[1:], [f"{long_}:", why, _FIX], r.stderr)
                self.assertLessEqual(len(prose), 6)
                self.assertEqual(OUT.lint(r.stderr, 120), [], r.stderr)

    def test_a_book_changed_or_without_its_record_refuses(self):
        root = self.project()
        with open(root / "work/margin_gains.json", "a", encoding="utf-8") as f:
            f.write("\n")
        (root / "work/.deps/margin_base.json.json").unlink()
        # A record a run writes holding no hash of the bytes (another
        # module's field alone) vouches for nothing.
        R.write_record(root / "work/margin_raw.json",
                       {"wash": {"blend": "synthetic", "wash": None, "inputs": {}}})
        self.refused(root, {"work/margin_gains.json": "changed since `tjs run` wrote it",
                            "work/margin_base.json": "no record says `tjs run` wrote it",
                            "work/margin_raw.json": "no record says `tjs run` wrote it"})

    def test_what_a_stopped_run_wrote_goes(self):
        """The hash a stopped run's stage noted (PENDING) is the run's."""
        root = self.project()
        out = root / "work/margin_gains.json"
        R.write_record(out, {R.PENDING: R.sha256_file(out)})
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(out.exists())

    def test_a_link_a_folder_a_pipe_or_an_unreadable_file_refuses(self):
        root = self.project()
        os.replace(root / "work/margin_raw.json", root / "raw_saved.json")
        (root / "work/margin_raw.json").symlink_to("../raw_saved.json")
        (root / "reports/leaps.rpt").unlink()
        plant(root / "reports/leaps.rpt/mine.txt")
        (root / "reports/margin_wash.sum").unlink()
        os.mkfifo(root / "reports/margin_wash.sum")
        # A folder of yours a record names (its name the record's output).
        plant(root / "work/sub/file.txt")
        R.write_record(root / "work/sub", {"out": "0" * 64, "inputs": {},
                                           "config": None, "code": "synthetic"})
        named = {"work/margin_raw.json": "a symlink, which `tjs clean` never follows",
                 "reports/leaps.rpt/": "a folder, where `tjs run` writes a file",
                 "work/sub/": "a folder, where `tjs run` writes a file",
                 "reports/margin_wash.sum": "not a regular file (a pipe or a device)"}
        if os.geteuid() != 0:       # (root reads a file of mode 000)
            os.chmod(root / "reports/ccd.rpt", 0)
            named["reports/ccd.rpt"] = "it cannot be read"
        try:
            self.refused(root, named)
        finally:
            os.chmod(root / "reports/ccd.rpt", 0o600)


class TestTheOutputs(unittest.TestCase):

    def test_the_outputs_are_the_stage_tables_rows(self):
        """The names whose record `tjs clean` reads before one goes are the
        stage table's rows' outputs, in work/ and in reports/."""
        from taxjson.pipeline import stage_table as ST
        root = Path(private_dir()) / "p"
        ctx = ST.StageCtx(work=root / "work", account="zacct", tag="ztag", root_dir=root)
        marks = (("zacct", "{a}"), ("zgrp", "{b}"), ("ztt", "{t}"), ("ztag", "{tag}"))
        rows = set()
        for row, st in ST.TABLE.items():
            q = ST._path(st.out, ST.Inst(row, ctx, broker="zgrp", tt=Path("ztt.tt")))
            name = q.name
            for v, k in marks:
                name = name.replace(v, k)
            rows.add((q.parent.name, name))
        self.assertEqual({n for d, n in rows if d == "work"},
                         {*CL.ACCOUNT_BOOKS, *CL.GROUP_BOOKS, *CL.TT_BOOKS,
                          *CL.ACCOUNT_OUTPUTS, *CL.BLEND_OUTPUTS, *CL.WORK_OUTPUTS,
                          *CL.BY_NAME_OUTPUTS})
        self.assertEqual({n for d, n in rows if d == "reports"},
                         {*CL.REPORT_OUTPUTS, *CL.ACCOUNT_REPORT_OUTPUTS})
        k = CL.Known(frozenset({"zacct"}), work=frozenset({"mine.json", "sheltered_base.json"}),
                     reports=frozenset({"mine.rpt"}), tts=frozenset({"ztt"}))
        for n in ("zacct_gains.json", "zacct_ib.json", "zacct_tt_ztt.json", ".blend_base.json",
                  "to_base.csv", ".zacct_merged.json", "mine.json"):
            self.assertIn(n, k.outputs)
        for n in ("zacct.sum", "fees.rpt", "wash_radar_zacct.rpt", "mine.rpt"):
            self.assertIn(n, k.report_outputs)
        # The registered accounts' book goes by its name, as before, a
        # record naming it or none (written for an in-kind contribution
        # alone, it has none).
        for n in ("zacct_gains.json.diag", "zacct_sources.list", ".blend_all_base.json",
                  "sheltered_base.json"):
            self.assertNotIn(n, k.outputs)
        for n in ("run_summary.json", "fx_cash.rpt", "wash_radar_zacct.json"):
            self.assertNotIn(n, k.report_outputs)


class TestTheRecordsFolder(_Ran):
    """TJ-4973 point 7: work/.deps/ holds the run's records, nothing else."""

    _NOT_RECORDS = {
        "work/.deps/notes.txt": "my notes\n",
        "work/.deps/mine.json": '{"format": "csv", "title": "notes"}\n',
        "work/.deps/only.json.json": '{"format": 2}\n',
        "work/.deps/reports/reports/nested.json": '{"format": 2}\n',
        "work/.deps/notes.bump": "x\n",
        "work/.deps/margin_base.json.json.0123abcd.part": "x\n",
        "work/.deps/keep.tt": _TRADES,
    }

    def test_a_file_of_yours_there_refuses(self):
        root = self.project()
        plant(root / "work/.deps/notes.txt", "my notes\n")
        self.refused(root, {"work/.deps/notes.txt":
                            "in the records' folder, and not a record `tjs run` writes"})
        root = self.project()
        for rel, text in self._NOT_RECORDS.items():
            plant(root / rel, text)
        named = {rel: "in the records' folder, and not a record" for rel in self._NOT_RECORDS}
        del named["work/.deps/reports/reports/nested.json"]
        named["work/.deps/reports/reports/"] = "a folder in the records' folder"
        self.refused(root, named)

    def test_json_nested_too_deeply_refuses(self):
        """The fifth review's P2: JSON nested too deeply to read, in the
        records' folder, at a book's record's place or as the last run's
        list, is named (exit 2), never a traceback (lib/records
        `read_strict`, lib/clean `_last_run`)."""
        deep = "[" * 12500 + "0" + "]" * 12500 + "\n"
        for rel in ("work/.deps/notes.json", "work/.deps/margin_base.json.json",
                    "work/.deps/run.json"):
            with self.subTest(rel=rel):
                root = self.project()
                plant(root / rel, deep)
                self.refused(root, {rel: "in the records' folder, and not a record"}, "--json")

    def test_the_rates_kept_field_in_a_record_refuses(self):
        """Why a run kept an earlier run's rates is a field of its list (lib/
        report_model RATES_KEPT_FIELD, TJ-6184), no record's: in any record,
        the rates' own too, both cleans refuse (exit 2) and keep it, as
        before, and a run moves it to work/kept/. In the
        list as the run writes it (text, beside the instances) the clean
        goes; of another type, or with no instances, it refuses."""
        rates, run = "work/.deps/to_base.csv.json", "work/.deps/run.json"
        bad = "in the records' folder, and not a record"
        root = self.project()
        rec = json.loads((root / rates).read_text(encoding="utf-8"))
        listed = json.loads((root / run).read_text(encoding="utf-8"))
        cases = {
            "work/.deps/notes.json": {"format": 2, "rates_kept": ["my own notes"]},
            "work/.deps/margin_base.json.json": dict(
                json.loads((root / "work/.deps/margin_base.json.json").read_text(
                    encoding="utf-8")), rates_kept="my own notes"),
            rates: dict(rec, rates_kept="USD: offline"),
            "work/.deps/reports/to_base.csv.json": dict(rec, rates_kept="my own notes"),
        }
        for rel, doc in cases.items():
            with self.subTest(rel=rel, doc=doc):
                root = self.project()
                plant(root / rel, json.dumps(doc) + "\n")
                for args in (("--dry-run", "--json"), ("--json",)):
                    self.refused(root, {rel: bad}, *args)
        with self.subTest("a null output, the rates file moved aside"):
            # The last re-check's first P1: at the rates' record's place,
            # notes with a null output and the field.
            root = self.project()
            os.replace(root / "work/to_base.csv", root / "to_base.csv.aside")
            plant(root / rates, json.dumps({"format": 2, "inputs": {}, "code": "",
                                            "config": None, "out": None,
                                            "rates_kept": "my own notes"}) + "\n")
            for args in (("--dry-run", "--json"), ("--json",)):
                self.refused(root, {rates: bad}, *args)
        with self.subTest("an array beside the rates' record, then a run"):
            # Its second: refused, and moved to work/kept/ by the next run,
            # which writes the rates and their record anew (TJ-6248).
            root = self.project()
            plant(root / rates, json.dumps(dict(rec, rates_kept=["my own notes"])) + "\n")
            mine = (root / rates).read_bytes()
            self.refused(root, {rates: bad}, "--dry-run", "--json")
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-1500:])
            self.assertEqual((root / "work/kept" / Path(rates).name).read_bytes(), mine)
            self.assertEqual(R.vouched(root / "work/to_base.csv"), R.OK)
        # In the run's list.
        self.assertNotIn("rates_kept", listed)
        for doc in (dict(listed, rates_kept=["USD: offline"]), dict(listed, rates_kept=None),
                    {"format": 2, "loss_checks": {}, "rates_kept": "USD: offline"}):
            with self.subTest(doc=doc):
                root = self.project()
                plant(root / run, json.dumps(doc) + "\n")
                for args in (("--dry-run", "--json"), ("--json",)):
                    self.refused(root, {run: bad}, *args)
        root = self.project()
        plant(root / run, json.dumps(dict(listed, rates_kept="USD: offline")) + "\n")
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "work").exists())

    def test_a_deep_folder_refuses_with_the_rest(self):
        """The sixth review's P2: a folder of the user's in the records'
        folder, deeper than Python's recursion limit, beside a draft: each
        named (exit 2, `--json` and `--dry-run` too), never a traceback; the
        folder is never walked (one that cannot be looked into is named the
        same way). Deep in work/compare/prev/ (the run's copy of the
        reports, removed only as the run made it: TJ-6186): named as not one
        the run made, with every other problem, and never walked, however
        deep; one holding a .tt at its bottom kept."""
        root = self.project()
        plant(root / "work/.deps/draft0.tt", "draft\n")
        _deep(self, root / "work/.deps/backup")
        for args in (("--json",), ("--dry-run", "--json")):
            with self.subTest(args=args):
                self.refused(root, {"work/.deps/draft0.tt": "in the records' folder, and not",
                                    "work/.deps/backup/": "a folder in the records' folder"},
                             *args)
        if os.geteuid() != 0:       # (root reads a folder of mode 000)
            # One that cannot be looked into: named with the rest, never read.
            root = self.project()
            plant(root / "work/.deps/draft0.tt", "draft\n")
            (root / "work/.deps/locked").mkdir()
            os.chmod(root / "work/.deps/locked", 0)
            self.addCleanup(os.chmod, root / "work/.deps/locked", 0o700)
            self.refused(root, {"work/.deps/draft0.tt": "in the records' folder, and not",
                                "work/.deps/locked/": "a folder in the records' folder"})
        root = self.project()
        plant(root / "work/.deps/notes.txt", "my notes\n")
        _deep(self, root / "work/compare/prev/mine")
        self.refused(root, {"work/.deps/notes.txt": "in the records' folder, and not",
                            "work/compare/prev/": "no record of the copies `tjs run` made",
                            "work/compare/prev/mine/": "in the copy `tjs run` keeps, and not one it made"})
        root = self.project()
        plant(_deep(self, root / "work/compare/prev/mine") / "draft.tt", "draft\n")
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn({"path": "work/compare/prev/", "why": CL._TT_WHY},
                      json.loads(r.stdout)["kept"])
        root = self.project()
        _deep(self, root / "work/compare/prev/mine", CL._DEEPEST - 1)   # (as deep as went)
        self.refused(root, {"work/compare/prev/mine/": "in the copy `tjs run` keeps, and not one it made"})

    def test_a_record_goes_with_its_output_or_when_that_is_gone(self):
        root = self.project()
        (root / "work/margin_raw.json").unlink()
        self.assertTrue((root / "work/.deps/margin_raw.json.json").is_file())
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "work").exists())

    def test_a_linked_records_folder_refuses(self):
        root = self.project()
        os.replace(root / "work/.deps", root / "prev")
        (root / "work/.deps").symlink_to("../prev")
        said = self.refused(root, {"work/.deps": "where `tjs run` keeps its records"})
        self.assertRegex(said, _said("reports/fees.rpt", "its record in work/.deps/ is not one"))

    def test_the_records_shape(self):
        """What a run writes there, and the field names, pinned to their
        writers."""
        from taxjson.lib import report_model
        from taxjson.pipeline import freshness
        self.assertEqual(R.PENDING, freshness.PENDING)
        self.assertLessEqual(set(freshness._OWN), R.RECORD_FIELDS)
        self.assertIn(report_model.WASH_FIELD, R.RECORD_FIELDS)
        self.assertIn(report_model.FULL_HISTORY_CHECK_FIELD, R.RECORD_FIELDS)
        # Why a run kept an earlier run's rates: its list's, no record's.
        self.assertNotIn(report_model.RATES_KEPT_FIELD, R.RECORD_FIELDS)
        self.assertIn(report_model.RATES_KEPT_FIELD, R.RUN_FIELDS)
        self.assertIn(report_model.LOSS_CHECKS_FIELD, R.RUN_FIELDS)
        deps = self.ran / "work/.deps"
        recs = [p for p in [*deps.glob("*.json"), *(deps / "reports").glob("*.json")]
                if p.name != R.RUN_FILE]
        self.assertGreater(len(recs), 15)
        for p in recs:
            self.assertEqual(R.read_strict(p)[0], R.OK, p.name)
        self.assertEqual(R.read_strict(deps / R.RUN_FILE, R.run_list_shape)[0], R.OK)
        h = "0" * 64
        for doc in ({"format": "csv"}, {"format": 2}, {"format": 3, R.PENDING: h},
                    {"format": 2, "out": "bad", "inputs": {}, "config": None, "code": "x"},
                    {"format": 2, "out": h}, {"format": 2, R.PENDING: h, "mine": 1}):
            self.assertFalse(R.record_shape(doc), doc)
        self.assertTrue(R.record_shape({"format": 2, R.PENDING: h}))
        self.assertTrue(R.record_shape({"format": 2, "out": None, "inputs": {"a": None},
                                        "config": None, "code": "x"}))
        # The last run's list: the list (pipeline/stage_table `commit_run`), the
        # passes' checks alone (lib/report_model `record_loss_checks`, a run
        # that stopped after them), or both; never the format alone.
        # Beside the list, why its run kept an earlier run's rates: text.
        for doc in ({"format": 2, "instances": {}}, {"format": 2, "loss_checks": {}},
                    {"format": 2, "instances": {"work/a": {"row": "b"}}, "loss_checks": {}},
                    {"format": 2, "instances": {}, "rates_kept": "USD: offline"},
                    {"format": 2, "instances": {}, "loss_checks": {}, "rates_kept": ""}):
            self.assertTrue(R.run_list_shape(doc), doc)
        for doc in ({"format": 2}, {"format": 2, "instances": []},
                    {"format": 2, "loss_checks": "mine"}, {"format": 2, "instances": {"a": 1}},
                    {"format": 2, "loss_checks": {}, "mine": 1},
                    {"format": 2, "rates_kept": "USD: offline"},
                    {"format": 2, "loss_checks": {}, "rates_kept": "USD: offline"},
                    {"format": 2, "instances": {}, "rates_kept": ["USD"]},
                    {"format": 2, "instances": {}, "rates_kept": None}):
            self.assertFalse(R.run_list_shape(doc), doc)


_SETTINGS = ('[settings]\nyear = {year}\ncountry = "canada"\nbase_currency = "CAD"\n'
             'source_currencies = []\ninputs_dir = "../inputs"\nexports_dir = "../exports"\n'
             '[accounts.margin]\ntype = "taxable"\n')


class TestAnotherYearsSettings(unittest.TestCase):
    """TJ-4973 point 8: what another year reads from this year's folders."""

    def _years(self, holdings: str = "../2023/reports/margin_holdings.toml") -> Path:
        root = Path(private_dir()) / "proj"
        plant(root / "inputs/margin/trades.tt", _TRADES)
        for y in (2023, 2024):
            plant(root / str(y) / "taxjson.toml", _SETTINGS.format(year=y))
            written(root / str(y) / "work/margin_gains.json", '{"transactions": []}\n')
            written(root / str(y) / "reports/margin.sum", "SUMMARY\n")
        # 2024 starts from the holdings report 2023's run wrote (and
        # exported).
        written(root / "2023/reports/margin_holdings.toml", "[positions]\n")
        exported(root / "exports", 2023, {"margin_holdings.toml": "[positions]\n",
                                          "README.txt": "synthetic\n"})
        cfg = root / "2024/taxjson.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8") + f'holdings = "{holdings}"\n',
                       encoding="utf-8")
        return root

    def _refused(self, where: Path, root: Path, *texts: str) -> None:
        before = files(root)
        r = _tjs(where, "clean")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        lines = [ln for ln in r.stderr.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, r.stderr)
        for t in texts:
            self.assertIn(t, lines[0])
        self.assertIn("nothing was removed", lines[0])
        self.assertEqual(files(root), before)

    def test_a_holdings_file_another_year_reads_refuses(self):
        root = self._years()
        for where, cfg, inside in ((root / "2023", "../2024/taxjson.toml", "reports/"),
                                   (root, "2024/taxjson.toml", "2023/reports/")):
            with self.subTest(where=where.name):
                self._refused(where, root, '[accounts.margin] holdings = '
                              f'"../2023/reports/margin_holdings.toml" in {cfg} '
                              f'is inside {inside},')
        # 2024's own clean: nothing of 2023's is in its folders.
        r = _tjs(root / "2024", "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "2024/work").exists())
        self.assertTrue((root / "2023/reports/margin_holdings.toml").is_file())

    def test_a_holdings_file_in_the_export_refuses(self):
        root = self._years("../exports/margin_holdings.toml")
        for where, cfg in ((root / "2023", "../2024/taxjson.toml"),
                           (root, "2024/taxjson.toml")):
            with self.subTest(where=where.name):
                self._refused(where, root, '[accounts.margin] holdings = '
                              f'"../exports/margin_holdings.toml" in {cfg} is ',
                              "an export of `tjs run`'s")

    def test_another_years_settings_that_cannot_be_read_refuse(self):
        root = self._years("holdings/margin.toml")
        (root / "2024/taxjson.toml").write_text("[settings\n", encoding="utf-8")
        self._refused(root / "2023", root, "2024/taxjson.toml")

    def test_a_setting_that_names_no_path_refuses(self):
        """The fifth review's P2: another year's setting that names no path
        `tjs clean` can check (a date in a list of holdings files, a NUL, a
        number, a table; a [settings] folder that is a number or holds a
        NUL), or its taxjson.toml that is no regular file (a pipe): exit 2,
        one line naming the year's file, the table and the key, never a
        traceback; this year's own the same way."""
        cases = (
            ('holdings = [2024-02-02, "snapshot.toml"]',
             "[accounts.margin] holdings in {cfg} holds a date or time, not a path"),
            ('holdings = "path\\u0000file"',
             "[accounts.margin] holdings in {cfg} holds a path with a NUL character"),
            ('holdings = ["snapshot.toml", 5]',
             "[accounts.margin] holdings in {cfg} holds a number, not a path"),
            ('holdings = ["snapshot.toml", 2024-02-02]',
             "[accounts.margin] holdings in {cfg} holds a date or time, not a path"),
            ("holdings = {file = 1}",
             "[accounts.margin] holdings in {cfg} is a table, not a path or a list of paths"),
            ("@holdings_dir = 5", "[settings] holdings_dir in {cfg} is a number, not a path"),
            ('@holdings_dir = "snap\\u0000shots"',
             "[settings] holdings_dir in {cfg} is a path with a NUL character"),
        )
        for line, said in cases:
            for where, cfg in (("2023", "../2024/taxjson.toml"), ("2024", "taxjson.toml")):
                with self.subTest(line=line, where=where):
                    root = self._years("holdings/margin.toml")
                    text = _SETTINGS.format(year=2024)
                    if line.startswith("@"):
                        text = text.replace('inputs_dir = "../inputs"\n',
                                            f'inputs_dir = "../inputs"\n{line[1:]}\n')
                    else:
                        text += line + "\n"
                    (root / "2024/taxjson.toml").write_text(text, encoding="utf-8")
                    self._refused(root / where, root, said.format(cfg=cfg))
        root = self._years("holdings/margin.toml")
        (root / "2024/taxjson.toml").unlink()
        os.mkfifo(root / "2024/taxjson.toml")
        self._refused(root / "2023", root, "../2024/taxjson.toml is no regular file")

    def test_the_years_go_by_year_then_path(self):
        """The sixth review's P3: from the folder holding the years, a year
        named in full-width digits (２０２４) goes before 2025, as
        project_layout `year_dirs` orders them, in every `--json` list."""
        root = Path(private_dir()) / "proj"
        for y in ("２０２４", "2025"):
            plant(root / y / "taxjson.toml", _SETTINGS.format(year=int(y)))
            plant(root / y / "work/notes.txt", "my notes\n")
        r = _tjs(root, "clean", "--dry-run", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual(doc["not_written"], ["２０２４/work/notes.txt", "2025/work/notes.txt"])
        self.assertEqual([CL.projects(root)[i].name for i in (0, 1)], ["２０２４", "2025"])

    def test_years_that_cannot_all_be_checked_refuse(self):
        """The folder holding the years cannot be listed, a year is a link,
        this year is reached through one, a year cannot be looked into:
        2023's clean cannot know what 2024 reads."""
        root = self._years()
        os.chmod(root, 0o311)
        try:
            self._refused(root / "2023", root, "cannot be listed")
        finally:
            os.chmod(root, 0o700)
        os.replace(root / "2024", root / "next")
        (root / "2024").symlink_to("next")
        self._refused(root / "2023", root, "../2024/ is a symlink")
        (root / "2024").unlink()
        os.replace(root / "next", root / "2024")
        os.replace(root / "2023", root / "cur")
        (root / "2023").symlink_to("cur")
        self._refused(root / "2023", root, "../2023/ is a symlink to this project")
        (root / "2023").unlink()
        os.replace(root / "cur", root / "2023")
        if os.geteuid() == 0:       # (root looks into a folder of mode 000)
            return
        # A year that cannot be looked into (the dispatcher's own reading of
        # the years comes first from the command line: backlog).
        os.chmod(root / "2024", 0)
        try:
            with self.assertRaises(CL.CleanError) as e:
                CL.projects(root / "2023")
        finally:
            os.chmod(root / "2024", 0o700)
        self.assertIn("../2024/ cannot be looked into", str(e.exception))
        self.assertIn("nothing was removed", str(e.exception))

    def test_a_years_name_that_is_no_folder_is_no_year(self):
        """The third review's #35: beside the years, a file named as a
        year, a link to a file and a link to nothing are not years."""
        root = self._years("holdings/margin.toml")
        plant(root / "notes.txt")
        plant(root / "2022")
        (root / "2021").symlink_to("notes.txt")
        (root / "2020").symlink_to("nowhere")
        r = _tjs(root / "2023", "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "2023/work").exists())
        self.assertTrue((root / "2024/work/margin_gains.json").is_file())


class TestTheFileRemovedIsTheFilePlanned(_Ran):

    def test_a_folder_made_where_a_file_was_planned_stays(self):
        root = self.project()
        roots = CL.projects(root)
        with CL.held(roots, dry_run=False) as made:
            pl = CL.plan(root, roots, made)
            n = pl.files
            (root / "reports/fees.rpt").unlink()
            plant(root / "reports/fees.rpt/saved.txt", "mine\n")
            CL.remove(pl)
        self.assertEqual((root / "reports/fees.rpt/saved.txt").read_text(encoding="utf-8"),
                         "mine\n")
        self.assertIn("reports/fees.rpt/", pl.foreign)
        self.assertEqual(pl.files, n - 1)
        self.assertFalse((root / "work").exists())


class TestTheReviewsCases(unittest.TestCase):
    """Each ends as without `tjs clean`: the refusal changes nothing."""

    def _refused(self, root: Path, path: str) -> None:
        before = files(root)
        r = _tjs(root, "clean", "--json")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertRegex(r.stderr, _said(path))
        self.assertEqual(files(root), before)

    def test_first_pass_1_a_changed_crypto_book_then_an_account_added(self):
        root = Path(private_dir()) / "c"
        plant(root / "taxjson.toml",
              '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\nlocal_timezone = "America/Toronto"\n'
              '[accounts.margin]\ntype = "taxable"\ncrypto = true\n')
        plant(root / "inputs/margin/trades.tt",
              "BUYSELL 2025-01-07 10:00:00 ZZC 10 CAD 10 -100 0\n"
              "BUYSELL 2025-04-07 10:00:00 ZZC -10 CAD 25 250 0\n")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        os.replace(root / "inputs/margin/trades.tt", root / "disabled.tt")
        with open(root / "taxjson.toml", "a", encoding="utf-8") as f:
            f.write('\n[accounts.second]\ntype = "taxable"\n')
        plant(root / "inputs/second/trades.tt", _SECOND)
        with open(root / "work/margin_gains.json", "a", encoding="utf-8") as f:
            f.write("\n")
        self._refused(root, "work/margin_gains.json")

    def test_first_pass_2_a_parse_of_yours_with_no_input(self):
        root = _run_project(Path(private_dir()), trades=_TRADES)
        plant(root / "work/margin_ib.json", '{"memo": "mine"}')
        self._refused(root, "work/margin_ib.json")

    def test_first_pass_12_a_conversion_changed(self):
        root = _run_project(Path(private_dir()), trades=_FEES)
        conv = root / "work/margin_tt_trades.json"
        text = conv.read_text(encoding="utf-8")
        self.assertIn('"fee": 1.0', text)
        conv.write_text(text.replace('"fee": 1.0', '"fee": 9.0'), encoding="utf-8")
        self._refused(root, "work/margin_tt_trades.json")

    def test_first_pass_13_a_note_in_a_renamed_accounts_report(self):
        root = _run_project(Path(private_dir()), trades=_TRADES)
        os.replace(root / "inputs/margin", root / "inputs/second")
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(
            "[accounts.margin]", "[accounts.second]"), encoding="utf-8")
        plant(root / "reports/margin_holdings.toml", "my private note\n")
        self._refused(root, "reports/margin_holdings.toml")

    def test_third_pass_26_an_edited_comparison_copy_stays(self):
        root = _run_project(Path(private_dir()), trades=_TRADES)
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        prev = root / "work/compare/prev/reports"
        plant(prev / "fees.rpt", "my saved fees\n")
        plant(prev / "saved.tt", _SECOND)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((prev / "fees.rpt").read_text(encoding="utf-8"), "my saved fees\n")
        self.assertEqual((prev / "saved.tt").read_text(encoding="utf-8"), _SECOND)

    def test_third_pass_24_a_draft_in_the_comparison_copy_stays_out_of_the_inputs(self):
        """An account's inputs in work/kept/ through a link: the draft in
        the comparison copy stays where it is; the filing figure is the
        same before and after the clean."""
        root = Path(private_dir()) / "p"
        plant(root / "taxjson.toml",
              '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\n[accounts.margin]\ntype = "taxable"\n')
        plant(root / "work/kept/trades.tt", _TRADES)
        (root / "inputs").mkdir()
        (root / "inputs/margin").symlink_to("../work/kept")
        for _ in range(2):
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])

        def schedule3() -> dict:
            r = _tjs(root, "form-export", "--form", "schedule3", "--json")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            return json.loads(r.stdout)
        before = schedule3()
        plant(root / "work/compare/prev/reports/saved.tt", _SECOND)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(root / "work/kept")), ["trades.tt"])
        self.assertTrue((root / "work/compare/prev/reports/saved.tt").is_file())
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        after = schedule3()
        self.assertEqual(before["gain_unrounded"], -40.0)
        self.assertEqual((after["gain_unrounded"], after["rows"]),
                         (before["gain_unrounded"], before["rows"]))



class TestARunsOwnFilesNeverRefuse(unittest.TestCase):
    """A fresh `tjs run`, whatever its end, then `tjs clean`: what the run
    wrote goes; after a run that stopped, the rates file refuses, alone and
    named, until a run completes or it is moved out (TJ-6188)."""

    def _project(self, name: str, tt: str, trades: str, extra: str = "") -> Path:
        root = Path(private_dir()) / "p"
        plant(root / "taxjson.toml",
              '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\n[accounts.margin]\ntype = "taxable"\n' + extra)
        plant(root / "inputs/margin" / tt, trades)
        return root

    def _cleans(self, root: Path, run_code: int, *run_args: str) -> None:
        r = _tjs(root, "run", "--no-input", *run_args)
        self.assertEqual(r.returncode, run_code, r.stderr[-2000:])
        if run_code:
            # A stopped run: its rates file refused until a run completes.
            _stopped_rates_refused(self, root)
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        dry = _tjs(root, "clean", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(files(root / "work"), {})
        self.assertEqual(files(root / "reports"), {})

    def test_an_in_kind_contribution_with_no_registered_account(self):
        root = self._in_kind()
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        book = root / "work/sheltered_base.json"
        self.assertTrue(book.is_file())
        # No stage's record: its writer's note (lib/safe_write `noted`, TJ-6186)
        self.assertEqual(R.vouched(book), R.OK)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(book.exists())

    def test_a_run_stopped_for_elections(self):
        root = Path(private_dir()) / "p"
        plant(root / "taxjson.toml",
              '[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
              'source_currencies = []\n[accounts.margin]\ntype = "taxable"\n')
        plant(root / "inputs/margin/ib_events.csv",
              _SSL_RGLD_CSV.replace("ABG", "ZZG").replace("ABH", "ZZH"))
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 3, r.stderr[-2000:])
        run = json.loads((root / "work/.deps/run.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(run), ["format", "loss_checks"])
        # No run completes without the elections: the rates file moved out.
        _stopped_rates_refused(self, root, move=True)
        dry = _tjs(root, "clean", "--dry-run")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(_tjs(root, "clean").returncode, 0)
        self.assertFalse((root / "work/.deps").exists())

    def test_a_strict_run_that_stopped(self):
        root = self._project("strict", "trades.tt",
                             _FEES + "RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
        self._cleans(root, 1, "--strict")

    def test_an_input_name_with_a_backslash(self):
        """Its record is one (by its shape and the output it names), so the
        records' folder does not refuse; the name is no account's file's,
        so the conversion, the notes beside it (of either account) and a
        draft under a temporary file's name stay, as before, the conversion
        moved out first too (the final re-check's P1 4)."""
        for moved in (False, True):
            with self.subTest(moved=moved):
                root = self._project("slash", "book\\2025.tt", _FEES,
                                     '[accounts.second]\ntype = "taxable"\n')
                plant(root / "inputs/second/trades.tt", _SECOND)
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                conv = root / "work/margin_tt_book\\2025.json"
                self.assertEqual(R.vouched(conv), R.OK)
                notes = [plant(root / "work/second_tt_book\\2025.json.diag", "handwritten notes\n"),
                         plant(root / "work/margin_tt_book\\2025.traces", "handwritten notes\n"),
                         plant(root / "work/margin_tt_book\\2025.json.20250306.notes.part",
                               "handwritten reconciliation draft\n")]
                if moved:
                    os.replace(conv, root / "saved.json")
                else:
                    notes.append(conv)
                want = {q: q.read_bytes() for q in notes}
                r = _tjs(root, "clean", "--json")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual({q: q.read_bytes() for q in notes}, want)
                self.assertEqual(sorted(json.loads(r.stdout)["not_written"]),
                                 sorted(f"work/{q.name}" for q in notes))

    def test_a_manifest_tts_conversion_stays_as_before(self):
        """Its name is an older layout's for your elections: `tjs clean`
        keeps it, after a completed run and after a stopped one (the rates
        file moved out: TJ-6188), as before (an input renamed then counts
        its fees twice: backlog)."""
        for args, code in (((), 0), (("--strict",), 1)):
            with self.subTest(args=args):
                root = self._project("manifest", "manifest.tt",
                                     _FEES + "RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
                r = _tjs(root, "run", "--no-input", *args)
                self.assertEqual(r.returncode, code, r.stderr[-2000:])
                conv = root / "work/margin_tt_manifest.json"
                kept = conv.read_bytes()
                if code:
                    _stopped_rates_refused(self, root, move=True)
                r = _tjs(root, "clean")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(conv.read_bytes(), kept)

    def test_an_older_layouts_elections_stay(self):
        root = self._project("legacy", "trades.tt", _FEES)
        self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
        legacy = plant(root / "work/margin_manifest.json", '{"elections": {}}\n')
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(legacy.read_text(encoding="utf-8"), '{"elections": {}}\n')

    def test_a_book_rewritten_before_a_stop_is_noted_as_rewritten(self):
        """A USD adjustment restated in the native book, and an IB merger
        renamed by ticker.map, rewritten after the stage noted the bytes,
        then the run stopped (--strict): the rewrite's writer notes the
        bytes it wrote too (lib/safe_write `noted`, TJ-6186), so the book is
        as taxjson wrote it and the clean refuses only the rates file the
        stopped run noted (TJ-6188); a completed run, and the clean goes."""
        with self.subTest("usd adjustment"):
            root, env = _usd_project()
            r = _tjs(root, "run", "--no-input", "--strict", env_extra=env)
            self.assertEqual(r.returncode, 1, r.stderr[-2000:])
            self._noted_as_rewritten(root, "work/margin_raw.json", env)
        with self.subTest("ib merger"):
            root = _merger_project(self)
            self.assertEqual(_tjs(root, "run", "--no-input", "--strict").returncode, 1)
            self._noted_as_rewritten(root, "work/margin_ib_corp.json")

    def _noted_as_rewritten(self, root: Path, rel: str, env: dict = None) -> None:
        self.assertEqual(R.vouched(root / rel), R.OK)
        _stopped_rates_refused(self, root)       # (the book not named)
        r = _tjs(root, "run", "--no-input", env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        r = _tjs(root, "clean", env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "work").exists())

    def test_the_in_kind_book_with_its_registered_account_gone(self):
        """The run's sweep removes the book written for the in-kind
        contribution alone as its writer's note says taxjson wrote it (lib/
        safe_write `noted`, TJ-6186; it was moved to work/kept/ before), and
        the run stops on the stale wash-adjusted books; the clean then
        goes."""
        root = self._in_kind()
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text(encoding="utf-8") + '[accounts.tfsa]\ntype = "sheltered"\n',
                        encoding="utf-8")
        plant(root / "inputs/tfsa/trades.tt", _SECOND)
        self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
        shutil.rmtree(root / "inputs/tfsa")
        toml.write_text(toml.read_text(encoding="utf-8").replace(
            '[accounts.tfsa]\ntype = "sheltered"\n', ""), encoding="utf-8")
        r = _tjs(root, "run", "--no-input")
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertFalse((root / "work/kept/sheltered_base.json").exists())
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_long_input_name(self):
        """221 letters: the conversion's record is written, so it goes. 222:
        its record's temporary file's name is too long for a folder, as
        before, so it has none: the clean refuses, naming it (a refusal to
        expect: move it out)."""
        for n in (221, 222):
            with self.subTest(n=n):
                root = self._project("long", "Z" * n + ".tt", _FEES)
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                conv = f"work/margin_tt_{'Z' * n}.json"
                if n == 221:
                    self.assertEqual(R.vouched(root / conv), R.OK)
                    r = _tjs(root, "clean")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertFalse((root / "work").exists())
                    continue
                before = files(root)
                r = _tjs(root, "clean")
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertRegex(r.stderr, rf"(?m)^ *{re.escape(conv)}:\s+no record says")
                self.assertEqual(files(root), before)

    # A file of yours at a record's place: JSON of no record's shape (a
    # format of none taxjson wrote, an older one's without its fields, an
    # empty object, a format alone).
    _YOURS = ('{"notes": "my copy", "format": 3}\n', '{"notes": "my copy", "format": 1}\n',
              "{}\n", '{"format": 2}\n', '{"format": 1}\n')

    def _refuses(self, root: Path, rel: str) -> None:
        r = _tjs(root, "clean", "--dry-run")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertRegex(r.stderr, _said(rel, "in the records' folder, and not a record"))

    def _ours(self, root: Path, out: str, run: subprocess.CompletedProcess,
              code: int = 0) -> None:
        """The run kept its exit and wrote `out`'s record: the clean goes."""
        self.assertEqual(run.returncode, code, run.stderr[-2000:])
        self.assertEqual(R.vouched(root / out), R.OK)
        r = _tjs(root, "clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((root / "work").exists())

    def test_a_records_place_is_the_runs(self):
        """work/.deps/ is taxjson's records' folder: a file of yours put at a
        record's place before a run is moved to work/kept/ as the run begins,
        named, a run that stops too (TJ-6248), and the clean goes; after the
        run, it stays and the clean refuses, naming it."""
        def moved(root: Path, rel: str, notes: str, run: subprocess.CompletedProcess,
                  code: int = 0) -> None:
            self.assertEqual(run.returncode, code, run.stderr[-2000:])
            kept = root / "work/kept" / Path(rel).name
            self.assertEqual(kept.read_text(encoding="utf-8"), notes)
            self.assertIn(f"moved {rel} to work/kept/{kept.name} (no record taxjson writes)",
                          " ".join(run.stdout.split()))
        for notes in self._YOURS:
            with self.subTest(notes=notes, at="in-kind"):
                root = self._in_kind()
                rel = "work/.deps/sheltered_base.json.json"
                plant(root / rel, notes)
                moved(root, rel, notes, _tjs(root, "run", "--no-input"))
            with self.subTest(notes=notes, at="a full run"):
                root = self._project("full", "trades.tt", _FEES)
                rel = "work/.deps/margin_base.json.json"
                plant(root / rel, notes)
                moved(root, rel, notes, _tjs(root, "run", "--no-input"))
                self.assertEqual(R.vouched(root / "work/margin_base.json"), R.OK)
                r = _tjs(root, "clean")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual([p.name for p in (root / "work").iterdir()
                                  if p.name != ".run.lock"], ["kept"])
        with self.subTest(at="a stop"):
            root = self._project("stopped", "trades.tt", _FEES)
            rel = "work/.deps/margin_base.json.json"
            plant(root / rel, self._YOURS[0])
            moved(root, rel, self._YOURS[0], self._stopped(root, "margin_base.json"), 130)
        with self.subTest(at="a long name"):
            root = self._project("long", "Z" * 222 + ".tt", _FEES)
            rel = f"work/.deps/margin_tt_{'Z' * 222}.json.json"
            plant(root / rel, self._YOURS[0])
            moved(root, rel, self._YOURS[0], _tjs(root, "run", "--no-input"))
        with self.subTest(at="a record's format with a field of yours"):
            root = self._project("field", "trades.tt", _FEES)
            rel, notes = "work/.deps/margin_base.json.json", '{"notes": "my copy", "format": 2}\n'
            plant(root / rel, notes)
            moved(root, rel, notes, _tjs(root, "run", "--no-input"))
            out = root / "work/margin_base.json"
            self.assertEqual(R.read_record(out)["out"], R.sha256_file(out))
        with self.subTest(at="after the run"):
            root = self._project("after", "trades.tt", _FEES)
            self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
            rel = "work/.deps/margin_base.json.json"
            (root / rel).write_text(self._YOURS[0], encoding="utf-8")
            self._refuses(root, rel)
            self.assertEqual((root / rel).read_text(encoding="utf-8"), self._YOURS[0])

    def test_an_older_taxjsons_record_is_written_over(self):
        """A record in the one layout an older taxjson wrote (format 1) is
        taxjson's: the run writes its own over it, and the clean goes; at a
        book's place that the next run no longer builds, the sweep removes
        it, as a record."""
        old = {"format": 1, "out": "0" * 64, "inputs": {"inputs/margin/trades.tt": None},
               "config": None, "code": "synthetic"}
        with self.subTest(at="a book the run builds"):
            root = self._project("older", "trades.tt", _FEES)
            plant(root / "work/.deps/margin_base.json.json", json.dumps(old) + "\n")
            self._ours(root, "work/margin_base.json", _tjs(root, "run", "--no-input"))
        with self.subTest(at="an account gone"):
            second = '[accounts.second]\ntype = "taxable"\n'
            root = self._project("older-gone", "trades.tt", _FEES, second)
            plant(root / "inputs/second/trades.tt", _SECOND)
            self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
            rel = "work/.deps/second_base.json.json"
            (root / rel).write_text(json.dumps(old) + "\n", encoding="utf-8")
            shutil.rmtree(root / "inputs/second")
            toml = root / "taxjson.toml"
            toml.write_text(toml.read_text(encoding="utf-8").replace(second, ""),
                            encoding="utf-8")
            r = _tjs(root, "run", "--no-input")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertTrue((root / "work/kept/second_base.json").is_file())
            self.assertFalse(os.path.lexists(root / rel))
            r = _tjs(root, "clean")
            self.assertEqual(r.returncode, 0, r.stderr)

    def _in_kind(self) -> Path:
        root = self._project("ink", "inkind.tt",
                             "INKIND 2025-03-14 ZZQ.TO -10 CAD 6 plan=tfsa\n")
        plant(root / "inputs/margin/ib.csv",
              _ib([("2025-01-10", 10, 10)], [("2025-03-14", -10, 60)], sym="ZZQ",
                  acct="U1234567"))
        return root

    def _stopped(self, root: Path, name: str) -> subprocess.CompletedProcess:
        """`tjs run` stopped once the stage writing `name` wrote it (_STOPPED)."""
        env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                   PYTHONPATH=os.pathsep.join(filter(None, (
                       str(REPO / "src"), os.environ.get("PYTHONPATH")))))
        return subprocess.run([sys.executable, "-P", "-c", _STOPPED, name, "-C",
                               str(root), "run", "--no-input"], env=env,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=600)

    def test_a_run_stopped_after_a_stage_wrote(self):
        """Stopped (Ctrl-C) after a stage wrote its output and before the
        stage's own note: its writer noted the bytes it published (lib/
        safe_write `noted`, TJ-6186), so the file is as taxjson wrote it
        and the clean refuses only the rates file the stopped run noted
        (TJ-6188); a completed run, and the clean goes."""
        for name, where in (("margin_base.json", "work"), ("margin.sum", "reports")):
            with self.subTest(name=name):
                root = self._project("stopped", "trades.tt", _FEES)
                r = self._stopped(root, name)
                self.assertEqual(r.returncode, 130, r.stderr[-2000:])
                self.assertEqual(R.vouched(root / where / name), R.OK)
                _stopped_rates_refused(self, root)
                self._cleans(root, 0)

    def test_a_stopped_stage_claims_no_file(self):
        """A stage stopped before its write, or after it and before its
        note, claims no file at its output's name: no record, as before (a
        file of yours there stays yours; the clean refuses it until a
        completed run records what it wrote)."""
        work = Path(private_dir()) / "p/work"
        mine = plant(work / "m_t.out", "mine\n")

        def build(i, _r, write):
            if write:
                ST.output(i).write_text("built\n", encoding="utf-8")
            raise KeyboardInterrupt
        row = ST.Stage("t_row", ST.ACCOUNT, "{work}/{a}_t.out", ())
        with mock.patch.object(run_state, "current", run_state.RunState()), \
                mock.patch.dict(ST.TABLE, {"t_row": row}):
            for write in (False, True):
                table = ST.bound({"t_row": ST.Steps(lambda i, r, w=write: build(i, r, w))})
                with self.assertRaises(KeyboardInterrupt):
                    ST.execute(table, ST.StageCtx(work=work, account="m"), "t_row")
                self.assertEqual(mine.read_text(encoding="utf-8"), "built\n" if write else "mine\n")
                self.assertIsNone(R.read_record(mine))


class TestWhatMainKeptStays(unittest.TestCase):
    """The run is main's, and what main kept stays: the final re-check's
    P1s 1 to 3 (a file of yours beside a conversion stays in work/, or goes
    to work/kept/ by the run's sweep: no record is written for bytes no
    stage published, and a conversion's record, or none, never gives its
    name to notes beside it) and the fifth review's P1s 1 to 3 (a book a
    step rewrote before a stop, a record of yours, a stopped run's record
    of yours before the strict check of an account renamed: each ends as
    main ends it)."""

    def _project(self, tt: str = "trades.tt", trades: str = _FEES) -> Path:
        return _canada(trades, tt)

    def _run(self, root: Path, *args: str, code: int = 0, env: dict = None) -> str:
        r = _tjs(root, "run", "--no-input", *args, env_extra=env)
        self.assertEqual(r.returncode, code, r.stderr[-2000:])
        return r.stderr

    def test_a_failed_conversion_beside_a_hard_link(self):
        """P1 1: the conversion fails (exit 1) and replaces its diagnostic,
        a hard link to your file at its name: your file stays in work/
        through a clean, and goes to work/kept/ with the input taken out."""
        for finish in ("clean", "rerun"):
            with self.subTest(finish=finish):
                root = self._project()
                self._run(root)
                plant(root / "inputs/margin/bad.tt", "NOTAROW invalid row\n")
                mine = plant(root / "work/margin_tt_bad.json", '{"notes":"my original notes"}\n')
                os.link(mine, root / "work/margin_tt_bad.json.diag")
                self._run(root, code=1)
                self.assertIsNone(R.read_record(mine))
                if finish == "clean":
                    r = _tjs(root, "clean", "--json")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertEqual(mine.read_text(encoding="utf-8"),
                                     '{"notes":"my original notes"}\n')
                else:
                    os.replace(root / "inputs/margin/bad.tt", root / "bad.tt")
                    self._run(root)
                    # (the link at the diagnostic's name went first, as the
                    # run wrote its own: TJ-6240)
                    for n in ("margin_tt_bad.json.diag", "margin_tt_bad-2.json"):
                        self.assertEqual((root / "work/kept" / n).read_text(
                            encoding="utf-8"), '{"notes":"my original notes"}\n')

    def test_notes_beside_a_long_names_conversion_renamed(self):
        """P1 2: a 222-letter input renamed back, or its account renamed:
        the conversion and the notes beside it go to work/kept/."""
        z = "Z" * 222
        for how in ("input", "account"):
            with self.subTest(how=how):
                root = self._project(f"{z}.tt")
                self._run(root)
                notes = {f"margin_tt_{z}.json.diag": "my notes on processing\n"}
                if how == "account":
                    notes.update({f"margin_tt_{z}.traces": "my trace notes\n",
                                  f".margin_tt_{z}.timeline.json": "my timeline notes\n"})
                for n, text in notes.items():
                    plant(root / "work" / n, text)
                if how == "input":
                    os.replace(root / f"inputs/margin/{z}.tt", root / "inputs/margin/trades.tt")
                else:
                    os.rename(root / "inputs/margin", root / "inputs/second")
                    toml = root / "taxjson.toml"
                    toml.write_text(toml.read_text(encoding="utf-8").replace(
                        "accounts.margin", "accounts.second"), encoding="utf-8")
                self._run(root)
                for n, text in notes.items():
                    self.assertEqual((root / "work/kept" / n).read_text(encoding="utf-8"), text)

    def test_notes_beside_a_stopped_runs_conversion(self):
        """P1 3: after a run stopped (--strict, exit 1; Ctrl-C after the
        conversion's write, exit 130), the clean leaves notes written beside
        the conversion: named as not taxjson's beside the conversion with no
        record (its name too long for one, TJ-6202), or refused, named,
        nothing removed, beside the one its writer noted (lib/safe_write
        `noted`, TJ-6186); the rates file that run noted moved out first
        (TJ-6188)."""
        z = "Z" * 222
        with self.subTest(at="--strict"):
            root = self._project(f"{z}.tt", _FEES + "RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
            self._run(root, "--strict", code=1)
            mine = plant(root / f"work/margin_tt_{z}.traces", "my notes on processing\n")
            _stopped_rates_refused(self, root, move=True)
            r = _tjs(root, "clean", "--json")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(mine.read_text(encoding="utf-8"), "my notes on processing\n")
            self.assertIn(f"work/{mine.name}", json.loads(r.stdout)["not_written"])
        with self.subTest(at="Ctrl-C"):
            root = self._project()
            env = dict(os.environ, TAXJSON_OFFLINE="1", TAXJSON_WIDTH="0",
                       PYTHONPATH=os.pathsep.join(filter(None, (
                           str(REPO / "src"), os.environ.get("PYTHONPATH")))))
            r = subprocess.run([sys.executable, "-P", "-c", _STOPPED, "margin_tt_trades.json",
                                "-C", str(root), "run", "--no-input"], env=env,
                               capture_output=True, text=True, stdin=subprocess.DEVNULL,
                               timeout=600)
            self.assertEqual(r.returncode, 130, r.stderr[-2000:])
            self.assertEqual(R.vouched(root / "work/margin_tt_trades.json"), R.OK)
            mine = (plant(root / "work/margin_tt_trades.json.diag", "my diag notes\n"),
                    plant(root / "work/margin_tt_trades.traces", "my trace notes\n"))
            os.replace(root / "work/to_base.csv", root.parent / "to_base.csv.saved")
            before = files(root)
            r = _tjs(root, "clean")
            self.assertEqual(r.returncode, 2, r.stderr)
            for q in mine:
                self.assertRegex(r.stderr, _said(f"work/{q.name}",
                                                 "no record says `tjs run` wrote it"))
            self.assertEqual(len(re.findall(r"(?m)^ *work/\S+: ", r.stderr)), 2, r.stderr)
            self.assertEqual(files(root), before)


    def test_notes_beside_a_book_rewritten_before_a_stop(self):
        """The fifth review's P1 1: a book a step rewrote after its stage's
        note (a USD adjustment restated; an IB merger renamed by
        ticker.map), the run then stopped (--strict), notes of yours put
        beside it, the account renamed (or the merger's input taken out):
        the next run removes the book, as its rewrite's writer noted it
        (lib/safe_write `noted`, TJ-6186), and moves the notes to work/kept/,
        each by its own record, never the book's (TJ-6194); with work/kept/
        taken by a file of yours, it stops (exit 1), leaving the notes where
        they are."""
        notes = {"margin_raw.json.diag": "my manual processing notes\n",
                 "margin_raw.traces": "my manual trace notes\n",
                 ".margin_raw.timeline.json": "my manual timeline notes\n"}
        for occupied in (False, True):
            with self.subTest("usd adjustment", occupied=occupied):
                root, env = _usd_project()
                self._run(root, "--strict", code=1, env=env)
                book = root / "work/margin_raw.json"
                # (as its rewrite's writer noted it: the stopped run's bytes)
                self.assertEqual(R.vouched(book), R.OK)
                for n, text in notes.items():
                    plant(root / "work" / n, text)
                if occupied:
                    plant(root / "work/kept", "occupied\n")
                _renamed(root, "margin", "second")
                self._run(root, code=1 if occupied else 0, env=env)
                where = root / ("work" if occupied else "work/kept")
                self.assertFalse(book.exists())
                self.assertFalse((root / "work/kept/margin_raw.json").exists())
                # (with its record, by a run that completes)
                self.assertEqual(os.path.lexists(R.record_path(book)), occupied)
                for n, text in notes.items():
                    self.assertEqual((where / n).read_text(encoding="utf-8"), text)
        with self.subTest("ib merger"):
            root = _merger_project(self)
            self._run(root, "--strict", code=1)
            book = root / "work/margin_ib_corp.json"
            self.assertEqual(R.vouched(book), R.OK)
            plant(root / "work/margin_ib_corp.json.diag", "my manual processing notes\n")
            os.replace(root / "inputs/margin/ib.csv", root / "ib.csv")
            plant(root / "inputs/margin/trades.tt", _FEES)
            self._run(root)
            self.assertFalse(book.exists())
            self.assertFalse((root / "work/kept/margin_ib_corp.json").exists())
            self.assertFalse(os.path.lexists(R.record_path(book)))
            self.assertEqual((root / "work/kept/margin_ib_corp.json.diag").read_text(
                encoding="utf-8"), "my manual processing notes\n")

    def test_a_restored_conversion_beside_a_record_of_yours(self):
        """The fifth review's P1 2: the conversion's record with a field of
        yours (or a link to a copy of it), the conversion moved out and its
        input renamed, a run; the conversion then put back with notes of
        yours beside it: the next run moves both to work/kept/."""
        for how in ("annotated", "link"):
            with self.subTest(how=how):
                root = self._project()
                self._run(root)
                rp = root / "work/.deps/margin_tt_trades.json.json"
                if how == "annotated":
                    _annotated(rp)
                else:
                    os.replace(rp, root / "original.json")
                    rp.symlink_to("../../original.json")
                conv = root / "work/margin_tt_trades.json"
                os.replace(conv, root / "saved.json")
                os.replace(root / "inputs/margin/trades.tt", root / "inputs/margin/buys.tt")
                self._run(root)
                os.replace(root / "saved.json", conv)
                book = conv.read_bytes()
                plant(root / "work/margin_tt_trades.json.diag",
                      "my manual notes on the original version\n")
                self._run(root)
                self.assertEqual((root / "work/kept/margin_tt_trades.json").read_bytes(), book)
                self.assertEqual((root / "work/kept/margin_tt_trades.json.diag").read_text(
                    encoding="utf-8"), "my manual notes on the original version\n")

    def test_a_stopped_runs_record_of_yours_and_the_strict_check(self):
        """The fifth review's P1 3: a stopped run's record with a field of
        yours, the account renamed and run, its earlier books put back with
        files of yours: the strict run stops on the account no longer in
        taxjson.toml (exit 1), leaving the four files; each filing reader
        refuses the books the last run neither built nor listed
        (unlisted-books, TJ-6185; it said they were not clean,
        orphan-books), and `tjs close-year` refuses, writing no lock."""
        root = self._project(trades=_FEES.replace("90 359", "120 479")
                             + "RENAME 2025-03-12 ZZK.TO ZZT.TO\n")
        self._run(root, "--strict", code=1)
        _annotated(root / "work/.deps/margin_base.json.json")
        earlier = {n: (root / "work" / n).read_bytes()
                   for n in ("margin_base.json", "margin_gains.json")}
        _renamed(root, "margin", "second")
        tt = root / "inputs/second/trades.tt"
        tt.write_text(_FEES.replace("90 359", "120 479"), encoding="utf-8")
        self._run(root)
        for n, b in earlier.items():
            (root / "work" / n).write_bytes(b)
        plant(root / "work/margin_gains_all.json",
              '{"notes":"my manual historical reconciliation"}\n')
        plant(root / "work/margin_sources.list", "my manual source list\n")
        want = {n: (root / "work" / n).read_bytes() for n in (
            *earlier, "margin_gains_all.json", "margin_sources.list")}
        said = self._run(root, "--strict", code=1)
        self.assertIn("account(s) not in taxjson.toml: margin", said)
        self.assertEqual({n: (root / "work" / n).read_bytes() for n in want}, want)
        for args in (("form-export", "--form", "schedule3", "--json"), ("sum", "--json"),
                     ("carryover", "--json")):
            with self.subTest(command=args[0]):
                r = _tjs(root, *args)
                self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
                self.assertIn("books in work/ that the last `tjs run` neither built nor "
                              "listed: work/margin_base.json, work/margin_gains.json", r.stderr)
        r = _tjs(root, "list", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        state = json.loads(r.stdout)["books_state"]
        self.assertFalse(state["clean"])
        self.assertIn("unlisted-books", [q["kind"] for q in state["problems"]])
        self.assertEqual(_tjs(root, "close-year", "--yes").returncode, 1)
        self.assertFalse((root / "filed/2025.json").exists())


def _no_stamp(doc):
    """A command's JSON without its time stamps."""
    if isinstance(doc, dict):
        return {k: _no_stamp(v) for k, v in doc.items() if k != "generated_at"}
    if isinstance(doc, list):
        return [_no_stamp(v) for v in doc]
    return doc


class TestABookPutBackIsSeen(unittest.TestCase):
    """work/.deps/ is taxjson's records' folder: the run writes a book's
    record there whatever was at its place (a file of yours is moved to
    work/kept/ first, TJ-6248), so the record holds the bytes it wrote, and a book put back
    after the run (an earlier copy) reads as replaced: every filing command
    refuses it or gives the rebuilt figure. Declining to write left no
    evidence, and the earlier figure was exported and locked (TJ-4973)."""

    _CA = ('[settings]\nyear = 2025\ncountry = "canada"\nbase_currency = "CAD"\n'
           'source_currencies = []\n')
    _BOX18 = ('[[capital_gains_dividends]]\naccount = "margin"\namount = "all"\n'
              'date = 2025-05-12\nsymbol = "ZZQ.TO"\n')
    _DIVIDEND = "DIVIDEND 2025-05-12 10:00:00 ZZQ.TO 0 CAD 0 80.00 0\n"
    _NOTES = '{"notes": "my copy"}\n'

    def _project(self, kind: str) -> tuple:
        """(project, the book, the form, the input edit) of `kind`."""
        cfg, trades = self._CA + '[accounts.margin]\ntype = "taxable"\n', _FEES
        book, form, edit = "margin_gains_wash.json", "schedule3", ("90 359", "120 479")
        if kind == "us":
            cfg = cfg.replace('"canada"', '"usa"').replace('"CAD"', '"USD"')
            trades, form = _FEES.replace("ZZQ.TO", "ZZQ").replace("CAD", "USD"), "8949"
        elif kind == "crypto":
            cfg = (self._CA + 'local_timezone = "America/Toronto"\n'
                   '[accounts.margin]\ntype = "taxable"\ncrypto = true\n')
            trades, book = _FEES.replace("ZZQ.TO", "ZZC"), "margin_gains.json"
        elif kind == "box18":
            cfg, trades = cfg + self._BOX18, _FEES + self._DIVIDEND
            book, edit = "box18.json", ("80.00", "20.00")
        elif kind == "report":
            book = "margin_report.json"
        root = Path(private_dir()) / "p"
        plant(root / "taxjson.toml", cfg)
        plant(root / "inputs/margin/trades.tt", trades)
        return root, book, form, edit

    def _read(self, root: Path, form: str) -> dict:
        """What each filing reader gives: (exit, its JSON or None)."""
        got = {}
        for args in (("form-export", "--form", form, "--json"), ("sum", "--json"),
                     ("carryover", "--json")):
            r = _tjs(root, *args)
            got[args[0]] = (r.returncode, _no_stamp(json.loads(r.stdout))
                            if r.returncode == 0 else None)
        return got

    def _closed(self, root: Path) -> tuple:
        r = _tjs(root, "close-year", "--yes")
        lock = root / "filed/2025.json"
        return r.returncode, (json.loads(lock.read_text(encoding="utf-8"))["accounts"]
                              if r.returncode == 0 else None)

    def test_a_book_put_back_after_a_file_of_yours_at_its_records_place(self):
        for kind in ("wash", "us", "crypto", "box18", "report"):
            with self.subTest(kind=kind):
                root, book, form, (was, now) = self._project(kind)
                self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
                earlier = (root / "work" / book).read_bytes()
                tt = root / "inputs/margin/trades.tt"
                tt.write_text(tt.read_text(encoding="utf-8").replace(was, now),
                              encoding="utf-8")
                plant(root / "work/.deps" / f"{book}.json", self._NOTES)
                r = _tjs(root, "run", "--no-input")
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                rebuilt = self._read(root, form)
                self.assertTrue(all(code == 0 for code, _doc in rebuilt.values()), rebuilt)
                ref = Path(private_dir()) / "ref"
                shutil.copytree(root, ref, symlinks=True)
                closed = self._closed(ref)
                self.assertEqual(closed[0], 0)
                (root / "work" / book).write_bytes(earlier)
                for name, (code, doc) in self._read(root, form).items():
                    with self.subTest(command=name):
                        if code:
                            self.assertEqual((code, doc), (1, None))
                        else:
                            self.assertEqual(doc, rebuilt[name][1])
                code, accounts = self._closed(root)
                if code:
                    self.assertEqual((code, accounts), (1, None))
                else:
                    self.assertEqual(accounts, closed[1])

    def test_json_of_yours_at_the_box_18_splits_record_place(self):
        """The run moves it aside and writes its own: the readers read the
        split as the run wrote it."""
        root, book, form, _edit = self._project("box18")
        plant(root / "work/.deps/box18.json.json", '{"format": 2, "notes": "my copy"}\n')
        self.assertEqual(_tjs(root, "run", "--no-input").returncode, 0)
        for name, (code, _doc) in self._read(root, form).items():
            with self.subTest(command=name):
                self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
