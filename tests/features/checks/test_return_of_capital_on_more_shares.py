"""TJ-6586: a return of capital whose words state more shares than the books
held is listed by `tjs sanity`, as a dividend's row is. "ON 100 SHS" on 10 held
took the whole 30.00 off the cost of the 10 with nothing said. The figures
stand, and the run says nothing of it: an opening balance, a transfer or an
export that starts later leave the same rows."""
import json
import unittest

from _support import corp_projects as P
from _support.cli_inproc import inproc
from taxjson.lib import positions_check as PC

WORDS = 'ZYQ FUND RETURN OF CAPITAL ON 100 SHS REC 06/01/26 PAY 06/15/26'


def buy(qty, day='2026-01-05'):
    return {'action': 'BUYSELL', 'date': day, 'date_settle': day, 'symbol': 'ZYQ.TO',
            'quantity': qty, 'net_amount': -5.0 * qty, 'currency': 'CAD', 'account': 'margin'}


def roc(words=WORDS, net=-30.0, day='2026-06-15', **kw):
    return {'action': 'ADJUST', 'type': 'roc', 'date': day, 'date_settle': day,
            'symbol': 'ZYQ.TO', 'quantity': 0, 'net_amount': net, 'currency': 'CAD',
            'account': 'margin', 'description': words, **kw}


class TestReturnOfCapitalOnMoreShares(unittest.TestCase):

    def _found(self, *rows):
        return PC.income_share_mismatches(list(rows), 'margin')

    def test_more_shares_than_held(self):
        m, = self._found(buy(10), roc())
        self.assertEqual((m['kind'], m['stated_shares'], m['books_shares'], m['on']),
                         ('return of capital', 100.0, 10.0, '2026-06-01'))

    def test_silent_where_the_words_fit_or_say_nothing(self):
        for rows in ([buy(100), roc()], [buy(200), roc()],
                     [buy(100), buy(-90, '2026-06-05'), roc()],     # sold after the record date
                     [buy(10), roc('ZYQ FUND RETURN OF CAPITAL')],
                     [buy(10), roc(), roc(net=30.0, day='2026-06-16')],          # taken back
                     [buy(10), roc(type='', corp_event_id='e1')]):
            self.assertEqual(self._found(*rows), [])

    def test_a_reversal_takes_back_one_payment(self):
        self.assertEqual(len(self._found(buy(10), roc(), roc(net=30.0), roc())), 1)

    def test_sanity_lists_it(self):
        def book(held):
            return {('margin', 'q.csv'): P.QT_HEAD
                    + P.qt('2026-01-05', 'Buy', 'ZYQ.TO', 'ZYQ FUND WE ACTED AS AGENT', held,
                           net=-5 * held, price=5, act='Trades')
                    + P.qt('2026-06-15', 'DIV', 'ZYQ.TO', WORDS, 0, net='30.00')}
        ran = P.run(self, book(10))
        self.assertEqual(ran.code, 0)
        self.assertEqual(ran.held(), {'ZYQ.TO': (10, 20.0)})
        self.assertNotIn('return of capital', ran.said)
        _code, out, _err = inproc(ran.root, 'sanity')
        self.assertIn('INCOME: 1 return of capital row(s) state shares the books did not hold', out)
        _code, out, _err = inproc(ran.root, 'sanity', '--json')
        self.assertEqual([m['kind'] for m in json.loads(out)['income_share_mismatches']],
                         ['return of capital'])
        _code, out, _err = inproc(P.run(self, book(100)).root, 'sanity')
        self.assertNotIn('state shares the books did not hold', out)


if __name__ == '__main__':
    unittest.main()
