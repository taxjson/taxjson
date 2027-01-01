"""TJ-6483: an RBC merger whose rows state no ratio sells the fraction its
cash-in-lieu row states, or asks for the ratio (CA-CORP-04, CA-CORP-05). The
missing ratio was read as 1 for 1: 100 ZYQ.TO for 40 NEWQ.TO and 12.00 in
cash for half a share sold 60 NEWQ.TO, at a loss of 588.00.
"""
import re
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support import corp_projects as P

ROLL = 'rollover_s_85_1_5'


def rows(*cash, ratio='', got=40, old=100):
    """OLD ZYQ.TO at 10 exchanged for GOT NEWQ.TO; CASH: (amount, the
    words for the fraction, currency) of each cash-in-lieu row."""
    return (P.RBC_HEAD
            + P.rbc('2026-01-05', 'Buy', 'ZYQ', 'ZYQ CORP', old, f'{-old * 10:g}', 'ZYQ CORP',
                    price='10')
            + P.rbc('2026-06-15', 'Reorganization', 'ZYQ', 'ZYQ CORP', -old, 0,
                    'MGR - ZYQ CORP MERGER TO NEWQ INC' + ratio)
            + P.rbc('2026-06-15', 'Reorganization', 'NEWQ', 'NEWQ INC', got, 0,
                    'MGR - NEWQ INC SHRS RECEIVED THRU MERGER')
            + ''.join(P.rbc('2026-06-18', 'Reorganization', 'NEWQ', 'NEWQ INC', 0, amount,
                            f'CIL - NEWQ INC CASH IN LIEU OF {words}', cur=cur)
                      for amount, words, cur in cash))


HALF = ('12.00', '0.5 SHS', 'CAD')
UNSIZED = ('12.00', 'FRAC SHARES', 'CAD')


class TestRbcMergerWithoutARatio(unittest.TestCase):

    def _run(self, text, hints=(), election=ROLL):
        return P.run(self, {('margin', 'r.csv'): text}, [(election, list(hints))])

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_the_stated_fraction_is_sold(self):
        # 40.5 shares at 1000.00: the half costs 12.35 (the loss of 0.35 is
        # denied, 40 held at day 30, and added to their cost).
        ran = self._run(rows(HALF))
        self.assertEqual(ran.gains(), [('NEWQ.TO', 0.5, 12.35, 0.0)])
        self.assertEqual(ran.held()['NEWQ.TO'], (40, 988.0))
        self.assertIn('the export states no ratio; the 0.5 share(s)', ran.diag())

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_as_a_stated_ratio_reads_it(self):
        ran = self._run(rows(UNSIZED, ratio=' 81 NEW = 200 OLD'))
        self.assertEqual(ran.gains(), [('NEWQ.TO', 0.5, 12.35, 0.0)])

    @rule(R.CA_CORP_04)
    def test_a_fraction_no_row_sizes_asks_for_the_ratio(self):
        ran = P.run(self, {('margin', 'r.csv'): rows(UNSIZED)})
        self.assertEqual(ran.code, 3)
        roll = next(o for o in ran.pending[0]['options'] if o['election'] == ROLL)
        self.assertEqual([h['key'] for h in roll['hints']], ['new_per_old'])
        ran = self._run(rows(UNSIZED), ['new_per_old=0.405'])
        self.assertEqual(ran.gains(), [('NEWQ.TO', 0.5, 12.35, 0.0)])

    @rule(R.CA_CORP_04)
    def test_a_ratio_that_gives_no_fraction_is_refused(self):
        for ratio in ('1', '0.4', '0.39'):
            with self.subTest(ratio=ratio):
                ran = self._run(rows(UNSIZED), [f'new_per_old={ratio}'])
                self.assertEqual(ran.code, 1)
                self.assertIn('not a fraction', ran.said)
                self.assertIn('--hint new_per_old=<ratio>', ran.said)

    @rule(R.CA_CORP_04)
    def test_one_share_or_more_is_no_fraction(self):
        for text in (rows(('12.00', '1.5 SHS', 'CAD')), rows(HALF, ratio=' 1 NEW = 1 OLD')):
            ran = P.run(self, {('margin', 'r.csv'): text})
            self.assertEqual(ran.code, 3)

    @rule(R.CA_CORP_11)
    def test_a_registered_account_is_never_asked(self):
        # Its cost is used nowhere: the 40 delivered at the 1000.00 carried.
        for cash in (UNSIZED, ('12.00', '1.5 SHS', 'CAD')):
            ran = P.run(self, {('rrsp', 'r.csv'): rows(cash)}, accounts=P.RRSP, acct='rrsp')
            self.assertEqual((ran.code, ran.held('rrsp')), (0, {'NEWQ.TO': (40, 1000.0)}))
            self.assertRegex(ran.diag('rrsp'), 'note: .*12.00 CAD .*not booked .*'
                                               'new_per_old=<new shares per old share>')
            self.assertNotIn('UNBOOKED', ran.diag('rrsp') + ran.said)
        ran = P.run(self, {('rrsp', 'r.csv'): rows(HALF)}, accounts=P.RRSP, acct='rrsp')
        self.assertEqual((ran.code, ran.held('rrsp')['NEWQ.TO'][0]), (0, 40))

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_nothing_asked_where_no_fraction_is_sold(self):
        self.assertEqual(self._run(rows()).held()['NEWQ.TO'], (40, 1000.0))
        ran = self._run(rows(UNSIZED), ['fmv_per_share=24'], 'taxable_disposition')
        self.assertEqual(ran.gains(), [('ZYQ.TO', 100, 1000.0, -28.0)])

    @rule(R.CA_CORP_05)
    def test_cash_in_two_currencies_is_not_booked(self):
        ran = self._run(rows(HALF, ('8.00', '0.5 SHS', 'USD')))
        self.assertEqual(ran.gains(), [])
        self.assertEqual(ran.held()['NEWQ.TO'], (40, 1000.0))
        self.assertRegex(ran.diag(), r'UNBOOKED: \[row=r\.csv:5:\w+\].*'
                                     r'12\.00 CAD and 8\.00 USD .*NOT booked')
        ran = self._run(rows(HALF, ('-12.00', '0.5 SHS', 'CAD'), ('8.00', '0.5 SHS', 'USD')))
        self.assertEqual(ran.gains(), [('NEWQ.TO', 0.5, 12.35, 0.0)])     # 8.00 USD: 12.00


    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_one_for_one_of_a_fractional_holding_asks_too(self):
        # 100.5 for 100 can be 1 for 1, or a little over 0.995 for 1.
        text = rows(('5.00', 'FRAC SHARES', 'CAD'), got=100, old=100.5)
        self.assertEqual(P.run(self, {('margin', 'r.csv'): text}).code, 3)
        ran = self._run(text, ['new_per_old=1'])
        self.assertEqual(ran.gains(), [('NEWQ.TO', 0.5, 5.0, 0.0)])
        self.assertEqual(ran.held(), {'NEWQ.TO': (100, 1000.0)})


