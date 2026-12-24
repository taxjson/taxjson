"""A merger whose accounts received different ratios, after a split inside
a purchase's settle lag: the US engine orders by the trade date, so the
purchase is split with the shares (20 bought, 40 held), and the holdings
its symbol-wide lots weigh are not re-denominated again, as the Canadian
engine's settle-first weights are (backlog TJ-6087). Per-account lots
(US-CORP-14) and symbol-wide lots land on the same 560.00. The weights
read a split on the moment the books apply it, an IRA's earlier copy's
(US-CORP-13), in both engines: the symbol-wide lots received what the
brokers delivered (they kept 0.4 shares no account received).

Made-up tickers and accounts; amounts under 1,000.
"""
import io
import unittest
from contextlib import redirect_stderr

from tax_rules import rule
from taxjson.engine.us.taxrules import USATaxRules
from taxjson.model.transaction import TaxTransaction
from taxjson.rules import ids as R


def _row(day, qty, price=0.0, *, account="aaa", sym="ZZQ", new="", settle=""):
    kw = dict(symbol_new=new, corp_event_id=account + day) if new else {}
    return TaxTransaction(action="SPLIT" if new or not price else "BUYSELL", date=day,
                          date_settle=settle or day, time="09:30:00", symbol=sym, account=account,
                          currency="USD", quantity=qty, price=price, net_amount=abs(qty) * price, **kw)


class TestTheWeightsFollowTheTradeDate(unittest.TestCase):

    @rule(R.US_CORP_13, R.US_CORP_14)
    def test_a_purchase_settling_across_a_split(self):
        rows = [_row("2025-01-06", 20, 20, settle="2025-01-08"), _row("2024-10-01", 6, 20, account="bbb"),
                _row("2025-01-07", 2), _row("2025-01-07", 2, account="bbb"),
                _row("2025-02-03", 1, account="bbb", new="ZZR"), _row("2025-02-03", 1.05, new="ZZR"),
                _row("2025-05-01", -42, 20, sym="ZZR"), _row("2025-05-01", -12, 20, account="bbb", sym="ZZR")]
        for per_account in (False, True):
            with self.subTest(per_account_basis=per_account), redirect_stderr(io.StringIO()):
                r = USATaxRules().compute_gains(list(rows), per_account_basis=per_account)
                self.assertEqual((round(r["summary"]["total_gain"], 2), r["inventory"]), (560.0, []))

    @rule(R.US_CORP_13, R.US_CORP_14)
    def test_a_split_an_ira_dates_earlier(self):
        # The IRA's copy of a 2-for-1 split is dated 02-03, the taxable
        # copies 02-05; aaa buys 20 on 02-04 (after the split: 100 and 80).
        # The merger delivers 105 and 80, all sold at 12 (it said 1321.94
        # with 0.4 ZZR left in the symbol-wide lots).
        rows = [_row("2024-10-01", 40, 10), _row("2024-10-01", 40, 10, account="bbb"),
                _row("2025-02-04", 20, 5), _row("2025-02-05", 2), _row("2025-02-05", 2, account="bbb"),
                _row("2025-03-10", 1.05, new="ZZR"), _row("2025-03-10", 1, account="bbb", new="ZZR"),
                _row("2025-05-01", -105, 12, sym="ZZR"), _row("2025-05-01", -80, 12, account="bbb", sym="ZZR")]
        ira = [_row("2024-10-01", 10, 10, account="ira"), _row("2025-02-03", 2, account="ira")]
        for per_account in (False, True):
            with self.subTest(per_account_basis=per_account), redirect_stderr(io.StringIO()):
                r = USATaxRules().compute_gains(list(rows), sheltered_transactions=list(ira),
                                                per_account_basis=per_account)
                self.assertEqual((round(r["summary"]["total_gain"], 2), r["inventory"]), (1320.0, []))


if __name__ == "__main__":
    unittest.main()
