"""An option still written under its old root when it is exercised after
its underlying's declared RENAME puts its premium in the shares delivered
under the new ticker (TJ-5120).

A call bought under SYNO and still open at `RENAME 2025-06-01 SYNO.US
SYNW.US` is exercised the next day: its row still names the old root, its
100 shares arrive under SYNW. The contract follows its underlying's change
(CA-ACB-RENAME; TJ-5008), so the exercise is booked as the SYNW contract's
and the delivery takes the premium. Before, the premium was staged under
SYNO: the delivery took none and a purchase of the reused SYNO ticker
within the week took it (SYNW at a cost of 1000 and a gain of 200, SYNO at
1300 and no gain); an opening snapshot of SYNW after the delivery counted
it twice (a total of 100 against 200); and with no later trade of SYNO the
exercise was booked as cash-settled.

Every fixture is SYNTHETIC: invented SYN* tickers, a fake account name.
"""
import json
import tempfile
import unittest

from tax_rules import rule
from tax_rules.dual import cli, projects_both
from taxjson.rules import ids as R

_OPT = "SYNO250620C00010000.US"
_HEAD = (f"BUYSELL 2024-06-03 10:00:00 {_OPT} 1 CAD 1 100 0\n"
         "RENAME 2025-06-01 SYNO.US SYNW.US\n"
         f"ASSIGN 2025-06-02 10:00:00 {_OPT} -1 CAD 0 0 0\n"
         "ASSIGN 2025-06-02 10:01:00 SYNW.US 100 CAD 10 1000 0\n")
_SNAPSHOT = "OPENING 2025-06-04 SYNW.US 100 CAD 1100 2025-06-02\n"
_OLD_BUY = "BUYSELL 2025-06-05 10:00:00 SYNO.US 100 CAD 12 1200 0\n"
_NEW_SALE = "BUYSELL 2025-06-10 10:00:00 SYNW.US -100 CAD 12 1200 0\n"
_OLD_SALE = "BUYSELL 2025-06-10 10:05:00 SYNO.US -100 CAD 13 1300 0\n"


def _flat(text):
    return " ".join(text.split())


class TestTheExercisedPremiumFollowsTheRename(unittest.TestCase):
    """The run's dispositions as (symbol, cost, gain), and what it said."""

    def _run(self, book):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = projects_both(td.name, files={
            "inputs/margin/m.tt": book})["canada"]
        r = cli(root, "run", "--no-input")
        said = _flat(r.stdout + r.stderr)
        self.assertEqual(r.returncode, 0, said[-3000:])
        doc = json.loads(
            (root / "work" / "margin_gains_wash.json").read_text())
        diag = root / "work" / "margin_gains.json.diag"
        said += " " + _flat(diag.read_text() if diag.exists() else "")
        rows = sorted((t["symbol"], round(float(t["cost"]), 2),
                       round(float(t["gain"]), 2))
                      for t in doc["transactions"]
                      if t.get("qty") and "gain" in t and not t.get("action"))
        return rows, round(doc["summary"]["total_gain"], 2), said

    # The premium once, in the delivered SYNW shares; the reused SYNO
    # ticker's purchase at its own cost.
    ONCE = [("SYNO.US", 1200.0, 100.0), ("SYNW.US", 1100.0, 100.0)]

    @rule(R.CA_ACB_RENAME)
    def test_the_delivery_under_the_new_ticker_takes_the_premium(self):
        rows, total, said = self._run(
            _HEAD + _OLD_BUY + _NEW_SALE + _OLD_SALE)
        self.assertEqual((rows, total), (self.ONCE, 200.0))
        self.assertNotIn("cash-settled", said)
        self.assertNotIn("unconsumed option-assignment", said)

    @rule(R.CA_ACB_RENAME)
    def test_a_snapshot_of_the_new_ticker_holds_the_premium_once(self):
        rows, total, said = self._run(
            _HEAD + _SNAPSHOT + _OLD_BUY + _NEW_SALE + _OLD_SALE)
        self.assertEqual((rows, total), (self.ONCE, 200.0))
        self.assertNotIn("cash-settled", said)

    @rule(R.CA_ACB_RENAME)
    def test_with_no_later_trade_of_the_old_ticker_it_is_not_cash_settled(
            self):
        rows, total, said = self._run(_HEAD + _NEW_SALE)
        self.assertEqual((rows, total), ([("SYNW.US", 1100.0, 100.0)], 100.0))
        self.assertNotIn("cash-settled", said)
        self.assertNotIn("books nothing", said)


if __name__ == "__main__":
    unittest.main()
