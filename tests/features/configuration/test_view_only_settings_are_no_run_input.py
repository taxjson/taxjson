"""`[settings] leaps_months`, the LEAPS views' cut-off (`tjs leaps`, `tjs
leaps-sum`), is read by no stage of `tjs run`, no figure and no check: set
or changed after a run, it leaves the books fresh, a closed year's frozen
inputs unchanged and the checklist's verdicts kept, as `benchmark` and
`log_keep` do. Before, `tjs list` said "inputs changed since the last full
run (changed: taxjson.toml)", `tjs sum` and the filing commands refused, and
a closed year's `tjs check-filed` said a frozen input changed (TJ-4983,
TJ-5069). Every [settings] key that no tax rule reads (lib/tax_logic
NON_RULE_SETTINGS) is no run input, or is listed here with why the run's
digest keeps it. Synthetic data only: made-up tickers, amounts under
1,000."""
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


GAIN_150 = ("BUYSELL 2025-01-07 10:00:00 ZZQ.TO 10 CAD 10 -100 0\n"
            "BUYSELL 2025-04-07 10:00:00 ZZQ.TO -10 CAD 25 250 0\n")
# The keys of NON_RULE_SETTINGS that taxjson.toml's run-read part keeps
# (lib/checklist `_run_config_part`), each with why.
RUN_DIGEST_KEEPS = {
    "year": "the year whose books the run builds",
    "source_currencies": "the FX series the rates stage fetches: the rates the books are "
                         "converted at",
    "cross_asset": "retired, warned about and ignored by every command; hashed as it was",
    "requires_taxjson": "the oldest taxjson that runs the project; the run's own elections "
                        "writer raising it alone is no edit (lib/checklist "
                        "`_requirement_raised_alone`)",
}


class _Project(unittest.TestCase):
    def setUp(self):
        # load_config, run in this process, sets the project's variables
        # in os.environ: put the environment back.
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = accounts_files_project(Path(tmp.name) / "p",
                                           files={"margin/a.tt": GAIN_150})
        self.run_ok()

    def run_ok(self):
        code, out, err = inproc_let_go(self.root, "run", "--no-input")
        self.assertEqual(code, 0, out[-2000:] + err[-2000:])
        return out + err

    def set_key(self, value):
        toml = self.root / "taxjson.toml"
        text = toml.read_text()
        if "leaps_months" in text:
            text = "".join(ln for ln in text.splitlines(keepends=True)
                           if not ln.startswith("leaps_months"))
        toml.write_text(text.replace("[settings]\n", f"[settings]\nleaps_months = {value}\n", 1))


class TestLeapsMonthsIsNoRunInput(_Project):
    """TJ-4983, TJ-5069."""

    def test_the_books_stay_fresh(self):
        for value in (6, 12):
            with self.subTest(value=value):
                self.set_key(value)
                code, out, err = inproc(self.root, "list")
                self.assertEqual(code, 0, err[-1000:])
                self.assertNotIn("changed", out + err)
                code, out, err = inproc(self.root, "sum", "--json")
                self.assertEqual(code, 0, err[-1000:])
                doc = json.loads(out)
                self.assertTrue(doc["books_state"]["clean"], doc["books_state"])
                self.assertEqual(doc["totals"]["realized"], 150)

    def test_a_closed_year_stays_ok(self):
        code, out, err = inproc_let_go(self.root, "close-year", "--yes")
        self.assertEqual(code, 0, out[-1000:] + err[-1000:])
        self.set_key(6)
        code, out, err = inproc(self.root, "check-filed")
        self.assertEqual(code, 0, out + err)
        self.assertIn("filed 2025: OK", out)
        self.assertNotIn("frozen", self.run_ok())
        code, out, err = inproc(self.root, "check-filed")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("frozen", out + err)

    def test_the_checklist_verdicts_stay_fresh(self):
        inproc(self.root, "checklist", "--run")
        self.set_key(6)
        code, out, err = inproc(self.root, "checklist")
        self.assertIn("Checked ", out)
        self.assertNotIn("Since then", out)


class TestEveryNonRuleSettingIsPlaced(unittest.TestCase):
    """A [settings] key no tax rule reads is no run input (lib/checklist
    _PLANNING_SETTINGS), or the run's digest keeps it for a reason
    (RUN_DIGEST_KEEPS): the next view's key is not hashed with the books'
    settings by omission (TJ-4983)."""

    def test_each_key(self):
        from taxjson.lib.checklist import _PLANNING_SETTINGS
        from taxjson.lib.tax_logic import NON_RULE_SETTINGS
        for key in NON_RULE_SETTINGS:
            with self.subTest(key):
                self.assertNotEqual(key in _PLANNING_SETTINGS, key in RUN_DIGEST_KEEPS)
        self.assertLessEqual(set(RUN_DIGEST_KEEPS), set(NON_RULE_SETTINGS))

    def test_a_view_key_leaves_the_run_digest(self):
        from taxjson.lib.checklist import _run_config_digest_of
        base = b'[settings]\nyear = 2025\ncountry = "canada"\n'
        for line in (b"leaps_months = 6\n", b'benchmark = "^ZZQX"\n', b"log_keep = 3\n"):
            with self.subTest(line):
                self.assertEqual(_run_config_digest_of(base + line), _run_config_digest_of(base))
        self.assertNotEqual(_run_config_digest_of(base + b"source_currencies = []\n"),
                            _run_config_digest_of(base))


if __name__ == "__main__":
    unittest.main()
