"""A `tjs run --account` that names no account of taxjson.toml stops before
it takes the run's lock, sets the last full run's record aside or writes
anything into work/ or reports/: the books it leaves are the last full
run's, and the record still vouches for them. Before, it set the record
aside first and every filing and cash command refused until a full run
(TJ-4374, TJ-5070). An --account run that builds still sets it aside
(TJ-4356). Synthetic data only: made-up tickers, amounts under 1,000."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from _style import CapturedWidth
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

# Captured output (TAXJSON_WIDTH=0, as scripts/ci.sh runs the suite).
_WIDTH = CapturedWidth()


def setUpModule():
    _WIDTH.start()


def tearDownModule():
    _WIDTH.stop()


# A gain of 150.00 (margin), one of 50.00 (second).
GAIN_150 = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
GAIN_50 = ("BUYSELL 2025-02-03 10:00:00 ZZR.TO 5 CAD 10 -50 0\n"
           "BUYSELL 2025-05-05 10:00:00 ZZR.TO -5 CAD 20 100 0\n")
RECORD = ".inputs_fingerprint.json"
UNFINISHED = "the last `tjs run` did not finish a full run"


def _tree(root: Path) -> dict:
    """{path under the project: bytes} of every file in work/ and reports/."""
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for d in ("work", "reports") for p in sorted((root / d).rglob("*"))
            if p.is_file()}


class TestAnAccountNoTableNames(unittest.TestCase):
    """TJ-4374, TJ-5070: `tjs run --account nosuch` on books a full run left
    clean."""

    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(
            Path(tmp.name) / "p", accounts={"margin": "taxable", "second": "taxable"},
            files={"margin/a.tt": GAIN_150, "second/b.tt": GAIN_50})
        code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])

    def filing(self, cmd):
        code, out, err = inproc(self.root, cmd, "--json")
        self.assertEqual(code, 0, err[-1000:])
        doc = json.loads(out)
        self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
        return doc

    def test_stops_before_anything_is_written(self):
        before = _tree(self.root)
        self.assertIn(f"work/{RECORD}", before)
        code, out, err = inproc_let_go(self.root, "run", "--account", "nosuch", "--no-input")
        self.assertEqual((code, out), (1, "==> Checking the project\n"), err[-1000:])
        self.assertTrue(err.endswith("tjs run: error: no [accounts.nosuch] in taxjson.toml\n"),
                        err[-1000:])
        self.assertEqual(_tree(self.root), before)

    def test_the_filing_commands_read_the_books_as_before(self):
        code, _out, err = inproc_let_go(self.root, "run", "--account", "nosuch", "--no-input")
        self.assertEqual(code, 1, err[-1000:])
        self.assertEqual(self.filing("sum")["totals"]["realized"], 200)
        self.filing("carryover")
        self.assertEqual(self.filing("form-export")["totals"]["gain_all"], 200)

    def test_an_account_it_names_still_sets_the_record_aside(self):
        # The scoped run rebuilds margin's books: the full run's record no
        # longer vouches for them (TJ-4356).
        code, out, err = inproc_let_go(self.root, "run", "--account", "margin", "--no-input")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        self.assertFalse((self.root / "work" / RECORD).exists())
        code, out, err = inproc(self.root, "sum", "--json")
        self.assertEqual((code, out), (1, ""), err[-1000:])
        self.assertIn(UNFINISHED, err)


if __name__ == "__main__":
    unittest.main()
