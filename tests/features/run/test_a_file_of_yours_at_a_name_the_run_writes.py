"""A file of yours, or a hand edit of a generated one, at one of taxjson's
names in work/ or reports/ is moved to work/kept/ and named before `tjs run`
writes over or removes it: never lost in silence, never a stopped run
(backlog TJ-6240, TJ-6241, TJ-6218, TJ-6341, TJ-6353, TJ-6248).

- An edited report, book and `.diag`, and files of yours at names the run
  removes: each moved, its bytes kept, the run's own in its place.
- A folder at a name (a link too, its target untouched): moved.
- At a first run; a file at a record's place.
- What taxjson wrote is never moved: runs again, `--account`, a run killed,
  a copy with other times, `tjs clean`, a tool in a process of its own, a
  work/ an older taxjson wrote (its files with no note), records gone.
- A move that fails stops the run, the file left; a note that could not be
  kept leaves no file taken for yours.

All data synthetic."""
import contextlib
import json
import os
import shutil
import signal
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from _support.cli_clean_files import as_an_older_work, plant
from _support.cli_command_runs import _tjs
from _support.cli_inproc import inproc_let_go
from _support.suite_child_env import child_env
from _support.suite_projects import accounts_files_project
from _tmpfiles import private_dir

from taxjson.lib import records as R
from taxjson.lib import safe_write as SW
from taxjson.lib.dispatch import python_module_argv
from taxjson.pipeline import run_state
from taxjson.pipeline import stage_table as ST

_BOOK = ("BUYSELL 2025-01-08 10:00:00 {t} 100 CAD 5 -500 0\n"
         "BUYSELL 2025-03-04 10:00:00 {t} -40 CAD 6 240 0\n")


def _made() -> Path:
    """Two taxable accounts and a registered one, on made-up tickers."""
    return accounts_files_project(
        Path(private_dir()) / "p",
        accounts={"margin": "taxable", "second": "taxable", "tfsa": "sheltered"},
        files={"margin/t.tt": _BOOK.format(t="ZYQ.TO"), "second/t.tt": _BOOK.format(t="ZXQ.TO"),
               "tfsa/t.tt": _BOOK.format(t="ZWQ.TO")})


def _yours(p: Path, text: str) -> Path:
    """`p` holding `text`, with no record of taxjson's."""
    plant(p, text)
    R.record_path(p).unlink(missing_ok=True)
    return p


