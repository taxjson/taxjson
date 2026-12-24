"""The gains files a filing command reads are the last full run's, or the
command says they are not, in its refusal, its banner and its document
alike. With one taxable account's gains files gone, `tjs sum` read the
others' as the whole, and it, `tjs list` and `tjs carryover` said the books
were clean, where `tjs form-export` refused; one whose folder holds a
positions report only, or nothing, got a refusal no run cures, or none at all
(TJ-6002). A stale wash file was said only in a line of the gains-file
resolver, beside a document whose `books_state` was clean, and above the
refusals (TJ-6003). The plain gains file of an account with no wash pass was
served when replaced (TJ-6038), and so were the books a run that stopped or
failed wrote for an account whose export was then taken out (the next full run
kept them), and the report `tjs sum` reads beside the gains file (TJ-6051).
Synthetic data only: made-up tickers, amounts under 1,000."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _style import CapturedWidth
from _paths import EXAMPLES
from _support.cli_inproc import inproc
from _support.filing_positions_reports import _RBC_HOLD
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# A gain of 150.00, and the same purchase sold at 35 (250.00).
GAIN_150 = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
GAIN_250 = GAIN_150.replace("25 250", "35 350")
BUY = "BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 -50 0\n"
COIN_150 = GAIN_150.replace("ZZQ.TO", "ZZC")
# A gain of 200.00 in a coin, and one of 300.00 with a holding left.
COIN_200 = GAIN_150.replace("ZZQ.TO", "ZZD").replace("25 250", "30 300")
GAIN_300 = (GAIN_150.replace("ZZQ.TO", "ZZB.TO").replace("25 250", "40 400")
            + "BUYSELL 2025-05-07 10:00:00 ZZH.TO 7 CAD 10 -70 0\n")
BAD_LINE = "BUYSELL not a line\n"


def stopped_at(name: str):
    """A run stopped (Ctrl-C) as it writes work/`name`."""
    from taxjson.pipeline import stages
    real = stages.run_to_file

    def stop(cmd, out, *a, **kw):
        if Path(out).name == name:
            raise KeyboardInterrupt
        return real(cmd, out, *a, **kw)
    return mock.patch.object(stages, "run_to_file", stop)


def make_crypto(toml: Path) -> None:
    """taxjson.toml's last account made a crypto account."""
    toml.write_text(toml.read_text() + "crypto = true\n")


class _Project(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_ok(self, root):
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return err

    def kept(self, path: Path) -> Path:
        """A copy of `path` aside, as a person keeps one."""
        aside = self.tmp / "aside" / path.name
        aside.parent.mkdir(exist_ok=True)
        shutil.copy2(path, aside)
        return aside

    def refused(self, root, cmd, said):
        code, out, err = inproc(root, cmd, "--json")
        self.assertEqual(code, 1, out[-500:] + err[-500:])
        self.assertEqual(out, "")
        self.assertIn(said, err)
        return err

    def state(self, root, cmd):
        """(`books_state` of `cmd --json`, its stderr); exit 0."""
        code, out, err = inproc(root, cmd, "--json")
        self.assertEqual(code, 0, err[-1000:])
        return json.loads(out)["books_state"], err

    def figures(self, root):
        """(`tjs sum --json`'s realized, `tjs form-export --json`'s gain),
        both clean."""
        code, out, err = inproc(root, "sum", "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        code, out, err = inproc(root, "form-export", "--json")
        self.assertEqual(code, 0, err[-1000:])
        exp = json.loads(out)
        self.assertTrue(exp["books_state"]["clean"], exp["books_state"])
        return doc["totals"]["realized"], exp["totals"]["gain_all"]


class TestAnAccountsGainsFilesGone(_Project):
    """TJ-6002: one fact, one answer: the filing commands refuse, the views
    say it in `books_state`, as form-export refused."""

    def test_sum_list_and_carryover(self):
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "sheltered"},
            files={"aaa/a.tt": GAIN_150, "bbb/b.tt": BUY})
        self.run_ok(root)
        for name in ("aaa_gains.json", "aaa_gains_wash.json"):
            shutil.move(root / "work" / name, self.tmp / name)
        said = ("no gains file for taxable account(s) aaa — the last `tjs run` did not "
                "build them (did it fail?)")
        for cmd in ("sum", "carryover", "form-export"):
            with self.subTest(cmd):
                self.refused(root, cmd, said)
        state, err = self.state(root, "list")
        self.assertEqual(state, {"clean": False, "problems": [
            {"kind": "no-gains-file", "text": said}]})
        self.assertEqual(err.count(said), 1, err)
        self.run_ok(root)
        self.assertEqual(self.figures(root), (150.0, 150.0))

    def test_one_of_two_taxable_accounts(self):
        # Its missing wash file is not run-clean's `unblended` too: one fact,
        # one problem, the refusal's.
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "taxable"},
            files={"aaa/a.tt": GAIN_150, "bbb/b.tt": BUY})
        self.run_ok(root)
        for name in ("aaa_gains.json", "aaa_gains_wash.json"):
            (root / "work" / name).unlink()
        said = ("no gains file for taxable account(s) aaa — the last `tjs run` did not "
                "build them (did it fail?)")
        self.refused(root, "sum", said)
        state, err = self.state(root, "list")
        self.assertEqual(state["problems"], [{"kind": "no-gains-file", "text": said}])
        self.assertEqual(err.count(said), 1, err)


