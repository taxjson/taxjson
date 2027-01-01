"""TJ-6478: one s.86.1 election over a parent held on two listings of one
account moves its amount once in all (CA-CORP-06). A CAD and a USD holding
are two events under one id, and each moved the whole 60.00: 120.00 left the
parent's cost, and the two sales gained 30.00 for 90.00.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P
from _support.ib_corp_projects import _IB_CA, _IB_HEAD, _IB_TRADES, _ib_buy, _ib_ca

SPIN = 'ZYQ(US0000000777) Spinoff  1 for 4 (ZYR, ZYR CORP, US0000000778)'
ONE = 'TOBASE ZYQ.US ZYQ.TO\nTOBASE ZYR.US ZYR.TO\n'


def book(cad, usd):
    """CAD and USD parent shares, 1 new for 4, and the new ones sold for
    3.00 CAD and 2.00 USD (3.00 CAD) each."""
    def sale(qty, price, cur):
        return (f'Trades,Data,Order,Stocks,{cur},ZYR,"2026-06-10, 10:00:00",{-qty},{price},'
                f'{price},{qty * price:.2f},0,0,0,0,C\n')
    return {('margin', 'ib.csv'): _IB_HEAD.format(acct='U1234567') + _IB_TRADES
            + _ib_buy('ZYQ', cad, 5) + _ib_buy('ZYQ', usd, 4, cur='USD')
            + sale(cad // 4, 3, 'CAD') + sale(usd // 4, 2, 'USD')
            + _IB_CA + _ib_ca(SPIN, cad // 4, 75) + _ib_ca(SPIN, usd // 4, 50, cur='USD')}


class TestOneElectionTwoListings(unittest.TestCase):

    @rule(R.CA_CORP_06)
    def test_the_amount_moves_once(self):
        ran = P.run(self, book(100, 100), [('rollover_s_86_1', ['allocated_acb_cad=60'])],
                    ticker_map=ONE)
        self.assertEqual(ran.gains(), [('ZYR.TO', 25, 30.0, 45.0)] * 2)
        self.assertEqual(ran.held(), {'ZYQ.TO': (200, 1040.0)})      # 500 + 600 - 60
        self.assertIn("the one election's 60.00 CAD is moved once, shared by the ZYQ.TO each "
                      "listing holds: 30.00 for 100 held in CAD, 30.00 for 100 held in USD",
                      ran.diag())

    @rule(R.CA_CORP_06)
    def test_shared_by_the_parent_shares_each_holds(self):
        ran = P.run(self, book(300, 100), [('rollover_s_86_1', ['allocated_acb_cad=60'])],
                    ticker_map=ONE)
        self.assertEqual(ran.gains(), [('ZYR.TO', 75, 45.0, 180.0), ('ZYR.TO', 25, 15.0, 60.0)])

    def _events(self, *copies):
        from taxjson.lib import corp_actions as CA
        return [CA.CorporateAction(
            date='2026-04-01', time='20:25:00', action_type='spinoff', source_symbol='ZYQ.TO',
            source_isin='US0000000777', target_symbol='ZYR.TO', target_isin='US0000000778',
            ratio_new=1, ratio_old=4, qty_disposed=0, qty_received=got, fmv=0, currency=cur, target_currency=cur,
            account='margin') for got, cur in copies]

    @rule(R.CA_CORP_06)
    def test_the_parts_add_to_the_amount(self):
        from taxjson.lib.corp_actions import share_allocated_basis
        got = share_allocated_basis(self._events((25, 'CAD'), (25, 'USD'), (25, 'EUR')),
                                    'rollover_s_86_1', {'allocated_acb_cad': 100.0})
        self.assertEqual([h['allocated_acb_cad'] for h in got], [33.33, 33.33, 33.34])

    @rule(R.CA_CORP_06)
    def test_one_listing_and_a_declared_zero_are_left_as_given(self):
        from taxjson.lib.corp_actions import share_allocated_basis
        for copies, hint in (([(25, 'CAD')], 60.0), ([(25, 'CAD'), (25, 'USD')], 0.0)):
            got = share_allocated_basis(self._events(*copies), 'rollover_s_86_1',
                                        {'allocated_acb_cad': hint})
            self.assertEqual(got, [{'allocated_acb_cad': hint}] * len(copies))

    @rule(R.CA_CORP_06)
    def test_an_amount_with_no_currency_is_refused_over_two(self):
        from taxjson.lib.corp_actions import share_allocated_basis
        with self.assertRaisesRegex(ValueError, 'allocated_acb_cad=<amount>'):
            share_allocated_basis(self._events((25, 'CAD'), (25, 'USD')),
                                  'rollover_s_86_1', {'allocated_acb': 60.0})


if __name__ == '__main__':
    unittest.main()
