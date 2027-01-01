"""The radar on a ticker that passes from one company to another in one day
(backlog TJ-6410): ZQA.TO becomes ZQB.TO and ZQC.TO becomes ZQA.TO. The TFSA's
purchase of ZQC.TO in the window replaces the loss of the company it is, as in
the books (`same_day_handovers`), not the other's.

Synthetic data only (ZQ tickers, made-up prices).
"""
import json
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support.planning_radar import _radar_main, _row


def _rename(old, new, acct):
    return dict(_row('2024-03-01', old, 1.0, 0.0, acct=acct, currency='CAD'), action="SPLIT", symbol_new=new,
                net_amount=0.0, time="00:00:00", id=f"{acct}-{old}-rename")


def _categories(lost):
    renames = [('ZQA.TO', 'ZQB.TO'), ('ZQC.TO', 'ZQA.TO')]
    taxable = [_row('2024-01-03', 'ZQA.TO', 100, 20.0), _row('2024-01-04', 'ZQC.TO', 100, 20.0),
               *(_rename(*r, 'margin') for r in renames), _row('2024-03-05', lost, -60, 10.0)]
    tfsa = [_row('2024-02-20', 'ZQC.TO', 30, 15.0, acct='tfsa', currency='CAD'), *(_rename(*r, 'tfsa') for r in renames)]
    doc = json.loads(_radar_main('canada', taxable, tfsa, '2024-03-12', ('--all', '--json')))
    return {r['ticker']: r['category'] for s in doc['sections'] for r in s.get('rows') or []}


class TestHandedOver(unittest.TestCase):

    @rule(R.CA_PLAN_01)
    def test_each_companys_loss_reads_its_own_purchases(self):
        self.assertEqual(_categories('ZQA.TO')['ZQA.TO'], 'VIOLATION')
        self.assertNotEqual(_categories('ZQB.TO')['ZQB.TO'], 'VIOLATION')


if __name__ == "__main__":
    unittest.main()