class TestATaxableAccountWithNothingARunBuildsFrom(_Project):
    """TJ-6002: a taxable account whose folder holds a positions report only,
    or nothing: no run builds its books. `tjs sum` served the other accounts'
    figures (or said nothing, the folder empty) and the other filing commands
    asked for a run that could not build them; one sentence now, the cure in
    it, and one problem in the views."""

    SAID = ("no activity export or .tt for taxable account(s) bbb in inputs/bbb (a positions "
            "report or an empty folder builds no books): save the account's activity export "
            "for the year there (one with no rows if it had no trades: a header-only export "
            "builds its books) or a .tt, or remove [accounts.bbb] from taxjson.toml if you "
            "hold none")

    def _project(self, files):
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "taxable"},
            files={"aaa/a.tt": GAIN_150, **files})
        err = self.run_ok(root)
        self.assertNotIn("`tjs run` first", err)
        return root

    def said_alike(self, root, views=("list", "cash")):
        for cmd in ("sum", "form-export", "gains-cra", "t1135", "carryover"):
            with self.subTest(cmd):
                err = self.refused(root, cmd, self.SAID)
                self.assertEqual(err.count(self.SAID), 1, err)
                self.assertNotIn("`tjs run`", err)        # no run cures it
        for force in ((), ("--force",)):
            with self.subTest("close-year", force=force):
                code, _out, err = inproc(root, "close-year", "--yes", *force)
                self.assertEqual(code, 1, err[-1000:])
                self.assertEqual(err.count(self.SAID), 1, err)
                self.assertNotIn("did it fail?", err)
        self.assertFalse((root / "filed").exists() and any((root / "filed").iterdir()))
        one = [{"kind": "no-activity-input", "text": self.SAID}]
        for cmd in views:
            with self.subTest(cmd):
                state, err = self.state(root, cmd)
                self.assertEqual(state, {"clean": False, "problems": one})
                self.assertNotIn("`tjs run` first", err)
        code, out, err = inproc(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "run-clean"]
        self.assertEqual(step["problems"], one)

    def test_a_positions_report_only(self):
        root = self._project({"bbb/holdings.csv": _RBC_HOLD})
        self.said_alike(root)
        # The cure it names: an activity export with no rows builds its books.
        head = (EXAMPLES / "questrade_demo.csv").read_text().splitlines()[0]
        (root / "inputs" / "bbb" / "activity.csv").write_text(head + "\n")
        self.run_ok(root)
        self.assertEqual(self.figures(root), (150.0, 150.0))

    def test_an_empty_folder(self):
        root = self._project({})
        self.said_alike(root)
        (root / "inputs" / "bbb" / "none.tt").write_text("")
        self.run_ok(root)
        self.assertEqual(self.figures(root), (150.0, 150.0))

    def test_a_fresh_projects_unused_crypto_account(self):
        # A crypto account whose inputs/crypto/ holds a README only (what
        # `tjs init` made before it wrote that account commented out,
        # TJ-6230): refused, its table named (the owner's call: one switch
        # makes it the run's warning alone).
        from taxjson.lib import checklist
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "crypto": "taxable"},
            files={"aaa/a.tt": GAIN_150, "crypto/README.txt": "Save the exports here.\n"},
            settings='local_timezone = "America/Toronto"')
        make_crypto(root / "taxjson.toml")
        self.run_ok(root)
        said = self.SAID.replace("bbb", "crypto")
        err = self.refused(root, "sum", said)
        self.assertNotIn("`tjs run`", err)
        with mock.patch.object(checklist, "EMPTY_TAXABLE_FOLDER_REFUSED", False):
            self.assertEqual(self.figures(root), (150.0, 150.0))
            # (a positions report is refused either way)
            (root / "inputs" / "crypto" / "holdings.csv").write_text(_RBC_HOLD)
            self.run_ok(root)
            self.refused(root, "sum", said)

    def test_the_only_taxable_account(self):
        # Beside a registered account with an export: `tjs carryover`,
        # `tjs form-export`, `tjs gains-cra` and `tjs close-year` said no
        # taxable account had inputs or gains files, and asked for a run.
        # (`tjs cash` warns in the sentence, then finds no taxable books.)
        from taxjson.lib import checklist
        for files in ({"bbb/holdings.csv": _RBC_HOLD},
                      *([{}] if checklist.EMPTY_TAXABLE_FOLDER_REFUSED else [])):
            with self.subTest(sorted(files)):
                root = accounts_files_project(
                    self.tmp / f"p{len(files)}", accounts={"bbb": "taxable", "ttt": "sheltered"},
                    files={"ttt/t.tt": BUY, **files})
                self.run_ok(root)
                self.said_alike(root, views=("list",))

    def test_a_registered_account_with_a_positions_report_only(self):
        # Still said, as ever (`unreported`): its activity can deny a taxable
        # account's loss. Not refused, as before.
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "ttt": "sheltered"},
            files={"aaa/a.tt": GAIN_150, "ttt/holdings.csv": _RBC_HOLD})
        self.run_ok(root)
        one = [{"kind": "unreported", "text": "no reports/<account>.sum for ttt — the last run "
                                              "did not finish them (run `tjs run` with no "
                                              "--account)"}]
        for cmd in ("list", "sum"):
            with self.subTest(cmd):
                state, _err = self.state(root, cmd)
                self.assertEqual(state, {"clean": False, "problems": one})

    def test_no_account_with_anything_a_run_builds_from(self):
        # The last run had no input at all: said as an empty folder is, its
        # positions report named, never a run to make.
        root = accounts_files_project(self.tmp / "p", accounts={"bbb": "taxable"},
                                      files={"bbb/holdings.csv": _RBC_HOLD})
        self.run_ok(root)
        err = self.refused(root, "sum", "the last run had no input: inputs/bbb holds no activity "
                                        "export or .tt (a positions report builds none), so it "
                                        "made no books")
        self.assertNotIn("`tjs run`", err)

    def test_every_reader_counts_inputs_as_the_run_does(self):
        from taxjson.lib.rename_migration import _has_inputs as run_s
        from taxjson.pipeline.sanity import _has_inputs as sanity_s
        head = (EXAMPLES / "questrade_demo.csv").read_text().splitlines()[0] + "\n"
        for files, builds in (({}, False), ({"README.txt": "notes"}, False),
                              ({"holdings.csv": _RBC_HOLD}, False),
                              ({"holdings.csv": _RBC_HOLD, "activity.csv": head}, True),
                              ({"none.tt": ""}, True)):
            with self.subTest(sorted(files)):
                root = accounts_files_project(
                    self.tmp / f"p{len(list(self.tmp.iterdir()))}", accounts={"bbb": "taxable"},
                    files={f"bbb/{n}": t for n, t in files.items()})
                self.assertEqual((run_s(root, "bbb"), sanity_s(root, "bbb")), (builds, builds))


