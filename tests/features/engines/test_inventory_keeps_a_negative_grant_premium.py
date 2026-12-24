"""The 2026-10-29 fix round 7 (wave C), planning: buy-check and
sell-check with a mapped option alias, harvest's cached radar cohorts,
pooled grant-timed premium split per account, a negative grant-timed
premium in the inventory, and the loss-window review's day-30
explanation of a new short (backlog TJ-1000, TJ-1009, TJ-1010,
TJ-1012, TJ-1014). Synthetic data only: made-up tickers (SYN, ALT) in
throwaway folders.

Formerly: test_fix_1029_r7c_planning"""
import json
import tempfile
import unittest
from pathlib import Path

from _qa_project import tj
from _support.tt_projects import grant_timed_project as _grant_project, _grant_year, _grant_symbol


def _inventory(root, account):
    for name in (f"{account}_gains_wash.json", f"{account}_gains.json"):
        f = root / "work" / name
        if f.exists():
            return json.loads(f.read_text())["inventory"]
    raise AssertionError(f"no gains file for {account}")


class TestNegativeGrantPremium(unittest.TestCase):
    """TJ-1012: a grant-timed put written for 10 with a commission of 15
    (net debit 5): the write books a loss of 5. The inventory dropped
    the negative recognised premium, so harvest charged the 5 again (a
    buy-back at 10 forecast a loss of 15; the close books 10).

    Formerly: test_fix_1029_r7c_planning.TestNegativeGrantPremium"""

    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls._td.name)
        cls.sym = _grant_project(
            root, ("margin",),
            f"BUYSELL {_grant_year()}-01-02 10:00:00 {_grant_symbol()} -1 "
            f"CAD .1 -5 15\n")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_tj1012_inventory_keeps_the_signed_premium(self):
        inv = [r for r in _inventory(self.root, "margin")
               if r["symbol"] == self.sym]
        self.assertEqual(len(inv), 1, inv)
        self.assertAlmostEqual(inv[0].get("recognised_premium", 0.0), -5.0,
                               places=4, msg=inv[0])

    def test_tj1012_harvest_forecasts_the_close(self):
        r = tj(self.root, "harvest", "--options", "--no-ibkr", "--json")
        doc = json.loads(r.stdout)
        self.assertAlmostEqual(doc["totals"]["unrealized"], -10.0,
                               places=2, msg=doc["totals"])


if __name__ == "__main__":
    unittest.main()
