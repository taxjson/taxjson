"""Backlog group `errors` (2026-10-25): error messages, atomic writes and
the smaller commands (elect, fetch --list, slips, t1135, tax-logic).

Each test cites its backlog id (TJ-NNNN). Every fixture is SYNTHETIC:
made-up tickers (ZZ*), account 99900001.

Formerly: test_fix_backlog_errors
"""
import tempfile
import unittest

from _support.cli_command_runs import init_demo_year as _demo, _tjs


SPIN = "20240603-parnt-spnco-3509"      # the demo's spin-off (synthetic)


class TestElect(unittest.TestCase):
    """TJ-0037 and TJ-0176: `tjs elections` in the years layout.

    Formerly: test_fix_backlog_errors.TestElect"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.year = _demo(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_missing_hint_is_explained_in_place(self):
        # TJ-0037: an event already elected is no pending election, so
        # `elections --pending` (the old pointer) said "No pending elections".
        r = _tjs(self.year, "elections", "margin", "--set",
                 f"{SPIN}=rollover_s_86_1")
        # A usage error: exit 2 (backlog TJ-0539).
        self.assertEqual(r.returncode, 2, r.stderr)
        text = " ".join(r.stderr.split())
        self.assertIn("rollover_s_86_1 needs allocated_acb_cad", text)
        self.assertIn("allocated_acb_cad: Cost (in CAD) moved from the "
                      "parent to the spun-off shares", text)
        self.assertIn("Add `--hint allocated_acb_cad=<value>`. Nothing was "
                      "saved.", text)
        self.assertNotIn("--pending", text)
        r = _tjs(self.year, "elections", "--pending")
        self.assertIn("No pending elections", r.stdout + r.stderr)

    def test_shared_manifest_is_shown_relative(self):
        # TJ-0176: the shared manifest is ../inputs/..., not the
        # absolute path (153 columns in a temp folder).
        r = _tjs(self.year, "elections")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("margin — ../inputs/margin/elections.json", r.stdout)
        self.assertNotIn(str(self.year.parent), r.stdout)

    def test_set_and_reset_name_the_manifest_relative(self):
        with tempfile.TemporaryDirectory() as d:
            year = _demo(d)
            r = _tjs(year, "elections", "margin", "--reset", "--event", SPIN)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Cleared 1 election(s) from "
                          "../inputs/margin/elections.json.", r.stdout)
            r = _tjs(year, "elections", "margin", "--set",
                     f"{SPIN}=rollover_s_86_1", "--hint",
                     "allocated_acb_cad=100")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("../inputs/margin/elections.json", r.stdout)
            self.assertNotIn(str(year.parent), r.stdout)


if __name__ == "__main__":
    unittest.main()
