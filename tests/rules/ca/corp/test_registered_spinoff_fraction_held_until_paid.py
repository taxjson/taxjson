"""TJ-6482: a registered account's spin-off booked without asking receives
the fraction with the whole shares and sells it when the cash is paid
(CA-CORP-11), so the units a loss is denied by at day 30 count it
(CA-SL-08): 10 ZXQ.TO sold at a loss of 200.00 beside 2.5 held denies 50.00,
not the 40.00 of the 2 whole ones.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P

BOTH = P.MARGIN + P.RRSP


def book(paid='2026-07-24', words='0.5 SHS', tt=''):
    rrsp = (P.RBC_HEAD
            + P.rbc('2026-01-05', 'Buy', 'ZYQ', 'ZYQ PARENT CORP', 25, '-250', 'ZYQ PARENT CORP',
                    price='10')
            + P.rbc('2026-06-15', 'Reorganization', 'ZXQ', 'ZXQ SPINCO INC', 2, 0,
                    'DIS - ZXQ SPINCO INC SPINOFF ON 25 SHS FROM SEC# X123456 ZYQ PARENT CORP '
                    'REC 06/01/26 PAY 06/15/26')
            + P.rbc(paid, 'Reorganization', 'ZXQ', 'ZXQ SPINCO INC', 0, '10.00',
                    f'CIL - ZXQ SPINCO INC CASH IN LIEU OF {words}'))
    margin = (P.RBC_HEAD
              + P.rbc('2026-02-05', 'Buy', 'ZXQ', 'ZXQ SPINCO INC', 10, '-400', 'ZXQ SPINCO INC',
                      price='40')
              + P.rbc('2026-06-19', 'Sell', 'ZXQ', 'ZXQ SPINCO INC', -10, '200',
                      'ZXQ SPINCO INC', price='20'))
    files = {('margin', 'm.csv'): margin, ('rrsp', 'r.csv'): rrsp}
    if tt:
        files['rrsp', 'fraction.tt'] = tt
    return files


class TestRegisteredFraction(unittest.TestCase):

    def _run(self, **kw):
        ran = P.run(self, book(**kw), accounts=BOTH)
        self.assertEqual(ran.code, 0, ran.said)
        return ran

    @rule(R.CA_CORP_11, R.CA_SL_08)
    def test_a_fraction_paid_after_day_30_is_held_then(self):
        ran = self._run()
        self.assertEqual(ran.gains(), [('ZXQ.TO', 10, 400.0, -150.0)])
        self.assertEqual(ran.held('rrsp')['ZXQ.TO'], (2, 0.0))

    @rule(R.CA_CORP_11, R.CA_SL_08)
    def test_a_fraction_paid_before_day_30_is_not(self):
        self.assertEqual(self._run(paid='2026-06-18').gains(), [('ZXQ.TO', 10, 400.0, -160.0)])

    @rule(R.CA_CORP_11)
    def test_a_fraction_of_no_stated_size_is_said(self):
        ran = self._run(words='FRAC SHARES')
        self.assertEqual(ran.gains(), [('ZXQ.TO', 10, 400.0, -160.0)])
        # Nothing there is taxed: a note, and the books stay complete.
        self.assertRegex(ran.diag('rrsp'), 'note: .*not booked .*does not state the fraction')
        self.assertNotIn('UNBOOKED', ran.diag('rrsp') + ran.said)

    @rule(R.CA_CORP_11)
    def test_a_fraction_paid_in_two_currencies_is_a_note(self):
        files = book()
        files['rrsp', 'r.csv'] += P.rbc('2026-07-28', 'Reorganization', 'ZXQ', 'ZXQ SPINCO INC', 0,
                                        '8.00', 'CIL - ZXQ SPINCO INC CASH IN LIEU OF 0.5 SHS',
                                        cur='USD')
        ran = P.run(self, files, accounts=BOTH)
        self.assertEqual(ran.held('rrsp')['ZXQ.TO'], (2, 0.0))
        self.assertRegex(ran.diag('rrsp'), 'note: .*10.00 CAD and 8.00 USD .*not booked')
        self.assertNotIn('UNBOOKED', ran.diag('rrsp') + ran.said)

    @rule(R.CA_CORP_11)
    def test_a_fraction_booked_by_hand_is_booked_once(self):
        ran = self._run(tt='BUYSELL 2026-06-15 10:00:00 ZXQ.TO 0.5 CAD 0 0 0\n'
                           'BUYSELL 2026-07-24 10:00:00 ZXQ.TO -0.5 CAD 20 10 0\n')
        self.assertEqual(ran.gains(), [('ZXQ.TO', 10, 400.0, -150.0)])
        self.assertEqual(ran.held('rrsp')['ZXQ.TO'], (2, 0.0))

    @rule(R.CA_CORP_11)
    def test_a_snapshot_before_the_cash_shows_the_whole_shares(self):
        from taxjson.lib.corp_actions import SHELTERED_DEFAULT
        from taxjson.lib.positions_check import fractions_awaiting_cash
        rows = [{'action': 'BUYSELL', 'date': d, 'symbol': 'ZXQ.TO', 'quantity': q,
                 'corp_event_id': 'e1', 'corp_election': SHELTERED_DEFAULT}
                for d, q in (('2026-06-15', 2.5), ('2026-07-24', -0.5))]
        self.assertEqual(fractions_awaiting_cash(rows, '2026-06-30'),
                         {'ZXQ.TO': [{'quantity': 0.5, 'received': '2026-06-15',
                                      'paid': '2026-07-24'}]})
        self.assertEqual(fractions_awaiting_cash(rows, '2026-07-24'), {})


if __name__ == '__main__':
    unittest.main()
