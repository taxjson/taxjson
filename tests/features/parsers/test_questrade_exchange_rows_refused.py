"""TJ-6644: the `MGR` rows of a Questrade account that pair in number and are
still no exchange to book: two unlike companies, shares received before the
old ones leave and traded between; and one row two exports spell two ways.
"""
import unittest

from tax_rules import rule
from taxjson.rules import ids as R
from _support.qt_mgr import buy, mgr, read

BUY = buy('2026-03-02', 'ZYA.TO', 100)


def out(ratio=' @ 1:1', day='2026-06-02'):
    return mgr(day, 'ZYA.TO', f'AMBER MINES CORP PLAN OF ARRANGEMENT{ratio}', -100)


def into(name='AMBER MINES INC', qty=100, day='2026-06-02', sym='ZXA.TO'):
    return mgr(day, sym, f'{name} SHRS RECEIVED THRU MERGER', qty)


class TestTwoCompanies(unittest.TestCase):

    @rule(R.CA_CORP_04)
    def test_a_lone_pair_with_no_ratio_needs_names_alike(self):
        units, events, said = read(BUY + out('') + into('CEDAR POWER INC', 37))
        self.assertEqual((units, events), ({'ZYA.TO': -100.0, 'ZXA.TO': 37.0}, []))
        self.assertIn('the rows state no ratio, and their names share no company word', said)
        self.assertEqual(len(read(BUY + out('') + into(qty=37))[1]), 1)

    @rule(R.CA_CORP_04)
    def test_a_stated_ratio_pairs_an_acquirer_of_another_name(self):
        rows = BUY + out() + into('CEDAR POWER INC')
        self.assertEqual(len(read(rows)[1]), 1)
        # ... unless a row whose security is not known may be the other side.
        units, events, said = read(rows + into(sym=''))
        self.assertEqual(events, [])
        self.assertEqual((units['ZYA.TO'], units['ZXA.TO']), (-100.0, 100.0))
        self.assertIn('may be the other side of one', said)
        self.assertEqual(len(read(rows + into(sym='', day='2026-06-20'))[1]), 1)


class TestTheReceiptFirst(unittest.TestCase):

    def _read(self, *trades):
        return read(BUY + buy('2026-03-02', 'ZXA.TO', 20) + into(day='2026-06-02')
                    + ''.join(trades) + out(day='2026-06-04'))

    @rule(R.CA_CORP_03, R.CA_CORP_04)
    def test_a_trade_between_the_two_days(self):
        for sym, day in (('ZXA.TO', '2026-06-03'), ('ZXA.TO', '2026-06-02'),
                         ('ZYA.TO', '2026-06-03')):
            with self.subTest(sym=sym, day=day):
                _units, events, said = self._read(buy(day, sym, 15, side='Sell'))
                self.assertEqual(events, [])
                self.assertIn(f'{sym} is traded on {day}, between the two', said)
        self.assertEqual(len(self._read()[1]), 1)
        self.assertEqual(len(self._read(buy('2026-06-05', 'ZXA.TO', 15, side='Sell'))[1]), 1)


class TestOneRowSpelledTwoWays(unittest.TestCase):

    @rule(R.CA_CORP_04)
    def test_two_exports_of_one_exchange(self):
        rows = buy('2026-03-02', 'ZYA.TO', 250) + out() + into()
        _units, (event,), said = read(rows, rows.replace('ZYA.TO', 'ZYA').replace('ZXA.TO', 'ZXA'))
        self.assertEqual((event.qty_disposed, event.qty_received), (100, 100))
        self.assertNotIn('UNBOOKED', said)


class TestWhatTheRefusalSays(unittest.TestCase):

    def test_shares_held_short_name_the_tt_files(self):
        said = read(buy('2026-03-02', 'ZYA.TO', 40, side='Sell') + out() + into())[2]
        self.assertIn('an opening balance or a ticker change in a .tt file is not read here', said)

    def test_shares_bought_on_the_day_are_held(self):
        said = read(buy('2026-03-02', 'ZYA.TO', 60) + buy('2026-06-02', 'ZYA.TO', 40)
                    + out() + into())[2]
        self.assertNotIn("rows before it hold", said)


if __name__ == '__main__':
    unittest.main()
