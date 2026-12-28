"""A filed US year's own lock is no instruction to the run that feeds
`tjs close-year --force` (TJ-3479).

Authority: IRC 1091(a) and (d). Expected amounts, computed apart from the
engine. `qa` buys 10 ZZQ.US for 1000 on 2024-11-01 and sells them for 500
on 2025-01-10: a loss of 500, denied by the 10 `qb` bought for 800 on
2024-12-20, whose basis becomes 1300. `qb` had sold them for 850 on
2024-12-27 (US-WASH-22: a replacement sold before the loss still washes):
its loss is 850 - 1300 = -450, and the 10 `qc` bought for 800 on 2024-12-23
and still holds deny it. So the 2024 return has one sale, of `qb`: cost
1300, proceeds 850, 450 disallowed, gain 0; `qc`'s lot carries 800 + 450.

An earlier version's 2024 lock recorded that sale with the wash add in its
cost and its own loss allowed (gain -450, denied 0). The run then read the
year's own lock and left the row as first filed, so `tjs close-year
--force` wrote the same row again and `qc`'s lot kept 800: an amended year
could not be closed in one command. A lock is evidence to compare with,
never an instruction: the run computes the row, names the filed one beside
it (`prior_year_wash_review`), and the forced close records what the run
computed.

Synthetic data: a made-up ticker and made-up accounts.
"""
import contextlib
import copy
import io
import json
import unittest
from pathlib import Path

from tax_rules import rule
from tax_rules.dual import tx
from taxjson.lib.pipeline import GainsRequest, run_gains
from taxjson.rules import ids as R

from _support.cli_command_runs import _tjs
from _support.tt_projects import taxable_trades_project
from _tmpfiles import private_dir

# The 2024 sale as the earlier version's lock recorded it.
_FIRST_FILED = {"account": "qb", "symbol": "ZZQ.US", "date": "2024-12-27", "qty": 10,
                "cost": 1300, "proceeds": 850, "gain": -450, "denied": 0}
_BOOKS = {
    "qa": ("BUYSELL 2024-11-01 10:00:00 ZZQ.US 10 USD 100 -1000 0\n"
           "BUYSELL 2025-01-10 10:00:00 ZZQ.US -10 USD 50 500 0\n"),
    "qb": ("BUYSELL 2024-12-20 10:00:00 ZZQ.US 10 USD 80 -800 0\n"
           "BUYSELL 2024-12-27 10:00:00 ZZQ.US -10 USD 85 850 0\n"),
    "qc": "BUYSELL 2024-12-23 10:00:00 ZZQ.US 10 USD 80 -800 0\n"}


def _gains(records=()):
    """The book above through the 2024 run's engine pass, 2024 locked when
    `records` names its lock."""
    book = [tx("BUYSELL", "2024-11-01", "ZZQ.US", 10, 1000, account="qa"),
            tx("BUYSELL", "2025-01-10", "ZZQ.US", -10, 500, account="qa"),
            tx("BUYSELL", "2024-12-20", "ZZQ.US", 10, 800, account="qb"),
            tx("BUYSELL", "2024-12-27", "ZZQ.US", -10, 850, account="qb"),
            tx("BUYSELL", "2024-12-23", "ZZQ.US", 10, 800, account="qc")]
    with contextlib.redirect_stderr(io.StringIO()):
        return run_gains(copy.deepcopy(book), [], [], req=GainsRequest(
            country="usa", year=2024, taxable=True, tax_date="trade", per_account_basis=True,
            locked_years=(2024,) if records else (), locked_records=records),
            unconverged='caller')


@rule(R.US_WASH_22)
class TestAFiledYearsOwnLockIsNoInstruction(unittest.TestCase):

    def test_the_years_own_run_computes_the_row_its_lock_first_filed(self):
        lock = Path(private_dir()) / "2024.json"
        lock.write_text(json.dumps({"year": 2024, "dispositions": [_FIRST_FILED]}),
                        encoding="utf-8")
        plain, filed = _gains(), _gains(records=(str(lock),))
        sale, = filed["transactions"]
        self.assertEqual((sale["account"], sale["cost"], sale["proceeds"]), ("qb", 1300, 850))
        self.assertEqual((sale["gain"], sale["disallowed_amount"]), (0, 450))
        self.assertEqual(filed["transactions"], plain["transactions"])
        lot, = filed["inventory"]
        self.assertEqual((lot["account"], lot["qty"], lot["total_cost"]), ("qc", 10, 1250))
        review, = filed["prior_year_wash_review"]
        self.assertEqual(review["filed_rows"], [_FIRST_FILED])
        self.assertEqual((review["filed_totals"]["gain"],
                          review["filed_totals"]["disallowed_amount"]), (-450, 0))
        self.assertEqual((review["corrected_totals"]["gain"],
                          review["corrected_totals"]["disallowed_amount"]), (0, 450))
        self.assertTrue(review["needs_review"])

    def test_a_forced_close_records_the_computed_row(self):
        root = taxable_trades_project(Path(private_dir()) / "p", 2024, list(_BOOKS), _BOOKS,
                                      country="usa")
        lock = root / "filed" / "2024.json"

        def step(*args):
            r = _tjs(root, *args)
            self.assertEqual(r.returncode, 0, (args, (r.stdout + r.stderr)[-3000:]))
            return r.stdout + r.stderr

        def filed_row():
            row, = json.loads(lock.read_text(encoding="utf-8"))["dispositions"]
            return row["account"], row["cost"], row["proceeds"], row["gain"], row["denied"]

        step("run", "--no-input")
        step("close-year", "--yes")
        self.assertEqual(filed_row(), ("qb", 1300, 850, 0, 450))
        # The lock as the earlier version wrote it: the row's own loss allowed.
        doc = json.loads(lock.read_text(encoding="utf-8"))
        doc["dispositions"][0].update(gain=-450.0, denied=0.0)
        lock.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        self.assertEqual(filed_row(), ("qb", 1300, 850, -450, 0))

        said = step("run", "--no-input")
        self.assertIn("the 2024-12-27 disposition in qb has recomputed wash-sale figures in 2024",
                      said)
        self.assertNotIn("left as filed", said)
        step("close-year", "--yes", "--force")
        self.assertEqual(filed_row(), ("qb", 1300, 850, 0, 450))


if __name__ == "__main__":
    unittest.main()
