"""An option root names the common shares: a call on them delivers no preferred
share, warrant, right or debenture, so it replaces none (CA-SL-05, CA-ACB-04;
backlog TJ-6496). A class share's own calls trade under the bare root, and stay
its replacement.

Made-up tickers; 20 shares, amounts under 1,000."""
import unittest

from _support.ca_loss_runs import denied, run_books, trade
from taxjson.engine.assign import class_root_aliases
from taxjson.rules import ids as R
from tax_rules import rule

CALL = "ZYQ251219C00010000"


def _denied(sold, *more, call=CALL):
    """The denial of a loss of 80.00 on `sold` on June 3, 2025, with a call bought
    in a registered account on June 9."""
    market = sold.rpartition(".")[2]
    book = [trade("2025-01-02", 20, 200, symbol=sold), trade("2025-06-03", -20, 120, symbol=sold)]
    return denied(run_books([*book, *more], [
        trade("2025-06-09", 1, 100, "plan", f"{call}.{market}")])[0])


class TestTheRootsLine(unittest.TestCase):
    @rule(R.CA_SL_05, R.CA_ACB_04)
    def test_another_security_of_the_company(self):
        for sold in ("ZYQ.PR.A.TO", "ZYQ.PRA.TO", "ZYQ-P-A.TO", "ZYQ.PF.B.TO", "ZYQ.PR.A.US", "ZYQ.WT.TO",
                     "ZYQ.WT.B.TO", "ZYQ-WT.TO", "ZYQ.WS.US", "ZYQ.RT.TO", "ZYQ.DB.TO", "ZYQ.DB.A.TO"):
            with self.subTest(sold):
                self.assertEqual(_denied(sold), 0.0)

    @rule(R.CA_SL_05)
    def test_a_class_of_the_shares(self):
        for sold in ("ZYQ.TO", "ZYQ.A.TO", "ZYQ-A.TO", "ZYQ.B.TO", "ZYQ.B.US", "ZYQ.UN.TO", "ZYQ.U.TO"):
            with self.subTest(sold):
                self.assertEqual(_denied(sold), 80.0)

    @rule(R.CA_SL_05)
    def test_the_class_beside_a_preferred_series(self):
        # One line of the books is the root's: the preferred is no second one.
        self.assertEqual(_denied("ZYQ.B.TO", trade("2025-01-06", 5, 100, symbol="ZYQ.PR.A.TO")), 80.0)
        # Two classes: which one the root names is not known.
        self.assertEqual(_denied("ZYQ.B.TO", trade("2025-01-06", 5, 100, symbol="ZYQ.A.TO")), 0.0)

    @rule(R.CA_SL_05)
    def test_a_root_that_spells_the_whole_line(self):
        self.assertEqual(class_root_aliases(["ZYQWT251219C00010000.TO", "ZYQ.WT.TO"]),
                         {"ZYQWT.TO": "ZYQ.WT.TO"})


if __name__ == "__main__":
    unittest.main()