class TestTwoRbcAccounts(unittest.TestCase):
    """100 ZYQ.TO for 40 NEWQ.TO in one RBC account, 300 for 121 in another,
    one taxjson account: one merger. Copies kept apart by the currency of cash
    that no row sells wrote a SPLIT each, of two ratios, both applied."""

    def _run(self, first, second, ratio='', acct='margin'):
        files = {(acct, 'r.csv'): rows(*first, ratio=ratio),
                 (acct, 's.csv'): rows(*second, ratio=ratio, got=121, old=300).replace(
                     P.ACCT, '99900088')}
        elect = [(ROLL, [])] if acct == 'margin' else []
        ran = P.run(self, files, elect, acct=acct,
                    accounts=P.MARGIN if acct == 'margin' else P.RRSP)
        self.assertEqual(ran.code, 0, ran.said)
        self.assertNotIn('conflicting splits', ran.diag(acct) + ran.said)
        self.assertEqual(ran.held(acct)['NEWQ.TO'][0], 161)
        return ran

    @rule(R.CA_CORP_04, R.CA_CORP_05)
    def test_cash_taken_back_in_one_account(self):
        back = (HALF, ('-12.00', '0.5 SHS', 'CAD'))
        paid = (('8.00', '0.5 SHS', 'CAD'), ('-8.00', '0.5 SHS', 'CAD'), ('6.00', '0.5 SHS', 'USD'))
        for acct in ('margin', 'rrsp'):
            with self.subTest(acct=acct):
                ran = self._run(back, paid, ' 81 NEW = 200 OLD', acct)
                # 162 by the ratio, 161 delivered: the one left is the 6.00 USD
                self.assertEqual(ran._doc(f'{acct}_gains.json')['transactions'][0]['qty'], 1)
                # Said as conflicting splits before: where the gain is taxed,
                # the line names the account, and on the console.
                said = re.search(r'ATTENTION: merger .*broker account (\S+) was taken back, and '
                                 r'its fraction is sold for another account.s: 1 for 6\.00 USD',
                                 ran.diag(acct))
                self.assertEqual(said and said.group(1),
                                 P.ACCT[:2] + '***' if acct == 'margin' else None)
                self.assertEqual('was taken back' in ' '.join(ran.said.split()), bool(said))

    @rule(R.CA_CORP_05)
    def test_nothing_taken_back_says_nothing(self):
        whole = (('6.00', '0.5 SHS', 'CAD'),)
        again = (HALF, ('-12.00', '0.5 SHS', 'CAD'), ('12.00', '0.5 SHS', 'CAD'))
        for first in ((HALF,), again, ()):
            with self.subTest(first=first):
                ran = self._run(first, whole, ' 81 NEW = 200 OLD')
                self.assertNotIn('was taken back', ran.diag())

    @rule(R.CA_CORP_05)
    def test_cash_in_two_currencies_in_one_account(self):
        two = (('6.00', '0.5 SHS', 'USD'), ('8.00', '0.5 SHS', 'CAD'))
        ran = self._run((HALF,), two, ' 81 NEW = 200 OLD')
        self.assertEqual(ran.gains(), [])
        self.assertRegex(ran.diag(), r'UNBOOKED: \[row=s\.csv:\d:\w+\].*12\.00 CAD and 6\.00 USD '
                                     r'and 8\.00 CAD')

    @rule(R.CA_CORP_11)
    def test_a_registered_accounts_unsized_cash_of_two_currencies(self):
        ran = self._run((UNSIZED,), (('8.00', 'FRAC SHARES', 'USD'),), acct='rrsp')
        self.assertEqual(ran.held('rrsp')['NEWQ.TO'], (161, 4000.0))
        self.assertRegex(ran.diag('rrsp'), r'note: .*12\.00 CAD and 8\.00 USD .*not booked')


if __name__ == '__main__':
    unittest.main()