class _Runs(unittest.TestCase):
    maxDiff = None

    def _run(self, root: Path, *args: str, code: int = 0, **env: str) -> str:
        r = _tjs(root, "run", "--no-input", *args, env_extra=env)
        self.assertEqual(r.returncode, code, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertNotIn("Traceback", r.stderr)
        return " ".join((r.stdout + r.stderr).split())

    def _kept(self, root: Path) -> dict:
        d = root / "work/kept"
        return {p.name: p.read_text() for p in d.iterdir() if p.is_file()} if d.is_dir() else {}

    def _nothing_moved(self, root: Path, said: str = "") -> None:
        self.assertFalse((root / "work/kept").exists(), sorted(self._kept(root)))
        self.assertNotIn("work/kept/", said)


class TestYoursIsMoved(_Runs):

    def test_an_edit_of_a_report_a_book_and_the_notes_beside_it(self):
        root = _made()
        self._run(root)
        names = ("reports/margin.sum", "work/margin_base.json", "work/margin_gains.json.diag")
        own = {}
        for n in names:
            p = root / n
            own[n] = p.read_bytes() if p.is_file() else None
            with open(p, "a", encoding="utf-8") as f:
                f.write("my note\n")
        said = self._run(root)
        kept = self._kept(root)
        for n in names:
            self.assertIn("my note\n", kept[Path(n).name])
            self.assertIn(n, said)
            self.assertEqual((root / n).read_bytes() if (root / n).is_file() else None, own[n])
        # Once: the next run moves nothing, and the filing commands answer.
        self.assertNotIn("moved", self._run(root))
        self.assertEqual(sorted(self._kept(root)), sorted(kept))
        self.assertEqual(_tjs(root, "sum").returncode, 0)

    def test_one_edit_is_one_line_with_where_it_went(self):
        root = _made()
        self._run(root)
        plant(root / "reports/margin.sum", "mine\n")
        self.assertIn("moved reports/margin.sum to work/kept/margin.sum (edited since "
                      "taxjson wrote it); this run writes its own", self._run(root))
        plant(root / "reports/margin.sum", "mine again\n")
        self.assertIn("to work/kept/margin-2.sum", self._run(root))
        self.assertEqual(self._kept(root), {"margin.sum": "mine\n", "margin-2.sum": "mine again\n"})

    def test_files_of_yours_at_names_the_run_removes(self):
        root = _made()
        self._run(root)
        names = ("work/margin_gains_wash.json.diag", "work/second_gains.json.diag",
                 "work/pending_elections.json", "work/in_kind.json",
                 "work/ticker.map.effective", "work/skipped_accounts.json",
                 "work/.run_started", "work/.inputs_fingerprint.set_aside.json",
                 "work/split_readings.state", "work/margin_split_findings.state",
                 "work/tfsa_gains_wash.json", "work/tfsa_gains_wash.traces",
                 "reports/tfsa_wash.sum", "reports/fees.rpt.diag")
        for n in names:
            self.assertFalse((root / n).exists(), n)
            _yours(root / n, f"mine: {n}\n")
        said = self._run(root)
        self.assertNotIn("removed stale", said)
        self.assertEqual(self._kept(root), {Path(n).name: f"mine: {n}\n" for n in names})
        for n in names:
            self.assertFalse((root / n).exists(), n)
        # What it leaves are books the filing commands read.
        self.assertEqual(_tjs(root, "sum").returncode, 0)

    def test_a_folder_or_a_link_at_a_name(self):
        root = _made()
        self._run(root)
        mine = plant(root / "notes.txt", "my notes\n")
        for n in ("work/margin_split_findings.state", "work/second_base.json",
                  "work/to_base.csv", "reports/second.sum"):
            (root / n).unlink(missing_ok=True)
            (root / n).mkdir()
            plant(root / n / "in.txt", n)
        for n in ("work/margin_gains.json", "reports/margin.sum"):
            (root / n).unlink()
            (root / n).symlink_to(mine)
        self._run(root)
        for n in ("margin_split_findings.state", "second_base.json", "to_base.csv", "second.sum"):
            self.assertTrue((root / "work/kept" / n / "in.txt").is_file(), n)
        self.assertEqual(mine.read_text(), "my notes\n")
        for n in ("margin_gains.json", "margin.sum"):
            self.assertEqual((root / "work/kept" / n).resolve(), mine.resolve())
        for n in ("work/margin_gains.json", "work/second_base.json", "reports/fees.rpt"):
            self.assertEqual(R.vouched(root / n), R.OK, n)

    def test_before_the_first_run(self):
        root = _made()
        for n in ("work/split_readings.state", "work/margin_base.json", "reports/fees.rpt"):
            plant(root / n, f"mine: {n}\n")
        self._run(root)
        self.assertEqual(sorted(self._kept(root)),
                         ["fees.rpt", "margin_base.json", "split_readings.state"])

    def test_a_file_at_a_records_place_no_longer_hides_a_save(self):
        root = _made()
        self._run(root)
        rec = plant(R.record_path(root / "reports/margin.sum"), '{"x": 1}')
        said = self._run(root)
        self.assertIn("work/.deps/reports/margin.sum.json", said)
        self.assertEqual(self._kept(root), {"margin.sum.json": '{"x": 1}'})
        self.assertEqual(R.read_strict(rec)[0], R.OK)
        self.assertEqual(R.vouched(root / "reports/margin.sum"), R.OK)

    def test_a_run_that_stops_says_what_it_moved(self):
        root = _made()
        self._run(root)
        plant(root / "work/margin_base.json", "mine\n")
        plant(root / "inputs/second/t.tt", "BUYSELL 2025-01-08 10:00:00 ZXQ.TO oops\n")
        r = _tjs(root, "run", "--no-input")
        self.assertNotEqual(r.returncode, 0)
        if not (root / "work/kept").exists():       # (it stopped before the book's write)
            self.assertEqual((root / "work/margin_base.json").read_text(), "mine\n")
        else:
            self.assertIn("work/kept/margin_base.json", r.stdout)

    def test_a_move_that_fails_stops_the_run_and_keeps_the_file(self):
        for n in ("work/margin_base.json", "work/in_kind.json", "reports/margin.sum"):
            with self.subTest(n):
                root = _made()
                self._run(root)
                _yours(root / n, "mine\n")
                plant(root / "work/kept", "a file\n")
                r = _tjs(root, "run", "--no-input")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(n, r.stderr)
                self.assertIn("work/kept/", r.stderr)
                self.assertNotIn("Errno", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual((root / n).read_text(), "mine\n")


    def test_a_save_beside_a_file_at_its_records_place(self):
        """The list knows the report still: the save is moved too (TJ-6248)."""
        root = _made()
        self._run(root)
        rec = plant(R.record_path(root / "reports/margin.sum"), '{"x": 1}')
        self._run(root)
        plant(rec, '{"x": 2}')
        plant(root / "reports/margin.sum", "mine\n")
        self._run(root)
        self.assertEqual(self._kept(root), {"margin.sum.json": '{"x": 1}', "margin.sum": "mine\n",
                                            "margin.sum-2.json": '{"x": 2}'})

    def test_what_a_tool_in_a_process_of_its_own_writes(self):
        root = _made()
        self._run(root)
        names = ("work/margin_gains.traces", "work/.margin_gains.timeline.json",
                 "reports/wash_radar_margin.json")
        for n in names:
            plant(root / n, f"mine: {n}\n")
        self._run(root, TAXJSON_DISPATCH="subprocess")
        self.assertEqual(self._kept(root), {Path(n).name: f"mine: {n}\n" for n in names})

    def test_a_file_of_yours_at_the_lists_name(self):
        root = _made()
        self._run(root)
        lst = plant(root / "work" / R.LIST_FILE, "mine\n")
        SW.write_atomic(root / "work/margin_base.json", "{}\n")
        self.assertEqual(lst.read_text(), "mine\n")
        r = _tjs(root, "clean")
        self.assertEqual((r.returncode, lst.read_text()), (2, "mine\n"))
        self._run(root)
        self.assertEqual(self._kept(root), {R.LIST_FILE: "mine\n"})
        self.assertEqual(_tjs(root, "clean").returncode, 0)
        self.assertFalse(lst.exists())

    def test_the_note_on_a_narrow_console(self):
        """Where the files went is said within 80 columns, and that the run
        writes its own only where it does."""
        root = _made()
        self._run(root)
        plant(root / "reports/margin.sum", "mine\n")
        r = _tjs(root, "run", "--no-input", env_extra={"TAXJSON_WIDTH": "80"})
        self.assertIn("moved reports/margin.sum to work/kept/margin.sum", r.stdout)
        plant(root / "work/pending_elections.json", "mine\n")
        said = self._run(root)
        self.assertIn("moved work/pending_elections.json to work/kept/", said)
        self.assertNotIn("writes its own", said)
        for n in ("margin.sum", "second.sum", "tfsa.sum", "fees.rpt"):
            plant(root / "reports" / n, "mine\n")
        r = _tjs(root, "run", "--no-input", env_extra={"TAXJSON_WIDTH": "80"})
        self.assertIn("moved 4 files to work/kept/: reports/", r.stdout)


class TestTaxjsonsOwnIsNot(_Runs):

    def test_ordinary_runs(self):
        root = _made()
        for args in ((), (), ("--account", "margin"), ("--account", "tfsa"), ()):
            self._nothing_moved(root, self._run(root, *args))
        self._nothing_moved(root, self._run(root, TAXJSON_DISPATCH="subprocess"))
        # [[distributions]]: the merged book staged, then written over in place.
        cfg = root / "taxjson.toml"
        cfg.write_text(cfg.read_text() + '\n[[distributions]]\nsymbol = "ZYQ.TO"\n'
                       'record_date = 2025-02-03\nper_share = 0.50\n')
        for _ in range(2):
            self._nothing_moved(root, self._run(root))
        # An input changed, an account's gone, one retyped.
        plant(root / "inputs/margin/t.tt", _BOOK.format(t="ZVQ.TO"))
        self._nothing_moved(root, self._run(root))
        cfg.write_text(cfg.read_text().replace('[accounts.second]\ntype = "taxable"',
                                               '[accounts.second]\ntype = "sheltered"'))
        self._nothing_moved(root, self._run(root))
        cfg.write_text(cfg.read_text().replace('[accounts.second]\ntype = "sheltered"\n', ""))
        shutil.rmtree(root / "inputs/second")
        self._nothing_moved(root, self._run(root))

    def test_a_copy_with_other_times_and_after_clean(self):
        root = _made()
        self._run(root)
        copy = root.with_name("copy")
        shutil.copytree(root, copy, copy_function=shutil.copyfile)
        for i, p in enumerate(sorted(copy.rglob("*"))):
            os.utime(p, (1_600_000_000 + i, 1_600_000_000 + i))
        self._nothing_moved(copy, self._run(copy))
        self.assertEqual(_tjs(copy, "clean").returncode, 0)
        self._nothing_moved(copy, self._run(copy))

    def test_after_runs_that_were_killed(self):
        for first in (True, False):
            with self.subTest(first=first):
                root = _made()
                if not first:
                    self._run(root)
                for sig, wait in ((signal.SIGKILL, 1.2), (signal.SIGINT, 1.6), (signal.SIGKILL, 2)):
                    p = subprocess.Popen(
                        python_module_argv("taxjson.bin.taxjson_run",
                                           ["-C", str(root), "run", "--no-input"]),
                        env=dict(os.environ, **child_env(TAXJSON_OFFLINE="1")), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(wait)
                    p.send_signal(sig)
                    p.wait()
                self._nothing_moved(root, self._run(root))

    def test_killed_between_a_note_and_its_rename(self):
        root = _made()
        self._run(root)
        p = root / "work/margin_base.json.diag"
        SW.write_atomic(p, "the last run's\n")

        real = os.replace

        def killed(tmp, final):
            if final == str(p):
                raise SystemExit
            real(tmp, final)
        with mock.patch.object(SW.os, "replace", killed), self.assertRaises(SystemExit):
            SW.publish(plant(root / "work/x.part", "the next run's\n"), p)
        self.assertEqual((p.read_text(), R.vouched(p)), ("the last run's\n", R.CHANGED))
        self._nothing_moved(root, self._run(root))

    def test_a_work_folder_an_older_taxjson_wrote(self):
        root = _made()
        self._run(root)
        # As it left it: no note of what its stages wrote beside their
        # outputs, no list of what it wrote.
        as_an_older_work(root)
        plant(root / "work/margin_base.json.diag", "note: an older run's\n")
        self._nothing_moved(root, self._run(root))
        self.assertIsNotNone(R.files_written(root / "work"))

    def test_what_an_older_taxjson_left_and_no_run_has_written_since(self):
        """Its file that no stage of the upgrade's run writes or removes (its
        checklist's verdicts here) is listed as it is: written over by
        taxjson later, moved once it is edited."""
        root = _made()
        self._run(root)
        as_an_older_work(root)
        p = plant(root / "work/checklist_results.json", '{"older": "verdicts"}\n')
        for args in ((), ("--account", "margin"), ()):
            self._nothing_moved(root, self._run(root, *args))
        self.addCleanup(run_state.begin_run)
        run_state.begin_run()
        ST.begin_keeping(root / "work")
        with SW.keeping(ST.keep_from_run):
            SW.write_atomic(p, '{"new": "verdicts"}\n')
            self.assertEqual(run_state.current.kept_yours, [])
            plant(p, "mine\n")
            SW.write_atomic(p, '{"newer": "verdicts"}\n')
        self.assertEqual(self._kept(root), {"checklist_results.json": "mine\n"})

    def test_an_accounts_files_from_before_the_records(self):
        """work/'s records gone, and the account with no inputs at the next
        run, which leaves its files: taken as taxjson's when its export is
        back."""
        root = _made()
        self._run(root)
        self._no_records(root)
        tt = root / "inputs/second/t.tt"
        text = tt.read_text()
        tt.unlink()
        self._nothing_moved(root, self._run(root))
        plant(tt, text)
        self._nothing_moved(root, self._run(root))
        self._nothing_moved(root, self._run(root))
        plant(root / "work/second_gains.json", "mine\n")
        self._run(root)
        self.assertEqual(self._kept(root), {"second_gains.json": "mine\n"})

    def _no_records(self, root: Path) -> None:
        for n in ("work/to_base.csv", "reports/run_summary.json"):
            (root / n).unlink(missing_ok=True)      # (moved with no record before too: TJ-6212)
        for p in (root / "work").glob(".*"):
            shutil.rmtree(p) if p.is_dir() else p.unlink()

    def test_records_gone_from_a_copy(self):
        root = _made()
        self._run(root)
        self._no_records(root)
        self._nothing_moved(root, self._run(root))

    def test_a_project_file_that_is_a_link(self):
        """Every file is noted as in any project, and `tjs clean` knows them."""
        root = _made()
        (root / "conf").mkdir()
        (root / "taxjson.toml").rename(root / "conf/taxjson.toml")
        (root / "taxjson.toml").symlink_to("conf/taxjson.toml")
        for _ in range(2):
            self._nothing_moved(root, self._run(root))
        plant(root / "reports/margin.sum", "mine\n")
        self._run(root)
        self.assertEqual(self._kept(root), {"margin.sum": "mine\n"})
        self.assertEqual(_tjs(root, "clean").returncode, 0)

    def test_the_project_file_away_while_a_file_is_written(self):
        root = _made()
        self._run(root)
        (root / "taxjson.toml").rename(root / "away")
        SW.write_atomic(root / "work/margin_base.json", "{}\n")
        (root / "away").rename(root / "taxjson.toml")
        self._nothing_moved(root, self._run(root))

    def test_work_deleted_and_reports_left(self):
        """The run's own message for a damaged work/ says to delete it."""
        for args in ((), ("--account", "margin")):
            with self.subTest(args):
                root = _made()
                self._run(root)
                shutil.rmtree(root / "work")
                self._nothing_moved(root, self._run(root, *args))
                self._nothing_moved(root, self._run(root))
                plant(root / "reports/second.sum", "mine\n")
                self._run(root)
                self.assertEqual(self._kept(root), {"second.sum": "mine\n"})

    def test_every_report_a_run_writes_reads_as_one(self):
        """What tells reports/ a run wrote from a new project's (above)."""
        root = _made()
        self._run(root)
        for p in (root / "reports").iterdir():
            if p.name != "run_summary.json":
                self.assertTrue(ST._reads_as_ours(p), p.name)

    def test_the_records_gone_but_not_the_list(self):
        """The list alone knows them: nothing is moved but an edit."""
        for gone in ("work/.deps", "work/.deps/reports"):
            with self.subTest(gone):
                root = _made()
                self._run(root)
                (root / "work/to_base.csv").unlink(missing_ok=True)     # (its own rule: TJ-6212)
                shutil.rmtree(root / gone)
                plant(root / "reports/margin.sum", "mine\n")
                self._run(root)
                self.assertEqual(self._kept(root), {"margin.sum": "mine\n"})

    def test_records_that_could_not_be_written(self):
        """work/.deps/ read-only for a run (its inputs changed): the list
        holds what the records could not."""
        if os.geteuid() == 0:
            self.skipTest("root writes anywhere")
        root = _made()
        self._run(root)
        plant(root / "inputs/margin/t.tt", _BOOK.format(t="ZVQ.TO"))
        deps = [root / "work/.deps/reports", root / "work/.deps"]
        try:
            for d in deps:
                d.chmod(0o500)
            self._nothing_moved(root, self._run(root))
        finally:
            for d in reversed(deps):
                d.chmod(0o700)
        self._nothing_moved(root, self._run(root))

    def test_a_list_that_could_not_be_added_to(self):
        """A full disk: neither the record nor the list takes the note of a
        file. The list is no longer whole, so it goes, and nothing is moved
        until a run lists what is there."""
        root = _made()
        self._run(root)
        plant(root / "inputs/margin/t.tt", _BOOK.format(t="ZVQ.TO"))
        full, real, record = [], os.write, R.write_record

        def write(fd, data):
            if b"margin_base.json" in data and not full:
                full.append(data)
                raise OSError(28, "No space left on device")
            return real(fd, data)

        def refused(out, rec):
            if Path(out).name == "margin_base.json":
                raise OSError(28, "No space left on device")
            record(out, rec)
        with mock.patch.object(R.os, "write", write), \
                mock.patch.object(R, "write_record", refused):
            code, out, err = inproc_let_go(root, "run", "--no-input")
        self.assertEqual((code, len(full)), (0, 1), err)
        self._nothing_moved(root, out)
        self._nothing_moved(root, self._run(root))
        plant(root / "reports/margin.sum", "mine\n")
        self._run(root)
        self.assertEqual(self._kept(root), {"margin.sum": "mine\n"})

    def test_work_put_back_from_an_older_copy(self):
        """Its list knows nothing of the reports the runs since wrote."""
        root = _made()
        self._run(root)
        shutil.copytree(root / "work", root / "copy")
        time.sleep(1.1)                         # (a snapshot's time is to the second)
        plant(root / "inputs/margin/t.tt", _BOOK.format(t="ZVQ.TO"))
        self._run(root)
        shutil.rmtree(root / "work")
        (root / "copy").rename(root / "work")
        self._nothing_moved(root, self._run(root))
        # An edited snapshot keeps the time it was taken: it is moved.
        p = root / "reports/margin_holdings.toml"
        plant(p, p.read_text() + "# my note\n")
        self._run(root)
        self.assertEqual(sorted(self._kept(root)), ["margin_holdings.toml"])

    def test_a_summary_with_no_list(self):
        """The first run after an upgrade (no list) moves an edited run
        summary, as the release before did, and no other: not one its record
        does not know because an older release, or the run of another copy,
        wrote it."""
        from taxjson.lib.fingerprint_record import FINGERPRINT_FILE
        made = _made()
        self._run(made)
        (made / "work" / R.LIST_FILE).unlink()

        def other(root, **changed):             # (as every release lays it out)
            p = root / "reports/run_summary.json"
            plant(p, json.dumps({**json.loads(p.read_text()), **changed},
                                indent=2, sort_keys=True) + "\n")
            return p.read_text()

        def in_place(root):
            return other(root, year=1999)

        def a_line(root):
            p = root / "reports/run_summary.json"
            plant(p, p.read_text().replace("{\n", '{\n  "my_note": "kept",\n', 1))
            return p.read_text()

        def a_line_and_the_records_of_an_older_release(root):
            older_release(root)
            return a_line(root)

        def older_release(root):
            other(root, year=1999)
            fp = root / "work" / FINGERPRINT_FILE
            plant(fp, json.dumps({**json.loads(fp.read_text()), "code": "0" * 64}))

        def older_work(root):
            other(root, year=1999)
            p = root / "reports/margin_holdings.toml"
            plant(p, p.read_text().replace("generated_at = ", "generated_at =  ", 1))

        def no_records(root):
            other(root, year=1999)
            shutil.rmtree(root / "work/.deps")

        for change in (in_place, a_line, a_line_and_the_records_of_an_older_release,
                       older_release, older_work, no_records):
            with self.subTest(change.__name__):
                root = Path(private_dir()) / "p"
                shutil.copytree(made, root)
                mine = change(root)
                said = self._run(root)
                self.assertEqual(self._kept(root), {"run_summary.json": mine} if mine else {})
                self.assertEqual("moved reports/run_summary.json to work/kept/" in said, bool(mine))

    def test_an_older_taxjson_run_since(self):
        """An older release, installed again, ran and lists nothing: its files
        are none the list holds."""
        from taxjson.lib.fingerprint_record import FINGERPRINT_FILE
        root = _made()
        self._run(root)
        listed = (root / "work" / R.LIST_FILE).read_bytes()
        fp = root / "work" / FINGERPRINT_FILE
        plant(fp, json.dumps({**json.loads(fp.read_text()), "code": "0" * 64}))
        for n in ("reports/fees.rpt", "work/margin_gains.traces"):
            _yours(root / n, "an older release's\n")
        self.assertEqual((root / "work" / R.LIST_FILE).read_bytes(), listed)
        self._nothing_moved(root, self._run(root))


class TestTheKeeper(unittest.TestCase):

    def test_only_in_a_run_and_only_straight_in_work_and_reports(self):
        root = _made()
        (root / "work").mkdir()
        p = plant(root / "work/x.state", "mine\n")
        SW.write_atomic(p, "written\n")                 # (no run: as before)
        self.assertEqual(p.read_text(), "written\n")
        self.addCleanup(run_state.begin_run)
        run_state.begin_run()
        ST.begin_keeping(root / "work")
        inside = plant(root / "work/compare/x.state", "mine\n")
        with SW.keeping(ST.keep_from_run):
            SW.write_atomic(inside, "written\n")
            SW.write_atomic(p, "again\n")
        self.assertEqual([r for r, _to, _w in run_state.current.kept_yours], [])
        with contextlib.suppress(FileNotFoundError):
            R.record_path(p).unlink()
        plant(p, "mine\n")
        with SW.keeping(ST.keep_from_run):
            SW.write_atomic(p, "mine\n")                # (the bytes it writes: nothing to keep)
            self.assertEqual(run_state.current.kept_yours, [])
            plant(p, "")
            SW.write_atomic(p, "again\n")               # (an empty file)
            self.assertEqual(run_state.current.kept_yours, [])
            plant(p, "my notes\n")
            self.assertFalse(R.remove_written(p))
        self.assertEqual([r for r, _to, _w in run_state.current.kept_yours], ["work/x.state"])
        self.assertEqual((root / "work/kept/x.state").read_text(), "my notes\n")


if __name__ == "__main__":
    unittest.main()
