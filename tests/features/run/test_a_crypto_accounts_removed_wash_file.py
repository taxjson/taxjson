"""A crypto account's wash-adjusted file the last run wrote is asked for as
an equity account's is: removed or replaced by hand, every filing command
refuses the books and the views say it (TJ-6089). Before, the missing-wash
test exempted crypto accounts: two Canadian crypto accounts' blended gains
of 100.00 became one account's own 150.00 in `tjs sum`, `tjs estimate` and
`tjs form-export` with `books_state` clean, `tjs checklist --run` showed the
run clean and `tjs close-year` locked them. A crypto account whose own
engine pass is the whole check has no wash file, and its plain gains stay
its books; with no record of the last run, no book is one a run listed,
and the books are refused as such (TJ-6185). Synthetic data only:
made-up tickers, amounts under 1,000."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from _style import CapturedWidth
from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# aaa buys 10 ZZC at 10 and sells them at 25; bbb buys 10 at 20 between:
# blended, the pooled cost of 15 a unit, a gain of 100.00; aaa alone 150.00.
SELL_ZZC = ("BUYSELL 2025-01-07 10:00:00 ZZC 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZC -10 CAD 25 250 0\n")
BUY_ZZC = "BUYSELL 2025-02-03 10:00:00 ZZC 10 CAD 20 -200 0\n"
BUY_RRSP = "BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 -50 0\n"
SETTINGS = 'local_timezone = "America/Toronto"\nprovince = "ON"'
REMOVED = "A wash file in work/ was removed since the run wrote it."
NO_LIST = ("books in work/ that no `tjs run` has listed: {} (its list of the books it "
           "built, work/.deps/run.json, is missing or damaged)")
LISTS_THEM = "a full `tjs run` (no --account) builds and lists them"
FILING = ("sum", "estimate", "form-export", "carryover")


class _Project(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def project(self, accounts, files, crypto):
        root = accounts_files_project(self.tmp / "p", accounts=accounts, files=files,
                                      settings=SETTINGS)
        toml = root / "taxjson.toml"
        text = toml.read_text()
        for name in crypto:
            table = f'[accounts.{name}]\ntype = "taxable"\n'
            text = text.replace(table, table + "crypto = true\n")
        toml.write_text(text)
        self.run_ok(root)
        return root

    def run_ok(self, root):
        code, out, err = inproc(root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])

    def figures(self, root):
        """(`tjs sum --json`'s realized, `tjs form-export --json`'s gain),
        both clean."""
        got = []
        for cmd, key in (("sum", "realized"), ("form-export", "gain_all")):
            code, out, err = inproc(root, cmd, "--json")
            self.assertEqual(code, 0, err[-1000:])
            doc = json.loads(out)
            self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
            got.append(doc["totals"][key])
        return tuple(got)

    def refused_everywhere(self, root, said, why, kind="stale-gains"):
        """Every filing command refuses with `said` and `why`, never the
        note of a per-account rebuild; close-year locks nothing, --force
        neither; the views and run-clean say one problem, of `kind`."""
        for cmd in FILING:
            with self.subTest(cmd):
                code, out, err = inproc(root, cmd, "--json")
                self.assertEqual(code, 1, out[-500:] + err[-500:])
                self.assertEqual(out, "")
                self.assertIn(said, err)
                self.assertIn(why, err)
                self.assertNotIn("wash-adjusted only", err)
        for force in ((), ("--force",)):
            with self.subTest("close-year", force=force):
                code, _out, err = inproc(root, "close-year", "--yes", *force)
                self.assertEqual(code, 1, err[-1000:])
                self.assertIn(said, err)
                self.assertNotIn("locking books with open problems", err)
        self.assertFalse((root / "filed").exists() and any((root / "filed").iterdir()))
        code, out, err = inproc(root, "list", "--json")
        self.assertEqual(code, 0, err[-1000:])
        state = json.loads(out)["books_state"]
        self.assertFalse(state["clean"])
        self.assertEqual([p["kind"] for p in state["problems"]], [kind])
        code, out, err = inproc(root, "checklist", "--run", "--only", "run-clean", "--json")
        step, = [s for s in json.loads(out)["steps"] if s["id"] == "run-clean"]
        self.assertNotEqual(step["status"], "done", step)
        self.assertEqual([p["kind"] for p in step["problems"]], [kind])


class TestABlendedCryptoAccountsWashFile(_Project):
    """Two Canadian crypto accounts, one pass across them: each one's wash
    file is its books."""

    def _project(self):
        return self.project({"aaa": "taxable", "bbb": "taxable"},
                            {"aaa/a.tt": SELL_ZZC, "bbb/b.tt": BUY_ZZC}, ("aaa", "bbb"))

    def test_removed(self):
        root = self._project()
        self.assertEqual(self.figures(root), (100.0, 100.0))
        (root / "work" / "aaa_gains_wash.json").rename(self.tmp / "aside.json")
        self.refused_everywhere(
            root, "the wash-adjusted gains of aaa are not the last full run's", REMOVED)
        self.run_ok(root)
        self.assertEqual(self.figures(root), (100.0, 100.0))

    def test_removed_with_the_runs_record(self):
        # The run's record removed too: no book is one a run listed, so
        # all are refused (served, the plain 150.00 read clean and
        # close-year locked it; TJ-6185).
        root = self._project()
        (root / "work" / "aaa_gains_wash.json").unlink()
        (root / "work" / ".deps" / "run.json").unlink()
        self.refused_everywhere(
            root, NO_LIST.format("work/aaa_base.json, work/aaa_gains.json, work/bbb_base.json, "
                                 "work/bbb_gains.json, work/bbb_gains_wash.json"),
            LISTS_THEM, "unlisted-books")
        self.run_ok(root)
        self.assertEqual(self.figures(root), (100.0, 100.0))

    def test_close_year_force_after_an_input_changed(self):
        # The run's record no longer current, --force: close-year names the
        # account's pre-wash gains, as it names an equity account's.
        root = self._project()
        (root / "work" / "aaa_gains_wash.json").unlink()
        tt = root / "inputs" / "bbb" / "b.tt"
        tt.write_text(tt.read_text() + "# a note\n")
        code, _out, err = inproc(root, "close-year", "--yes", "--force")
        self.assertEqual(code, 1, err[-1000:])
        self.assertIn("aaa only has per-account (pre-wash, unblended) gains", err)
        self.assertFalse((root / "filed").exists() and any((root / "filed").iterdir()))

    def test_replaced(self):
        root = self._project()
        wash = root / "work" / "aaa_gains_wash.json"
        shutil.copy2(wash, self.tmp / "kept.json")
        tt = root / "inputs" / "aaa" / "a.tt"
        tt.write_text(SELL_ZZC.replace("25 250", "35 350"))
        self.run_ok(root)
        self.assertEqual(self.figures(root), (200.0, 200.0))
        shutil.copy2(self.tmp / "kept.json", wash)
        self.refused_everywhere(
            root, "aaa_gains_wash.json is not the file the last wash pass wrote",
            "A wash file in work/ was copied over or restored since the run wrote it.")


class TestALoneCryptoAccountsWashFile(_Project):
    """One crypto account: checked against the registered accounts' book,
    its wash file is its books; with no registered account its own engine
    pass is the whole check and its plain gains are."""

    def test_removed_beside_a_registered_account(self):
        root = self.project({"aaa": "taxable", "rrsp": "sheltered"},
                            {"aaa/a.tt": SELL_ZZC, "rrsp/r.tt": BUY_RRSP}, ("aaa",))
        self.assertTrue((root / "work" / "aaa_gains_wash.json").is_file())
        self.assertEqual(self.figures(root), (150.0, 150.0))
        (root / "work" / "aaa_gains_wash.json").unlink()
        self.refused_everywhere(
            root, "the wash-adjusted gains of aaa are not the last full run's", REMOVED)

    def test_no_wash_file_alone(self):
        from taxjson.lib.report_model import wash_due, wash_written
        root = self.project({"aaa": "taxable"}, {"aaa/a.tt": SELL_ZZC}, ("aaa",))
        self.assertFalse((root / "work" / "aaa_gains_wash.json").exists())
        self.assertEqual((wash_written(root / "work", "aaa"),
                          wash_due(root / "work", "aaa", True)), (False, False))
        self.assertEqual(self.figures(root), (150.0, 150.0))
        # The run's record removed: no book is one a run listed, so
        # refused, saying why (TJ-6185).
        (root / "work" / ".deps" / "run.json").unlink()
        self.assertEqual((wash_written(root / "work", "aaa"),
                          wash_due(root / "work", "aaa", True)), (None, True))
        self.refused_everywhere(
            root, NO_LIST.format("work/aaa_base.json, work/aaa_gains.json"), LISTS_THEM,
            "unlisted-books")


if __name__ == "__main__":
    unittest.main()