class TestAStaleWashFileInTheDocument(_Project):
    """TJ-6003: the views' `books_state` lists the stale wash file their
    stderr names, said once."""

    def test_an_older_base_book_put_back(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": GAIN_150})
        self.run_ok(root)
        base = self.kept(root / "work" / "margin_base.json")
        tt = root / "inputs" / "margin" / "a.tt"
        tt.write_text(tt.read_text().replace("10 CAD 10 -100", "10 CAD 20 -200"))
        self.run_ok(root)
        shutil.copy2(base, root / "work" / "margin_base.json")
        said = ("the wash-adjusted gains of margin (older than margin_base.json) are not "
                "the last full run's")
        for cmd in ("list", "wash-sales"):
            with self.subTest(cmd):
                state, err = self.state(root, cmd)
                self.assertEqual(state, {"clean": False, "problems": [
                    {"kind": "stale-gains", "text": said}]})
                self.assertEqual(err.count(said), 1, err)
                self.assertNotIn("was built before", err)
        for cmd in ("sum", "form-export", "gains-cra", "t1135"):
            with self.subTest(cmd):
                err = self.refused(root, cmd, said)
                self.assertEqual(err.count(said), 1, err)
                self.assertNotIn("was built before", err)
                # (a book put back by hand, never an `--account` run: none ran)
                self.assertIn("A book in work/ that the wash pass read was copied over, "
                              "restored or removed since the run wrote it.", err)
                self.assertNotIn("--account", err)
        code, out, err = inproc(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "run-clean"]
        self.assertEqual(step["problems"], [{"kind": "stale-gains", "text": said}])
        self.run_ok(root)
        self.assertEqual(self.figures(root), (50.0, 50.0))

    def test_close_year_says_a_replaced_wash_file_in_the_same_words(self):
        # TJ-6034: it said "wash-adjusted gains for margin (older than
        # margin_gains_wash.json) are STALE", blaming an `--account` run.
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": GAIN_150})
        self.run_ok(root)
        wash = self.kept(root / "work" / "margin_gains_wash.json")
        tt = root / "inputs" / "margin" / "a.tt"
        tt.write_text(GAIN_250)
        self.run_ok(root)
        shutil.copy2(wash, root / "work" / "margin_gains_wash.json")
        said = ("the wash-adjusted gains of margin (margin_gains_wash.json is not the file the "
                "last wash pass wrote (replaced or restored since)) are not the last full run's")
        for force in ((), ("--force",)):
            with self.subTest(force=force):
                code, _out, err = inproc(root, "close-year", "--yes", *force)
                self.assertEqual(code, 1, err[-1000:])
                self.assertEqual(err.count(said), 1, err)
                self.assertNotIn("STALE", err)
                self.assertNotIn("--account", err)
                self.assertNotIn("was built before", err)
        self.assertFalse((root / "filed" / "2025.json").exists())


class TestBooksARunThatStoppedLeft(_Project):
    """TJ-6038: the books a run that stopped or failed wrote for an account
    whose export was then taken out stayed: the next full run removed only
    what the last run that completed listed, warned that they "STILL EXIST",
    and every command served them clean (`tjs sum` counted a coin sold in a
    file no longer in inputs/, `tjs close-year` filed it). The full run
    removes them as a completed run's, in the same words."""

    def said(self, name):
        return TestATaxableAccountWithNothingARunBuildsFrom.SAID.replace("bbb", name)

    def left(self, root, name):
        """What work/ and reports/ hold of account `name`, its hidden files too."""
        return sorted(str(p.relative_to(root)) for d in ("work", "work/.deps", "reports")
                      for g in (f"{name}*", f".{name}_*") for p in (root / d).glob(g)
                      if p.is_file())

    def emptied_run(self, root, name):
        """The full run after the account's export was taken out: its books
        go, said as a completed run's are; (stdout, stderr)."""
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn(f"no CSVs or .tt files in inputs/{name}; skipping account '{name}'", err)
        self.assertNotIn("STILL EXIST", err)
        self.assertIn("files the last run built and this one does not", out)
        # No book of the account is left, nor a record of a file that is
        # gone. The files no stage records (its stamps, its detection's
        # notes) stay, as they did, each with its writer's note (TJ-6186).
        self.assertEqual([f for f in self.left(root, name) if f.endswith(".json")
                          and not self.a_kept_files_record(root, f)], [])
        return out, err

    @staticmethod
    def a_kept_files_record(root, rel):
        """`rel` is the record (work/.deps/) of a file of work/ still there
        that is not a book."""
        if not rel.startswith("work/.deps/"):
            return False
        kept = root / "work" / rel[len("work/.deps/"):-len(".json")]
        return kept.is_file() and not kept.name.endswith(".json")

    def nothing_left(self, root, name, cmds=("sum",)):
        """What the commands say once the account's books are gone and its
        folder is empty: the one sentence, `tjs close-year` filing nothing (an
        empty folder refused: EMPTY_TAXABLE_FOLDER_REFUSED), or the other
        accounts' figures, clean (the run's warning alone)."""
        from taxjson.lib import checklist
        if not checklist.EMPTY_TAXABLE_FOLDER_REFUSED:
            self.assertEqual(self.figures(root), (150.0, 150.0))
            return
        for cmd in cmds:
            with self.subTest(cmd):
                self.refused(root, cmd, self.said(name))
        code, _out, err = inproc(root, "close-year", "--yes")
        self.assertEqual(code, 1, err[-1000:])
        self.assertEqual(err.count(self.said(name)), 1, err)
        self.assertFalse((root / "filed").exists() and any((root / "filed").iterdir()))

    def test_a_crypto_accounts_books_from_a_run_that_failed_later(self):
        from taxjson.lib import checklist
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "coins": "taxable", "zzz": "taxable"},
            files={"aaa/a.tt": GAIN_150, "zzz/z.tt": BUY},
            settings='local_timezone = "America/Toronto"')
        toml = root / "taxjson.toml"
        toml.write_text(toml.read_text().replace("[accounts.coins]\ntype = \"taxable\"\n",
                                                 "[accounts.coins]\ntype = \"taxable\"\n"
                                                 "crypto = true\n"))
        self.run_ok(root)
        coin, z = root / "inputs" / "coins" / "c.tt", root / "inputs" / "zzz" / "z.tt"
        coin.write_text(COIN_200)
        z.write_text(BUY + BAD_LINE)
        code, _out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, err[-1000:])
        self.assertTrue((root / "work" / "coins_gains.json").is_file())
        coin.unlink()
        z.write_text(BUY)
        self.emptied_run(root, "coins")
        self.nothing_left(root, "coins")                    # was 350.00, clean, and filed
        with mock.patch.object(checklist, "EMPTY_TAXABLE_FOLDER_REFUSED", False):
            self.assertEqual(self.figures(root), (150.0, 150.0))

    def test_an_accounts_books_with_its_table_taken_out(self):
        # Its export and its [accounts.coins] table both taken out: the books
        # the failed run left go as a completed run's of an account no longer
        # named (TJ-4264), never `orphan-books` counted by `tjs sum` (350.00).
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "coins": "taxable", "zzz": "taxable"},
            files={"aaa/a.tt": GAIN_150, "zzz/z.tt": BUY},
            settings='local_timezone = "America/Toronto"')
        toml = root / "taxjson.toml"
        table = '[accounts.coins]\ntype = "taxable"\n'
        toml.write_text(toml.read_text().replace(table, table + "crypto = true\n"))
        self.run_ok(root)
        coin, z = root / "inputs" / "coins" / "c.tt", root / "inputs" / "zzz" / "z.tt"
        coin.write_text(COIN_200)
        z.write_text(BUY + BAD_LINE)
        code, _out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, err[-1000:])
        self.assertTrue((root / "work" / "coins_gains.json").is_file())
        shutil.rmtree(coin.parent)
        z.write_text(BUY)
        toml.write_text(toml.read_text().replace(table + "crypto = true\n", ""))
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        self.assertIn("files the last run built and this one does not", out)
        self.assertNotIn("not in taxjson.toml", err)
        self.assertEqual([f for f in self.left(root, "coins") if f.endswith(".json")], [])
        self.assertEqual(self.figures(root), (150.0, 150.0))

    def test_an_equity_accounts_base_book_from_a_stopped_run(self):
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "taxable"},
            files={"aaa/a.tt": GAIN_150, "bbb/b.tt": GAIN_300})
        with stopped_at("bbb_gains.json"):
            code, _out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 130, err[-1000:])
        self.assertTrue((root / "work" / "bbb_base.json").is_file())
        self.assertFalse((root / "work" / "bbb_gains.json").exists())
        (root / "inputs" / "bbb" / "b.tt").unlink()
        self.emptied_run(root, "bbb")
        self.nothing_left(root, "bbb", ("sum", "carryover"))   # clean, ZZH.TO filed

    def test_an_equity_accounts_gains_from_a_run_that_failed_later(self):
        # Never "A wash file in work/ was removed": the run wrote none.
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "taxable", "ccc": "taxable"},
            files={"aaa/a.tt": GAIN_150, "ccc/c.tt": BUY})
        self.run_ok(root)
        b, c = root / "inputs" / "bbb" / "b.tt", root / "inputs" / "ccc" / "c.tt"
        b.write_text(GAIN_300)
        c.write_text(BUY + BAD_LINE)
        code, _out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 1, err[-1000:])
        self.assertTrue((root / "work" / "bbb_gains.json").is_file())
        self.assertFalse((root / "work" / "bbb_gains_wash.json").exists())
        b.unlink()
        c.write_text(BUY)
        self.emptied_run(root, "bbb")
        self.nothing_left(root, "bbb")
        _code, _out, err = inproc(root, "sum", "--json")
        self.assertNotIn("A wash file in work/ was removed", err)

    def test_a_stopped_runs_books_go_as_a_completed_runs(self):
        # Each kind of book: an account's, a .tt's, an export's, and the
        # hidden merged book [[distributions]] are applied to.
        head = (EXAMPLES / "questrade_demo.csv").read_text().splitlines()[0] + "\n"
        got = []
        for stop in (None, "bbb_gains_wash.json"):
            root = accounts_files_project(
                self.tmp / f"p{len(got)}", accounts={"aaa": "taxable", "bbb": "taxable"},
                files={"aaa/a.tt": GAIN_150, "bbb/b.tt": GAIN_300, "bbb/activity.csv": head})
            with open(root / "taxjson.toml", "a") as fh:
                fh.write('\n[[distributions]]\nsymbol = "ZZB.TO"\n'
                         'record_date = 2025-03-03\nper_share = 0.50\n')
            if stop is None:
                self.run_ok(root)
            else:
                with stopped_at(stop):
                    code, _out, err = inproc(root, "run", "--no-input")
                self.assertEqual(code, 130, err[-1000:])
            for book in ("bbb_base", "bbb_tt_b", "bbb_questrade", ".bbb_merged"):
                self.assertIn(f"work/{book}.json", self.left(root, "bbb"))
            for name in ("b.tt", "activity.csv"):
                (root / "inputs" / "bbb" / name).unlink()
            _out, err = self.emptied_run(root, "bbb")
            got.append((self.left(root, "bbb"),
                        [ln for ln in err.splitlines() if "bbb" in ln]))
        self.assertEqual(got[0], got[1])

    def test_a_base_book_a_record_names(self):
        # A run leaves none (above). One written by hand is a book no run
        # lists, refused as such (TJ-6185: it was read as clean), not as the
        # account's lack of input; one a record names is that too.
        from taxjson.lib import records
        root = accounts_files_project(
            self.tmp / "p", accounts={"aaa": "taxable", "bbb": "taxable"},
            files={"aaa/a.tt": GAIN_150, "bbb/holdings.csv": _RBC_HOLD})
        self.run_ok(root)
        book = root / "work" / "bbb_base.json"
        book.write_text('{"transactions": []}\n')
        unlisted = ("books in work/ that the last `tjs run` neither built nor listed: "
                    "work/bbb_base.json")
        err = self.refused(root, "sum", unlisted)
        self.assertNotIn(self.said("bbb"), err)
        records.write_record(book, {"out": records.sha256_file(book)})
        err = self.refused(root, "sum", self.said("bbb"))
        self.assertIn(unlisted, err)


