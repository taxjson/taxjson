"""US: a basis adjustment the engine could not apply ("unapplied basis
adjustment: SYM ADJUST of +X on DATE ... the row was NOT applied") leaves
the books not ready: readiness reads the line of the account's own pass
and of the gains pass across accounts as one conservation issue, naming
the pass that is filed, with the fix the line gives (backlog TJ-6125, the
owner's decision of 2026-12-22: as TJ-6086 reads Canada's row on an
empty pool). The books read ready before, the line only in the run's
console. Re-dated before the sale, the row is applied and the books
ready.

Made-up ticker and account; amounts under 1,000.
"""
import json
import tempfile
import unittest

from _support.cli_inproc import inproc
from _support.suite_projects import accounts_files_project

BUY = "BUYSELL 2024-10-01 09:30:00 ZZQ 30 USD 10 -300 0\n"
SELL = "BUYSELL 2025-03-01 09:30:00 ZZQ -30 USD 11 330 0\n"


def _ready(adjust_day):
    """`tjs sum --json`'s readiness and the run's console of one taxable
    US account that holds 30 ZZQ from 2024-10-01 to 2025-03-01, an ADJUST
    of +3 on `adjust_day`."""
    with tempfile.TemporaryDirectory() as d:
        accounts_files_project(d, country="usa", accounts={"margin": "taxable"},
                               files={"margin/a.tt": BUY + SELL
                                      + f"ADJUST {adjust_day} 00:00:00 ZZQ USD 3\n"})
        code, out, err = inproc(d, "run", "--no-input")
        assert code == 0, (out + err)[-2000:]
        code, doc, err = inproc(d, "sum", "--json")
        assert code == 0, err[-2000:]
        return json.loads(doc)["readiness"], out + err


class TestAnUnappliedAdjustment(unittest.TestCase):
    def test_the_books_are_not_ready(self):
        readiness, console = _ready("2025-06-30")
        self.assertEqual(readiness["complete"], False)
        (issue,) = readiness["issues"]
        self.assertEqual(issue["kind"], "conservation")
        self.assertTrue(issue["detail"].startswith(
            "ZZQ: margin's ADJUST of +3.00 on 2025-06-30 was NOT applied (an unapplied basis "
            "adjustment) in margin's own pass and the gains pass across accounts, the one filed "
            "(reports/margin_wash.sum): found no open long lots (the position was closed)"),
            issue["detail"])
        self.assertTrue(issue["fix"].startswith("the line says what the row needs: re-date it"),
                        issue["fix"])
        self.assertEqual(console.count("unapplied basis adjustment: ZZQ ADJUST of +3.00"), 1,
                         console)
        # Re-dated before the sale, the row is applied: ready, nothing said.
        readiness, console = _ready("2025-01-15")
        self.assertEqual(readiness, {"complete": True, "issues": []})
        self.assertNotIn("unapplied basis adjustment", console)


if __name__ == "__main__":
    unittest.main()