class TestARemovedWashFile(_Project):
    """An equity account's wash file removed by hand after a full run: the
    refusal says so, never an `--account` run that did not run."""

    def test_the_reason_is_the_removed_file(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": GAIN_150})
        self.run_ok(root)
        (root / "work" / "margin_gains_wash.json").unlink()
        said = "the wash-adjusted gains of margin are not the last full run's"
        err = self.refused(root, "sum", said)
        self.assertIn("A wash file in work/ was removed since the run wrote it.", err)
        self.assertNotIn("--account", err)
        self.run_ok(root)
        self.assertEqual(self.figures(root), (150.0, 150.0))


class TestAReplacedPlainGainsFile(_Project):
    """TJ-6038: a crypto account with no wash pass files from its plain
    gains file: one put back over it is refused, as a replaced wash file is
    (TJ-6000)."""

    def _project(self):
        root = accounts_files_project(self.tmp / "p", accounts={"crypto": "taxable"},
                                      files={"crypto/a.tt": COIN_150},
                                      settings='local_timezone = "America/Toronto"')
        make_crypto(root / "taxjson.toml")
        return root

    def test_an_earlier_runs_gains_file_put_back(self):
        root = self._project()
        self.run_ok(root)
        gains = root / "work" / "crypto_gains.json"
        self.assertFalse((root / "work" / "crypto_gains_wash.json").exists())
        kept = self.kept(gains)
        tt = root / "inputs" / "crypto" / "a.tt"
        tt.write_text(tt.read_text().replace("25 250", "35 350"))
        self.run_ok(root)
        shutil.copy2(kept, gains)
        said = ("the wash-adjusted gains of crypto (crypto_gains.json is not the file the "
                "last run wrote (replaced or restored since)) are not the last full run's")
        for cmd in ("sum", "form-export"):
            with self.subTest(cmd):
                err = self.refused(root, cmd, said)
                self.assertIn("A gains file in work/ was copied over or restored since the "
                              "run wrote it.", err)
        state, _err = self.state(root, "list")
        self.assertEqual([p["kind"] for p in state["problems"]], ["stale-gains"])
        # --force never locks them, and refuses before it would begin to.
        code, _out, err = inproc(root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn(said, err)
        self.assertNotIn("--force to lock", err)
        self.assertNotIn("locking books with open problems", err)
        self.assertFalse((root / "filed").exists() and any((root / "filed").iterdir()))
        self.run_ok(root)
        self.assertEqual(self.figures(root), (250.0, 250.0))

    def test_what_is_not_a_replaced_file(self):
        from taxjson.lib.report_model import written_replaced
        root = self._project()
        self.run_ok(root)
        gains = root / "work" / "crypto_gains.json"
        self.assertFalse(written_replaced(gains))
        os.utime(gains, (1, 1))                       # the same bytes, touched
        self.assertFalse(written_replaced(gains))
        doc = json.loads(gains.read_text())
        for text, replaced in ((json.dumps(doc, indent=3), True),      # other bytes
                               ("[]", False), ("{not json", False)):  # damaged: its readers'
            with self.subTest(text[:9]):
                gains.write_text(text)
                self.assertEqual(written_replaced(gains), replaced)
        gains.unlink()
        self.assertFalse(written_replaced(gains))
        other = self.tmp / "other.json"            # no record: nothing to compare
        other.write_text("{}")
        self.assertFalse(written_replaced(other))


class TestAReplacedReport(_Project):
    """TJ-6051: `tjs sum` reads the report beside the gains file only when it
    is the one the run wrote: one put back gave another year's figure than
    form-export's."""

    def test_an_earlier_runs_report_put_back(self):
        root = accounts_files_project(self.tmp / "p", files={"margin/a.tt": GAIN_250})
        self.run_ok(root)
        report = root / "work" / "margin_report.json"
        kept = self.kept(report)
        tt = root / "inputs" / "margin" / "a.tt"
        tt.write_text(GAIN_150)
        self.run_ok(root)
        self.assertEqual(self.figures(root), (150.0, 150.0))
        shutil.copy2(kept, report)
        os.utime(report)                    # no older than the gains file
        self.assertEqual(self.figures(root), (150.0, 150.0))


if __name__ == "__main__":
    unittest.main()
